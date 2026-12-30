"""KIPRIS Plus domestic published-patent intelligence; separate from DART."""
import asyncio, json, os, re, unicodedata, logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote
import httpx
from lxml import etree
from . import db, public_data, job_progress
from .models import StrictModel
from pydantic import Field

URL='https://plus.kipris.or.kr/kipo-api/kipi/patUtiModInfoSearchSevice/getAdvancedSearch'
SOURCE='https://plus.kipris.or.kr/portal/data/service/DBII_000000000000001/view.do'
GATE=asyncio.Semaphore(1)
PAGE_SIZE=300
MAX_PAGES=8
MAX_CALLS=12
AUTO_FRESH=timedelta(days=7)
AUTO_PARTIAL_FRESH=timedelta(hours=24)
AUTO_ERROR_COOLDOWN=timedelta(hours=1)
AUTO_TIMEOUT=150
COLLECT_TIMEOUT=135
PARTIAL_NOTICE='일부 검색 결과만 확인했습니다. 호출 상한 또는 페이지 일관성 확인이 필요합니다.'
RULE_KEY='patent:technology-rules:v1'
PARSER_VERSION=3
LOG=logging.getLogger("uvicorn.error")
DEFAULT_RULES=[
 {'name':'정제·분리','keywords':['고순도','초고순도','증류','정제용제','불순물 제거','분리막 정제','purification','distillation']},
 {'name':'용제 재생·회수','keywords':['용제 회수','용제 재생','폐용제','유기용제 재활용','solvent recovery','solvent recycling']},
 {'name':'반도체 소재','keywords':['반도체 세정','반도체 공정','반도체용','전자급','포토레지스트','semiconductor cleaning','photoresist']},
 {'name':'디스플레이 소재','keywords':['디스플레이용','디스플레이 소재','액정 표시','OLED 소재','display material']},
 {'name':'이차전지 소재','keywords':['전해액','전해질','리튬이온 전지','이차전지','배터리 첨가제','electrolyte','lithium ion battery']},
 {'name':'생산공정·효율화','keywords':['수율 향상','공정 최적화','생산 효율','연속 공정','공정 제어','process optimization']},
 {'name':'환경·저감','keywords':['폐수 처리','폐기물 처리','탄소 저감','배출 저감','에너지 절감','휘발성 유기화합물','wastewater treatment']},
]
class PatentError(Exception): pass

class Rule(StrictModel):
    name:str=Field(min_length=1,max_length=50)
    keywords:list[str]=Field(min_length=1,max_length=25)

class RulesIn(StrictModel):
    rules:list[Rule]=Field(min_length=1,max_length=20)

class AliasesIn(StrictModel):
    aliases:list[str]=Field(max_length=3)

def configured():return bool(os.getenv('KIPRIS_API_KEY','').strip())
def key():return os.getenv('KIPRIS_API_KEY','').strip()
def rule_list():return db.setting(RULE_KEY,DEFAULT_RULES)
def save_rules(payload):
    rules=[];seen=set()
    for r in payload.rules:
        name=r.name.strip()
        ks=list(dict.fromkeys(k.strip() for k in r.keywords if k.strip()))
        if not name or name=='미분류' or name in seen or not ks or any(not 2<=len(k)<=80 for k in ks):
            raise ValueError('기술분류명은 고유해야 하며 키워드는 2~80자입니다.')
        seen.add(name);rules.append({'name':name,'keywords':ks})
    public_data.setting_set(RULE_KEY,rules);return rules

def applicant_key(s):
    t=unicodedata.normalize('NFKC',str(s or '')).casefold()
    t=re.sub(r'주식회사|유한회사|\(주\)|\(유\)|㈜','',t)
    t=re.sub(r'[, .]+(?:co\.?[, ]+ltd\.?|incorporated|inc\.?|corporation|corp\.?|limited|ltd\.?)$','',t)
    return re.sub(r'[^0-9a-z가-힣]','',t)

def aliases(cid):return db.setting('patent:aliases:'+cid,[])
def save_aliases(cid,payload):
    a=list(dict.fromkeys(x.strip() for x in payload.aliases if x.strip()))
    if any(not 2<=len(x)<=100 or not applicant_key(x) or re.search(r'[|*?~&=<>\n\r]',x) for x in a):
        raise ValueError('출원인 별칭은 2~100자의 실제 회사명만 입력하십시오.')
    public_data.setting_set('patent:aliases:'+cid,a);return a

def official_names(c):
    found=db.setting('patent:official-names:'+c['id'],{})
    return found.get('names',[]) if found.get('corp_code')==c.get('corp_code') else []

def applicant_names(c):
    values=[c['name'],*official_names(c),*aliases(c['id'])]
    return list(dict.fromkeys(str(v).strip() for v in values if applicant_key(v)))

async def resolve_official_names(c):
    # Confirm names by registered DART corporate code, never by a fuzzy
    # transliteration or an issuer-specific spelling exception.
    if not c.get('corp_code') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return False
    cached=db.setting('patent:official-names:'+c['id'],{})
    if cached.get('corp_code')==c['corp_code'] and cached.get('names') and recent(cached.get('collected_at'),timedelta(days=30)):return True
    from .dart import DartClient,DartError
    try:
        raw=await asyncio.wait_for(DartClient().request('company.json',{'corp_code':c['corp_code']}),timeout=15)
        if raw.get('status')!='000':return False
        if raw.get('corp_code') and raw['corp_code']!=c['corp_code']:return False
        found=list(dict.fromkeys(str(raw.get(k) or '').strip() for k in ('corp_name','corp_name_eng','stock_name') if applicant_key(raw.get(k))))
        if not found:return False
        public_data.setting_set('patent:official-names:'+c['id'],{'corp_code':c['corp_code'],'names':found,'collected_at':db.now()})
        return True
    except (DartError,TimeoutError):return False

def applicant_parts(value):
    return [v.strip() for v in str(value or '').split('|') if applicant_key(v)]

def applicant_queries(c,names):
    # Matching identity and API query spelling are different concepts. Preserve
    # exact verified legal names even when their normalized keys equal short names.
    official=official_names(c)
    values=[*official,c['name'],*aliases(c['id']),*names]
    extra=[]
    for name in official:
        if re.search(r'주식회사|\(주\)|㈜',name) and re.search(r'[가-힣]',name):
            base=applicant_key(name)
            if re.fullmatch(r'[가-힣0-9]+',base):
                extra.extend([base+'주식회사','주식회사 '+base])
    unique={}
    for value in [*values,*extra]:
        value=' '.join(unicodedata.normalize('NFKC',str(value or '')).split())
        if applicant_key(value):unique.setdefault(value.casefold(),value)
    return list(unique.values())

def matches_applicant(value,names):
    known={applicant_key(n) for n in names}
    return bool(known & {applicant_key(v) for v in applicant_parts(value)})

def ddate(value):
    try:return date.fromisoformat(re.sub(r'^(\d{4})(\d{2})(\d{2})$',r'\1-\2-\3',str(value or '').strip())).isoformat()
    except ValueError:return None

def cleaned(value,limit=1500):
    value=str(value or '')[:limit]
    for k in (key(),unquote(key())):
        if k:value=value.replace(k,'[인증정보 제거]')
    return value

def parse(content):
    try:
        root=etree.fromstring(content,etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))
        if root.getroottree().docinfo.doctype:raise PatentError('지원하지 않는 XML 형식')
    except (etree.XMLSyntaxError,ValueError):raise PatentError('KIPRIS 응답 형식 확인 필요') from None
    if etree.QName(root).localname!='response':raise PatentError('KIPRIS 정상 응답 미확인')
    header=root.find('header')
    if header is None or header.findtext('successYN','').upper()=='N' or header.findtext('resultCode','') not in ('0','00','0000'):
        raise PatentError('KIPRIS 이용 승인, 인증키, 호출 조건 또는 한도를 확인하십시오.')
    total_text=root.findtext('.//totalCount')
    try:total=int(total_text)
    except (ValueError,TypeError):raise PatentError('KIPRIS 검색 전체건수 미확인') from None
    if total<0:raise PatentError('KIPRIS 검색건수 오류')
    rows=[]
    for item in root.findall('.//items/item'):
        read=lambda k:item.findtext(k,'')
        application=re.sub(r'[^0-9]','',read('applicationNumber'))
        if not re.fullmatch(r'10\d{11}',application):continue
        rows.append({'application_number':application,'title':cleaned(read('inventionTitle'),500),
                     'applicant':cleaned(read('applicantName'),500),'abstract':cleaned(read('astrtCont'),1500),
                     'filed':ddate(read('applicationDate')),'published':ddate(read('openDate')),
                     'announced':ddate(read('publicationDate')),'registered':ddate(read('registerDate')),
                     'registration_number':cleaned(read('registerNumber'),30),
                     'open_number':cleaned(read('openNumber'),30),'publication_number':cleaned(read('publicationNumber'),30),
                     'status':cleaned(read('registerStatus'),50),
                     'ipc':[cleaned(v.strip(),30) for v in read('ipcNumber').split('|') if v.strip()][:30]})
    # An unknown schema or missing ID is never interpreted as zero results.
    raw=len(root.findall('.//items/item'))
    if raw!=len(rows) or (total>0 and raw==0) or (total==0 and raw>0):raise PatentError('KIPRIS 특허 데이터 필드 확인 필요')
    return rows,total

def reserve():
    today=date.today();keys=[('patent:usage:day:'+today.isoformat(),60),('patent:usage:month:'+today.strftime('%Y-%m'),800)]
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        for k,limit in keys:
            r=conn.execute('SELECT value FROM settings WHERE key=?',(k,)).fetchone()
            count=int(r[0]) if r else 0
            if count>=limit:raise PatentError('KIPRIS 자체 호출 상한에 도달했습니다.')
            conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(k,str(count+1)))

async def request(client,applicant,start,end,page):
    if not key():raise PatentError('KIPRIS 인증키가 설정되지 않았습니다.')
    params={'ServiceKey':unquote(key()),'applicant':applicant,'applicationDate':start.replace('-','')+'~'+end.replace('-',''),
            'patent':'true','utility':'false','numOfRows':PAGE_SIZE,'pageNo':page,'sortSpec':'AD','descSort':'true'}
    async with GATE:
        await asyncio.to_thread(reserve)
        try:
            async with asyncio.timeout(12):
                async with client.stream('GET',URL,params=params) as r:
                    if r.status_code!=200:raise PatentError(f'KIPRIS HTTP {r.status_code} · 응답 확인 필요')
                    chunks=[];size=0
                    async for chunk in r.aiter_bytes():
                        size+=len(chunk)
                        if size>4_000_000:raise PatentError('KIPRIS 응답 크기 상한')
                        chunks.append(chunk)
        except (httpx.HTTPError,TimeoutError):raise PatentError('KIPRIS 응답 지연 또는 연결 오류') from None
    return parse(b''.join(chunks))

def snapshot_key(cid,start,year):return f'patent:snapshot:{cid}:{start}:{year}'
def snapshot(cid,start,year):return db.setting(snapshot_key(cid,start,year),{})

def recent(timestamp,window):
    if not timestamp:return False
    try:
        at=datetime.fromisoformat(timestamp.replace('Z','+00:00'))
        if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
        return timedelta(0)<=datetime.now(timezone.utc)-at<window
    except (ValueError,TypeError,AttributeError):return False

def auto_reuse(ctx,c):
    """Return a terminal preparation response or None when collection is due.

    Only patent search inputs determine reuse; financial filters and as-of dates
    do not affect KIPRIS collection. Explicit collection can bypass freshness.
    """
    if not configured():return {'status':'completed','detail':{'collected':0,'errors':[]}}
    old=snapshot(c['id'],ctx.start_year,ctx.year)
    if old.get('last_error') and old.get('attempted_parser_version')==PARSER_VERSION and recent(old.get('attempted_at'),AUTO_ERROR_COOLDOWN):
        return {'status':'failed','detail':{'collected':0,'errors':[old['last_error']]}}
    if old.get('complete') and not old.get('rows') and old.get('parser_version')!=PARSER_VERSION:return None
    if old.get('parser_version') not in (None,PARSER_VERSION) and not old.get('complete'):return None
    if old.get('last_error') and old.get('attempted_parser_version')!=PARSER_VERSION:return None
    if old.get('names')==applicant_names(c) and recent(old.get('collected_at'),AUTO_FRESH if old.get('complete') else AUTO_PARTIAL_FRESH):
        return {'status':'completed' if old.get('complete') else 'partial','detail':{'collected':0,'errors':[] if old.get('complete') else [PARTIAL_NOTICE]}}
    return None

async def collect_auto(ctx,c):
    # Recheck after job creation to cover an overlapping manual completion.
    reused=auto_reuse(ctx,c)
    if reused is not None:return reused['detail']
    try:
        return await asyncio.wait_for(collect(ctx,c),timeout=AUTO_TIMEOUT)
    except asyncio.TimeoutError:
        reason='특허 자동 수집 대기 시간 초과 · 기존 자료를 유지합니다.'
        k=snapshot_key(c['id'],ctx.start_year,ctx.year)
        public_data.setting_set(k,{**snapshot(c['id'],ctx.start_year,ctx.year),'last_error':reason,'attempted_at':db.now(),'attempted_parser_version':PARSER_VERSION})
        return {'collected':0,'errors':[reason]}

async def collect(ctx,c):
    start,year=ctx.start_year,ctx.year
    store_key=snapshot_key(c['id'],start,year);old=snapshot(c['id'],start,year)
    deadline=asyncio.get_running_loop().time()+COLLECT_TIMEOUT
    job_progress.step('patents','DART 법인명·영문명 및 등록 출원인 별칭 확인 중')
    verified_names=await resolve_official_names(c) if configured() else False
    names=applicant_names(c)
    lo=f'{start}-01-01';hi=min(date.today(),date(year,12,31)).isoformat()
    if lo>hi: raise ValueError('현재 이후의 출원기간은 조회할 수 없습니다.')
    collected={};matched_seen=set();raw_total=0;calls=0;complete=True;errors=[];query_totals={}
    plans=[];failure=None
    try:
        if not configured():raise PatentError('KIPRIS 인증키가 설정되지 않았습니다.')
        if not names:raise PatentError('출원인명이 확인되지 않았습니다.')
        plans=[{'name':name,'page':1,'count':0,'expected':None,'seen':set(),'matched':set(),'done':False} for name in applicant_queries(c,names)]
        async with httpx.AsyncClient(timeout=10,follow_redirects=False,limits=httpx.Limits(max_connections=1,max_keepalive_connections=1)) as client:
            # Round-robin probes: a high-volume short name cannot exhaust the
            # call budget before the verified legal and alternative spellings.
            while calls<MAX_CALLS and any(not plan['done'] for plan in plans):
                for plan in plans:
                    if plan['done'] or calls>=MAX_CALLS:continue
                    name,page=plan['name'],plan['page']
                    calls+=1
                    job_progress.step('patents',f'{name} · KIPRIS {page}페이지 검색 중 ({calls}/{MAX_CALLS}회 호출)',period=f'{start}~{year}년')
                    remaining=deadline-asyncio.get_running_loop().time()
                    if remaining<=0:raise PatentError('특허 수집 시간 상한 · 확인한 자료를 유지합니다.')
                    try:rows,total=await asyncio.wait_for(request(client,name,lo,hi,page),timeout=remaining)
                    except TimeoutError:raise PatentError('특허 수집 시간 상한 · 확인한 자료를 유지합니다.') from None
                    job_progress.step('patents',f'{len(rows)}건 응답 · 출원인·공개일·IPC·중복 출원 검증 중',period=f'{start}~{year}년')
                    if plan['expected'] is not None and plan['expected']!=total:complete=False
                    plan['expected']=total;query_totals[name]=total
                    seen_before=len(plan['seen'])
                    for row in rows:
                        app=row['application_number']
                        if app in plan['seen']:complete=False
                        plan['seen'].add(app)
                        if not matches_applicant(row['applicant'],names):continue
                        matched_seen.add(app)
                        if not row['filed'] or not lo<=row['filed']<=hi:complete=False;continue
                        plan['matched'].add(app)
                        if app in collected and collected[app]!=row:complete=False
                        collected[app]=row
                    plan['count']+=len(rows);raw_total+=len(rows)
                    if plan['count']>=total:plan['done']=True
                    elif not rows or len(plan['seen'])==seen_before or page>=MAX_PAGES:
                        complete=False;plan['done']=True
                    else:plan['page']+=1
            if any(plan['expected'] is None or plan['count']<plan['expected'] for plan in plans):complete=False
    except PatentError as exc:
        failure=str(exc);complete=False
    if not failure and not collected and raw_total and not matched_seen:failure='검색 결과는 있으나 등록 출원인명과 일치하는 항목 미확인 · 출원인 검증 필요'
    if not failure and not collected and not complete:failure='부분 조회에서 출원인 일치 자료 미확인 · 0건으로 확정하지 않습니다.'
    if not failure and not collected and not verified_names and (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):failure='출원인 공식 명칭 검증 실패 · 0건으로 확정하지 않습니다.'
    if not failure and not collected and matched_seen:failure='출원일이 확인되지 않아 연도별 집계를 보류했습니다.'
    if collected and not verified_names and (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):
        complete=False;failure=failure or '공식 법인명 검증 미완료 · 확인한 출원만 표시합니다.'
    if not complete and old.get('complete') and old.get('rows'):
        failure=failure or '부분 조회 결과로 기존 전체 조회 자료를 대체하지 않았습니다.'
    query_details=[{'name':p['name'],'total':p['expected'],'received':p['count'],'matched':len(p['matched']),
                    'complete':p['expected'] is not None and len(p['seen'])>=p['expected']} for p in plans]
    last_attempt={'query_details':query_details,'calls':calls,'raw_count':raw_total,'verified':len(collected)}
    if failure and (not collected or old.get('complete') and old.get('rows')):
        public_data.setting_set(store_key,{**old,'last_error':failure,'attempted_at':db.now(),'attempted_parser_version':PARSER_VERSION,'last_attempt':last_attempt})
        LOG.info('ARGOS patents company=%s period=%s-%s calls=%s verified=%s status=failed reason=%s',c['id'],start,year,calls,len(collected),failure)
        return {'collected':0,'errors':[failure]}
    if not complete:
        errors.append(failure or PARTIAL_NOTICE)
        # Preserve already verified records from earlier partial queries. Never
        # promote a union of incomplete snapshots to a complete result.
        for row in old.get('rows',[]):
            if row.get('application_number') and row.get('filed') and lo<=row['filed']<=hi and matches_applicant(row.get('applicant'),names):
                collected.setdefault(row['application_number'],row)
    value={'collected_at':db.now(),'start':start,'year':year,'names':names,'complete':complete,
           'raw_count':raw_total,'rows':list(collected.values()),'last_error':failure,'parser_version':PARSER_VERSION,
           'attempted_at':db.now(),'attempted_parser_version':PARSER_VERSION,'query_totals':query_totals,'query_calls':calls,
           'query_details':query_details,'last_attempt':last_attempt}
    job_progress.step('patents',f'검증 출원 {len(collected)}건 · 검색 범위 및 수집 결과 저장 중')
    public_data.setting_set(store_key,value)
    LOG.info('ARGOS patents company=%s period=%s-%s calls=%s verified=%s raw=%s status=%s',c['id'],start,year,calls,len(collected),raw_total,'complete' if complete else 'partial')
    return {'collected':len(collected),'errors':errors}

def classify(row,rules):
    text=unicodedata.normalize('NFKC',row.get('title','')+' '+row.get('abstract','')).casefold()
    compact=re.sub(r'[^0-9a-z가-힣]','',text)
    matches={}
    for rule in rules:
        hits=[]
        for word in rule['keywords']:
            normalized=re.sub(r'[^0-9a-z가-힣]','',unicodedata.normalize('NFKC',word).casefold())
            if len(normalized)>=2 and normalized in compact:hits.append(word)
        if hits:matches[rule['name']]=hits
    return matches

def visible(row,as_of):
    dates=[v for v in (row.get('published'),row.get('announced')) if v]
    return bool(dates and min(dates)<=as_of)

IPC_SECTIONS={'A':'생활·건강','B':'처리·운수','C':'화학·야금','D':'섬유·제지','E':'건설','F':'기계·조명·가열 등','G':'물리','H':'전기'}

def ipc_code(row):
    return next((m[0] for v in row.get('ipc',[]) if (m:=re.match(r'^[A-H][0-9]{2}[A-Z]',v.upper().replace(' ','')))),None)

def portfolio_analysis(rows,names,start,year,as_of,complete):
    # Use the first valid IPC subclass only, so each patent contributes once.
    # Details describe the observed cohort rather than evaluating patent quality.
    years=list(range(start,year+1));cut=date.fromisoformat(as_of)
    primary={r['application_number']:ipc_code(r) for r in rows}
    by_code=Counter(code for code in primary.values() if code)
    by_year={y:Counter(primary[r['application_number']] for r in rows if int(r['filed'][:4])==y and primary[r['application_number']]) for y in years}
    covered=sum(by_code.values());self_keys={applicant_key(n) for n in names}
    sections=Counter()
    for code,n in by_code.items():sections[code[0]]+=n
    profiles=[]
    for code,count in by_code.most_common(12):
        examples=[{'title':r['title'],'application_number':r['application_number'],'filed':r['filed']} for r in rows if primary[r['application_number']]==code and r.get('title')][:3]
        profiles.append({'code':code,'section':IPC_SECTIONS[code[0]],'count':count,
                         'share':round(100*count/covered,2) if complete and covered else None,
                         'annual':[by_year[y][code] if complete or by_year[y][code] else None for y in years],
                         'examples':examples})
    collaborators={};coapp=0
    for row in rows:
        partners={}
        for name in applicant_parts(row.get('applicant')):
            k=applicant_key(name)
            if k not in self_keys:partners.setdefault(k,name)
        if partners:coapp+=1
        for k,name in partners.items():
            entry=collaborators.setdefault(k,{'name':name,'count':0,'latest_filed':row['filed'],'example_number':row['application_number']})
            entry['count']+=1
    collab=sorted(collaborators.values(),key=lambda r:(-r['count'],r['name']))[:12]
    # Compare equal filing windows only after allowing publication lag. A
    # December year end is treated as mature from the following 18-month June.
    # Incomplete searches and small classified cohorts do not imply a trend.
    mature=[y for y in years if date(y+2,6,30)<=cut];trend=None
    if complete and len(mature)>=2:
        width=min(2,len(mature)//2);prior=mature[-2*width:-width];recent_years=mature[-width:]
        previous=Counter();recent_codes=Counter()
        for y in prior:previous.update(by_year[y])
        for y in recent_years:recent_codes.update(by_year[y])
        ptotal,rtotal=sum(previous.values()),sum(recent_codes.values())
        if ptotal>=10 and rtotal>=10:
            changes=[]
            for code in previous.keys()|recent_codes.keys():
                a,b=previous[code],recent_codes[code]
                delta=round(100*(b/rtotal-a/ptotal),2)
                if not delta:continue
                changes.append({'code':code,'section':IPC_SECTIONS[code[0]],'previous':a,'recent':b,'previous_share':round(100*a/ptotal,2),'recent_share':round(100*b/rtotal,2),'share_change':delta})
            changes.sort(key=lambda r:(-abs(r['share_change']),r['code']))
            if changes:trend={'previous_years':prior,'recent_years':recent_years,'previous_classified':ptotal,'recent_classified':rtotal,'changes':changes[:10]}
    filed_public_years={}
    for row in rows:
        dates=[d for d in (row.get('published'),row.get('announced')) if d and d<=as_of]
        if dates:
            y=int(min(dates)[:4]);filed_public_years.setdefault(y,[0,0])[0]+=1
        reg=row.get('registered')
        if reg and reg<=as_of:
            y=int(reg[:4]);filed_public_years.setdefault(y,[0,0])[1]+=1
    events=[]
    if filed_public_years:
        for y in range(min(filed_public_years),max(filed_public_years)+1):
            v=filed_public_years.get(y,[0,0]);events.append({'year':y,'published':v[0] if complete or v[0] else None,'registered':v[1] if complete or v[1] else None})
    return {'ipc_profiles':profiles,'ipc_counts':dict(by_code),'covered':covered,'ipc_sections':[{'code':k,'label':IPC_SECTIONS[k],'count':v} for k,v in sections.most_common()],
            'trend':trend,'collaborators':collab,'coapplication_count':coapp if complete or coapp else None,
            'registration_count':sum(bool(r.get('registered') and r['registered']<=as_of) for r in rows) if complete or any(r.get('registered') and r['registered']<=as_of for r in rows) else None,
            'events':events}

def summarize(c,start,year,as_of,rules,*,include_rows=False):
    snap=snapshot(c['id'],start,year);current_names=applicant_names(c)
    has_snapshot=bool(snap.get('collected_at'))
    same_names=set(snap.get('names',[]))==set(current_names)
    stale_zero=bool(has_snapshot and snap.get('complete') and not snap.get('rows') and snap.get('parser_version')!=PARSER_VERSION)
    if stale_zero:has_snapshot=False
    complete=bool(has_snapshot and snap.get('complete') and same_names)
    rows=[{**r,'matches':classify(r,rules)} for r in snap.get('rows',[]) if visible(r,as_of) and matches_applicant(r.get('applicant'),current_names)]
    rows.sort(key=lambda r:(r['filed'],r['application_number']),reverse=True)
    prior_unknown=sum(1 for r in snap.get('rows',[]) if not r.get('published') and not r.get('announced'))
    search_complete=complete;complete=complete and not prior_unknown
    observed=lambda n:n if has_snapshot and (complete and not prior_unknown or n>0) else None
    annual=[]
    for y in range(start,year+1):
        seq=[r for r in rows if int(r['filed'][:4])==y]
        annual.append({'year':y,'known':observed(len(seq)),
                       'registered':observed(sum(bool(r['registered'] and r['registered']<=as_of) for r in seq)),
                       'related':observed(sum(bool(r['matches']) for r in seq))})
    categories={r['name']:observed(sum(r['name'] in p['matches'] for p in rows)) for r in rules}
    categories['미분류']=observed(sum(not r['matches'] for r in rows))
    # Multi-label categories do not sum to a unique patent count.
    # Status is the most recent KIPRIS response, never a historical legal-status reconstruction.
    statuses=dict(Counter(r['status'] or '미확인' for r in rows))
    # Primary IPC subclass gives a general description of actual patent
    # technology regardless of the user's niche keyword taxonomy.
    analytics=portfolio_analysis(rows,current_names,start,year,as_of,complete and not prior_unknown)
    ipc_top=[{'code':k,'count':v} for k,v in list(analytics['ipc_counts'].items())]
    ipc_top.sort(key=lambda r:(-r['count'],r['code']))
    ipc_top=ipc_top[:10]
    result={'id':c['id'],'name':c['name'],'collected_at':snap.get('collected_at'),'complete':complete,'search_complete':search_complete,'has_snapshot':has_snapshot,
            'aliases_changed':has_snapshot and not same_names,'last_error':snap.get('last_error'),
            'unknown_public_date':prior_unknown,'known_count':observed(len(rows)),
            'related_count':observed(sum(bool(r['matches']) for r in rows)),
            'annual':annual,'categories':categories,'statuses':statuses,'signals':[],
            'ipc_top':ipc_top,'ipc_covered':analytics['covered'],'analytics':analytics,'query_totals':snap.get('query_totals',{}),'query_details':snap.get('query_details') or snap.get('last_attempt',{}).get('query_details',[]),'raw_count':snap.get('raw_count'),'query_calls':snap.get('query_calls'),
            'names':current_names}
    if include_rows:result.update(rows=rows[:150],display_limit=150,omitted=max(0,len(rows)-150))
    return result

def dashboard(company,peers,start,year,as_of):
    as_of=min(date.today(),as_of).isoformat()
    rules=rule_list()
    return {'configured':configured(),'rules':rules,'start_year':start,'year':year,'as_of':as_of,'source_url':SOURCE,
            'company':summarize(company,start,year,as_of,rules,include_rows=True),
            'peers':[summarize(c,start,year,as_of,rules) for c in peers]}
