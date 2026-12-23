"""Official-source adapters. Fixed hosts, bounded calls, no credentials in storage/errors."""
import asyncio, calendar, hashlib, json, os, re, time, logging
from datetime import date, timedelta
from urllib.parse import quote
import httpx
from . import db
from .parsing import number

logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

KEYS={'KRX':'KRX_API_KEY','KOSIS':'KOSIS_API_KEY','ECOS':'ECOS_API_KEY'}
KRX_URL='https://data-dbg.krx.co.kr/svc/apis/sto/'
KOSIS_URL='https://kosis.kr/openapi/'
ECOS_URL='https://ecos.bok.or.kr/api/'
MARKETS={'KOSPI':'stk_bydd_trd','KOSDAQ':'ksq_bydd_trd','KONEX':'knx_bydd_trd'}
GATE=asyncio.Semaphore(3)
class SourceError(Exception):
    def __init__(self,message,code=None):
        super().__init__(message)
        self.code=code

def key_config(provider):
    return bool(os.getenv(KEYS[provider]))
def statuses():
    return [{'provider':p,'configured':key_config(p),'verified_at':db.setting('v2_verified_'+p)} for p in KEYS]
def numeric(v):
    x=number(v)
    return x if x is not None and abs(x)<float('inf') else None

async def get(provider, path, params=None, *, ttl=3600, client=None):
    key=os.getenv(KEYS[provider])
    if not key:raise SourceError(provider+' 인증키 미설정','missing_key')
    params=dict(params or {})
    fingerprints=hashlib.sha256(json.dumps([provider,path,params],sort_keys=True).encode()).hexdigest()
    ck='v2-external:'+fingerprints
    with db.connection() as conn:
        row=conn.execute('SELECT content FROM cache WHERE key=? AND expires_at>?',(ck,time.time())).fetchone()
    if row:return json.loads(row[0])
    headers={}
    if provider=='KRX':
        if path not in MARKETS.values():raise SourceError('허용되지 않은 KRX 서비스')
        url=KRX_URL+path;headers={'AUTH_KEY':key}
    elif provider=='KOSIS':
        if path not in ('statisticsSearch.do','statisticsData.do'):raise SourceError('허용되지 않은 KOSIS 서비스')
        url=KOSIS_URL+path;params.update(apiKey=key,method='getList',format='json',jsonVD='Y')
    elif provider=='ECOS':
        if not re.fullmatch(r'Statistic(?:Search|ItemList)/[A-Za-z0-9_/.-]+',path):raise SourceError('허용되지 않은 ECOS 요청')
        head,rest=path.split('/',1); url=ECOS_URL+head+'/'+quote(key,safe='')+'/json/kr/'+rest
    else:raise SourceError('등록되지 않은 기관')
    own=client is None
    client=client or httpx.AsyncClient(timeout=25,follow_redirects=False)
    try:
        async with GATE:
            # Bound external requests separately from DART.
            day=date.today().isoformat()
            with db.connection() as conn:
                usage='v2_usage_'+provider+'_'+day
                count=conn.execute('SELECT value FROM settings WHERE key=?',(usage,)).fetchone()
                count=int(json.loads(count[0])) if count else 0
                if count>=int(os.getenv('CI_EXTERNAL_DAILY_LIMIT','350')):raise SourceError(provider+' 일일 호출 상한','limit')
                conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(usage,json.dumps(count+1)))
            try:
                response=await client.get(url,params=params,headers=headers)
            except httpx.HTTPError:raise SourceError(provider+' 네트워크 오류','network') from None
        if response.status_code!=200:
            status=response.status_code
            code='permission' if status in (401,403) else 'limit' if status==429 else 'network' if status>=500 else 'endpoint' if status==404 else 'request'
            reason='인증·서비스 이용승인 확인' if code=='permission' else '호출 한도' if code=='limit' else '일시적 응답 오류' if code=='network' else 'API 주소·서비스 상태 확인' if code=='endpoint' else '요청 응답 오류'
            raise SourceError(f'{provider} HTTP {status} ({reason})',code)
        if len(response.content)>15_000_000:raise SourceError(provider+' 응답 크기 한도')
        try: data=response.json()
        except ValueError:raise SourceError(provider+' JSON 응답 미제공','format') from None
        if provider=='KRX' and not isinstance(data.get('OutBlock_1') if isinstance(data,dict) else None,list):
            raise SourceError('KRX 서비스 권한 또는 응답 형식 확인 필요','format')
        if provider=='KOSIS' and not isinstance(data,list):
            raise SourceError('KOSIS 인증/통계표 요청 조건 확인 필요')
        if provider=='KOSIS' and any(isinstance(x,dict) and ('err' in x or 'errMsg' in x) for x in data):
            raise SourceError('KOSIS 통계표 조회 실패')
        if provider=='ECOS':
            section=path.split('/')[0]
            if not isinstance(data.get(section,{}).get('row') if isinstance(data,dict) else None,list):
                raise SourceError('ECOS 인증 또는 통계 항목/기간 확인 필요')
        with db.connection() as conn:
            conn.execute('DELETE FROM cache WHERE key LIKE ? AND expires_at<?',('v2-external:%',time.time()))
            conn.execute('INSERT OR REPLACE INTO cache(key,expires_at,content) VALUES(?,?,?)',(ck,time.time()+ttl,json.dumps(data,ensure_ascii=False)))
            conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',('v2_verified_'+provider,json.dumps(db.now())))
        return data
    finally:
        if own:await client.aclose()

async def krx_daily(day,market,client=None):
    data=await get('KRX',MARKETS[market],{'basDd':day.strftime('%Y%m%d')},ttl=86400,client=client)
    result=[]
    for row in data['OutBlock_1']:
        if not isinstance(row,dict):continue
        code=str(row.get('ISU_CD','')).strip()
        if re.fullmatch(r'A[0-9]{6}',code):code=code[1:]
        if re.fullmatch(r'[0-9]{1,6}',code):code=code.zfill(6)
        if not re.fullmatch(r'[0-9A-Z]{6}',code):continue
        if str(row.get('BAS_DD','')).replace('-','')!=day.strftime('%Y%m%d'):continue
        q={'date':day.isoformat(),'market':market,'code':code,'name':row.get('ISU_NM',''),
           **{k:numeric(row.get(v)) for k,v in {'close':'TDD_CLSPRC','open':'TDD_OPNPRC','high':'TDD_HGPRC','low':'TDD_LWPRC','volume':'ACC_TRDVOL','turnover':'ACC_TRDVAL','market_cap':'MKTCAP','shares':'LIST_SHRS','daily_change':'FLUC_RT'}.items()}}
        for field in ('close','market_cap','shares'):
            if q[field] is not None and q[field]<=0:q[field]=None
        q['market_cap_basis']='KRX MKTCAP' if q['market_cap'] is not None else None
        if q['market_cap'] is None and q['close'] is not None and q['shares'] is not None:
            q['market_cap']=q['close']*q['shares'];q['market_cap_basis']='KRX 종가 × 상장주식수'
        result.append(q)
    return result

async def quote_at(code,day,market=None,client=None,preferred=None):
    if not re.fullmatch(r'[0-9A-Z]{6}',code or ''):return None
    markets=[market] if market in MARKETS else ['KOSDAQ','KOSPI']
    if preferred in markets:markets=[preferred]+[m for m in markets if m!=preferred]
    errors={};blocked=set();success=set()
    for offset in range(8):
        target=day-timedelta(days=offset)
        if target.weekday()>4:continue
        for m in markets:
            if m in blocked:continue
            try:
                rows=await krx_daily(target,m,client)
                success.add(m)
                row=next((r for r in rows if r['code']==code and (r['close'] is not None or r['market_cap'] is not None)),None)
                if row:return row
                errors.pop(m,None)
            except SourceError as e:
                errors[m]=e
                if e.code in ('permission','missing_key','format','limit','network','endpoint'):blocked.add(m)
                if e.code in ('missing_key','limit'):raise e
        if len(blocked)==len(markets):break
    if errors:
        labels={'KOSPI':'코스피','KOSDAQ':'코스닥','KONEX':'코넥스'}
        detail='; '.join(f'{labels[m]}({MARKETS[m]}): {e}' for m,e in errors.items())
        codes={e.code for e in errors.values()}
        code=next(iter(codes)) if len(codes)==1 and not success else 'partial'
        raise SourceError(detail,code)
    return None

async def probe_market_services():
    """One bounded read-only check per deployed database; credentials stay server-side."""
    if not key_config('KRX') or db.setting('v2_market_probe_4'):return
    logger=logging.getLogger('uvicorn.error')
    # Last completed calendar year: the quote lookup also covers year-end non-trading days.
    target=date(date.today().year-1,12,31)
    results={}
    for market,code in (('KOSDAQ','348370'),('KOSPI','005930')):
        try:
            q=await quote_at(code,target,market=market)
            results[market]='ok' if q else '거래자료 미확인'
        except SourceError as e:results[market]=str(e)
        except Exception as e:results[market]='자료 처리 오류 ('+type(e).__name__+')'
        logger.info('ARGUS market probe %s %s %s',market,target,results[market])
    with db.connection() as conn:
        conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',
                     ('v2_market_probe_4',json.dumps(results,ensure_ascii=False)))

async def kosis_search(query,client=None):
    data=await get('KOSIS','statisticsSearch.do',{'searchNm':query,'startCount':1,'resultCount':30,'sort':'RANK'},client=client)
    return [{'org':x.get('ORG_ID'),'table':x.get('TBL_ID'),'title':x.get('TBL_NM'),'path':x.get('FULL_PATH'),'item':x.get('ITM_NM'),'source':'KOSIS'} for x in data if x.get('TBL_ID')]

async def kosis_series(org,table,item,objects,start,end,client=None):
    if not all(re.fullmatch(r'[A-Za-z0-9_+.-]{1,100}',v) for v in [org,table,item,*objects]):
        raise SourceError('KOSIS 항목·분류 코드 형식 오류')
    params={'orgId':org,'tblId':table,'itmId':item,'prdSe':'M','startPrdDe':start,'endPrdDe':end}
    params.update({f'objL{i+1}':v for i,v in enumerate(objects)})
    data=await get('KOSIS','statisticsData.do',params,client=client)
    groups={}
    for row in data:
        period=str(row.get('PRD_DE',''))
        if not re.fullmatch(r'\d{6}',period):continue
        codes=[str(row.get(f'C{i}','')) for i in range(1,9)]
        names=[str(row.get(f'C{i}_NM','')) for i in range(1,9)]
        identifier='|'.join([str(row.get('ITM_ID','')),*codes])
        label=' · '.join([str(row.get('ITM_NM','')),*[n for n in names if n]])
        group=groups.setdefault(identifier,{'name':label,'unit':row.get('UNIT_NM'),'rows':[]})
        group['rows'].append({'month':period,'value':numeric(row.get('DT'))})
    for group in groups.values():
        index={r['month']:r['value'] for r in group['rows']}
        for r in group['rows']:
            prior=index.get(str(int(r['month'][:4])-1)+r['month'][4:])
            r['yoy']=(r['value']/prior-1)*100 if r['value'] is not None and prior not in (None,0) else None
        group['rows'].sort(key=lambda r:r['month'])
    return {'source':'KOSIS','org':org,'table':table,'series':list(groups.values()),'note':'최신 개정 통계 기준 · 과거 발표 당시 빈티지는 보장하지 않음'}

async def ecos_series(table,item,cycle,start,end,client=None):
    if not all(re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',v) for v in (table,item,cycle,start,end)):
        raise SourceError('ECOS 코드 형식 오류')
    data=await get('ECOS',f'StatisticSearch/1/1000/{table}/{cycle}/{start}/{end}/{item}',client=client)
    rows=data['StatisticSearch']['row']
    return {'source':'ECOS','table':table,'item':item,'name':rows[0].get('ITEM_NAME1') if rows else '',
            'unit':rows[0].get('UNIT_NAME') if rows else '', 'rows':[{'period':r.get('TIME'),'value':numeric(r.get('DATA_VALUE'))} for r in rows],
            'note':'최신 개정 통계 기준'}

async def check_all(client=None):
    today=date.today()
    targets=[('KRX',lambda:quote_at('005930',today-timedelta(days=1),'KOSPI',client)),
             ('KOSIS',lambda:kosis_search('광공업생산지수',client)),
             ('ECOS',lambda:ecos_series('722Y001','0101000','D','20250102','20250108',client))]
    async def run(p,operation):
        try:
            result=await operation()
            return {'provider':p,'configured':key_config(p),'status':'verified' if result and (p!='ECOS' or result.get('rows')) else 'no_data','verified_at':db.setting('v2_verified_'+p)}
        except SourceError as e:return {'provider':p,'configured':key_config(p),'status':'failed' if key_config(p) else 'missing','reason':str(e)}
    return await asyncio.gather(*(run(*t) for t in targets))
