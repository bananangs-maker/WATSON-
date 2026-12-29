"""Official-source adapters. Fixed hosts, bounded calls, no credentials in storage/errors."""
import asyncio, calendar, hashlib, json, os, re, time, logging
from datetime import date, timedelta
from urllib.parse import quote, unquote
import httpx
from . import db
from .parsing import number

logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

KEYS={'FSC':'FSC_API_KEY','KRX':'KRX_API_KEY','KOSIS':'KOSIS_API_KEY','ECOS':'ECOS_API_KEY'}
KRX_URL='https://data-dbg.krx.co.kr/svc/apis/sto/'
KRX_INDEX_URL='https://data-dbg.krx.co.kr/svc/apis/idx/'
INDEX_MARKETS={'KOSPI':'kospi_dd_trd','KOSDAQ':'kosdaq_dd_trd'}
FSC_URL='https://apis.data.go.kr/1160100/'
# The portal's current V3 service and prior documented V2 operation.
# Only these fixed official endpoints can receive the service key.
FSC_PATHS=('GetStockSecuritiesInfoService_V3/getStockPriceInfo_V3',
           'GetStockSecuritiesInfoService_V3/getStockPriceInfo',
           'GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2')
KOSIS_URL='https://kosis.kr/openapi/'
ECOS_URL='https://ecos.bok.or.kr/api/'
MARKETS={'KOSPI':'stk_bydd_trd','KOSDAQ':'ksq_bydd_trd','KONEX':'knx_bydd_trd'}
_GATES={}
_REQUESTS={}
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
    # Only one request for identical parameters at a time. Other keys keep
    # using the existing provider concurrency bound. Failures are not cached.
    loop=asyncio.get_running_loop()
    token=(loop,str(db.db_path().resolve()),ck)
    gate=_GATES.setdefault(loop,[asyncio.Semaphore(3),0]);gate[1]+=1
    entry=_REQUESTS.setdefault(token,[asyncio.Lock(),0]);entry[1]+=1
    try:
        async with entry[0]:
            return await _get_locked(provider,path,params,ttl,client,key,ck,gate[0])
    finally:
        entry[1]-=1
        if not entry[1]:_REQUESTS.pop(token,None)
        gate[1]-=1
        if not gate[1]:_GATES.pop(loop,None)


async def _get_locked(provider,path,params,ttl,client,key,ck,gate):
    def cached():
        with db.connection() as conn:
            row=conn.execute('SELECT content FROM cache WHERE key=? AND expires_at>?',(ck,time.time())).fetchone()
            return json.loads(row[0]) if row else None
    saved=await asyncio.to_thread(cached)
    if saved is not None:return saved
    headers={}
    if provider=='KRX':
        if path in MARKETS.values():url=KRX_URL+path
        elif path in INDEX_MARKETS.values():url=KRX_INDEX_URL+path
        else:raise SourceError('허용되지 않은 KRX 서비스')
        headers={'AUTH_KEY':key}
    elif provider=='FSC':
        if path not in FSC_PATHS:raise SourceError('허용되지 않은 FSC 서비스')
        url=FSC_URL+path
        # Both portal key representations are accepted; httpx encodes exactly once.
        params.update(serviceKey=unquote(key.strip()),resultType='json')
    elif provider=='KOSIS':
        if path not in ('statisticsSearch.do','statisticsData.do','Param/statisticsParameterData.do'):raise SourceError('허용되지 않은 KOSIS 서비스')
        url=KOSIS_URL+path;params.setdefault('method','getList');params.update(apiKey=key,format='json',jsonVD='Y')
    elif provider=='ECOS':
        if not re.fullmatch(r'Statistic(?:Search|ItemList)/[A-Za-z0-9_/.-]+',path):raise SourceError('허용되지 않은 ECOS 요청')
        head,rest=path.split('/',1); url=ECOS_URL+head+'/'+quote(key,safe='')+'/json/kr/'+rest
    else:raise SourceError('등록되지 않은 기관')
    own=client is None
    client=client or httpx.AsyncClient(timeout=25,follow_redirects=False)
    try:
        async with gate:
            # Bound external requests separately from DART.
            def reserve():
                day=date.today().isoformat()
                with db.connection() as conn:
                    conn.execute('BEGIN IMMEDIATE')
                    usage='v2_usage_'+provider+'_'+day
                    count=conn.execute('SELECT value FROM settings WHERE key=?',(usage,)).fetchone()
                    count=int(json.loads(count[0])) if count else 0
                    if count>=int(os.getenv('CI_EXTERNAL_DAILY_LIMIT','350')):raise SourceError(provider+' 일일 호출 상한','limit')
                    conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(usage,json.dumps(count+1)))
            await asyncio.to_thread(reserve)
            try:
                response=await client.get(url,params=params,headers=headers)
            except httpx.HTTPError:raise SourceError(provider+' 네트워크 오류','network') from None
        if response.status_code!=200:
            status=response.status_code
            code='permission' if status in (401,403) else 'limit' if status==429 else 'network' if status>=500 else 'endpoint' if status==404 else 'request'
            reason='인증·서비스 이용승인 확인' if code=='permission' else '호출 한도' if code=='limit' else '일시적 응답 오류' if code=='network' else 'API 주소·서비스 상태 확인' if code=='endpoint' else '요청 응답 오류'
            raise SourceError(f'{provider} HTTP {status} ({reason})',code)
        if len(response.content)>15_000_000:raise SourceError(provider+' 응답 크기 한도')
        try: data=await asyncio.to_thread(response.json)
        except ValueError:
            if provider=='FSC':
                # Gateway errors can be XML even when JSON was requested.
                from xml.etree import ElementTree as ET
                try:
                    root=ET.fromstring(response.content)
                    value=root.findtext('.//returnReasonCode') or root.findtext('.//resultCode')
                    if value:fsc_error(value)
                except ET.ParseError:pass
            raise SourceError(provider+' JSON 응답 미제공','format') from None
        if provider=='FSC':
            envelope=data.get('response') if isinstance(data,dict) else None
            error=data.get('OpenAPI_ServiceResponse') if isinstance(data,dict) else None
            if isinstance(error,dict):
                header=error.get('cmmMsgHeader') or {}
                fsc_error(header.get('returnReasonCode'))
            if not isinstance(envelope,dict):raise SourceError('FSC 응답 형식 확인 필요','format')
            header=envelope.get('header') or {}
            if str(header.get('resultCode')) not in ('0','00'):fsc_error(header.get('resultCode'))
            if not isinstance(envelope.get('body'),dict):raise SourceError('FSC 자료 본문 미확인','format')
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
        def save():
            serialized=json.dumps(data,ensure_ascii=False)
            with db.connection() as conn:
                conn.execute('DELETE FROM cache WHERE key LIKE ? AND expires_at<?',('v2-external:%',time.time()))
                conn.execute('INSERT OR REPLACE INTO cache(key,expires_at,content) VALUES(?,?,?)',(ck,time.time()+ttl,serialized))
                conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',('v2_verified_'+provider,json.dumps(db.now())))
        await asyncio.to_thread(save)
        return data
    finally:
        if own:await client.aclose()

def fsc_error(value):
    # Do not log the provider's free-form error message or request URL.
    code=str(value or '')
    code=code if re.fullmatch(r'[0-9]{1,3}',code) else '미확인'
    meaning='permission' if code in ('20','21','30','31','32','33') else 'limit' if code=='22' else 'endpoint' if code in ('12','23') else 'no_data' if code=='03' else 'request'
    if code in ('01','02','04','05'):meaning='network'
    label={'permission':'인증·서비스 이용승인 확인','limit':'호출 한도','endpoint':'API 주소·서비스 상태 확인','network':'일시적 응답 오류','request':'요청 응답 오류','no_data':'거래자료 없음'}[meaning]
    raise SourceError(f'FSC 응답 코드 {code} ({label})',meaning)

def stock_code(value):
    code=str(value or '').strip()
    if re.fullmatch(r'A[0-9]{6}',code):code=code[1:]
    if re.fullmatch(r'[0-9]{1,6}',code):code=code.zfill(6)
    return code if re.fullmatch(r'[0-9A-Z]{6}',code) else None

async def fsc_quote_at(code,day,market=None,client=None):
    if not stock_code(code):return None
    code=stock_code(code)
    earliest=day-timedelta(days=7)
    saved=await asyncio.to_thread(db.setting,'v2_fsc_path')
    paths=([saved]+[p for p in FSC_PATHS if p!=saved]) if saved in FSC_PATHS else list(FSC_PATHS)
    errors=[]
    for path in paths:
        v3='Service_V3/' in path
        params={'numOfRows':100,'pageNo':1,
                'beginBasDt':earliest.strftime('%Y%m%d'),'endBasDt':(day+timedelta(days=1)).strftime('%Y%m%d'),
                ('srtnCd' if v3 else 'likeSrtnCd'):code}
        try:
            data=await get('FSC',path,params,ttl=600 if day>=date.today()-timedelta(days=3) else 86400,client=client)
        except SourceError as e:
            if e.code=='no_data':return None
            errors.append(e)
            if e.code in ('limit','missing_key','network'):raise
            continue
        body=data['response']['body']
        items=body.get('items') or []
        if isinstance(items,dict):items=items.get('item') or []
        if isinstance(items,dict):items=[items]
        if not isinstance(items,list):raise SourceError('FSC 시세 행 형식 확인 필요','format')
        # Always check identity, actual date and market locally; never accept an unrelated stock.
        rows=[]
        for row in items:
            if not isinstance(row,dict) or stock_code(row.get('srtnCd'))!=code:continue
            raw=str(row.get('basDt','')).replace('-','')
            if not re.fullmatch(r'[0-9]{8}',raw):continue
            try:actual=date(int(raw[:4]),int(raw[4:6]),int(raw[6:]))
            except ValueError:continue
            if not earliest<=actual<=day:continue
            m=str(row.get('mrktCtg') or row.get('mrktCls') or '').strip().upper()
            m={'유가증권':'KOSPI','코스피':'KOSPI','코스닥':'KOSDAQ','코넥스':'KONEX'}.get(m,m)
            if m not in MARKETS or (market and m!=market):continue
            q={'date':actual.isoformat(),'market':m,'code':code,'name':row.get('itmsNm',''),'provider':'FSC',
               **{k:numeric(row.get(v)) for k,v in {'close':'clpr','open':'mkp','high':'hipr','low':'lopr','volume':'trqu','turnover':'trPrc','market_cap':'mrktTotAmt','shares':'lstgStCnt','daily_change':'fltRt'}.items()}}
            for field in ('close','market_cap','shares'):
                if q[field] is not None and q[field]<=0:q[field]=None
            q['market_cap_basis']='금융위원회 mrktTotAmt' if q['market_cap'] is not None else None
            if q['market_cap'] is None and q['close'] is not None and q['shares'] is not None:
                q['market_cap']=q['close']*q['shares'];q['market_cap_basis']='금융위원회 종가 × 상장주식수'
            if q['close'] is not None or q['market_cap'] is not None:rows.append(q)
        total=numeric(body.get('totalCount'))
        if total is not None and total>len(items):
            raise SourceError('FSC 종목·기간 요청 결과 초과 · 필터 확인 필요','format')
        if path!=saved:
            def remember_path():
                with db.connection() as conn:
                    conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',('v2_fsc_path',json.dumps(path)))
            await asyncio.to_thread(remember_path)
        return max(rows,key=lambda r:r['date']) if rows else None
    if errors:raise errors[-1]
    return None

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
        q={'date':day.isoformat(),'market':market,'code':code,'name':row.get('ISU_NM',''),'provider':'KRX',
           **{k:numeric(row.get(v)) for k,v in {'close':'TDD_CLSPRC','open':'TDD_OPNPRC','high':'TDD_HGPRC','low':'TDD_LWPRC','volume':'ACC_TRDVOL','turnover':'ACC_TRDVAL','market_cap':'MKTCAP','shares':'LIST_SHRS','daily_change':'FLUC_RT'}.items()}}
        for field in ('close','market_cap','shares'):
            if q[field] is not None and q[field]<=0:q[field]=None
        q['market_cap_basis']='KRX MKTCAP' if q['market_cap'] is not None else None
        if q['market_cap'] is None and q['close'] is not None and q['shares'] is not None:
            q['market_cap']=q['close']*q['shares'];q['market_cap_basis']='KRX 종가 × 상장주식수'
        result.append(q)
    return result

async def krx_quote_at(code,day,market=None,client=None,preferred=None):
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

async def quote_at(code,day,market=None,client=None,preferred=None):
    if key_config('FSC'):
        try:
            return await fsc_quote_at(code,day,market,client)
        except SourceError as e:
            if not key_config('KRX'):raise
            try:
                q=await krx_quote_at(code,day,market,client,preferred)
                if q:return q
            except SourceError:
                pass
            # Primary error remains visible; the obsolete provider must not mask it.
            raise e
    return await krx_quote_at(code,day,market,client,preferred)

def remember_market_quote(cid,day,q):
    """Merge a period into the cache without overwriting other collectors' periods."""
    key='v2_quotes:'+cid
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        stored=json.loads(row[0]) if row else {}
        current=stored.get(str(day),{})
        if not current.get('date') or q['date']>=current['date']:
            stored[str(day)]=q
            conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(key,json.dumps(stored,ensure_ascii=False)))

def remember_market_error(cid,day,error):
    key='v2_market_errors:'+cid
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        stored=json.loads(row[0]) if row else {}
        quotes=conn.execute('SELECT value FROM settings WHERE key=?',('v2_quotes:'+cid,)).fetchone()
        quote=(json.loads(quotes[0]) if quotes else {}).get(str(day),{})
        if (quote.get('market_cap') or 0)>0 and quote.get('date','9999-12-31')<=str(day):error=None
        if error is None:
            if str(day) not in stored:return
            stored.pop(str(day))
        else:
            if stored.get(str(day))==error:return
            stored[str(day)]=error
        conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(key,json.dumps(stored,ensure_ascii=False)))


async def probe_market_services():
    """Check the registered source; validate Enchem annual and interim real quotations."""
    primary='FSC' if key_config('FSC') else 'KRX'
    if not key_config(primary) or db.setting('v2_market_probe_fsc_1'):return
    logger=logging.getLogger('uvicorn.error')
    today=date.today()
    last=today.year-1
    quarter=(today.month-1)//3
    last_completed=date(today.year,quarter*3,calendar.monthrange(today.year,quarter*3)[1]) if quarter else date(last,12,31)
    targets=[('KOSDAQ','348370',date(y,12,31)) for y in range(last-4,last+1)]
    if last_completed>targets[-1][2]:targets.append(('KOSDAQ','348370',last_completed))
    targets.append(('KOSPI','005930',date(last,12,31)))
    results={}
    for market,code,target in targets:
        try:
            q=await (fsc_quote_at(code,target,market=market) if primary=='FSC' else krx_quote_at(code,target,market=market))
            # The user specifically requested Enchem verification. Persist only verified
            # official quotations for its existing company record, never synthetic values.
            if q and code=='348370' and q.get('market_cap') is not None:
                with db.connection() as conn:
                    company=conn.execute("SELECT id,stock_code FROM companies WHERE id='enchem' AND demo=0").fetchone()
                if company and company['stock_code'] in (None,'','348370'):
                    remember_market_quote('enchem',target,q)
            result=('ok actual='+q['date']+' cap='+str(q['market_cap'] is not None)+' close='+str(q['close'] is not None)) if q else '거래자료 미확인'
            logger.info('ARGUS market probe %s %s %s %s',primary,code,target,result)
            results[code+':'+target.isoformat()]=result
        except SourceError as e:
            logger.warning('ARGUS market probe %s %s %s %s',primary,code,target,str(e))
            results[code+':'+target.isoformat()]=str(e)
            if e.code in ('permission','missing_key','limit','endpoint','network','format'):break
        except Exception as e:
            logger.warning('ARGUS market probe %s 처리 오류 (%s)',primary,type(e).__name__)
            break
    with db.connection() as conn:
        conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',
                     ('v2_market_probe_fsc_1',json.dumps(results,ensure_ascii=False)))

async def kosis_search(query,client=None):
    data=await get('KOSIS','statisticsSearch.do',{'searchNm':query,'startCount':1,'resultCount':30,'sort':'RANK'},client=client)
    return [{'org':x.get('ORG_ID'),'table':x.get('TBL_ID'),'title':x.get('TBL_NM'),'path':x.get('FULL_PATH'),'item':x.get('ITM_NM'),'source':'KOSIS'} for x in data if x.get('TBL_ID')]

async def kosis_series(org,table,item,objects,start,end,client=None):
    if not all(re.fullmatch(r'[A-Za-z0-9_+.-]{1,100}',v) for v in [org,table,item,*objects]):
        raise SourceError('KOSIS 항목·분류 코드 형식 오류')
    params={'orgId':org,'tblId':table,'itmId':item,'prdSe':'M','startPrdDe':start,'endPrdDe':end}
    params.update({f'objL{i+1}':v for i,v in enumerate(objects)})
    data=await get('KOSIS','Param/statisticsParameterData.do',params,client=client)
    groups={}
    for row in data:
        period=str(row.get('PRD_DE',''))
        if not re.fullmatch(r'\d{6}',period):continue
        codes=[str(row.get(f'C{i}','')) for i in range(1,9)]
        names=[str(row.get(f'C{i}_NM','')) for i in range(1,9)]
        identifier='|'.join([str(row.get('ITM_ID','')),*codes])
        label=' · '.join([str(row.get('ITM_NM','')),*[n for n in names if n]])
        group=groups.setdefault(identifier,{'name':label,'item_name':row.get('ITM_NM'),'item_code':row.get('ITM_ID'),'objects':[n for n in names if n],'unit':row.get('UNIT_NM'),'rows':[]})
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
    targets=[('FSC',lambda:fsc_quote_at('005930',today-timedelta(days=1),'KOSPI',client)),
             ('KRX',lambda:krx_quote_at('005930',today-timedelta(days=1),'KOSPI',client)),
             ('KOSIS',lambda:kosis_search('광공업생산지수',client)),
             ('ECOS',lambda:ecos_series('722Y001','0101000','D','20250102','20250108',client))]
    async def run(p,operation):
        try:
            result=await operation()
            return {'provider':p,'configured':key_config(p),'status':'verified' if result and (p!='ECOS' or result.get('rows')) else 'no_data','verified_at':db.setting('v2_verified_'+p)}
        except SourceError as e:return {'provider':p,'configured':key_config(p),'status':'failed' if key_config(p) else 'missing','reason':str(e)}
    return await asyncio.gather(*(run(*t) for t in targets))
