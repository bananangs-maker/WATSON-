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
FINANCE_OPERATIONS={'balance':'getBs_V2','income':'getIncoStat_V2'}
NPS_HISTORY_LIMIT=3
FACTORY_SCHEMA=2
NPS_SCHEMA=2
class PublicError(Exception): pass

def key(n): return os.getenv(f'DATA{n}_API_KEY','').strip()
def factory_hint(cid):
    value=db.setting('public-factory-hint:'+cid,{})
    return {'park':value.get('park',''),'factory_id':value.get('factory_id','')}
def save_factory_hint(cid,park,factory_id):
    park=park.strip();factory_id=factory_id.strip()
    if any(ord(ch)<32 for ch in park) or len(park)>100:raise ValueError('산업단지명을 확인하십시오.')
    if factory_id and not re.fullmatch(r'\d{6,30}',factory_id):raise ValueError('공장관리번호는 숫자 6~30자리로 입력하십시오.')
    setting_set('public-factory-hint:'+cid,{'park':park,'factory_id':factory_id})
    return factory_hint(cid)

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
    period='latest' if group in LATEST_GROUPS else 'range' if group=='finance' else ctx.year
    return f'public-data:{ctx.company_id}:{group}:{period}'

def auto_plan(ctx,c,group):
    if group not in AUTO_GROUPS:raise ValueError('자동 수집 대상이 아닙니다.')
    if group=='finance':
        summary,details,errors=finance_plan(ctx,c)
        return ({2} if summary or details else set()),errors
    due=set();errors=[]
    for n in GROUPS[group]:
        if not key(n):continue
        old=snapshot(c['id'],n,ctx.year)
        if n==12 and old.get('hint_attempted',{'park':'','factory_id':''})!=factory_hint(c['id']):
            due.add(n);continue
        if old.get('last_error') and recent(old.get('attempted_at'),AUTO_ERROR_COOLDOWN):
            errors.append(SOURCES[n][0]+': '+old['last_error']);continue
        if n==12 and old.get('schema')!=FACTORY_SCHEMA and old.get('rows'):
            due.add(n);continue
        if n==13 and old.get('schema')!=NPS_SCHEMA and any(r.get('사업장 식별번호') for r in old.get('rows',[])):
            due.add(n);continue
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
        if group=='finance':
            years,details,_=finance_plan(ctx,c)
            for y in years:
                k=snapshot_key(c['id'],2,y)
                setting_set(k,{**snapshot(c['id'],2,y),'last_error':reason,'attempted_at':db.now()})
            k=snapshot_key(c['id'],2,ctx.year)
            old=snapshot(c['id'],2,ctx.year);statements=dict(old.get('statements',{}))
            for kind in details:statements[kind]={**statements.get(kind,{}),'last_error':reason,'attempted_at':db.now()}
            setting_set(k,{**old,'statements':statements})
            return {'collected':0,'errors':errors+[SOURCES[2][0]+': '+reason]}
        for n in due&still_due:
            k=snapshot_key(c['id'],n,ctx.year)
            setting_set(k,{**snapshot(c['id'],n,ctx.year),'last_error':reason,'attempted_at':db.now(),**({'hint_attempted':factory_hint(c['id'])} if n==12 else {})})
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
        allowed={2:tuple(FINANCE_OPERATIONS.values()),12:('getFctryListInIrsttService_v2','getFctryByFctryManageNoService_v2'),13:('getDetailInfoSearchV2','getPdAcctoSttusInfoSearchV2')}
        if operation not in allowed.get(n,()):raise PublicError('등록되지 않은 조회 기능')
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

async def pages(n,params,client,limit=3,rows=100,*,operation=None):
    result=[]
    for p in range(1,limit+1):
        part,total=await request(n,{**params,'pageNo':p,'numOfRows':rows},client,**({'operation':operation} if operation else {}))
        result.extend(part)
        if total is not None and len(result)>=total:return result,True
        if not part:return result,total in (None,0) or len(result)>=total
        if total is None and len(part)<rows:return result,True
    return result,False

# Only selected allowlisted public business fields are stored/displayed; no raw error messages.
FIELDS={
1:{'corpNm':'법인명','enpRprFnm':'대표자','enpEstbDt':'설립일','enpBsadr':'주소','enpHmpgUrl':'홈페이지','enpMainBizNm':'주요 사업','enpEmpeCnt':'종업원 수','basDt':'자료 기준일','crno':'법인등록번호','bzno':'사업자등록번호'},
2:{'bizYear':'사업연도','basDt':'자료 기준일','fnclDcdNm':'재무제표 구분','curCd':'통화','enpSaleAmt':'매출액 (원문 단위)','enpBzopPft':'영업이익 (원문 단위)','enpCrtmNpf':'당기순이익 (원문 단위)','enpTastAmt':'자산 (원문 단위)','enpTdbtAmt':'부채 (원문 단위)','enpTcptAmt':'자본 (원문 단위)','enpCptlAmt':'자본금 (원문 단위)','fnclDebtRto':'기관 부채비율','iclsPalClcAmt':'법인세비용차감전순손익 (원문 단위)','fnclDcd':'재무제표 구분코드'},
3:{'b_no':'사업자등록번호','b_stt':'사업자 상태','tax_type':'과세 유형','end_dt':'폐업일'},
4:{'jobSeCode':'지정/지주 구분','othbcYm':'공개년월'},
5:{'unityGrupNm':'기업집단','unityGrupCode':'집단코드','smerNm':'동일인','repreCmpny':'대표회사','sumCmpnyCo':'계열회사 수','invstmntLmtt':'집단 구분'},
6:{'unityGrupNm':'기업집단','unityGrupCode':'집단코드','cmpnyNm':'회사명','jurirno':'법인등록번호','bizrno':'사업자등록번호','rprsntvNm':'대표자','incorDe':'편입일'},
7:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','stlmntDe':'결산일','assetsTotamt':'자산총액','debtTotamt':'부채총액','caplTotamt':'자본총액','salesAmt':'매출액','thstrmNtpf':'순이익'},
8:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','stockholderNm':'주주명','stockholderSe':'주주구분','commonStockQotaRt':'보통주 지분율','prfrStockQotaRt':'우선주 지분율'},
9:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','exctvNm':'임원명','executiveNm':'임원명','ofcpsNm':'직위','smerRelate':'동일인과의 관계'},
10:{'cmpnyNm':'회사명','jurirno':'법인등록번호','holdingCmpnyNm':'지주회사','subsidiaryNm':'자회사','grandchildNm':'손자회사','qotaRt':'지분율'},
11:{'unityGrupNm':'기업집단','cmpnyNm':'회사명','jurirno':'법인등록번호','chngDe':'변경일','chngResn':'변경 사유','chngSe':'변경 유형'},
12:{'cmpnyNm':'회사명','fctryManageNo':'공장관리번호','rnAdres':'도로명주소','irsttNm':'산업단지','indutyNm':'업종','mainProductCn':'주생산품','allEmplyCo':'등록 고용인원','frstFctryRegistDe':'최초 등록일','rprsntvIndutyCode':'대표업종코드','indutyCodes':'전체업종코드','cvplChrgOrgnztNm':'관할기관','rprsntvNm':'대표자'},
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
    cached=db.setting('public-identity:'+c['id'],{})
    if cached.get('corp_code')==c['corp_code'] and recent(cached.get('collected_at'),AUTO_FRESH):
        return cached['ids'],cached['name']
    try:
        d=await asyncio.wait_for(DartClient().request('company.json',{'corp_code':c['corp_code']}),18)
        if d.get('status') not in (None,'000'):return {},''
        cr,biz=digits(d.get('jurir_no')),digits(d.get('bizr_no'))
        ids={'crno':cr if len(cr)==13 and set(cr)!={'0'} else '', 'biz':biz if len(biz)==10 and set(biz)!={'0'} else ''}
        name=str(d.get('corp_name') or c['name'])
        if ids['crno'] and ids['biz']:setting_set('public-identity:'+c['id'],{'corp_code':c['corp_code'],'ids':ids,'name':name,'collected_at':db.now()})
        return ids,name
    except Exception:return {},''

async def collect(ctx,c,group,*,only=None):
    if group=='finance':return await collect_finance(ctx,c,automatic=only is not None)
    ids,official=await identity(c)
    cr,biz=ids.get('crno'),ids.get('biz')
    nm=official or c['name']
    collected=0;errors=[];results={}
    year=ctx.year
    async with httpx.AsyncClient(timeout=10,follow_redirects=False,limits=httpx.Limits(max_connections=2,max_keepalive_connections=2)) as client:
        id_candidate=False
        if group=='employment' and not biz:
            try:
                fallback,_=await fsc_identity_candidate(c,client,ids)
                if fallback.get('biz'):
                    biz=fallback['biz'];id_candidate=True
            except PublicError:pass
        async def save(n,params=None,*,body=None,filter_fn=None,candidate=False,limit=3,rows=100,reference=None,operation=None,merge_previous=False):
            nonlocal collected
            if only is not None and n not in only:return []
            old=snapshot(c['id'],n,year)
            k=snapshot_key(c['id'],n,year)
            try:
                if params is None:raise PublicError('필요한 기업 식별정보 또는 공개년월 미확인')
                if body is not None:data,total=await request(n,params,client,body=body);complete=True
                else:data,complete=await pages(n,params,client,limit,rows,**({'operation':operation} if operation else {}))
                if filter_fn:data=[row for row in data if filter_fn(row)]
                shown=[r for r in display(n,data) if r]
                if not complete:raise PublicError('조회 분량 상한 · 전체 자료 확인 필요')
                if data and len(shown)!=len(data):raise PublicError('공개 필드 매핑 확인 필요')
                if not shown and old.get('rows'):raise PublicError('이번 조회에서 일치 자료 미확인 · 이전 자료 유지')
                if candidate and old.get('status')=='matched' and old.get('rows'):raise PublicError('법인 일치 확인 필요 · 기존 확인 자료 유지')
                if merge_previous and shown:
                    new_ids={r.get('공장관리번호') for r in shown if r.get('공장관리번호')}
                    shown=unique_rows([r for r in old.get('rows',[]) if r.get('공장관리번호') not in new_ids]+shown)
                state='candidate' if candidate and shown else 'matched' if shown else 'empty'
                value={**({k:old[k] for k in ('history','schema') if k in old} if n==13 else {}),'status':state,'rows':shown[:250],'collected_at':db.now(),'reference':reference or '최신 조회 자료 · 과거 기준일 재현 아님','last_error':None,'truncated':len(shown)>250}
                setting_set(k,value);collected+=len(data);results[n]=data
                return data
            except PublicError as exc:
                reason=str(exc);errors.append(SOURCES[n][0]+': '+reason)
                setting_set(k,{**old,'last_error':reason,'attempted_at':db.now()})
                return []
        if group=='profile':
            await asyncio.gather(save(1,{'crno':cr,'resultType':'json'} if cr else {'corpNm':nm,'resultType':'json'},filter_fn=lambda r:digits(r.get('crno'))==cr if cr else name_key(r.get('corpNm'))==name_key(nm),candidate=not cr),
                                 save(3,{} if biz else None,body={'b_no':[biz]},filter_fn=lambda r:digits(r.get('b_no'))==biz))
        elif group=='factories':
            # FactoryON company search spec marks factory number mandatory; try the documented name operation without guessing an ID. Results remain candidates.
            hint=factory_hint(c['id'])
            # A manually supplied exact park/registration ID is only a fallback.
            # Never guess an ID or enumerate the nationwide factory registry.
            await save(12,{'cmpnyNm':nm,'type':'JSON'},filter_fn=lambda r:name_key(r.get('cmpnyNm'))==name_key(nm),candidate=True)
            if hint['factory_id'] or hint['park']:
                target=hint['factory_id'];park=hint['park']
                if target:
                    params={'fctryManageNo':target,'cmpnyNm':nm,'type':'JSON'}
                    op='getFctryByFctryManageNoService_v2'
                    match=lambda r: str(r.get('fctryManageNo',''))==target and name_key(r.get('cmpnyNm'))==name_key(nm)
                else:
                    params={'irsttNm':park,'type':'JSON'};op='getFctryListInIrsttService_v2'
                    match=lambda r: name_key(r.get('cmpnyNm'))==name_key(nm)
                await save(12,params,filter_fn=match,candidate=True,limit=3,rows=500,operation=op,merge_previous=True,
                           reference='회사명 일치 · 지정 공장 또는 산업단지 조회 후보 및 이전 확인 후보 포함')
            snap=snapshot(c['id'],12,year)
            if snap:
                setting_set(snapshot_key(c['id'],12,year),{**snap,'schema':FACTORY_SCHEMA,'hint_attempted':hint})
        elif group=='employment':
            nps,_=await asyncio.gather(save(13,{'wkplNm':nm,'bzowrRgstNo':biz[:6],'dataType':'json'} if biz else None,filter_fn=lambda r:digits(r.get('bzowrRgstNo'))[:6]==biz[:6] and name_key(r.get('wkplNm'))==name_key(nm),candidate=True),
                                 save(14,{'v_saeopjaDrno':biz,'opaBoheomFg':'2'} if biz else None,filter_fn=lambda r:digits(r.get('saeopjaDrno'))==biz,candidate=id_candidate))
            # Never sum distinct workplace candidates as a corporate headcount.
            if nps:errors.extend(await enrich_employment(ctx,c,nps,client))
            elif only is None or 13 in only:
                snap=snapshot(c['id'],13,year)
                if not snap.get('last_error') and snap.get('collected_at'):
                    setting_set(snapshot_key(c['id'],13,year),{**snap,'schema':NPS_SCHEMA})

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

# The finance and pension extensions use isolated, versioned snapshots. Neither
# writes to facts/documents or substitutes provider data into DART-derived models.
def finance_years(ctx):
    start=max(2015,ctx.year-9,getattr(ctx,'start_year',ctx.year))
    return tuple(range(start,ctx.year+1))

def refresh_state(old):
    if old.get('last_error') and recent(old.get('attempted_at'),AUTO_ERROR_COOLDOWN):
        return False,old['last_error']
    return not (old.get('status') in ('matched','candidate','empty') and recent(old.get('collected_at'),AUTO_FRESH)),None

def finance_plan(ctx,c):
    if not key(2):return [],[],[]
    years=[];details=[];errors=[]
    for y in finance_years(ctx):
        due,error=refresh_state(snapshot(c['id'],2,y))
        if due:years.append(y)
        if error:errors.append(f'{y} 요약재무제표: {error}')
    old=snapshot(c['id'],2,ctx.year)
    for kind in FINANCE_OPERATIONS:
        due,error=refresh_state(old.get('statements',{}).get(kind,{}))
        if due:details.append(kind)
        if error:errors.append(f'{ctx.year} '+('재무상태표' if kind=='balance' else '손익계산서')+': '+error)
    return years,details,errors

async def fsc_identity_candidate(c,client,known=None):
    # A name match is a candidate, not a substitute for a confirmed DART ID.
    if not key(1):return {},''
    items,complete=await pages(1,{'corpNm':c['name'],'resultType':'json'},client,limit=2)
    if not complete:return {},''
    by_id={}
    for r in items:
        cr=digits(r.get('crno'));biz=digits(r.get('bzno'))
        if name_key(r.get('corpNm'))!=name_key(c['name']) or len(cr)!=13 or set(cr)=={'0'}:
            continue
        if known and known.get('crno') and known['crno']!=cr:continue
        if known and known.get('biz') and len(biz)==10 and known['biz']!=biz:continue
        # Distinct business IDs for the same legal ID must be resolved externally.
        by_id.setdefault(cr,set()).add(biz if len(biz)==10 and set(biz)!={'0'} else '')
    if len(by_id)!=1:return {},''
    cr,bizs=next(iter(by_id.items()))
    if len(bizs)!=1:return {},''
    return {'crno':cr,'biz':next(iter(bizs)),'candidate':True},c['name']

STATEMENT_FIELDS={'basDt':'자료 기준일','bizYear':'사업연도','fnclDcd':'재무제표 구분코드',
                  'fnclDcdNm':'재무제표 구분','curCd':'통화','acitId':'계정과목 ID','acitNm':'계정과목',
                  'crtmAcitAmt':'당기 금액 (원문 단위)','pvtrAcitAmt':'전기 금액 (원문 단위)',
                  'bpvtrAcitAmt':'전전기 금액 (원문 단위)','thqrAcitAmt':'당분기 금액 (원문 단위)',
                  'lsqtAcitAmt':'전분기 금액 (원문 단위)'}

def statement_display(rows):
    secret=key(2)
    def cleaned(v):
        value=str(v)[:500]
        for token in (secret,unquote(secret)):
            if token:value=value.replace(token,'[인증정보 제거]')
        return value
    return [{label:cleaned(r[k]) for k,label in STATEMENT_FIELDS.items() if isinstance(r.get(k),(str,int,float)) and str(r[k]).strip()} for r in rows]

def unique_rows(rows):
    return list({json.dumps(r,ensure_ascii=False,sort_keys=True):r for r in rows}.values())

def snapshot_value(old,shown,candidate,reference,limit=1000):
    if candidate and old.get('status')=='matched' and old.get('rows'):raise PublicError('법인 일치 확인 필요 · 기존 확인 자료 유지')
    if not shown and old.get('rows'):raise PublicError('이번 조회에서 일치 자료 미확인 · 이전 자료 유지')
    return {'status':'candidate' if candidate and shown else 'matched' if shown else 'empty','rows':shown[:limit],
            'collected_at':db.now(),'reference':reference,'last_error':None,'truncated':len(shown)>limit}

async def collect_finance(ctx,c,automatic):
    if automatic:
        years,details,_=finance_plan(ctx,c)
    else:
        years=list(finance_years(ctx));details=list(FINANCE_OPERATIONS)
    if not years and not details:return {'collected':0,'errors':[]}
    ids,_=await identity(c);collected=0;errors=[]
    async with httpx.AsyncClient(timeout=10,follow_redirects=False,limits=httpx.Limits(max_connections=2,max_keepalive_connections=2)) as client:
        if not ids.get('crno'):
            try:ids,_=await fsc_identity_candidate(c,client,ids)
            except PublicError:ids={}
        cr=ids.get('crno');candidate=bool(ids.get('candidate'))
        basis='금융위 기업명 단일 후보 · 법인 일치 확인 필요' if candidate else 'DART 법인등록번호 일치'
        def exact(r,y):return bool(cr and digits(r.get('crno'))==cr and str(r.get('bizYear'))==str(y))
        def reason(old,error):return {**old,'last_error':str(error),'attempted_at':db.now()}
        if years:
            try:
                if not cr:raise PublicError('법인등록번호 미확인 · 동명 기업 또는 식별정보 확인 필요')
                # One corporate-ID filtered request for the entire selected range.
                # A single-year request retains the original query parameters.
                params={'crno':cr,'resultType':'json'}
                if len(years)==1:params['bizYear']=years[0]
                rows,complete=await pages(2,params,client,limit=3,rows=100) if len(years)>1 else await pages(2,params,client)
                if not complete:raise PublicError('요약재무제표 조회 상한 · 기존 자료 유지')
                for y in years:
                    old=snapshot(c['id'],2,y)
                    try:
                        shown=unique_rows(display(2,[r for r in rows if exact(r,y)]))
                        # Do not label identity-only/metadata-only rows as useful finance.
                        if shown and any(not any(k.endswith('(원문 단위)') for k in r) for r in shown):
                            raise PublicError('요약재무제표 금액 필드 미확인')
                        val=snapshot_value(old,shown,candidate,f'{y} 사업연도 · 기관 원문 재무제표 구분')
                        if 'statements' in old:val['statements']=old['statements']
                        val['identity_basis']=basis
                        setting_set(snapshot_key(c['id'],2,y),val);collected+=len(shown)
                    except PublicError as exc:
                        setting_set(snapshot_key(c['id'],2,y),reason(old,exc));errors.append(f'{y} 요약재무제표: {exc}')
            except PublicError as exc:
                for y in years:setting_set(snapshot_key(c['id'],2,y),reason(snapshot(c['id'],2,y),exc))
                errors.append('요약재무제표: '+str(exc))

        async def detail(kind):
            nonlocal collected
            old=snapshot(c['id'],2,ctx.year).get('statements',{}).get(kind,{})
            try:
                if not cr:raise PublicError('법인등록번호 미확인')
                raw,complete=await pages(2,{'crno':cr,'bizYear':ctx.year,'resultType':'json'},client,limit=3,rows=500,operation=FINANCE_OPERATIONS[kind])
                if not complete:raise PublicError('상세 계정 조회 상한 · 기존 자료 유지')
                matched=[r for r in raw if exact(r,ctx.year)]
                shown=unique_rows(statement_display(matched))
                if shown and any(not r.get('계정과목') or not any(k.endswith('(원문 단위)') for k in r) for r in shown):
                    raise PublicError('상세 계정과목 또는 금액 필드 미확인')
                val=snapshot_value(old,shown,candidate,f'{ctx.year} 사업연도 · 기관 원문 금액',limit=1000)
                val['identity_basis']=basis
                collected+=len(shown)
            except PublicError as exc:
                errors.append(('재무상태표' if kind=='balance' else '손익계산서')+': '+str(exc))
                val=reason(old,exc)
            # Merge synchronously after the await; independent statements never erase one another.
            key_=snapshot_key(c['id'],2,ctx.year);current=snapshot(c['id'],2,ctx.year)
            setting_set(key_,{**current,'statements':{**current.get('statements',{}),kind:val}})
        # Separately budgeted details for the selected year only.
        await asyncio.gather(*(detail(kind) for kind in details))
    return {'collected':collected,'errors':errors}

def month_key(value):
    value=str(value or '').strip()
    if not re.fullmatch(r'\d{6}|\d{4}-\d{2}',value):return None
    value=value.replace('-','')
    try:return date(int(value[:4]),int(value[4:]),1).strftime('%Y-%m')
    except ValueError:return None

def nps_month_rows(rows,seq):
    # Conflicting duplicate months are excluded rather than silently choosing a number.
    grouped={}
    for r in rows:
        if str(r.get('seq',seq))!=seq:continue
        month=month_key(r.get('dataCrtYm'))
        if not month:continue
        metrics={k:str(r[k]).strip() for k in ('jnngpCnt','crrmmNtcAmt','nwAcqzrCnt','lssJnngpCnt') if isinstance(r.get(k),(str,int,float)) and str(r[k]).strip()}
        if not metrics:continue
        if month in grouped and grouped[month]!=metrics:grouped[month]=None
        elif month not in grouped:grouped[month]=metrics
    return [{'seq':seq,'dataCrtYm':month,**metrics} for month,metrics in sorted(grouped.items()) if metrics is not None]

async def enrich_employment(ctx,c,nps,client):
    year=ctx.year;k=snapshot_key(c['id'],13,year);snap=snapshot(c['id'],13,year)
    prior=snap.get('history',{});history={};errors=[]
    ordered=sorted(nps,key=lambda r:month_key(r.get('dataCrtYm')) or '')
    by_seq={str(r['seq']):r for r in ordered if re.fullmatch(r'\d{1,30}',str(r.get('seq','')))}
    # At most 3 distinct candidates per automatic/manual collection. Larger
    # candidate sets stay explicitly unresolved rather than creating call storms.
    if len(by_seq)>NPS_HISTORY_LIMIT:
        errors.append('국민연금 사업장 후보가 많아 월별 이력 조회를 보류했습니다.')
        history={seq:prior[seq] for seq,base in by_seq.items() if seq in prior and prior[seq].get('identity')==[name_key(base.get('wkplNm')),digits(base.get('bzowrRgstNo'))[:6],str(base.get('wkplRoadNmDtlAddr') or base.get('ldongAddr') or '')]}
    else:
        async def one(seq,base):
            old=prior.get(seq,{})
            # Do not carry a cached sequence across a changed identity/address.
            identity=[name_key(base.get('wkplNm')),digits(base.get('bzowrRgstNo'))[:6],str(base.get('wkplRoadNmDtlAddr') or base.get('ldongAddr') or '')]
            if old.get('identity')!=identity:old={}
            try:
                raw,complete=await pages(13,{'seq':seq,'dataType':'json'},client,limit=2,rows=100,operation='getPdAcctoSttusInfoSearchV2')
                if not complete:raise PublicError('월별 이력 조회 상한 · 기존 이력 유지')
                monthly=nps_month_rows(raw,seq)
                if raw and not monthly:raise PublicError('월별 지표 또는 기준월 미확인')
                if not monthly and old.get('rows'):raise PublicError('월별 이력 미확인 · 기존 이력 유지')
                # Preserve old verified months missing from the latest API window.
                merged={r['자료생성년월']:r for r in old.get('rows',[]) if r.get('자료생성년월')}
                merged.update({r['자료생성년월']:r for r in display(13,monthly)})
                expected={month_key(r.get('dataCrtYm')) for r in raw if str(r.get('seq',seq))==seq and month_key(r.get('dataCrtYm'))}
                missing=expected-{r['dataCrtYm'] for r in monthly}
                warning='일부 월별 중복 또는 금액 필드 불일치 · 확인된 이력만 표시' if missing else None
                if warning:errors.append('국민연금 월별 이력: '+warning)
                history[seq]={'identity':identity,'rows':[merged[m] for m in sorted(merged)[-120:]],'collected_at':db.now(),'last_error':warning}
            except PublicError as exc:
                errors.append('국민연금 월별 이력: '+str(exc))
                history[seq]={**old,'identity':identity,'last_error':str(exc),'attempted_at':db.now()}
            # Detail is scoped to this exact sequence, not to the legal entity.
            try:
                detail,_=await request(13,{'seq':seq,'pageNo':1,'numOfRows':10,'dataType':'json'},client,operation='getDetailInfoSearchV2')
                allowed=[r for r in detail if str(r.get('seq',seq))==seq and ('jnngpCnt' in r or 'crrmmNtcAmt' in r)]
                if allowed:
                    latest=max(allowed,key=lambda r:month_key(r.get('dataCrtYm')) or '')
                    if (month_key(latest.get('dataCrtYm')) or '') >= (month_key(base.get('dataCrtYm')) or ''):
                        by_seq[seq]={**base,**{f:v for f,v in latest.items() if f in ('jnngpCnt','crrmmNtcAmt','dataCrtYm','nwAcqzrCnt','lssJnngpCnt')}}
            except PublicError as exc:errors.append('국민연금 상세: '+str(exc))
        await asyncio.gather(*(one(seq,base) for seq,base in by_seq.items()))
    without_seq=[r for r in nps if not re.fullmatch(r'\d{1,30}',str(r.get('seq','')))]
    shown=display(13,list(by_seq.values())+without_seq)
    setting_set(k,{**snap,'rows':shown[:250],'schema':NPS_SCHEMA,'history':history,'history_limited':len(by_seq)>NPS_HISTORY_LIMIT})
    return errors
