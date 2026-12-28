"""KIPRIS Plus domestic published-patent intelligence; separate from DART."""
import asyncio, json, os, re, unicodedata
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote
import httpx
from lxml import etree
from . import db, public_data
from .models import StrictModel
from pydantic import Field

URL='https://plus.kipris.or.kr/kipo-api/kipi/patUtiModInfoSearchSevice/getAdvancedSearch'
SOURCE='https://plus.kipris.or.kr/portal/data/service/DBII_000000000000001/view.do'
GATE=asyncio.Semaphore(1)
PAGE_SIZE=100
MAX_PAGES=8
MAX_CALLS=12
AUTO_FRESH=timedelta(days=7)
AUTO_PARTIAL_FRESH=timedelta(hours=24)
AUTO_ERROR_COOLDOWN=timedelta(hours=1)
AUTO_TIMEOUT=150
PARTIAL_NOTICE='일부 검색 결과만 확인했습니다. 호출 상한 또는 페이지 일관성 확인이 필요합니다.'
RULE_KEY='patent:technology-rules:v1'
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
    return re.sub(r'[^0-9a-z가-힣]','',t)

def aliases(cid):return db.setting('patent:aliases:'+cid,[])
def save_aliases(cid,payload):
    a=list(dict.fromkeys(x.strip() for x in payload.aliases if x.strip()))
    if any(not 2<=len(x)<=100 or not applicant_key(x) or re.search(r'[|*?~&=<>\n\r]',x) for x in a):
        raise ValueError('출원인 별칭은 2~100자의 실제 회사명만 입력하십시오.')
    public_data.setting_set('patent:aliases:'+cid,a);return a

def applicant_names(c):
    values=[c['name'],*aliases(c['id'])]
    # Corporate suffix normalization supports exact matching; query only legal names explicitly provided.
    return list(dict.fromkeys(str(v).strip() for v in values if applicant_key(v)))

def matches_applicant(value,names):
    known={applicant_key(n) for n in names}
    return bool(known & {applicant_key(v) for v in str(value or '').split('|') if applicant_key(v)})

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
            'patent':'true','utility':'false','numOfRows':PAGE_SIZE,'pageNo':page}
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
    if old.get('last_error') and recent(old.get('attempted_at'),AUTO_ERROR_COOLDOWN):
        return {'status':'failed','detail':{'collected':0,'errors':[old['last_error']]}}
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
        public_data.setting_set(k,{**snapshot(c['id'],ctx.start_year,ctx.year),'last_error':reason,'attempted_at':db.now()})
        return {'collected':0,'errors':[reason]}

async def collect(ctx,c):
    start,year=ctx.start_year,ctx.year
    store_key=snapshot_key(c['id'],start,year);old=snapshot(c['id'],start,year)
    names=applicant_names(c)
    lo=f'{start}-01-01';hi=min(date.today(),date(year,12,31)).isoformat()
    if lo>hi: raise ValueError('현재 이후의 출원기간은 조회할 수 없습니다.')
    collected={};matched_seen=set();raw_total=0;calls=0;complete=True;errors=[]
    try:
        if not configured():raise PatentError('KIPRIS 인증키가 설정되지 않았습니다.')
        if not names:raise PatentError('출원인명이 확인되지 않았습니다.')
        async with httpx.AsyncClient(timeout=10,follow_redirects=False,limits=httpx.Limits(max_connections=1,max_keepalive_connections=1)) as client:
            for name in names:
                count=0;expected=None;query_seen=set()
                for page in range(1,MAX_PAGES+1):
                    if calls>=MAX_CALLS:complete=False;break
                    calls+=1
                    rows,total=await request(client,name,lo,hi,page)
                    if expected is not None and expected!=total:complete=False
                    expected=total
                    for row in rows:
                        app=row['application_number']
                        if app in query_seen:complete=False
                        query_seen.add(app)
                        if not matches_applicant(row['applicant'],names):continue
                        matched_seen.add(app)
                        if not row['filed'] or not lo<=row['filed']<=hi:complete=False;continue
                        if app in collected and collected[app]!=row:complete=False
                        collected[app]=row
                    count+=len(rows);raw_total+=len(rows)
                    if count>=total:break
                    if not rows or len(rows)<PAGE_SIZE:complete=False;break
                if expected is None or count<expected:complete=False
        if not complete:errors.append(PARTIAL_NOTICE)
        if not collected and matched_seen:raise PatentError('출원일이 확인되지 않아 연도별 집계를 보류했습니다.')
        value={'collected_at':db.now(),'start':start,'year':year,'names':names,'complete':complete,
               'raw_count':raw_total,'rows':list(collected.values()),'last_error':None}
        if not complete and old.get('complete'):
            raise PatentError('부분 조회 결과로 기존 전체 조회 자료를 대체하지 않았습니다.')
        public_data.setting_set(store_key,value)
    except PatentError as exc:
        public_data.setting_set(store_key,{**old,'last_error':str(exc),'attempted_at':db.now()})
        return {'collected':0,'errors':[str(exc)]}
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

def summarize(c,start,year,as_of,rules,*,include_rows=False):
    snap=snapshot(c['id'],start,year);current_names=applicant_names(c)
    has_snapshot=bool(snap.get('collected_at'))
    same_names=set(snap.get('names',[]))==set(current_names)
    complete=bool(has_snapshot and snap.get('complete') and same_names)
    rows=[{**r,'matches':classify(r,rules)} for r in snap.get('rows',[]) if visible(r,as_of) and matches_applicant(r.get('applicant'),current_names)]
    rows.sort(key=lambda r:(r['filed'],r['application_number']),reverse=True)
    prior_unknown=sum(1 for r in snap.get('rows',[]) if not r.get('published') and not r.get('announced'))
    annual=[]
    for y in range(start,year+1):
        seq=[r for r in rows if int(r['filed'][:4])==y]
        annual.append({'year':y,'known':len(seq) if has_snapshot else None,
                       'registered':sum(bool(r['registered'] and r['registered']<=as_of) for r in seq) if has_snapshot else None,
                       'related':sum(bool(r['matches']) for r in seq) if has_snapshot else None})
    categories={r['name']:sum(r['name'] in p['matches'] for p in rows) if has_snapshot else None for r in rules}
    categories['미분류']=sum(not r['matches'] for r in rows) if has_snapshot else None
    # Multi-label categories do not sum to a unique patent count.
    # Status is the most recent KIPRIS response, never a historical legal-status reconstruction.
    statuses=dict(Counter(r['status'] or '미확인' for r in rows))
    recent_year=min(year,int(as_of[:4]));older=recent_year-2
    old=[r for r in rows if older-2<=int(r['filed'][:4])<=older]
    recent=[r for r in rows if older<int(r['filed'][:4])<=recent_year]
    signals=[]
    if complete and recent_year-4>=start:
        for rule in rules:
            n=rule['name'];a=sum(n in r['matches'] for r in old);b=sum(n in r['matches'] for r in recent)
            if b>=2 and a==0:signals.append({'category':n,'recent':b,'earlier':a,'reason':'이전 비교기간 미관측 · 최근 신규 관측'})
    result={'id':c['id'],'name':c['name'],'collected_at':snap.get('collected_at'),'complete':complete,'has_snapshot':has_snapshot,
            'aliases_changed':has_snapshot and not same_names,'last_error':snap.get('last_error'),
            'unknown_public_date':prior_unknown,'known_count':len(rows) if has_snapshot else None,
            'related_count':sum(bool(r['matches']) for r in rows) if has_snapshot else None,
            'annual':annual,'categories':categories,'statuses':statuses,'signals':signals,
            'names':current_names}
    if include_rows:result.update(rows=rows[:150],display_limit=150,omitted=max(0,len(rows)-150))
    return result

def dashboard(company,peers,start,year,as_of):
    as_of=min(date.today(),as_of).isoformat()
    rules=rule_list()
    return {'configured':configured(),'rules':rules,'start_year':start,'year':year,'as_of':as_of,'source_url':SOURCE,
            'company':summarize(company,start,year,as_of,rules,include_rows=True),
            'peers':[summarize(c,start,year,as_of,rules) for c in peers]}
