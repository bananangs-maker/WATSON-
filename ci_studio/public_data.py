"""Isolated official public-data collection. Never replaces DART facts."""
import asyncio, json, os, re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote
import httpx
from lxml import etree
from . import db
from .dart import DartClient

BASE='https://apis.data.go.kr/'
FTC=BASE+'1130000/'
SOURCES={
 1:('금융위원회 기업기본정보','15043184',BASE+'1160100/service/GetCorpBasicInfoService_V2/getCorpOutline_V2','ServiceKey','profile'),
 2:('금융위원회 기업재무정보','15043459',BASE+'1160100/service/GetFinaStatInfoService_V2/getSummFinaStat_V2','serviceKey','finance'),
 3:('국세청 사업자등록 상태조회','15081808','https://api.odcloud.kr/api/nts-businessman/v1/status','serviceKey','profile'),
 4:('공정위 공개년월','15091910',FTC+'publicYmList/publicYmListApi','ServiceKey','groups'),
 5:('공정위 지정 기업집단','15091886',FTC+'appnGroupSttusList/appnGroupSttusListApi','ServiceKey','groups'),
 6:('공정위 소속회사','15091891',FTC+'appnGroupAffiList/appnGroupAffiListApi','ServiceKey','groups'),
 7:('공정위 소속회사 재무','15091895',FTC+'financeCompSttusList/financeCompSttusListApi','ServiceKey','groups'),
 8:('공정위 소속회사 주주','15091900',FTC+'stockholderCompSttusList/stockholderCompSttusListApi','ServiceKey','groups'),
 9:('공정위 소속회사 임원','15091898',FTC+'executiveCompSttusList/executiveCompSttusListApi','ServiceKey','groups'),
 10:('공정위 지주회사 소속','15091909',FTC+'holdingProgCompSttusList/holdingProgCompStusListApi','serviceKey','groups'),
 11:('공정위 계열 편입·제외','15093659',FTC+'tyAssetsRentDelngDtlsList/tyAssetsRentDelngDtlsListApi','serviceKey','groups'),
 12:('한국산업단지공단 공장등록','15087611',BASE+'B550624/fctryRegistInfo/getFctryPrdctnService_v2','serviceKey','factories'),
 13:('국민연금공단 가입사업장','3046071',BASE+'B552015/NpsBplcInfoInqireServiceV2/getBassInfoSearchV2','serviceKey','employment'),
 14:('근로복지공단 고용보험','15059256',BASE+'B490001/gySjbPstateInfoService/getGySjBoheomBsshItem','serviceKey','employment'),
}
GROUPS={g:tuple(n for n,s in SOURCES.items() if s[4]==g) for g in ('profile','finance','groups','factories','employment')}
GATE=asyncio.Semaphore(2)
LATEST_GROUPS=frozenset(('profile','factories','employment'))
AUTO_GROUPS=LATEST_GROUPS|{'finance'}
AUTO_FRESH=timedelta(days=7)
AUTO_ERROR_COOLDOWN=timedelta(hours=1)
AUTO_TIMEOUT=120
class PublicError(Exception): pass

def key(n): return os.getenv(f'DATA{n}_API_KEY','').strip()
def statuses(): return [{'id':n,'name':s[0],'group':s[4],'configured':bool(key(n)),'source_url':f'https://www.data.go.kr/data/{s[1]}/openapi.do'} for n,s in SOURCES.items()]
def digits(x): return re.sub(r'[^0-9]','',str(x or ''))
def name_key(x): return re.sub(r'\s+','',re.sub(r'주식회사|\(주\)|㈜','',str(x or '') )).casefold()
def setting_set(k,v):
    with db.connection() as conn: conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(k,json.dumps(v,ensure_ascii=False)))
def snapshot_key(cid,n,year):
    return f'public-data:{cid}:{n}:'+ (str(year) if n==2 or 4<=n<=11 else 'latest')
def snapshot(cid,n,year): return db.setting(snapshot_key(cid,n,year),{})
def read(cid,group,year):
    return [{'source':s,'snapshot':snapshot(cid,s['id'],year)} for s in statuses() if s['group']==group]

def recent(timestamp,window):
    if not timestamp:return False
    try:
        at=datetime.fromisoformat(timestamp.replace('Z','+00:00'))
        if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
        return timedelta(0)<=datetime.now(timezone.utc)-at<window
    except (ValueError,TypeError,AttributeError):return False

def operation_key(ctx,group):
    # These three sources are latest-only. Changing the financial period must
    # not schedule an overlapping collection for the same source snapshot.
    period='latest' if group in LATEST_GROUPS else ctx.year
    return f'public-data:{ctx.company_id}:{group}:{period}'

def auto_plan(ctx,c,group):
    if group not in AUTO_GROUPS:raise ValueError('자동 수집 대상이 아닙니다.')
    due=set();errors=[]
    for n in GROUPS[group]:
        if not key(n):continue
        old=snapshot(c['id'],n,ctx.year)
        if old.get('last_error') and recent(old.get('attempted_at'),AUTO_ERROR_COOLDOWN):
            errors.append(SOURCES[n][0]+': '+old['last_error']);continue
        if old.get('status') in ('matched','candidate','empty') and recent(old.get('collected_at'),AUTO_FRESH):continue
        due.add(n)
    return due,errors

async def collect_auto(ctx,c,group):
    due,cached_errors=auto_plan(ctx,c,group)
    if not due:return {'collected':0,'errors':cached_errors}
    try:
        result=await asyncio.wait_for(collect(ctx,c,group,only=due),timeout=AUTO_TIMEOUT)
        return {**result,'errors':cached_errors+result['errors']}
    except asyncio.TimeoutError:
        still_due,errors=auto_plan(ctx,c,group)
        reason='자동 수집 대기 시간 초과 · 기존 자료 유지'
        for n in due&still_due:
            k=snapshot_key(c['id'],n,ctx.year)
            setting_set(k,{**snapshot(c['id'],n,ctx.year),'last_error':reason,'attempted_at':db.now()})
            errors.append(SOURCES[n][0]+': '+reason)
        return {'collected':0,'errors':errors or [reason]}

def reserve_call(n):
    k=f'public-data-usage:{n}:{date.today().isoformat()}'
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('SELECT value FROM settings WHERE key=?',(k,)).fetchone()
        count=int(row[0]) if row else 0
        if count>=150: raise PublicError('일일 호출 상한에 도달했습니다.')
        conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(k,str(count+1)))

def xml_dict(node):
    if not len(node): return node.text or ''
    out={}
    for child in node:
        k=etree.QName(child).localname; v=xml_dict(child)
        if k in out:
            if not isinstance(out[k],list):out[k]=[out[k]]
            out[k].append(v)
        else:out[k]=v
    return out

def parse(content,n):
    try: data=json.loads(content)
    except (ValueError,UnicodeError):
        try:
            parser=etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False)
            root=etree.fromstring(content,parser)
            if root.getroottree().docinfo.doctype:raise PublicError('지원하지 않는 XML 응답')
            data={etree.QName(root).localname:xml_dict(root)}
        except (etree.XMLSyntaxError,ValueError):raise PublicError('응답 형식을 확인하십시오.') from None
    if not isinstance(data,dict):raise PublicError('응답 형식을 확인하십시오.')
    if n==3:
        if data.get('status_code')!='OK' or not isinstance(data.get('data'),list):raise PublicError('국세청 응답 또는 이용 권한을 확인하십시오.')
        return data['data'],len(data['data'])
    envelope=data.get('response')
    # Some services omit the outer wrapper; still require explicit success.
    if not isinstance(envelope,dict):envelope=data
    header=envelope.get('header')
    if not isinstance(header,dict):raise PublicError('API 응답 또는 이용 권한을 확인하십시오.')
    code=str(header.get('resultCode',''))
    if code=='03':return [],0
    if code not in ('00','0','0000'):raise PublicError('API 정상 응답 미확인 (인증·호출 한도·요청 조건 확인)')
    body=envelope.get('body')
    if body in ('',None):return [],0
    if not isinstance(body,dict):raise PublicError('자료 본문 형식을 확인하십시오.')
    total=body.get('totalCount')
    try:total=int(total)
    except (ValueError,TypeError):total=None
    def records(v):
        if isinstance(v,list):return [r for x in v for r in records(x)]
        if not isinstance(v,dict):return []
        if any(isinstance(x,(dict,list)) for x in v.values()):
            return [r for x in v.values() if isinstance(x,(dict,list)) for r in records(x)]
        return [v] if v else []
    rows=records({k:v for k,v in body.items() if k not in ('totalCount','pageNo','numOfRows')})
    if not rows and total not in (None,0):raise PublicError('자료 행 형식을 확인하십시오.')
    return rows,total

async def request(n,params,client,*,body=None,operation=None):
    secret=key(n)
    if not secret:raise PublicError('서버 인증키 미설정')
    url,auth=SOURCES[n][2:4]
    if operation is not None:
        if n!=13 or operation not in ('getDetailInfoSearchV2','getPdAcctoSttusInfoSearchV2'):raise PublicError('등록되지 않은 조회 기능')
        url=url.rsplit('/',1)[0]+'/'+operation
    query={**params,auth:unquote(secret)}
    async with GATE:
        await asyncio.to_thread(reserve_call,n)
        try:
            async with asyncio.timeout(12):
                # Fixed destinations and no redirects; never log a request URI or raw error.
                async with client.stream('POST' if body is not None else 'GET',url,params=query,**({'json':body} if body is not None else {})) as response:
                    if response.status_code!=200:raise PublicError(f'HTTP {response.status_code} · 기관 응답 확인 필요')
                    chunks=[];size=0
                    async for chunk in response.aiter_bytes():
                        size+=len(chunk)
                        if size>4_000_000:raise PublicError('응답 크기 상한')
                        chunks.append(chunk)
        except (httpx.HTTPError,TimeoutError):raise PublicError('기관 응답 지연 또는 연결 오류') from None
    return parse(b''.join(chunks),n)

async def pages(n,params,client,limit=3,rows=100):
    result=[]
    for p in range(1,limit+1):
        part,total=await request(n,{**params,'pageNo':p,'numOfRows':rows},client)
        result.extend(part)
        if total is not None and len(result)>=total:return result,True
        if not part:return result,total in (None,0) or len(result)>=total
        if total is None and len(part)<rows:return result,True
    return result,False

# Only selected allowlisted public business fields are stored/displayed; no raw error messages.
FIELDS={
1:{'corpNm':'법인명','enpRprFnm':'대표자','enpEstbDt':'설립일','enpBsadr':'주소','enpHmpgUrl':'홈페이지','enpMainBizNm':'주요 사업','enpEmpeCnt':'종업원 수','basDt':'자료 기준일','crno':'법인등록번호','bzno':'사업자등록번호'},
2:{'bizYear':'사업연도','basDt':'자료 기준일','fnclDcdNm':'재무제표 구분','curCd':'통화','enpSaleAmt':'매출액 (원문 단위)','enpBzopPft':'영업이익 (원문 단위)','enpCrtmNpf':'당기순이익 (원문 단위)','enpTastAmt':'자산 (원문 단위)','enpTdbtAmt':'부채 (원문 단위)','enpTcptAmt':'자본 (원문 단위)'},
3:{'b_no':'사업자등록번호','b_stt':'사업자 상태','tax_type':'과세 유형','end_dt':'폐업일'},
4:{'jobSeCode':'지정/지주 구분','othbcYm':'공개년월'},
5:{'unityGrupNm':'기업집단','unityGrupCode':'집단코드','smerNm':'동일인','repreCmpny':'대표회사','sumCmpnyCo':'계열회사 수','invstmntLmtt':'집단 구분'},
6:{'unityGrupNm':'기업집단','unityGrupCode':'집단코드','cmpnyNm':'회사명','jurirno':'법인등록번호','bizrno':'사업자등록번호','rprsntvNm':'대표자','incorDe':'편입일'},
7:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','stlmntDe':'결산일','assetsTotamt':'자산총액','debtTotamt':'부채총액','caplTotamt':'자본총액','salesAmt':'매출액','thstrmNtpf':'순이익'},
8:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','stockholderNm':'주주명','stockholderSe':'주주구분','commonStockQotaRt':'보통주 지분율','prfrStockQotaRt':'우선주 지분율'},
9:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','exctvNm':'임원명','executiveNm':'임원명','ofcpsNm':'직위','smerRelate':'동일인과의 관계'},
10:{'cmpnyNm':'회사명','jurirno':'법인등록번호','holdingCmpnyNm':'지주회사','subsidiaryNm':'자회사','grandchildNm':'손자회사','qotaRt':'지분율'},
11:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','chngDe':'변경일','chngResn':'변경 사유','chngSe':'변경 유형'},
12:{'cmpnyNm':'회사명','fctryManageNo':'공장관리번호','rnAdres':'도로명주소','irsttNm':'산업단지','indutyNm':'업종','mainProductCn':'주생산품','allEmplyCo':'등록 고용인원','frstFctryRegistDe':'최초 등록일'},
13:{'wkplNm':'사업장명','bzowrRgstNo':'사업자번호 일부','wkplJnngStcd':'가입상태 코드','ldongAddr':'주소','wkplRoadNmDtlAddr':'도로명주소','seq':'사업장 식별번호','dataCrtYm':'자료생성년월','jnngpCnt':'가입자 수','crrmmNtcAmt':'당월 고지금액','nwAcqzrCnt':'신규 취득자 수','lssJnngpCnt':'상실 가입자 수'},
14:{'saeopjangNm':'사업장명','addr':'주소','gyEopjongNm':'고용 업종','sangsiInwonCnt':'상시인원','seongripDt':'성립일','saeopjaDrno':'사업자등록번호'}
}
def display(n,rows):
    secret=key(n)
    def cleaned(v):
        value=str(v)[:500]
        for token in (secret,unquote(secret)):
            if token:value=value.replace(token,'[인증정보 제거]')
        return value
    return [{label:cleaned(row[k]) for k,label in FIELDS[n].items() if isinstance(row.get(k),(str,int,float)) and str(row[k]).strip()} for row in rows]

async def identity(c):
    if not c.get('corp_code'):return {},''
    try:
        d=await asyncio.wait_for(DartClient().request('company.json',{'corp_code':c['corp_code']}),18)
        if d.get('status') not in (None,'000'):return {},''
        cr,biz=digits(d.get('jurir_no')),digits(d.get('bizr_no'))
        return {'crno':cr if len(cr)==13 and set(cr)!={'0'} else '', 'biz':biz if len(biz)==10 and set(biz)!={'0'} else ''},str(d.get('corp_name') or c['name'])
    except Exception:return {},''

async def collect(ctx,c,group,*,only=None):
    ids,official=await identity(c)
    cr,biz=ids.get('crno'),ids.get('biz')
    nm=official or c['name']
    collected=0;errors=[];results={}
    year=ctx.year
    async with httpx.AsyncClient(timeout=10,follow_redirects=False,limits=httpx.Limits(max_connections=2,max_keepalive_connections=2)) as client:
        async def save(n,params=None,*,body=None,filter_fn=None,candidate=False,limit=3,rows=100,reference=None):
            nonlocal collected
            if only is not None and n not in only:return []
            old=snapshot(c['id'],n,year)
            k=snapshot_key(c['id'],n,year)
            try:
                if params is None:raise PublicError('필요한 기업 식별정보 또는 공개년월 미확인')
                if body is not None:data,total=await request(n,params,client,body=body);complete=True
                else:data,complete=await pages(n,params,client,limit,rows)
                if filter_fn:data=[row for row in data if filter_fn(row)]
                shown=[r for r in display(n,data) if r]
                if not complete:raise PublicError('조회 분량 상한 · 전체 자료 확인 필요')
                if data and len(shown)!=len(data):raise PublicError('공개 필드 매핑 확인 필요')
                if not shown and old.get('rows'):raise PublicError('이번 조회에서 일치 자료 미확인 · 이전 자료 유지')
                state='candidate' if candidate and shown else 'matched' if shown else 'empty'
                value={'status':state,'rows':shown[:250],'collected_at':db.now(),'reference':reference or '최신 조회 자료 · 과거 기준일 재현 아님','last_error':None,'truncated':len(shown)>250}
                setting_set(k,value);collected+=len(shown);results[n]=data
                return data
            except PublicError as exc:
                reason=str(exc);errors.append(SOURCES[n][0]+': '+reason)
                setting_set(k,{**old,'last_error':reason,'attempted_at':db.now()})
                return []
        if group=='profile':
            await asyncio.gather(save(1,{'crno':cr,'resultType':'json'} if cr else {'corpNm':nm,'resultType':'json'},filter_fn=lambda r:digits(r.get('crno'))==cr if cr else name_key(r.get('corpNm'))==name_key(nm),candidate=not cr),
                                 save(3,{} if biz else None,body={'b_no':[biz]},filter_fn=lambda r:digits(r.get('b_no'))==biz))
        elif group=='finance':
            await save(2,{'crno':cr,'bizYear':year,'resultType':'json'} if cr else None,filter_fn=lambda r:digits(r.get('crno'))==cr and str(r.get('bizYear'))==str(year),reference=f'{year} 사업연도 · 기관 원문 재무제표 구분')
        elif group=='factories':
            # FactoryON company search spec marks factory number mandatory; try the documented name operation without guessing an ID. Results remain candidates.
            await save(12,{'cmpnyNm':nm,'type':'JSON'},filter_fn=lambda r:name_key(r.get('cmpnyNm'))==name_key(nm),candidate=True)
        elif group=='employment':
            nps,_=await asyncio.gather(save(13,{'wkplNm':nm,'bzowrRgstNo':biz[:6],'dataType':'json'} if biz else None,filter_fn=lambda r:digits(r.get('bzowrRgstNo'))[:6]==biz[:6] and name_key(r.get('wkplNm'))==name_key(nm),candidate=True),
                                 save(14,{'v_saeopjaDrno':biz,'opaBoheomFg':'2'} if biz else None,filter_fn=lambda r:digits(r.get('saeopjaDrno'))==biz))
            # Detail is attached only to a single distinct workplace candidate, never a corporate headcount.
            by_seq={str(r.get('seq')):r for r in sorted(nps,key=lambda r:str(r.get('dataCrtYm',''))) if r.get('seq')}
            if len(by_seq)==1:
                seq,base=next(iter(by_seq.items()))
                if re.fullmatch(r'\d{1,30}',seq):
                    try:
                        detail,_=await request(13,{'seq':seq,'pageNo':1,'numOfRows':10,'dataType':'json'},client,operation='getDetailInfoSearchV2')
                        allowed=[r for r in detail if str(r.get('seq',seq))==seq and ('jnngpCnt' in r or 'crrmmNtcAmt' in r)]
                        if allowed:
                            latest=max(allowed,key=lambda r:str(r.get('dataCrtYm','')))
                            # Preserve candidate identity and source period separately from DART.
                            snap=snapshot(c['id'],13,year)
                            snap['rows']=display(13,[{**base,**{k:v for k,v in latest.items() if k in ('jnngpCnt','crrmmNtcAmt','dataCrtYm','nwAcqzrCnt','lssJnngpCnt')}}])
                            setting_set(snapshot_key(c['id'],13,year),snap)
                    except PublicError as exc:
                        errors.append(SOURCES[13][0]+' 상세: '+str(exc))

        elif group=='groups':
            available=await save(4,{'presentnYear':year},reference=f'{year} 공개년월')
            cutoff=min(ctx.as_of,date.today()).strftime('%Y%m')
            def latest(code):
                return max((str(r.get('othbcYm','')) for r in available if str(r.get('jobSeCode'))==code and re.fullmatch(r'\d{6}',str(r.get('othbcYm',''))) and str(r['othbcYm'])<=cutoff),default='')
            designation,holding=latest('0001'),latest('0003')
            if designation and cr:
                # A list of all group affiliates is bounded; only exact registration-number hits are retained.
                affiliated=await save(6,{'presentnYear':designation},filter_fn=lambda r:digits(r.get('jurirno'))==cr,limit=6,rows=1000,reference=designation)
                codes={str(r['unityGrupCode']) for r in affiliated if r.get('unityGrupCode')}
                await save(5,{'presentnYear':designation} if codes else None,filter_fn=lambda r:str(r.get('unityGrupCode')) in codes,reference=designation)
                await asyncio.gather(*(save(n,{'presentnYear':designation,'jurirno':cr},filter_fn=lambda r:digits(r.get('jurirno'))==cr,reference=designation) for n in (7,8,9)))
            else:
                for n in (5,6,7,8,9):await save(n)
            await asyncio.gather(save(10,{'presentnYm':holding,'jurirno':cr} if holding and cr else None,filter_fn=lambda r:digits(r.get('jurirno'))==cr,reference=holding),
                                 save(11,{'jurirno':cr,'pdBeginPresentnYm':f'{year}0101','pdEndPresentnYm':min(ctx.as_of,date.today(),date(year,12,31)).strftime('%Y%m%d')} if cr and date(year,1,1)<=ctx.as_of else None,filter_fn=lambda r:digits(r.get('jurirno'))==cr,reference=f'{year} 계열변동 조회'))
    return {'collected':collected,'errors':errors}
