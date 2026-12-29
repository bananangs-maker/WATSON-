"""Fixed-host OpenDART adapter. Credentials never enter URLs stored in DB/logs."""
import asyncio,io,hashlib,json,os,time,logging,re,calendar,copy
from contextvars import ContextVar
from contextlib import nullcontext
from datetime import date,timedelta,datetime,timezone
import httpx
from lxml import etree
from .db import connection,rows,now
from . import credit_events, job_progress
from .parsing import safe_zip_entries,dart_facts
from .models import BundleIn, FactIn, timestamp
from pydantic import ValidationError
from .store import save_bundle,company
from .finance import Financials
from .annual_summary import disclosed_usd_rates,krw_summary
from .statement_profiles import has_bank_observations
from .dart_viewer import annual_cash_flow, audit_statements, viewer_sections, statement_absent, statement_has_amounts, statement_foreign_currencies

logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

REPORT_CODES={1:'11013',2:'11012',3:'11014',4:'11011'}
# Minimum statement coverage is independent of optional investment/cash-flow data.
CORE_METRICS={'revenue':'매출액','operating_profit':'영업이익','net_income':'당기순이익',
              'assets':'자산총계','liabilities':'부채총계','equity':'자본총계'}
REQUIRED_METRICS={'cfo':'영업현금흐름','capex':'CAPEX'}

def core_requirements(values):
    requirements=dict(CORE_METRICS)
    if has_bank_observations(values):
        requirements.pop('revenue')
        requirements.update(net_interest_income='순이자이익',net_fee_income='순수수료이익')
    return requirements

def core_values(facts,year,quarter):
    return {f['metric']:f['value'] for f in facts
            if f['fiscal_year']==year and f['quarter']==quarter
            and f['basis']==('instant' if f['metric'] in ('assets','liabilities','equity') else 'ytd')
            and f['value'] is not None}

def validated_facts(facts):
    """Reject malformed observations individually; never discard a whole
    official filing because one optional account has an invalid sign/basis."""
    accepted=[];rejected=[]
    for fact in facts:
        try:
            FactIn.model_validate(fact)
        except ValidationError as exc:
            rejected.append({'metric':fact.get('metric'),'reason':'; '.join(str(e['msg']) for e in exc.errors(include_input=False,include_url=False,include_context=False))})
        else:accepted.append(fact)
    return accepted,rejected

BUSINESS_HEADINGS=('원재료및생산설비','주요계약및연구개발활동','매출및수주상황')
ALLOWED={'corpCode.xml','list.json','company.json','fnlttSinglAcntAll.json','empSttus.json','document.xml','exctvSttus.json','unrstExctvMendngSttus.json','drctrAdtAllMendngSttusMendngPymntamtTyCl.json','otrCprInvstmntSttus.json','alotMatter.json','stockTotqySttus.json','hyslrSttus.json','mrhlSttus.json'}
GATE=asyncio.Lock()
CATALOG_GATE=asyncio.Lock()
DOCUMENT_GATE=asyncio.Lock()
# Public HTML only; authenticated OpenDART requests remain serial.
VIEWER_GATE=asyncio.Semaphore(2)
# Protect the basic statement route from optional document/industry jobs.
# The total ceiling still applies to every authenticated request.
FINANCIAL_PRIORITY=ContextVar('dart_financial_priority',default=False)
def daily_limits():
    total=max(1,int(os.getenv('DART_DAILY_LIMIT','1500')))
    optional=max(0,min(total-1,int(os.getenv('DART_OPTIONAL_DAILY_LIMIT',str(min(500,total*3//4))))))
    return total,optional


async def save_document(bundle):
    async with DOCUMENT_GATE:
        # to_thread cannot stop a write once started. Keep the persistence
        # gate until it actually settles, even if the requesting job cancels.
        write=asyncio.create_task(asyncio.to_thread(save_bundle,bundle))
        try:return await asyncio.shield(write)
        except asyncio.CancelledError:
            try:await write
            except Exception as exc:logging.getLogger(__name__).warning('Cancelled document write ended: %s',type(exc).__name__)
            raise


def heading_key(title):
    return re.sub(r'[\s·ㆍ,]|및|과|와','',title)


def normalized_title(title):
    return re.sub(r'\s|\[(?:기재정정|첨부정정|첨부추가|정정)\]', '', title)


def audit_filing(filings, title, year, end):
    # Annual audits may close in any month; match fiscal ending year.
    choices=[]
    for item in filings:
        match=re.fullmatch(re.escape(title)+rf'\({year}[.\-/년](\d{{1,2}})월?\)',normalized_title(item.get('report_nm','')))
        if not match or not 1<=int(match[1])<=12:continue
        receipt=item.get('rcept_no','')
        if not re.fullmatch(r'\d{14}',receipt) or receipt[:8]>end or '철' in item.get('rm',''):continue
        month=int(match[1])
        if receipt[:8]<f'{year}{month:02}{calendar.monthrange(year,month)[1]:02}':continue
        choices.append((month,receipt,item))
    if not choices:return None,None
    month,_,item=max(choices,key=lambda a:(a[0],a[1]))
    return item,month


def latest_filing(filings, title, end):
    def matches(filing):
        name=normalized_title(filing.get('report_nm',''))
        receipt=filing.get('rcept_no','')
        return (re.sub(r'\.(\d)\)$',r'.0\1)',name)==title and '철' not in filing.get('rm','') and re.fullmatch(r'\d{14}',receipt)
                and receipt[:8]<=end)
    return max((item for item in filings if matches(item)),key=lambda item:item['rcept_no'],default=None)


def remember(key,value):
    with connection() as db:
        db.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))


class DartError(Exception):
    pass


class DartUnavailable(DartError):
    """A credential, service, or quota problem that affects every period."""


class DartClient:
    def __init__(self,client=None):
        self.client=client
        self.viewer_index={}
        self.refresh=False
        self._session_active=False
        self._owned_api=None
        self._owned_viewer=None
        self._disclosure_windows=[]

    async def __aenter__(self):
        # Pools are lazy and scoped to one collection. Cached-only collections
        # need no transport; public viewer reads are independently bounded.
        if self._session_active:raise RuntimeError('DART session already active')
        self._disclosure_windows.clear()
        self._session_active=True
        return self

    async def __aexit__(self,exc_type,exc,tb):
        api,viewer=self._owned_api,self._owned_viewer
        self._session_active=False
        self._disclosure_windows.clear()
        self._owned_api=self._owned_viewer=None
        if api is not None:self.client=None
        try:
            if api is not None:await api.aclose()
        finally:
            if viewer is not None:await viewer.aclose()

    @staticmethod
    def _transport(timeout):
        return httpx.AsyncClient(timeout=timeout,follow_redirects=False,
                                 limits=httpx.Limits(max_connections=2,max_keepalive_connections=2))

    async def request(self,endpoint,params=None,binary=False):
        if endpoint not in ALLOWED: raise DartError('허용되지 않은 OpenDART API')
        key=os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')
        if not key: raise DartUnavailable('OpenDART 연동 대기: Render 환경변수 DART_API_KEY 설정 필요')
        params=params or {}
        cachekey=hashlib.sha256(json.dumps([endpoint,params],sort_keys=True).encode()).hexdigest()
        # Raw binary ZIP responses are stored as parsed source documents, not API cache.
        def cache_lookup():
            with connection() as db:
                cached=db.execute('SELECT content FROM cache WHERE key=? AND expires_at>?',(cachekey,time.time())).fetchone()
                return json.loads(cached['content']) if cached else None
        use_cache=not self.refresh and not binary
        # A saved response never needs to wait behind an unrelated network retry.
        if use_cache:
            cached=await asyncio.to_thread(cache_lookup)
            if cached is not None:return cached
        async with GATE:
            today=date.today().isoformat()
            # Another request may have populated the cache while we waited.
            if use_cache:
                cached=await asyncio.to_thread(cache_lookup)
                if cached is not None:return cached
            def reserve_call():
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    db.execute('INSERT OR IGNORE INTO usage(day,calls) VALUES(?,0)',(today,))
                    count=db.execute('SELECT calls FROM usage WHERE day=?',(today,)).fetchone()[0]
                    total,optional=daily_limits()
                    if count>=total:
                        raise DartUnavailable('ARGOS 전체 일일 조회 상한 도달 · 보관 자료는 유지됩니다.')
                    if not (FINANCIAL_PRIORITY.get() or endpoint in ('fnlttSinglAcntAll.json','corpCode.xml')) and count>=optional:
                        raise DartUnavailable('추가 자료 일일 조회 상한 도달 · 기본 재무 조회 우선 보호 중')
                    db.execute('UPDATE usage SET calls=calls+1 WHERE day=?',(today,))
            def cache_result(data):
                with connection() as db:
                    db.execute('INSERT OR REPLACE INTO cache(key,expires_at,content) VALUES(?,?,?)',(cachekey,time.time()+3600,json.dumps(data,ensure_ascii=False)))
            client=self.client
            owns=client is None
            if owns:
                client=self._transport(30)
                if self._session_active:
                    self.client=self._owned_api=client
                    owns=False
            try:
                attempts=1 if binary else 3
                for attempt in range(attempts):
                    await asyncio.to_thread(reserve_call)
                    try:
                        r=await asyncio.wait_for(client.get('https://opendart.fss.or.kr/api/'+endpoint,params={**params,'crtfc_key':key}),timeout=60 if binary else 35)
                        if r.status_code>=500 and attempt<attempts-1:
                            await asyncio.sleep(.5*(2**attempt)); continue
                        if r.status_code!=200: raise DartError(f'OpenDART HTTP 오류({r.status_code})')
                        if len(r.content)>30_000_000: raise DartError('응답 크기 한도 초과')
                        if binary and r.content.startswith(b'PK'):
                            await asyncio.to_thread(remember,'dart_verified_at',now())
                            return r.content
                        try: data=r.json()
                        except ValueError:
                            try:
                                xml=etree.fromstring(r.content,parser=etree.XMLParser(resolve_entities=False,no_network=True))
                                data={'status':xml.findtext('status')}
                            except (etree.XMLSyntaxError,ValueError):raise DartError('OpenDART 비정상 응답') from None
                        status=data.get('status')
                        if status not in ('000','013'):
                            explanation={'010':'등록되지 않은 인증키','011':'사용이 중지된 인증키','012':'허용되지 않은 IP','020':'OpenDART 요청 한도 초과','800':'OpenDART 점검 중'}.get(status,'인증 설정 또는 제공기관 응답 확인 필요')
                            error = DartUnavailable if status in ('010','011','012','020','800','901') else DartError
                            raise error(f'OpenDART 오류 {status}: {explanation}')
                        await asyncio.to_thread(remember,'dart_verified_at',now())
                        if status=='013': return {'status':'013','list':[]}
                        if not binary:
                            await asyncio.to_thread(cache_result,data)
                        return data
                    except (httpx.TransportError,asyncio.TimeoutError):
                        if attempt==attempts-1: raise DartError('OpenDART 응답 지연 또는 네트워크 오류. 잠시 후 다시 시도하십시오. 인증키는 로그에 기록하지 않았습니다.') from None
                        await asyncio.sleep(.5*(2**attempt))
            finally:
                if owns: await client.aclose()

    async def companies(self):
        from . import job_progress
        if job_progress.has_track('catalog'):
            job_progress.step('catalog','공식 기업 목록 파일 다운로드 중')
        data=await self.request('corpCode.xml',binary=True)
        if not isinstance(data,bytes): raise DartError('고유번호 ZIP 미제공')
        if job_progress.has_track('catalog'):
            job_progress.step('catalog','기업 고유번호 XML 파싱·검색 목록 저장 중')
        return await asyncio.to_thread(self.store_companies,data)

    @staticmethod
    def store_companies(data):
        entries=safe_zip_entries(data,80_000_000)
        xml=next((b for n,b in entries if n.lower().endswith('.xml')),None)
        if not xml: raise DartError('고유번호 XML 없음')
        # Avoid keeping the entire XML DOM for the full public company directory.
        # Batch transactions release the single SQLite writer between chunks.
        count=0;batch=[]
        def save_batch(values):
            with connection() as db:
                db.execute('BEGIN IMMEDIATE')
                for code,name,stock in values:
                    existing=db.execute('SELECT id FROM companies WHERE corp_code=? OR (name=? AND demo=0 AND corp_code IS NULL)',(code,name)).fetchone()
                    if existing:
                        db.execute("UPDATE companies SET corp_code=?,stock_code=?,name=CASE WHEN id LIKE 'dart-%' THEN ? ELSE name END,identity_status='공식 고유번호 확인' WHERE id=? AND (corp_code IS NULL OR stock_code IS NOT ? OR (id LIKE 'dart-%' AND name<>?))",(code,stock,name,existing[0],stock,name))
                    else:
                        db.execute("INSERT OR IGNORE INTO companies(id,name,corp_code,stock_code,identity_status,watched,industry) VALUES(?,?,?,?,'공식 고유번호 확인',0,'미확인')",('dart-'+code,name,code,stock))
        for _,node in etree.iterparse(io.BytesIO(xml),events=('end',),tag='list',resolve_entities=False,no_network=True):
            code=node.findtext('corp_code');name=node.findtext('corp_name');stock=(node.findtext('stock_code') or '').strip()
            if code and name:
                batch.append((code,name,stock));count+=1
            node.clear()
            while node.getprevious() is not None:del node.getparent()[0]
            if len(batch)>=500:save_batch(batch);batch=[]
        if batch:save_batch(batch)
        if not count:raise DartError('공식 기업 목록이 비어 있습니다.')
        remember('dart_catalog_synced_at',now())
        return {'count':count}

    async def ensure_catalog(self,refresh_stale=False):
        from .db import setting
        async with CATALOG_GATE:
            synced=await asyncio.to_thread(setting,'dart_catalog_synced_at')
            stale=False
            if refresh_stale and synced:
                try:stale=datetime.now(timezone.utc)-datetime.fromisoformat(synced)>timedelta(hours=24)
                except (ValueError,TypeError):stale=True
            if not synced or stale:return await self.companies()
            return {'count':0,'reused':True}

    async def check(self):
        today=date.today()
        await self.request('list.json',{'bgn_de':(today-timedelta(days=7)).strftime('%Y%m%d'),'end_de':today.strftime('%Y%m%d'),'page_count':'1'})
        return {'status':'connected','message':'OpenDART 실제 응답으로 인증을 확인했습니다.'}

    async def disclosures(self,corp_code,start,end,detail=None):
        # A complete list fetched in this collection can answer a narrower
        # request without another API call. Never infer coverage from a partial
        # response, another issuer/detail, a prior collection, or refresh mode.
        def valid_day(value):
            try:
                return isinstance(value,str) and bool(re.fullmatch(r'[0-9]{8}',value)) and date.fromisoformat(value[:4]+'-'+value[4:6]+'-'+value[6:]) is not None
            except ValueError:return False
        if self.refresh:self._disclosure_windows.clear()
        reuse=self._session_active and not self.refresh and valid_day(start) and valid_day(end) and start<=end
        if reuse:
            for code,kind,lo,hi,items in reversed(self._disclosure_windows):
                if (code,kind)==(corp_code,detail) and lo<=start<=end<=hi:
                    return copy.deepcopy([f for f in items if start<=f['rcept_no'][:8]<=end])
        result=[];complete=True;expected_pages=None;expected_count=None
        for page in range(1,21):
            data=await self.request('list.json',{'corp_code':corp_code,'bgn_de':start,'end_de':end,'page_count':'100','page_no':str(page),'last_reprt_at':'N',**({'pblntf_detail_ty':detail} if detail else {})})
            items=data.get('list',[])
            result.extend(items)
            pages=int(data.get('total_page',1))
            # Coverage requires explicit pagination (except provider no-data),
            # and consistent counts across pages. Existing return behavior is
            # unchanged when a response is usable but not safe for reuse.
            no_data=data.get('status')=='013' and page==1 and items==[]
            if not no_data:
                count=data.get('total_count')
                if (not isinstance(items,list) or data.get('status')!='000' or
                    'total_page' not in data or pages<1 or
                    (expected_pages is not None and pages!=expected_pages) or
                    (count is not None and (not str(count).isdigit() or
                    (expected_count is not None and int(count)!=expected_count))) or
                    (data.get('page_no') is not None and str(data['page_no'])!=str(page)) or
                    (page<pages and len(items)!=100)):
                    complete=False
                expected_pages=pages
                if count is not None and str(count).isdigit():expected_count=int(count)
            if page>=pages:
                if expected_count is not None and expected_count!=len(result):complete=False
                if reuse and complete and len(result)<=2000 and all(
                    isinstance(f,dict) and isinstance(f.get('rcept_no'),str)
                    and re.fullmatch(r'[0-9]{14}',f['rcept_no']) and valid_day(f['rcept_no'][:8])
                    and start<=f['rcept_no'][:8]<=end
                    and f.get('rcept_dt',f['rcept_no'][:8])==f['rcept_no'][:8]
                    and f.get('corp_code',corp_code)==corp_code for f in result
                ) and len({f['rcept_no'] for f in result})==len(result):
                    self._disclosure_windows.append((corp_code,detail,start,end,copy.deepcopy(result)))
                    while len(self._disclosure_windows)>8 or sum(len(w[4]) for w in self._disclosure_windows)>4000:
                        self._disclosure_windows.pop(0)
                return result
        raise DartError('공시 목록 2,000건 초과: 기간을 나눠 수집하십시오.')

    async def periodic_filing(self, corp_code, year, quarter, end):
        month=quarter*3
        detail={1:'A003',2:'A002',3:'A003',4:'A001'}[quarter]
        name={1:'분기보고서',2:'반기보고서',3:'분기보고서',4:'사업보고서'}[quarter]
        start=f'{year+1}0101' if quarter==4 else f'{year}{month:02}01'
        if end<start:
            return None
        filings=await self.disclosures(corp_code,start,end,detail)
        return latest_filing(filings,f'{name}({year}.{month:02})',end)

    async def sync(self,company_id,year,quarter,scope,as_of=None):
        token=FINANCIAL_PRIORITY.set(True)
        try:
            existing=await asyncio.to_thread(self.period_coverage,company_id,year,quarter,scope,False,False,as_of)
            if existing.get('scope_status')=='scope_mismatch' and not self.refresh:
                return existing|{'status':'scope_mismatch','message':'동일 공시 원문에서 확인된 재무 범위 불일치'}
            result=await self._sync_financial(company_id,year,quarter,scope,as_of)
            coverage=await asyncio.to_thread(self.period_coverage,company_id,year,quarter,scope,False,False,as_of)
            return result|{k:coverage[k] for k in ('core_metrics','core_gaps','core_status','optional_gaps','balance_check')}
        finally:
            FINANCIAL_PRIORITY.reset(token)

    async def _sync_financial(self,company_id,year,quarter,scope,as_of=None):
        c=company(company_id)
        if c['demo']: raise DartError('가상 기업은 공식 API 수집 대상이 아닙니다.')
        if not c['corp_code']: raise DartError('공식 고유번호 목록을 먼저 동기화하십시오.')
        period=f'{year}년 Q{quarter}'
        job_progress.detail(('연결' if scope=='CFS' else '별도')+' 재무제표 API 요청 · 표준계정 수집 중',period=period)
        api_error=None
        try:
            data=await self.request('fnlttSinglAcntAll.json',{'corp_code':c['corp_code'],'bsns_year':str(year),'reprt_code':REPORT_CODES[quarter],'fs_div':scope})
        except DartUnavailable as exc:
            # Known receipt recovery uses the ordinary publicly accessible
            # document viewer, not another authenticated API request.
            coverage=await asyncio.to_thread(self.period_coverage,company_id,year,quarter,scope,False,False,as_of)
            receipt=coverage.get('receipt')
            if not receipt:
                opposite=await asyncio.to_thread(self.period_coverage,company_id,year,quarter,'OFS' if scope=='CFS' else 'CFS',False,False,as_of)
                # A different-scope periodic receipt is only a navigation hint.
                # Audit receipts are separate filings and cannot be substituted.
                if opposite.get('provider') in ('OpenDART','DART 정기보고서 재무제표','DART 공시 버전'):
                    receipt=opposite.get('receipt')
            if quarter==4 and receipt:
                alternative=await self.sync_periodic_viewer(c,year,quarter,scope,
                    {'rcept_no':receipt,'report_nm':f'{year}년 정기보고서 (보관 접수번호)'},str(exc))
                if alternative['status'] in ('collected','scope_mismatch','not_applicable'):
                    return alternative
            raise
        except DartError as exc:
            api_error=str(exc);data={}
        items=data.get('list',[])
        if not items:
            # Listed and unlisted entities can have different sources. Discover the
            # report independently of whether the structured financial API has rows.
            end=as_of.replace('-','') if as_of else date.today().strftime('%Y%m%d')
            if c.get('stock_code') or quarter!=4:
                job_progress.detail('표준계정 미확보 · 정기보고서 원문 접수번호 확인 중',period=period)
                filing=await self.periodic_filing(c['corp_code'],year,quarter,end)
                if filing:
                    return await self.sync_periodic_viewer(c,year,quarter,scope,filing,api_error)
            if quarter==4:
                result=await self.sync_audit(c,year,scope,as_of)
                if result['status']=='no_data' and api_error:
                    return result|{'status':'source_error','message':api_error+' · '+result['message']}
                return result
            return {'status':'source_error' if api_error else 'no_data','message':api_error or '해당 분기의 정기보고서 및 재무 API 자료가 없습니다. 연간 감사보고서는 연간에서 조회할 수 있습니다.'}
        receipts=set(i['rcept_no'] for i in items if i.get('rcept_no'))
        if len(receipts)!=1: raise DartError('서로 다른 접수번호 혼합: 원문 확인 필요')
        receipt=receipts.pop()
        if not re.fullmatch(r'\d{14}',receipt):raise DartError('OpenDART 재무제표 접수번호 형식 확인 필요')
        ref=f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}'
        end=as_of.replace('-','') if as_of else date.today().strftime('%Y%m%d')
        selected=None
        if self.refresh or receipt[:8]>end:
            selected=await self.periodic_filing(c['corp_code'],year,quarter,end)
        if selected and selected['rcept_no']!=receipt:
            target=selected['rcept_no']
            coverage=self.period_coverage(company_id,year,quarter,scope,False,False,as_of)
            if coverage['receipt']==target and not coverage['core_gaps']:
                return {'status':'collected','receipt':target,'message':'공개 기준일에 해당하는 보관 공시의 수치를 사용했습니다.',
                        'latest_receipt':target}
            if quarter==4:
                alternative=await self.sync_periodic_viewer(c,year,quarter,scope,selected)
                if alternative['status']=='collected':return alternative
            day=f'{target[:4]}-{target[4:6]}-{target[6:8]}'
            await save_document(BundleIn(document={'company_id':company_id,'provider':'DART 공시 버전',
                'title':selected['report_nm'],'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={target}',
                'external_id':target,'source_type':'기업 공시','reference_date':ref,'published_at':day,
                'scope':scope,'content':json.dumps(selected,ensure_ascii=False)}))
            return {'status':'revision_pending' if target>receipt else 'after_cutoff',
                    'receipt':target,'latest_receipt':target,
                    'message':'공시 목록의 접수번호와 재무 API 응답이 달라 해당 버전 재무 수치를 확인하지 못했습니다.'}
        if receipt[:8]>end:
            return {'status':'after_cutoff','latest_receipt':receipt,
                    'message':'재무 API가 공개 기준일 이후의 공시 버전만 반환했습니다.'}
        job_progress.detail(f'재무 API {len(items)}개 계정 · 기간·표시통화·계정 매핑 검증 중',period=period)
        facts,rejected=dart_facts(items,year,quarter,scope)
        facts,invalid=validated_facts(facts)
        rejected+=invalid
        if invalid:logging.getLogger('uvicorn.error').warning('ARGOS statement rejected rows=%s',json.dumps(invalid[:8],ensure_ascii=False))
        core={fact['metric'] for fact in facts if fact['fiscal_year']==year and fact['basis']=='ytd'}
        is_bank={'net_interest_income','net_fee_income'}<=core
        published=f'{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}'
        bundle=BundleIn(document={'company_id':company_id,'provider':'OpenDART','title':f'{c["name"]} {year} Q{quarter} 재무제표',
            'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt,
            'source_type':'기업 공시','reference_date':ref,'published_at':published,'scope':scope,
            'content':json.dumps(data,ensure_ascii=False)},facts=facts)
        job_progress.detail(f'확인된 재무 관측값 {len(facts)}개 · 출처 및 회계 범위 기록 중',period=period)
        result=await save_document(bundle)
        # Preserve the API response and all independently confirmed observations
        # before requesting a supplemental view of the same filing. Otherwise
        # returning from the viewer path discards valid API-only accounts.
        current=core_values(facts,year,quarter)
        if quarter==4 and not set(core_requirements(current))<=current.keys():
            # API receipt already identifies this report. Do not consume another
            # list request or lose foreign-currency recovery to a list failure.
            filing=selected or {'rcept_no':receipt,'report_nm':f'{year}년 정기보고서 (재무 API 접수번호)'}
            if filing['rcept_no']==receipt:
                alternative=await self.sync_periodic_viewer(c,year,quarter,scope,filing)
                if alternative['status'] in ('collected','scope_mismatch','not_applicable'):return alternative
        if not facts:
            currencies=sorted({str(i.get('currency')) for i in items if i.get('currency') and i.get('currency')!='KRW'})
            return {**result,'status':'currency_unverified' if currencies else 'parse_error','receipt':receipt,'currencies':currencies,'mapping_review':rejected,
                'message':'외화 원문 보존 · 원화 환산 기준 미검증' if currencies else '재무 API 원문 보존 · 검증된 계정 수치 미확보'}
        supplemental={}
        confirmed={fact['metric'] for fact in facts if fact['fiscal_year']==year and fact['basis']=='ytd'}
        if quarter==4 and not {'cfo','capex'}<=confirmed:
            try:
                heading='연결현금흐름표' if scope=='CFS' else '현금흐름표'
                content=await self.viewer_section(receipt,heading)
                from_viewer=await asyncio.to_thread(annual_cash_flow,content,year,scope)
                need={'cfo'} if 'cfo' not in confirmed else set()
                if 'capex' not in confirmed and any(fact['metric']=='capex' for fact in from_viewer):
                    need.update(('capex','capex_ppe','capex_intangible'))
                from_viewer=[fact for fact in from_viewer if fact['metric'] in need]
                if from_viewer:
                    source=bundle.document.model_dump()|{'provider':'DART 현금흐름표 원문',
                        'title':f'{c["name"]} {year}년 {heading}','external_id':receipt+':cash-flow','content':content}
                    supplemental=await save_document(BundleIn(document=source,facts=from_viewer))
            except (DartError,ValueError,etree.LxmlError):
                pass
        basic={'operating_profit'}|({'net_interest_income','net_fee_income'} if is_bank else {'revenue'})
        return {**result,'status':'collected' if basic<=core else 'partial','mapping_review':rejected,'receipt':receipt,
            'message':'기본 손익 수치 확인' if basic<=core else '일부 계정만 확인 · 기본 손익 수치 미확보',
            'supplemental_facts':supplemental.get('facts',0),
            'note':'API 현재 응답만으로 과거 정정 전 재무값이 복원되지는 않습니다. 최초 수집 이후의 응답 버전을 보존합니다.'}

    async def sync_periodic_viewer(self,c,year,quarter,scope,filing,api_error=None):
        receipt=filing['rcept_no']
        day=receipt[:8]
        ref=f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}'
        doc={'company_id':c['id'],'provider':'DART 공시 버전','title':filing['report_nm'],
             'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt,
             'source_type':'기업 공시','reference_date':ref,'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','scope':scope}
        # Store the verified receipt even if statement extraction fails; business
        # and note collection can continue independently and cite the source.
        await save_document(BundleIn(document=doc|{'content':json.dumps(filing,ensure_ascii=False)}))
        heading='연결재무제표' if scope=='CFS' else '재무제표'
        try:
            job_progress.detail(f'{heading} HTML 원문 조회 중',period=f'{year}년 Q{quarter}')
            content=await self.viewer_section(receipt,heading)
            job_progress.detail(f'{heading} 공시 여부·금액 열·표시통화 해석 중',period=f'{year}년 Q{quarter}')
            if statement_absent(content):
                other='OFS' if scope=='CFS' else 'CFS'
                other_heading='재무제표' if other=='OFS' else '연결재무제표'
                alternate=await self.viewer_section(receipt,other_heading)
                # Do not silently relabel or mix financial scopes.
                if statement_has_amounts(alternate):
                    await save_document(BundleIn(document=doc|{'provider':'DART 재무 범위 확인',
                        'content':json.dumps({'available_scope':other,'absence_source':content,'alternate_source':alternate},ensure_ascii=False)}))
                    return {'status':'scope_mismatch','receipt':receipt,'available_scope':other,
                            'message':f'{heading} 미공시 · {other_heading} 확인'}
                return {'status':'not_applicable','receipt':receipt,'message':f'{heading} 작성 대상 아님(원문 명시)'}
            if quarter!=4:
                return {'status':'source_error' if api_error else 'parse_error','receipt':receipt,
                        'message':api_error or '분기 재무 원문은 확인했으나 누적·당분기 금액 열의 검증이 필요합니다.'}
            _,facts=await asyncio.to_thread(audit_statements,content,year,scope)
            currencies=statement_foreign_currencies(content)
            current={f['metric']:f['value'] for f in facts if f['fiscal_year']==year}
            summary=''
            if currencies or not set(core_requirements(current))<=current.keys():
                try:
                    summary=await self.viewer_section(receipt,'요약재무정보')
                    other='연결재무제표' if scope=='OFS' else '재무제표'
                    try:
                        sole=statement_absent(await self.viewer_section(receipt,other))
                    except DartError:
                        sole=False
                    if currencies and all(v.upper()=='USD' for v in currencies):
                        rates=await asyncio.to_thread(disclosed_usd_rates,summary,year)
                        if rates:
                            _,facts=await asyncio.to_thread(audit_statements,content,year,scope,12,rates)
                    published=await asyncio.to_thread(krw_summary,summary,year,scope,scope_verified=sole)
                    # Exact reference amounts take precedence over converted values.
                    # Refuse a mismatching converted annual section, rather than
                    # mixing balances or a different reporting period.
                    key=lambda f:(f['metric'],f['fiscal_year'],f['basis'])
                    exact={key(f):f for f in published}
                    conflict=any(abs(f['value']-exact[key(f)]['value'])>max(1,abs(exact[key(f)]['value'])*.0001) for f in facts if key(f) in exact)
                    if conflict:
                        facts=[f for f in facts if 'USD/KRW' not in f['method']]
                    facts=[f for f in facts if key(f) not in exact]+published
                except (DartError,ValueError,etree.LxmlError):
                    pass
            facts,invalid=validated_facts(facts)
            current={f['metric']:f['value'] for f in facts if f['fiscal_year']==year}
            if invalid:logging.getLogger('uvicorn.error').warning('ARGOS viewer rejected rows=%s',json.dumps(invalid[:8],ensure_ascii=False))
            if not current:
                currencies=statement_foreign_currencies(content)
                if currencies:
                    return {'status':'currency_unverified','receipt':receipt,'currencies':currencies,'message':f'{heading} 외화 표시 원문 확보 · 원화 환산 기준 미검증 ({", ".join(currencies)})'}
                return {'status':'parse_error','receipt':receipt,'message':f'{heading} 원문 확보 · 기간·단위·금액 열 검증 실패'}
            result=await save_document(BundleIn(document=doc|{'provider':'DART 정기보고서 재무제표','content':content+('\n<!-- Same receipt: summary financial information -->\n'+summary if summary else '')},facts=facts))
            return result|{'status':'collected','receipt':receipt,'basis':'periodic_viewer','mapping_review':invalid,'message':'정기보고서 재무제표 원문에서 검증된 수치를 수집했습니다.'}
        except (DartError,ValueError,etree.LxmlError) as exc:
            return {'status':'source_error','receipt':receipt,'message':f'{heading} 원문 조회·처리 실패 · {type(exc).__name__}'}

    async def credit_disclosures(self, company_id, scope, cutoff):
        c=company(company_id)
        if not c['corp_code']:
            await self.ensure_catalog()
            c=company(company_id)
        if not c['corp_code']:
            raise DartError('기업의 DART 고유번호를 확인하지 못했습니다.')
        start=cutoff-timedelta(days=365)
        filings=await self.disclosures(c['corp_code'],start.strftime('%Y%m%d'),cutoff.strftime('%Y%m%d'))
        periods=[]
        for filing in filings:
            receipt=filing.get('rcept_no','')
            match=re.search(r'(?:사업|반기|분기)보고서\s*\((20\d{2})\.(03|06|09|12)\)\s*$',filing.get('report_nm',''))
            if match and '철' not in filing.get('rm','') and re.fullmatch(r'\d{14}',receipt):
                year,month=map(int,match.groups())
                periods.append((year,month//3,receipt))
        added=0
        gaps=[]
        for filing in filings:
            title=filing.get('report_nm','')
            receipt=filing.get('rcept_no','')
            kind=credit_events.classify(title)
            if not kind or not re.fullmatch(r'\d{14}',receipt) or '철' in filing.get('rm',''):
                continue
            with connection() as conn:
                saved=conn.execute(
                    "SELECT d.content,r.payload FROM documents d JOIN records r ON r.document_id=d.id "
                    "WHERE d.company_id=? AND d.scope=? AND d.provider='DART 신용사건 원문' AND d.external_id=? "
                    "AND r.category='event' ORDER BY d.id DESC LIMIT 1",(company_id,scope,receipt)).fetchone()
            if saved and json.loads(saved['payload']).get('parser_version')==credit_events.PARSER_VERSION:
                continue
            content=saved['content'] if saved else ''
            try:
                if not content:
                    nodes=await self.viewer_nodes(receipt)
                    keywords={'rehabilitation':('회생절차개시신청',),'default':('사채원리금미지급발생','부도발생','대출원리금연체사실발생'),
                              'acceleration':('상장채권기한의이익상실',),'bond_notice':('상장채권관련기타주요사항',)}
                    choices=[params for heading,params in nodes if heading in keywords[kind[0]]]
                    if len(nodes)==1:choices=[nodes[0][1]]
                    if len(choices)==1:
                        content=await self.public_viewer('/report/viewer.do',choices[0],4_000_000)
            except (DartError,ValueError):
                pass
            if not content:
                try:
                    archive=await self.request('document.xml',{'rcept_no':receipt},binary=True)
                    if isinstance(archive,bytes):
                        for name,body in safe_zip_entries(archive):
                            if name.lower().endswith(('.xml','.html','.htm')):
                                content=body.decode('utf-8-sig',errors='replace')
                                if '\ufffd' in content:
                                    content=body.decode('euc-kr',errors='replace')
                                break
                except (DartError,ValueError):
                    pass
            if not content:gaps.append(receipt+' 원문 확인 필요')
            event=credit_events.parse(title,content)
            if not event:
                continue
            day=date.fromisoformat(f'{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}').isoformat()
            event.update(published_on=day,receipt=receipt)
            result=await save_document(BundleIn(document={'company_id':company_id,'provider':'DART 신용사건 원문' if content else 'DART 공시 목록',
                'title':title,'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}',
                'external_id':receipt,'source_type':'기업 공시','reference_date':event['occurred_at'] or day,
                'published_at':day,'scope':scope,'content':content or title},
                records=[{'category':'event','record_key':f'credit:{receipt}','payload':event}]))
            added+=not result['deduplicated']
        newest=max(periods,default=None)
        return {'added':added,'gaps':gaps,'as_of':cutoff.isoformat(),'start_date':start.isoformat(),
                'latest_period':{'year':newest[0],'quarter':newest[1],'receipt':newest[2]} if newest else None}

    async def public_viewer(self,path,params,limit):
        """Read official public HTML on a fixed host without forwarding the API key."""
        async def download():
            client=self._owned_viewer
            owns=client is None
            if owns:
                client=self._transport(20)
                if self._session_active:
                    self._owned_viewer=client
                    owns=False
            try:
                async with client.stream('GET','https://dart.fss.or.kr'+path,params=params) as response:
                    response.raise_for_status()
                    body=bytearray()
                    async for block in response.aiter_bytes():
                        if len(body)+len(block)>limit:raise DartError('DART 뷰어의 선택 절이 수집 크기 한도를 초과합니다.')
                        body.extend(block)
                    try:
                        return body.decode('utf-8-sig')
                    except UnicodeDecodeError:
                        return body.decode('cp949')
            finally:
                if owns:await client.aclose()
        try:
            async with VIEWER_GATE:
                return await asyncio.wait_for(download(),timeout=30)
        except (httpx.HTTPError,asyncio.TimeoutError,UnicodeDecodeError,ImportError) as exc:
            raise DartError('DART 뷰어의 원문을 받지 못했습니다.') from exc

    async def viewer_nodes(self,receipt):
        if receipt not in self.viewer_index:
            page=await self.public_viewer('/dsaf001/main.do',{'rcpNo':receipt},2_000_000)
            self.viewer_index[receipt]=list(viewer_sections(page,receipt))
        return self.viewer_index[receipt]

    async def viewer_section(self,receipt,heading):
        candidates=[params for title,params in await self.viewer_nodes(receipt) if heading_key(title)==heading_key(heading)]
        if len(candidates)!=1:raise DartError('DART 뷰어에서 요청한 범위의 원문 절을 확정하지 못했습니다.')
        return await self.public_viewer('/report/viewer.do',candidates[0],18_000_000)

    async def business_sections(self, company_id, year, receipt, scope, quarter=4, headings=BUSINESS_HEADINGS, detail=False):
        provider='DART 정기보고서 상세' if detail else 'DART 사업보고서'
        with connection() as conn:
            saved = dict(conn.execute(
                "SELECT external_id,MAX(id) FROM documents WHERE company_id=? AND scope=? "
                "AND provider=? AND external_id LIKE ? GROUP BY external_id",
                (company_id, scope, provider, receipt + ':business:%')))
        missing = [heading for heading in headings if f'{receipt}:business:{heading}' not in saved]
        errors = []
        if missing:
            nodes = await self.viewer_nodes(receipt)
            day = receipt[:8]
            published = f'{day[:4]}-{day[4:6]}-{day[6:8]}'
            # Fetch at most two independent sections per batch. Persist in the
            # original order through DOCUMENT_GATE; errors stay section-local.
            async def read(heading):
                choices = [params for title, params in nodes if heading_key(title)==heading_key(heading)]
                if len(choices) != 1:
                    return None,heading + ' 원문 절 미식별'
                try:
                    return await self.public_viewer('/report/viewer.do', choices[0], 8_000_000),None
                except (DartError, ValueError):
                    return None,heading + ' 원문 수집 실패'
            for offset in range(0,len(missing),2):
                batch=missing[offset:offset+2]
                job_progress.detail(f'사업보고서 원문 {offset+1}~{offset+len(batch)}/{len(missing)}절 조회: '+', '.join(batch),period=f'{year}년 Q{quarter}')
                outcomes=await asyncio.gather(*(read(heading) for heading in batch),return_exceptions=True)
                for heading,outcome in zip(batch,outcomes):
                    if isinstance(outcome,BaseException):raise outcome
                    content,error=outcome
                    if error:
                        errors.append(error)
                        continue
                    try:
                        external_id = f'{receipt}:business:{heading}'
                        bundle = BundleIn(document={'company_id': company_id, 'provider': provider,
                            'title': f'{year}년 {quarter}Q 정기보고서 · {heading}',
                            'url': f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}',
                            'external_id': external_id, 'source_type': '기업 공시',
                            'reference_date': f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}', 'published_at': published,
                            'scope': scope, 'content': content}, parse_notes=not detail)
                        job_progress.detail(heading+' · 병합 셀·표와 주석 구조화 및 근거 저장 중',period=f'{year}년 Q{quarter}')
                        saved[external_id] = (await save_document(bundle))['document_id']
                    except (DartError, ValueError):
                        errors.append(heading + ' 원문 수집 실패')
        return {'document_ids': [v for k,v in saved.items() if k.rsplit(':',1)[-1] in headings], 'gaps': errors}

    @staticmethod
    def period_coverage(company_id, year, quarter, scope, include_notes, include_business, as_of=None, *, conn=None):
        reference=f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}'
        cutoff=timestamp(as_of) if as_of else now()
        with (connection() if conn is None else nullcontext(conn)) as conn:
            documents=rows(conn,"""SELECT id,external_id,provider,scope,published_at
                FROM documents WHERE company_id=? AND (reference_date=? OR (?=4 AND provider='DART 감사보고서' AND substr(reference_date,1,4)=?)) AND source_type='기업 공시'
                AND provider IN ('DART 감사보고서','DART 정기보고서 재무제표','OpenDART','DART 공시 버전','DART 재무 범위 확인') AND (provider!='DART 감사보고서' OR ?=4) AND published_at<=?
                ORDER BY published_at DESC,external_id DESC,(provider IN ('DART 공시 버전','DART 재무 범위 확인')) ASC,id DESC""", (company_id,reference,quarter,str(year),quarter,cutoff))
            valid=[doc for doc in documents if re.fullmatch(r'\d{14}',doc['external_id'])]
            document=next((doc for doc in valid if doc['scope']==scope),None)
            receipt=document['external_id'] if document else None
            observations=[]
            notes=0
            business=[]
            available_scope=None
            if document:
                if valid and valid[0]['external_id']==receipt:
                    marker=next((d for d in valid if d['scope']==scope and d['external_id']==receipt and d['provider']=='DART 재무 범위 확인'),None)
                    if marker:
                        try:
                            verified=json.loads(conn.execute('SELECT content FROM documents WHERE id=?',(marker['id'],)).fetchone()[0])
                            other='OFS' if scope=='CFS' else 'CFS'
                            if verified.get('available_scope')==other:available_scope=other
                        except (ValueError,TypeError):pass
                observations=rows(conn,"""SELECT f.*,d.published_at FROM facts f JOIN documents d ON d.id=f.document_id
                    WHERE f.company_id=? AND f.fiscal_year=? AND f.quarter=? AND f.scope=? AND f.currency='KRW'
                    AND f.state IN ('확인','산출') AND d.published_at<=? AND d.source_type='기업 공시'
                    AND ((d.external_id=? AND d.scope=? AND d.provider IN ('DART 감사보고서','DART 정기보고서 재무제표','OpenDART')) OR (d.provider='DART 현금흐름표 원문' AND d.external_id=?))""",
                    (company_id,year,quarter,scope,cutoff,receipt,scope,receipt+':cash-flow'))
                notes=conn.execute("""SELECT COUNT(*) FROM notes n JOIN documents d ON n.document_id=d.id
                    WHERE n.scope=? AND d.company_id=? AND d.scope=? AND d.source_type='기업 공시'
                    AND d.published_at<=? AND (d.id=? OR (d.external_id LIKE ? AND d.provider='OpenDART 원문'))""",
                    (scope,company_id,scope,cutoff,document['id'],receipt+':%')).fetchone()[0]
                if include_business and quarter==4 and document['provider']!='DART 감사보고서':
                    saved={row[0] for row in conn.execute("""SELECT external_id FROM documents WHERE company_id=?
                           AND scope=? AND source_type='기업 공시' AND provider='DART 사업보고서' AND published_at<=?
                           AND external_id LIKE ?""",(company_id,scope,cutoff,receipt+':business:%'))}
                    business=[heading+' 미확보' for heading in BUSINESS_HEADINGS
                              if f'{receipt}:business:{heading}' not in saved]
        fin=Financials(observations)
        if not document:
            reason='연결·별도 범위 불일치' if valid else '미수집'
        else:
            reason='선택 공시 버전 수치 미확보' if document['provider']=='DART 공시 버전' else '원문 수치 미확인·추출 점검 필요'
        values={metric:fin.value(metric,year,quarter,'ytd') for metric in (*CORE_METRICS,'net_interest_income','net_fee_income')}
        core=core_requirements(values)
        optional=dict(REQUIRED_METRICS)
        if has_bank_observations(values):optional.pop('capex',None)
        requirements=core|optional
        metrics={metric:'확인' if fin.value(metric,year,quarter,'ytd') is not None else reason for metric in requirements}
        core_gaps=[core[key]+' · '+metrics[key] for key in core if metrics[key]!='확인']
        optional_gaps=[optional[key]+' · '+metrics[key] for key in optional if metrics[key]!='확인']
        core_status='complete' if not core_gaps else ('partial' if any(metrics[k]=='확인' for k in core) else 'unverified')
        # Check the accounting identity, but never alter official values to force it.
        a,l,e=(values[k] for k in ('assets','liabilities','equity'))
        balance_check='unverified' if None in (a,l,e) else ('consistent' if abs(a-l-e)<=max(1,abs(a)*0.00001) else 'review')
        if available_scope and core_status!='unverified':available_scope=None
        gaps=core_gaps+optional_gaps
        if include_notes and not notes:
            gaps.append('재무제표 주석 미확보')
        return {'receipt':receipt,'provider':document['provider'] if document else None,'facts':len(observations),'metrics':metrics,'gaps':gaps+business,
                'core_metrics':{k:metrics[k] for k in core},'core_gaps':core_gaps,'core_status':core_status,
                'optional_gaps':optional_gaps,'balance_check':balance_check,
                'scope_status':'scope_mismatch' if available_scope else None,'available_scope':available_scope,
                'notes':{'status':'extracted'} if notes else None}

    @staticmethod
    def saved_period(company_id, year, quarter, scope, include_notes, include_business, as_of=None):
        coverage=DartClient.period_coverage(company_id,year,quarter,scope,include_notes,include_business,as_of)
        if not coverage['gaps']:
            return coverage|{'status':'reused','message':'공개 기준일 이전의 보관 공시에서 필수 지표를 확인했습니다.'}

    async def sync_audit(self,c,year,scope,as_of=None):
        """Use the audited annual statement when the structured financial API has no rows."""
        title='연결감사보고서' if scope=='CFS' else '감사보고서'
        start=f'{year}0101'
        end=as_of.replace('-','') if as_of else date.today().strftime('%Y%m%d')
        filings=await self.disclosures(c['corp_code'],start,end,'F002' if scope=='CFS' else 'F001') if end>=start else []
        filing,fiscal_month=audit_filing(filings,title,year,end)
        if not filing:
            alternative='감사보고서' if scope=='CFS' else '연결감사보고서'
            if end>=start:
                others=await self.disclosures(c['corp_code'],start,end,'F001' if scope=='CFS' else 'F002')
                if audit_filing(others,alternative,year,end)[0]:
                    return {'status':'scope_mismatch','available_scope':'OFS' if scope=='CFS' else 'CFS','message':f'공개 기준일까지 {alternative}만 확인했습니다.'}
            return {'status':'no_data','message':f'재무 API 자료와 {year}년 {title}를 공개 기준일까지 찾지 못했습니다.'}
        receipt=filing['rcept_no']
        reference=f'{year}-{fiscal_month:02}-{calendar.monthrange(year,fiscal_month)[1]:02}'
        with connection() as conn:
            saved=conn.execute("""SELECT d.id document_id,
                   (SELECT COUNT(*) FROM facts WHERE document_id=d.id AND fiscal_year=?) facts,
                   (SELECT COUNT(*) FROM notes WHERE document_id=d.id AND scope=?) notes
                   FROM documents d WHERE d.company_id=? AND d.external_id=? AND d.scope=?
                   AND d.provider='DART 감사보고서' AND d.reference_date=?
                   AND d.source_type='기업 공시' ORDER BY d.id DESC LIMIT 1""",
                   (year,scope,c['id'],receipt,scope,reference)).fetchone()
        previous=self.saved_period(c['id'],year,4,scope,True,False,as_of) if saved else None
        if previous and previous['receipt']==receipt:
            result=dict(saved)|{'deduplicated':True}
            return {**result,'status':'collected','receipt':receipt,'basis':'audit',
                    'notes':{'documents':[result],'status':'extracted'},
                    'message':'최신 공개 감사보고서 접수번호와 보관 자료가 일치하여 재사용했습니다.'}
        content=await self.viewer_section(receipt,'연결재무제표' if scope=='CFS' else '재무제표')
        _,facts=await asyncio.to_thread(audit_statements,content,year,scope,fiscal_month)
        facts,invalid=validated_facts(facts)
        if not any(fact['fiscal_year']==year for fact in facts):
            raise DartError(f'{year}년 {title} 원문을 찾았으나 재무제표 기간·단위 또는 금액 열을 확인하지 못했습니다.')
        day=receipt[:8]
        bundle=BundleIn(document={'company_id':c['id'],'provider':'DART 감사보고서','title':filing['report_nm'],
            'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt,
            'source_type':'기업 공시','reference_date':reference,'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}',
            'scope':scope,'content':content},facts=facts,parse_notes=True)
        result=await save_document(bundle)
        return {**result,'status':'collected','receipt':receipt,'basis':'audit','fiscal_end':reference,
                'notes':{'documents':[result],'status':'extracted'},'message':f'{title} 원문에서 재무제표와 주석을 수집했습니다.'}

    async def document(self,company_id,receipt,scope,prefer_viewer=False):
        c=company(company_id)
        if not c['corp_code']: raise DartError('기업 고유번호 확인 필요')
        if prefer_viewer:
            with connection() as conn:
                saved=conn.execute("""SELECT d.id document_id,COUNT(n.id) notes
                       FROM documents d JOIN notes n ON n.document_id=d.id AND n.scope=d.scope
                       WHERE d.company_id=? AND d.external_id=? AND d.scope=?
                       AND d.provider='OpenDART 원문' AND d.source_type='기업 공시'
                       GROUP BY d.id ORDER BY d.id DESC LIMIT 1""",
                       (company_id,receipt+':viewer-notes',scope)).fetchone()
            if saved:
                return {'documents':[dict(saved)|{'deduplicated':True}],'status':'extracted',
                        'note':'동일 접수번호와 범위의 보관 주석을 재사용했습니다.'}
        # Verify that the receipt belongs to the selected legal entity.
        day=receipt[:8]
        filings=await self.disclosures(c['corp_code'],day,day)
        filing=next((x for x in filings if x['rcept_no']==receipt),None)
        if not filing: raise DartError('접수번호와 기업 일치 확인 실패')
        published=f'{day[:4]}-{day[4:6]}-{day[6:8]}'
        if prefer_viewer:
            heading='연결재무제표주석' if scope=='CFS' else '재무제표주석'
            try:
                content=await self.viewer_section(receipt,heading)
                bundle=BundleIn(document={'company_id':company_id,'provider':'OpenDART 원문','title':filing['report_nm']+' '+heading,
                    'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt+':viewer-notes',
                    'source_type':'기업 공시','reference_date':published,'published_at':published,'scope':scope,'content':content},parse_notes=True)
                result=await save_document(bundle)
                if result['notes']:
                    return {'documents':[result],'status':'extracted','note':'DART 뷰어의 선택 범위 주석 절을 수집했습니다.'}
            except (DartError,ValueError):
                # Some filings have no standalone notes node. Keep the ZIP path.
                pass
        data=await self.request('document.xml',{'rcept_no':receipt},binary=True)
        if not isinstance(data,bytes):raise DartError('공시 원문 ZIP 없음')
        entries=safe_zip_entries(data)
        accepted=[]
        for name,body in entries:
            if not name.lower().endswith(('.xml','.html','.htm')):continue
            try:content=body.decode('utf-8')
            except UnicodeDecodeError:content=body.decode('euc-kr',errors='replace')
            result=await save_document(BundleIn(document={'company_id':company_id,'provider':'OpenDART 원문','title':filing['report_nm']+' '+name,
             'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}', 'external_id':receipt+':'+name,
             'source_type':'기업 공시','reference_date':f'{day[:4]}-{day[4:6]}-{day[6:8]}',
             'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','scope':scope,'content':content},parse_notes=True))
            accepted.append(result)
        return {'documents':accepted,'status':'extracted','note':'주석 범위와 수치·병합표는 사용자 검토 필요'}
