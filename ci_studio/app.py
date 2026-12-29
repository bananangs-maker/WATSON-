import asyncio,sqlite3,logging,base64,hashlib,hmac,io,json,os,re,secrets,time,uuid
from contextlib import asynccontextmanager
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import urlsplit
from typing import Literal
from fastapi import FastAPI,HTTPException,Request,Query,BackgroundTasks
from fastapi.responses import JSONResponse,FileResponse,Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from . import db,store,reports,note_analysis,filing_analysis,report_evidence,workspace_backup,benchmark,turso,job_progress
from .models import StrictModel,CompanyIn,BundleIn,SyncIn,StressIn,timestamp
from .dart import DartClient,DartError,DartUnavailable,daily_limits
from .risk import evaluate,DEFAULT,VERSION as RISK_VERSION,backtest,GRADE_ORDER,config_with_defaults,validate_config
from .exports import export_report,MIMES,safe_cell
from .seed import seed

STATIC=Path(__file__).parent/'static'
SECRET=os.getenv('CI_APP_SECRET') or secrets.token_hex(32)
LOGIN_ATTEMPTS={}
SERVER_GENERATION=uuid.uuid4().hex
KST=timezone(timedelta(hours=9))


def require_auth():return os.getenv('CI_REQUIRE_AUTH','false').lower()=='true'


def valid_session(token):
    try:
        exp,sig=token.split('.')
        return int(exp)>time.time() and hmac.compare_digest(sig,hmac.new(SECRET.encode(),exp.encode(),hashlib.sha256).hexdigest())
    except (ValueError,AttributeError):return False


@asynccontextmanager
async def lifespan(app):
    if require_auth() and not os.getenv('CI_APP_PASSWORD'):raise RuntimeError('CI_APP_PASSWORD is required')
    if require_auth() and not os.getenv('CI_APP_SECRET'):raise RuntimeError('CI_APP_SECRET is required')
    storage = app.state.storage = turso.Checkpoints()
    await asyncio.to_thread(storage.start)
    db.init();db.recover_interrupted_jobs();seed()
    checkpoints = asyncio.create_task(storage.run()) if storage.state['mode'] == 'active' else None
    task=None;market_probe=None;detail_probe=None;production_probe=None;ownership_probe=None;debt_probe=None;collection_probe=None;cohort_probe=None
    if os.getenv('RENDER')=='true' and os.getenv('CI_ENABLE_STARTUP_PROBES','false').lower()=='true':
        from .external_data import probe_market_services
        from .v2_routes import probe_detail_services, probe_production_services, probe_ownership_services, probe_debt_services, probe_collection_regression
        async def sequential_probes():
            for probe in (probe_market_services,probe_detail_services,probe_production_services,probe_ownership_services,probe_debt_services,probe_collection_regression):
                try:await probe()
                except Exception as exc:logging.getLogger(__name__).warning('Diagnostic probe failed: %s',type(exc).__name__)
        market_probe=asyncio.create_task(sequential_probes())
    if os.getenv('RENDER')=='true':
        async def diagnostic_cohort():
            from .cohort_audit import startup_summary,verify_basic_regression,verify_recovery_window,verify_generic_cohort
            try:
                await asyncio.sleep(2)
                await asyncio.to_thread(startup_summary)
                await verify_basic_regression()
                await verify_recovery_window()
                await verify_generic_cohort()
            except Exception as exc:
                logging.getLogger('uvicorn.error').warning('ARGOS cohort diagnostic unavailable: %s',type(exc).__name__)
        cohort_probe=asyncio.create_task(diagnostic_cohort())
    if os.getenv('CI_POLL_ENABLED','false').lower()=='true':
        from .scheduler import polling_loop
        task=asyncio.create_task(polling_loop())
    try:yield
    finally:
        for background in (checkpoints,task,market_probe,detail_probe,production_probe,ownership_probe,debt_probe,collection_probe,cohort_probe):
            if background:
                background.cancel()
                try:await background
                except asyncio.CancelledError:pass
        if checkpoints:
            await asyncio.to_thread(storage.sync)
        await asyncio.to_thread(storage.close)


app=FastAPI(title='ARGUS API',version='0.1.0',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
from .v2_routes import router as v2_router
app.include_router(v2_router)


@app.middleware('http')
async def protection(request:Request,call_next):
    path=request.url.path
    if request.headers.get('content-length','').isdigit() and int(request.headers['content-length'])>8_000_000:
        return JSONResponse({'detail':'요청 본문 8MB 한도'},status_code=413)
    if path.startswith('/api/') and path not in ('/api/auth/status','/api/auth/login') and require_auth():
        if not valid_session(request.cookies.get('ci_session')):return JSONResponse({'detail':'로그인이 필요합니다.'},status_code=401)
    if request.method in ('POST','PUT','PATCH','DELETE') and path.startswith('/api/'):
        origin=request.headers.get('origin')
        if origin and urlsplit(origin).netloc!=request.headers.get('host'):
            return JSONResponse({'detail':'다른 사이트의 변경 요청은 허용하지 않습니다.'},status_code=403)
        content_type='application/octet-stream' if path=='/api/workspace/restore' else 'application/json'
        if request.headers.get('content-type','').split(';',1)[0].strip()!=content_type:
            return JSONResponse({'detail':'요청 형식이 올바르지 않습니다.'},status_code=415)
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='same-origin'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    response.headers['Cache-Control']='no-store' if path.startswith('/api/') else 'no-cache'
    if path.startswith('/api/'):response.headers['X-ARGUS-Generation']=SERVER_GENERATION
    return response


@app.exception_handler(store.CompanyNotFound)
async def company_not_found(request,exc):return JSONResponse({'detail':str(exc),'code':'company_not_found'},status_code=422)


@app.exception_handler(ValueError)
async def value_error(request,exc):return JSONResponse({'detail':str(exc)},status_code=422)


@app.exception_handler(sqlite3.OperationalError)
async def database_error(request,exc):
    if 'locked' in str(exc).lower() or 'busy' in str(exc).lower():
        logging.getLogger(__name__).warning('ARGUS database busy: %s',request.url.path)
        return JSONResponse({'detail':'다른 자료를 저장 중입니다. 잠시 후 다시 확인하십시오.','code':'database_busy'},status_code=503,headers={'Retry-After':'2'})
    logging.getLogger(__name__).error('ARGUS database operation failed: %s',type(exc).__name__)
    return JSONResponse({'detail':'저장소 처리 오류. 다시 확인하십시오.','code':'database_error'},status_code=500)


@app.exception_handler(DartError)
async def dart_error(request,exc):return JSONResponse({'detail':str(exc),'status':'integration_pending_or_failed'},status_code=409)


@app.get('/healthz')
def health():
    with db.connection() as conn:conn.execute('SELECT 1').fetchone()
    return {'status':'ok','version':'0.1.0'}


@app.get('/api/auth/status')
def auth_status(request:Request):return {'required':require_auth(),'authenticated':not require_auth() or valid_session(request.cookies.get('ci_session'))}


class Login(StrictModel):
    password:str=Field(max_length=256)


@app.post('/api/auth/login')
def login(payload:Login,request:Request):
    ip=request.client.host if request.client else 'unknown';now=time.time()
    attempts=[t for t in LOGIN_ATTEMPTS.get(ip,[]) if now-t<60]
    if len(attempts)>=5:raise HTTPException(429,'잠시 후 다시 시도하십시오.')
    attempts.append(now);LOGIN_ATTEMPTS[ip]=attempts
    if not require_auth() or hmac.compare_digest(payload.password.encode('utf-8'),os.getenv('CI_APP_PASSWORD','').encode('utf-8')):
        exp=str(int(now)+8*3600);token=exp+'.'+hmac.new(SECRET.encode(),exp.encode(),hashlib.sha256).hexdigest()
        res=JSONResponse({'status':'ok'});res.set_cookie('ci_session',token,max_age=8*3600,httponly=True,secure=os.getenv('CI_COOKIE_SECURE','false').lower()=='true',samesite='strict')
        LOGIN_ATTEMPTS.pop(ip,None);return res
    raise HTTPException(401,'비밀번호를 확인하십시오.')


@app.post('/api/auth/logout')
def logout():
    res=JSONResponse({'status':'ok'});res.delete_cookie('ci_session');return res


@app.get('/api/companies')
def companies(q:str='',demo:bool=False,watched:bool=True):
    with db.connection() as conn:
        return db.rows(conn,"SELECT * FROM companies WHERE demo=? AND name LIKE ? AND (?=0 OR watched=1) ORDER BY watched DESC,name LIMIT 100",(int(demo),'%'+q+'%',int(watched)))


@app.post('/api/companies')
def add_company(payload:CompanyIn):
    with db.connection() as conn:
        old=conn.execute('SELECT * FROM companies WHERE name=?',(payload.name.strip(),)).fetchone()
        if old:return dict(old)
        cid='custom-'+uuid.uuid4().hex[:12]
        conn.execute('INSERT INTO companies(id,name,industry) VALUES(?,?,?)',(cid,payload.name.strip(),payload.industry))
    return store.company(cid)


@app.get('/api/companies/search')
def search_companies(tasks:BackgroundTasks,q:str=Query(min_length=1,max_length=100)):
    term=q.strip()
    if not term:raise ValueError('기업명 또는 종목코드를 입력하십시오.')
    def queue_catalog():
        if not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):raise DartError('실행 서버에 DART_API_KEY가 없습니다. Render에서 저장 후 재배포하십시오.')
        with db.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            old=conn.execute("SELECT id,started_at FROM jobs WHERE operation='OpenDART 기업 목록' AND status='running'").fetchone()
            job_id=old['id'] if old else conn.execute('INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)',
                (db.now(),'OpenDART 기업 목록','running',json.dumps({'phase':'공식 기업 목록 다운로드 중','results':[]}))).lastrowid
        if not old:tasks.add_task(catalog_job,job_id)
        with db.connection() as conn:
            started=conn.execute('SELECT started_at FROM jobs WHERE id=?',(job_id,)).fetchone()['started_at']
        return {'status':'indexing','job_id':job_id,'operation':'OpenDART 기업 목록','started_at':started,'results':[],'source':'OpenDART 공식 기업 고유번호 목록'}
    escaped=term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
    with db.connection() as conn:
        found=db.rows(conn,"""SELECT * FROM companies WHERE demo=0 AND corp_code IS NOT NULL
            AND (name LIKE ? ESCAPE '\\' OR stock_code=? OR corp_code=?)
            ORDER BY CASE WHEN name=? OR stock_code=? THEN 0 WHEN name LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END,
            CASE WHEN stock_code<>'' THEN 0 ELSE 1 END,name LIMIT 50""",
            ('%'+escaped+'%',term,term,term,term,escaped+'%'))
    if not found:
        synced=db.setting('dart_catalog_synced_at')
        if not synced:return queue_catalog()
        try:stale=datetime.now(timezone.utc)-datetime.fromisoformat(synced)>timedelta(hours=24)
        except (TypeError,ValueError):stale=True
        if stale and (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return queue_catalog()
    synced_at=db.setting('dart_catalog_synced_at')
    return {'results':found,'catalog_complete':bool(synced_at),'catalog_synced_at':synced_at,'source':'OpenDART 공식 기업 고유번호 목록'}


async def catalog_job(job_id):
    with job_progress.track(job_id):
        job_progress.step('catalog','OpenDART 기업 목록 갱신 여부 확인 중')
        await _catalog_job(job_id)

async def _catalog_job(job_id):
    try:
        result=await asyncio.wait_for(DartClient().ensure_catalog(refresh_stale=True),timeout=180);status='completed'
    except asyncio.CancelledError:
        await db.finish_job_reliably(job_id,'interrupted',{'reason':'기업 목록 수집이 중단되었습니다. 다시 검색하십시오.'})
        raise
    except Exception as e:
        result={'reason':str(e) if isinstance(e,(DartError,ValueError)) else '기업 목록 처리 오류. 다시 시도하십시오.'};status='failed'
    await db.finish_job_reliably(job_id,status,result)


@app.get('/api/data-status')
def data_status(company_id:str|None=None):
    with db.connection() as conn:
        catalog=conn.execute('SELECT COUNT(*) FROM companies WHERE corp_code IS NOT NULL AND demo=0').fetchone()[0]
        selected=None
        if company_id:
            c=store.company(company_id)
            sources=db.rows(conn,"""SELECT d.provider,COUNT(DISTINCT d.id) documents,COUNT(f.id) facts,MAX(d.collected_at) collected_at
                FROM documents d LEFT JOIN facts f ON f.document_id=d.id WHERE d.company_id=? GROUP BY d.provider""",(company_id,))
            periods=db.rows(conn,"""SELECT DISTINCT f.fiscal_year year,f.quarter,f.scope FROM facts f
                JOIN documents d ON d.id=f.document_id WHERE f.company_id=? AND d.provider IN ('OpenDART','DART 감사보고서') ORDER BY f.fiscal_year,f.quarter""",(company_id,))
            official_providers={'OpenDART','DART 감사보고서'}
            live=sum(s['facts'] for s in sources if s['provider'] in official_providers)
            sample=sum(s['facts'] for s in sources if s['provider'] not in official_providers)
            selected={'company_id':company_id,'name':c['name'],'corp_code':c['corp_code'],
                'mode':'demo' if c['demo'] else 'live' if live else 'reference_only' if sample else 'empty',
                'live_facts':live,'other_facts':sample,'sources':sources,'periods':periods}
    return {'key_configured':bool(os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')),
        'verified_at':db.setting('dart_verified_at'),'catalog_count':catalog,'catalog_synced_at':db.setting('dart_catalog_synced_at'),
        'selected':selected,'ai_connected':False}


@app.post('/api/dart/check')
async def check_dart():return await DartClient().check()


@app.post('/api/companies/{cid}/watch')
def watch(cid:str,payload:dict):
    store.company(cid)
    with db.connection() as conn:conn.execute('UPDATE companies SET watched=? WHERE id=?',(int(bool(payload.get('watched',True))),cid))
    return {'status':'updated'}


@app.post('/api/companies/{cid}/restore')
async def restore_company(cid:str):
    # Recover only an existing real company or an exact official DART identity.
    # Do not recreate arbitrary names, private records, or financial facts.
    try:c=await asyncio.to_thread(store.company,cid)
    except store.CompanyNotFound:
        match=re.fullmatch(r'dart-(\d{8})',cid)
        if not match:raise
        code=match.group(1)
        await DartClient().ensure_catalog()
        def lookup():
            with db.connection() as conn:
                return conn.execute("SELECT * FROM companies WHERE corp_code=? AND demo=0",(code,)).fetchone()
        row=await asyncio.to_thread(lookup)
        if row is None:raise store.CompanyNotFound('공식 기업 목록에서 해당 고유번호를 확인하지 못했습니다.')
        c=dict(row)
    if c['demo']:raise ValueError('실제 기업만 복구할 수 있습니다.')
    def watch_if_needed():
        if not c['watched']:
            with db.connection() as conn:conn.execute('UPDATE companies SET watched=1 WHERE id=? AND watched=0',(c['id'],))
        return store.company(c['id']) if not c['watched'] else c
    return {'company':await asyncio.to_thread(watch_if_needed),'generation':SERVER_GENERATION}


@app.get('/api/company/{cid}')
def get_company(cid:str):return store.company(cid)


@app.put('/api/company/{cid}/profile')
def update_profile(cid:str,payload:dict):
    store.company(cid)
    with db.connection() as conn:conn.execute('UPDATE companies SET profile=? WHERE id=?',(json.dumps(payload,ensure_ascii=False),cid))
    return {'status':'saved','note':'사용자 입력 프로필이며 공식 사실로 자동 등록되지 않습니다.'}


def context_company(cid,demo):
    c=store.company(cid)
    if bool(c['demo'])!=demo:raise ValueError('실제/가상 자료 모드가 일치하지 않습니다.')
    return c


@app.get('/api/financials/{cid}')
def financial_report(cid:str,as_of:str='2026-12-14',year:int=2025,quarter:int=4,period:Literal['annual','quarter','ttm','ytd']='annual',scope:Literal['CFS','OFS']='CFS',exclude_news:bool=True,demo:bool=False,include_facts:bool=True):
    context_company(cid,demo)
    if not 1990<=year<=2100 or quarter not in (1,2,3,4):raise ValueError('연도/분기 범위 확인 필요')
    if period=='annual':quarter=4
    fin=store.financials(cid,as_of,scope,exclude_news,demo)
    out=fin.report(year,quarter,period)
    out['series']=fin.series(year,quarter,period,5 if period=='annual' else 8)
    if include_facts:out['facts']=store.facts(cid,as_of,scope,exclude_news,demo)
    out['scope']=scope;out['demo']=demo;out['as_of']=as_of
    return out


@app.get('/api/filing-analysis/{cid}')
def filing_summary(cid:str,as_of:str='2026-12-15',year:int=Query(default=2025,ge=1990,le=2100),
        quarter:int=Query(default=4,ge=1,le=4),period:Literal['annual','quarter','ttm','ytd']='annual',
        scope:Literal['CFS','OFS']='CFS',demo:bool=False,start_year:int|None=None):
    context_company(cid,demo)
    data=filing_analysis.build(cid,as_of,year,quarter,period,scope,demo,start_year)
    perf=data.get('performance') or {}
    if not demo and period=='annual' and quarter==4 and not perf.get('bank') and any(r['year']==year and r.get('calendar_verified') for r in data.get('benchmark_series',[])):
        # Market data changes independently of the filing cache. Overlay read-only
        # at response time, without mutating the cached financial result.
        end=f'{year}-12-31'
        if end<=as_of[:10]:
            from .performance import valid
            from datetime import date
            w=db.setting(f'v2-wacc-market:{cid}:{end}',{})
            q=db.setting('v2_quotes:'+cid,{}).get(end,{})
            if w.get('points'):
                q=next((r for r in w['points'] if r['month']==f'{year}12'),q)
            inputs=dict((perf.get('advanced') or {}).get('wacc_inputs',{}))
            try:
                if valid(q.get('market_cap')) and q['market_cap']>0 and 0<=(date.fromisoformat(end)-date.fromisoformat(q['date'])).days<=7:
                    inputs['equity']={'value':q['market_cap']/1e8,'date':q['date'],'provider':q.get('provider')}
            except (ValueError,KeyError,TypeError):pass
            for k in ('rf','beta'):
                if valid(w.get(k)):
                    inputs[k]={'value':w[k],'source':w.get('rf_source') if k=='rf' else {'months':len(w.get('points',[]))-1,'end':end}}
            data={**data,'performance':{**perf,'advanced':{**(perf.get('advanced') or {}),'wacc_inputs':inputs,
                 'market_status':{k:w.get(k) for k in ('errors','limitation','market_price_cagr','collected_at','end','rf_source')}}}}
    return data


@app.get('/api/validation/cohort')
def cohort_validation(as_of:str):
    from datetime import date
    from . import cohort_audit
    cutoff=date.fromisoformat(as_of).isoformat()
    with db.connection() as conn:
        conn.execute('PRAGMA query_only=ON')
        return cohort_audit.run(conn,cutoff)


@app.get('/api/operating-analysis/{cid}')
def operating_analysis(cid:str,as_of:str='2026-12-15',year:int=Query(default=2025,ge=1990,le=2100),
        scope:Literal['CFS','OFS']='CFS',demo:bool=False):
    context_company(cid,demo)
    result=filing_analysis.build(cid,as_of,year,scope=scope,demo=demo,start_year=year)
    references={ref for period in result['operations']
                for point in [*period['rd'].values(),*period['production']]
                for ref in point['evidence_ids']}
    return {key:result[key] for key in ('year','scope','operations','rd_labels')} | {
        'evidence':{key:result['evidence'][key] for key in references}}


class BenchmarkRequest(StrictModel):
    company_ids:list[str]=Field(min_length=2,max_length=5)
    start_year:int=Field(ge=2015,le=2100)
    end_year:int=Field(ge=2015,le=2100)
    as_of:str
    scope:Literal['CFS','OFS']='CFS'
    demo:bool=False


@app.post('/api/benchmark')
def annual_benchmark(payload:BenchmarkRequest):
    if not 0<=payload.end_year-payload.start_year<=9:
        raise ValueError('비교 기간은 1~10개년이어야 합니다.')
    if len(set(payload.company_ids))!=len(payload.company_ids):
        raise ValueError('비교 기업은 중복 없이 선택하십시오.')
    for cid in payload.company_ids:
        context_company(cid,payload.demo)
    analyses=[filing_analysis.build(cid,payload.as_of,payload.end_year,scope=payload.scope,
                                   demo=payload.demo,start_year=payload.start_year) for cid in payload.company_ids]
    return benchmark.compare(analyses)


def dataset_rows(cid,as_of,scope,demo):
    docs=store.documents(cid,as_of,True,demo);ids=[d['id'] for d in docs if d['scope']==scope and d['source_type'] in ('기업 공시','공공기관 공식 데이터')]
    if not ids:return []
    with db.connection() as conn:
        datasets=db.rows(conn,f"SELECT * FROM note_datasets WHERE company_id=? AND document_id IN ({','.join('?' for _ in ids)}) ORDER BY id",[cid]+ids)
    return [json.loads(x['data']) for x in datasets]


def risk_result(cid,as_of,year,quarter,scope,demo,with_review=False):
    context_company(cid,demo)
    fin=store.financials(cid,as_of,scope,True,demo,True)
    recs=store.records(cid,as_of,True,demo,scope)
    recs.extend(store.additional_credit_records(cid,as_of,demo,scope))
    recs.sort(key=lambda row:(row['published_at'],row['id']))
    datasets=dataset_rows(cid,as_of,scope,demo)
    recs+=note_analysis.risk_signals(datasets,fin,year,quarter)
    analysis=filing_analysis.build(cid,as_of,year,quarter,'annual' if quarter==4 else 'ytd',scope,demo,start_year=year)
    result=evaluate(fin,year,quarter,recs,db.setting('risk_config',DEFAULT),analysis=analysis)
    if not demo:
        from .debt_intelligence import build as debt_build
        # Debt intelligence is independent from the selected CFS/OFS score.
        # Preserve confirmed-event priority and avoid modifying calibrated scores.
        try:
            debt=debt_build(cid,as_of[:10],False,replay=False,include_notes=False)
            result['debt_intelligence']={k:debt[k] for k in ('grade','signals','bands','coverage','cash','immediate')}
            result['debt_intelligence']['dynamic']=debt['dynamic']['summary']
            new_rules=[]
            for s in debt['signals']:
                if s['code'] in ('D00','D01'):continue  # already covered by confirmed credit events
                new_rules.append({'code':'DEBT-'+s['code'],'group':'debt','title':s['title'],'evaluable':True,'triggered':True,
                     'severity':95 if s['level']=='심각' else 70 if s['level']=='경계' else 45,'level':s['level'],
                     'observed':s['title'],'criterion':'발행회사 별도 재무와 공개 사채 계약·수시공시 대조','source_ids':s['source_ids'],'origin':'debt_intelligence'})
            result['rules']+=new_rules
            result['signals']+=new_rules
            result['urgent_codes']+= [s['code'] for s in new_rules if s['level']=='심각']
            if new_rules:
                result['fingerprint']=hashlib.sha256(json.dumps([result['fingerprint'],new_rules],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            severe=[s for s in debt['signals'] if s['level']=='심각']
            if severe and not result['event_state'] and result['headline']['kind']=='grade':
                result['headline']={'label':'채무상환 위험 긴급 검토','kind':'urgent','document_id':next(iter(severe[0]['source_ids']),None)}
        except (ValueError,TypeError):pass
    # A single display grade preserves the independently calibrated financial score.
    underlying={'정상':'안정','관심':'주의','주의':'경계','경계':'위험','심각':'심각','평가 유보':'미판정'}
    debt_mapping={'탐지 신호 없음':'안정','주의':'주의','경계':'위험','심각':'심각','사건 확인':'심각','미판정':'미판정'}
    grades=[underlying.get(result['grade'],'미판정'),debt_mapping.get(result.get('debt_intelligence',{}).get('grade'),'미판정')]
    order=['미판정','안정','주의','경계','위험','심각']
    result['integrated_grade']='심각' if result.get('event_state') else max(grades,key=order.index)
    if '미판정' in grades and result['integrated_grade']=='안정':result['integrated_grade']='미판정'
    if with_review:
        result['deep_analysis']=analysis.get('deep_analysis')
        result['note_review']=[f for f in analysis['findings'] if f['tone']=='negative' and f['topic']!='financial']
    return result


@app.get('/api/risk/{cid}')
def risk_report(cid:str,as_of:str='2026-12-14',year:int=2025,quarter:int=4,scope:Literal['CFS','OFS']='CFS',demo:bool=False):
    return risk_result(cid,as_of,year,quarter,scope,demo,with_review=True)


class RiskRun(StrictModel):
    as_of:str='2026-12-14'
    year:int=Field(default=2025,ge=1990,le=2100)
    quarter:int=Field(default=4,ge=1,le=4)
    scope:Literal['CFS','OFS']='CFS'
    demo:bool=False


class CreditSync(StrictModel):
    as_of:date
    scope:Literal['CFS','OFS']='CFS'
    sync_financials:bool=False


@app.post('/api/risk/{cid}/disclosures')
async def sync_credit_disclosures(cid:str,payload:CreditSync):
    context_company(cid,False)
    if payload.as_of>datetime.now(KST).date():raise ValueError('공개 기준일은 오늘까지 선택하십시오.')
    # Issuer-level events apply to both financial statement views.
    client=DartClient()
    result=await client.credit_disclosures(cid,'OFS',payload.as_of)
    latest=result['latest_period']
    if payload.sync_financials and not payload.as_of>datetime.now(KST).date():
        from .debt_intelligence import collect as collect_debt
        try:
            debt=await collect_debt(cid,payload.as_of)
            result['gaps']+=debt['errors']
        except (DartError,ValueError):
            result['gaps'].append('채무조건 추가 수집 미확인')
    if payload.sync_financials and latest:
        try:
            financial=await client.sync(cid,latest['year'],latest['quarter'],payload.scope,as_of=result['as_of'])
            receipt=financial.get('receipt')
            if receipt and not financial.get('notes'):
                await client.document(cid,receipt,payload.scope,prefer_viewer=True)
            if financial['status']!='collected':
                result['gaps'].append(financial.get('message','선택 재무 범위의 최신 자료 미확보'))
        except (DartError,ValueError) as error:
            result['gaps'].append(str(error))
    fin=store.financials(cid,result['as_of'],payload.scope,True,False,True)
    if fin.facts:
        year,quarter=max((f['fiscal_year'],f['quarter']) for f in fin.facts)
        result['evaluated_period']={'year':year,'quarter':quarter}
        from asyncio import to_thread
        latest_run=RiskRun(as_of=result['as_of'],year=year,quarter=quarter,scope=payload.scope)
        result['monitor']=await to_thread(monitor,cid,latest_run)
    else:
        current=payload.as_of
        from asyncio import to_thread
        result['monitor']=await to_thread(monitor,cid,RiskRun(as_of=result['as_of'],year=current.year,
            quarter=(current.month+2)//3,scope=payload.scope))
    return result


@app.post('/api/risk/{cid}/monitor')
def monitor(cid:str,payload:RiskRun):
    r=risk_result(cid,payload.as_of,payload.year,payload.quarter,payload.scope,payload.demo)
    ctx=f"{payload.scope}:{r['version']}"
    context=json.dumps(payload.model_dump(),sort_keys=True)
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        previous=conn.execute("SELECT result FROM risk_runs WHERE company_id=? AND json_extract(context,'$.scope')=? AND as_of<=? ORDER BY as_of DESC,id DESC LIMIT 1",
                              (cid,payload.scope,payload.as_of)).fetchone()
        old=json.loads(previous[0]) if previous else None
        conn.execute('INSERT OR IGNORE INTO risk_runs(company_id,evaluated_at,as_of,context,fingerprint,result) VALUES(?,?,?,?,?,?)',(cid,db.now(),payload.as_of,context,r['fingerprint'],json.dumps(r,ensure_ascii=False)))
        prior_codes={(s['code'],s.get('level')) for s in old['signals']} if old else set()
        new_codes={(s['code'],s.get('level')) for s in r['signals']}
        changed=(bool(new_codes or r['event_state'] or r['grade']!='평가 유보') if old is None else
                 old['grade']!=r['grade'] or old.get('event_state')!=r['event_state'] or prior_codes!=new_codes)
        if changed:
            change_titles=[s['title']+(f" ({s['level']})" if s.get('level') else '') for s in r['signals']]
            if r['event_state']:
                change_titles.insert(0,r.get('headline',{}).get('label') or r['event_state'].get('title') or '신용사건 공시 확인')
            cur=conn.execute('INSERT OR IGNORE INTO alerts(company_id,context,fingerprint,created_at,previous_grade,grade,reason) VALUES(?,?,?,?,?,?,?)',
                (cid,ctx,r['fingerprint'],db.now(),old['grade'] if old else None,r['grade'],json.dumps(change_titles,ensure_ascii=False)))
            changed=cur.rowcount==1
    return {'risk':r,'state':'변경 알림 기록' if changed else '기존 위험 지속 / 중복 알림 없음'}


@app.get('/api/alerts')
def alerts(demo:bool=False,company_id:str|None=None,scope:Literal['CFS','OFS']|None=None):
    sql='SELECT a.*,c.name FROM alerts a JOIN companies c ON c.id=a.company_id WHERE c.demo=?'
    params=[int(demo)]
    if company_id:
        sql+=' AND a.company_id=?'
        params.append(company_id)
    if scope:
        sql+=' AND a.context LIKE ?'
        params.append(scope+':%')
    with db.connection() as conn:return db.rows(conn,sql+' ORDER BY a.id DESC LIMIT 100',params)


@app.get('/api/risk/{cid}/history')
def risk_history(cid:str,as_of:str='2026-12-14',scope:Literal['CFS','OFS']='CFS',demo:bool=False):
    context_company(cid,demo)
    from .credit_events import confirmed
    docs=store.documents(cid,as_of,True,demo);timeline=[];first={}
    credit=confirmed(store.records(cid,as_of,True,demo,scope)+store.additional_credit_records(cid,as_of,demo,scope))
    credit_days={event['published_at'] for event in credit}
    for cutoff in sorted(set(d['published_at'] for d in docs))[-24:]:
        fin=store.financials(cid,cutoff,scope,True,demo,True)
        if not fin.facts and cutoff not in credit_days:
            continue
        anchor=datetime.fromisoformat(cutoff)
        y,q=max(((f['fiscal_year'],f['quarter']) for f in fin.facts),default=(anchor.year,(anchor.month+2)//3))
        r=risk_result(cid,cutoff,y,q,scope,demo)
        for signal in r['signals']:first.setdefault(signal['code'],cutoff)
        timeline.append({'as_of':cutoff,'year':y if fin.facts else None,'quarter':q if fin.facts else None,
           'grade':r['grade'],'headline':r['headline'],'coverage':r['coverage'],
           'signals':[{**s,'first_observed':first[s['code']]} for s in r['signals']]})
    return {'timeline':timeline,'limitation':'보존된 공시 버전의 최근 24개 공개 시점. 정정 전 원본 미수집 구간은 복원 불가.'}


@app.post('/api/risk/{cid}/stress')
def stress_test(cid:str,payload:StressIn,as_of:str='2026-12-14',year:int=2025,quarter:int=4,scope:Literal['CFS','OFS']='CFS',demo:bool=False):
    from .risk import stress
    context_company(cid,demo)
    fin=store.financials(cid,as_of,scope,True,demo,True)
    maturity=[x['payload'] for x in store.records(cid,as_of,True,demo,scope) if x['category']=='maturity' and x['state']=='확인' and x['source_type'] in ('기업 공시','공공기관 공식 데이터') and x['payload'].get('as_of')==f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}']
    return stress(fin.report(year,quarter,'ttm')['values'],maturity,payload.model_dump())


@app.post('/api/backtest')
def test_backtest(payload:dict):return backtest(payload.get('samples',[]))


class ReplaySample(StrictModel):
    company_id:str
    as_of:date
    followup_until:date
    confirmed_no_event:bool=False


class ReplayRequest(StrictModel):
    samples:list[ReplaySample]=Field(min_length=1,max_length=20)
    scope:Literal['CFS','OFS']='CFS'


@app.post('/api/backtest/replay')
def replay_risk_history(payload:ReplayRequest):
    samples=[];excluded=[];seen=set()
    for sample in payload.samples:
        cid=sample.company_id
        context_company(cid,False)
        cutoff=sample.as_of.isoformat()
        followup=sample.followup_until.isoformat()
        identity=(cid,cutoff)
        if identity in seen:raise ValueError('동일 기업·기준일 중복 표본')
        if sample.followup_until<sample.as_of or sample.followup_until>datetime.now(KST).date():
            raise ValueError('기준일 이후의 실제 추적종료일을 입력하십시오.')
        seen.add(identity)
        fin=store.financials(cid,cutoff,payload.scope,True,False,True)
        base={'company_id':cid,'as_of':cutoff,'followup_until':followup}
        if not fin.facts:
            excluded.append(base|{'excluded':'평가 기준일까지 공식 재무 수치 미확보'})
            continue
        permitted=[r for r in store.records(cid,followup,True,False)
                   if (r['scope']==payload.scope or r['provider'] in ('DART 신용사건 원문','DART 공시 목록'))
                   and r['category']=='event' and r['state']=='확인'
                   and r['source_type'] in ('기업 공시','공공기관 공식 데이터')
                   and r['payload'].get('event_type') in ('default','rehabilitation','bankruptcy')]
        events=[]
        for record in permitted:
            try:event=date.fromisoformat(record['payload'].get('occurred_at',''))
            except (TypeError,ValueError):continue
            if event<=sample.followup_until:events.append((event,record['document_id']))
        if any(event<=sample.as_of for event,_ in events):
            excluded.append(base|{'excluded':'기준일 전에 해당 사건이 이미 발생함'})
            continue
        matched=sorted((event,doc) for event,doc in events if (event-sample.as_of).days<=365)
        if not matched and not sample.confirmed_no_event:
            excluded.append(base|{'excluded':'365일 사건 미발생 검토 확인 없음'})
            continue
        y,q=max((f['fiscal_year'],f['quarter']) for f in fin.facts)
        calculated=risk_result(cid,cutoff,y,q,payload.scope,False)
        samples.append(base|{'grade':calculated['grade'],'year':y,'quarter':q,
                             'coverage':calculated['coverage'],
                             'signal_codes':[row['code'] for row in calculated['signals']],
                             'note_signal_codes':[row['code'] for row in calculated['signals'] if row.get('origin')=='note'],
                             'note_evaluated':any(row['evaluable'] for row in calculated['rules'] if row.get('origin')=='note'),
                             'event_date':matched[0][0].isoformat() if matched else None,
                             'event_source_id':matched[0][1] if matched else None})
    result=backtest(samples)
    result['details']+=excluded
    result['eligible']=sum('excluded' not in row for row in result['details'])
    result['method']='기준일까지 공개된 보관 공시로 현재 모델을 재평가합니다. 사건 표본은 확인된 공식 공시, 미발생 표본은 검토 확인을 사용합니다.'
    return result


@app.get('/api/risk-config')
def risk_config():return config_with_defaults(db.setting('risk_config',DEFAULT))


@app.put('/api/risk-config')
def save_risk_config(payload:dict):
    payload=validate_config(payload)
    with db.connection() as conn:conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',('risk_config',json.dumps(payload)))
    return {'status':'saved','model':RISK_VERSION+' (사용자 설정)'}


@app.get('/api/documents')
def list_documents(company_id:str|None=None,as_of:str='2026-12-14',exclude_news:bool=True,demo:bool=False):
    return [{k:v for k,v in d.items() if k!='content'} for d in store.documents(company_id,as_of,exclude_news,demo)]


@app.get('/api/documents/{did}')
def document(did:int):
    with db.connection() as conn:r=conn.execute('SELECT * FROM documents WHERE id=?',(did,)).fetchone()
    if not r:raise HTTPException(404,'원문 없음')
    # Return as text in JSON. Never execute raw disclosure HTML.
    return dict(r)


@app.post('/api/import')
def import_bundle(payload:BundleIn,demo:bool=False):return store.save_bundle(payload,demo)


@app.get('/api/records/{cid}')
def list_records(cid:str,category:str|None=None,as_of:str='2026-12-14',scope:Literal['CFS','OFS']='CFS',exclude_news:bool=True,demo:bool=False):
    context_company(cid,demo)
    data=store.records(cid,as_of,exclude_news,demo,scope)
    return [x for x in data if not category or x['category']==category]


@app.get('/api/notes/{cid}')
def notes(cid:str,as_of:str='2026-12-14',scope:Literal['CFS','OFS']='CFS',q:str='',demo:bool=False,year:int=2025,quarter:int=4):
    context_company(cid,demo);docs=store.documents(cid,as_of,True,demo);ids=[d['id'] for d in docs if d['scope']==scope]
    if not ids:return {'notes':[],'screening':[],'datasets':[],'auto_candidates':[],'cross_analysis':[]}
    with db.connection() as conn:
        data=db.rows(conn,f"SELECT n.*,d.title document_title,d.url,d.external_id,d.reference_date,d.published_at FROM notes n JOIN documents d ON d.id=n.document_id WHERE n.document_id IN ({','.join('?' for _ in ids)}) AND n.scope=? AND (n.title LIKE ? OR n.body LIKE ? OR n.tables_json LIKE ?) ORDER BY n.id",ids+[scope]+['%'+q+'%']*3)
        ds=db.rows(conn,f"SELECT * FROM note_datasets WHERE document_id IN ({','.join('?' for _ in ids)}) ORDER BY id",ids)
    for d in ds:d['data']=json.loads(d['data']);d['analysis']=note_analysis.analyse(d['data'])
    latest=max(((f['fiscal_year'],f['quarter']) for f in store.facts(cid,as_of,scope,True,demo)),default=(2025,4))
    return {'notes':data,'screening':note_analysis.scan(data),'datasets':ds,
      'auto_candidates':[candidate for note in data for candidate in note_analysis.automatic_datasets(note)],
      'cross_analysis':note_analysis.cross_analysis(store.financials(cid,as_of,scope,True,demo),year,quarter,[d['data'] for d in ds])}


@app.get('/api/note/{nid}/candidates')
def note_candidates(nid:int):
    with db.connection() as conn:n=conn.execute('SELECT * FROM notes WHERE id=?',(nid,)).fetchone()
    if not n:raise HTTPException(404,'주석 없음')
    return {'note':dict(n),'candidates':note_analysis.propose(dict(n))}


@app.post('/api/note-datasets')
def save_note_dataset(payload:dict):
    data=note_analysis.validate_dataset(payload)
    if data['definition']=='원문 집계 기준 검토 필요':raise ValueError('원문의 집계 기준을 확인해 입력하십시오.')
    with db.connection() as conn:
        note=conn.execute('SELECT n.*,d.company_id FROM notes n JOIN documents d ON d.id=n.document_id WHERE n.id=?',(data['note_id'],)).fetchone()
        if not note or note['document_id']!=data['document_id'] or note['scope']!=data['scope']:raise ValueError('주석·문서·범위 연결 불일치')
        cur=conn.execute('INSERT INTO note_datasets(company_id,document_id,note_id,data,created_at,review_status) VALUES(?,?,?,?,?,?)',
         (note['company_id'],data['document_id'],data['note_id'],json.dumps(data,ensure_ascii=False),db.now(),'사용자 검토 확인'))
        did=cur.lastrowid
    return {'id':did,'analysis':note_analysis.analyse(data)}


@app.get('/api/note-datasets/{did}')
def get_note_dataset(did:int):
    with db.connection() as conn:r=conn.execute('SELECT * FROM note_datasets WHERE id=?',(did,)).fetchone()
    if not r:raise HTTPException(404,'데이터셋 없음')
    out=dict(r);out['data']=json.loads(r['data']);out['analysis']=note_analysis.analyse(out['data']);return out


@app.get('/api/note-datasets/{did}/compare')
def compare_note_datasets(did:int,as_of:str='2026-12-14'):
    selected=get_note_dataset(did);c=store.company(selected['company_id']);data=selected['data']
    with db.connection() as conn:
        allsets=db.rows(conn,"""SELECT n.*,c.name,d.published_at FROM note_datasets n
         JOIN documents d ON d.id=n.document_id JOIN companies c ON c.id=n.company_id
         WHERE c.demo=? AND d.published_at<=? ORDER BY n.id""",(c['demo'],timestamp(as_of)))
    peers=[]
    for other in allsets:
        if other['company_id']==selected['company_id']:continue
        candidate=json.loads(other['data'])
        result=note_analysis.analyse(data,peer_datasets=[candidate])['peers'][0]
        peers.append({**result,'company':other['name'],'dataset_id':other['id'],'document_id':other['document_id'],
           'rows':candidate['rows'] if result['comparable'] else []})
    return {'selected':data,'peers':peers,'note':'집계 기준 명칭까지 일치하는 자료만 비교합니다. 동일 명칭이라도 원문 의미는 추가 확인이 필요합니다.'}


@app.get('/api/integrations')
def integrations():
    storage = getattr(app.state, 'storage', None)
    active = storage is not None and storage.state['mode'] == 'active'
    key=bool(os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY'))
    return {'sources':[
      {'name':'OpenDART','status':'키 설정됨 / 실제 수집 검증 필요' if key else '연동 대기','implemented':True,'needs':'DART_API_KEY','url':'https://opendart.fss.or.kr/','scope':'기업 식별·공시·전체 계정·공시 원문'},
      {'name':'KIPRIS Plus','status':'API 미연동 / 근거 등록 가능','implemented':False,'needs':'상품 승인 및 API 명세·키','url':'https://plus.kipris.or.kr/','scope':'특허 서지·법적 상태'},
      *[{'name':n,'status':'전용 API 미연동','implemented':False,'needs':'접근조건 검토 및 설정','url':url,'scope':scope} for n,url,scope in [('KIND','https://kind.krx.co.kr/','거래소 공시'),('KOSIS','https://kosis.kr/','산업통계'),('ECOS','https://ecos.bok.or.kr/','거시통계'),('NTIS','https://www.ntis.go.kr/','국가 연구과제')]],
      {'name':'AI 리서치','status':'미연동 / 규칙 기반 초안 사용','implemented':False,'needs':'모델 및 비용 정책 설정','url':'','scope':'근거 수집 결과의 해석'}],
      'storage':{'data_dir_configured':bool(os.getenv('CI_DATA_DIR')),'persistent_disk_required':not active,'note':'Turso 자동 저장 상태는 설정의 백업·복원에서 확인하세요.' if active else 'Render 무료 웹서비스 로컬 파일은 영구 저장되지 않습니다.'},
      'cost_control':{'dart_daily_limit':daily_limits()[0],'dart_optional_daily_limit':daily_limits()[1],'automatic_paid_upgrade':False}}


@app.post('/api/dart/companies')
async def sync_companies():return await DartClient().companies()


@app.post('/api/dart/financials')
async def sync_financials(payload:SyncIn):
    with db.connection() as conn:j=conn.execute('INSERT INTO jobs(started_at,operation,status) VALUES(?,?,?)',(db.now(),'OpenDART 재무','running')).lastrowid
    try:
        result=await DartClient().sync(payload.company_id,payload.year,payload.quarter,payload.scope)
    except DartError as e:
        with db.connection() as conn:conn.execute('UPDATE jobs SET status=?,finished_at=?,detail=? WHERE id=?',('failed',db.now(),str(e),j))
        raise
    with db.connection() as conn:conn.execute('UPDATE jobs SET status=?,finished_at=?,detail=? WHERE id=?',('completed',db.now(),json.dumps(result,ensure_ascii=False),j))
    return result


class SourceRequest(StrictModel):
    company_id:str
    receipt:str=Field(pattern=r'^\d{14}$')
    scope:Literal['CFS','OFS']='CFS'


@app.post('/api/dart/document')
async def sync_source(payload:SourceRequest):return await DartClient().document(payload.company_id,payload.receipt,payload.scope)


class CollectRequest(StrictModel):
    company_id:str
    start_year:int=Field(ge=2015,le=2100)
    end_year:int=Field(ge=2015,le=2100)
    scope:Literal['CFS','OFS']='CFS'
    include_notes:bool=True
    include_business:bool=False
    include_credit:bool=False
    only_missing:bool=False
    recheck:bool=False
    as_of:date|None=None
    quarter:int=Field(default=4,ge=1,le=4)
    request_id:str|None=Field(default=None,min_length=8,max_length=80,pattern=r'^[A-Za-z0-9_-]+$')


async def collect_range(payload:CollectRequest,job_id=None):
    from .v2_routes import PREPARE_LANES
    # Manual and automatic collection must not sync the same legal entity
    # simultaneously, even when scope and year differ.
    async with PREPARE_LANES.hold(payload.company_id):
        async with DartClient() as client:
            return await _collect_range(payload,job_id,client)


async def _collect_range(payload,job_id,client):
    if not 0<=payload.end_year-payload.start_year<=9:raise ValueError('최대 10개년 수집')
    company=context_company(payload.company_id,False)
    today=datetime.now(KST).date()
    if payload.as_of and payload.as_of>today:raise ValueError('공개 기준일은 오늘까지 선택하십시오.')
    as_of=(payload.as_of or today).isoformat()
    results=[]
    client.refresh=payload.recheck
    if not company['corp_code']:await client.ensure_catalog()
    for year in range(payload.start_year,payload.end_year+1):
        try:
            if job_id:
                await asyncio.to_thread(db.update_job_detail,job_id,{'company_id':payload.company_id,'current_year':year,'results':results})
            coverage_args=(payload.company_id,year,payload.quarter,payload.scope,payload.include_notes,payload.include_business,as_of)
            previous=await asyncio.to_thread(client.period_coverage,*coverage_args)
            if payload.only_missing and not payload.recheck and not previous['gaps']:
                results.append({'year':year,'status':'reused','coverage':previous,'receipt':previous['receipt']})
                continue
            r=await client.sync(payload.company_id,year,payload.quarter,payload.scope,as_of=as_of)
            if payload.include_notes and r.get('receipt') and not r.get('notes'):
                try:r['notes']=await client.document(payload.company_id,r['receipt'],payload.scope,prefer_viewer=True)
                except (DartError,ValueError) as e:r['notes_error']=str(e) if isinstance(e,DartError) else '공시 원문 크기 또는 형식 처리 실패. 재무 수치는 보존했습니다.'
            if payload.include_business and payload.quarter==4 and r.get('receipt') and r.get('basis')!='audit':
                try:r['business']=await client.business_sections(payload.company_id,year,r['receipt'],payload.scope)
                except (DartError,ValueError):r['business']={'document_ids':[], 'gaps':['사업보고서 원문 절 수집 실패']}
            coverage=await asyncio.to_thread(client.period_coverage,*coverage_args)
            status=r['status']
            reason={'no_data':'공개 기준일까지 공시 미확인','not_applicable':'원문에 작성 대상 아님 명시','currency_unverified':'외화 환산 기준 검증 보류','source_error':'원문 수집 실패','parse_error':'원문 확보 · 파싱 및 검증 실패','scope_mismatch':'연결·별도 범위 불일치',
                    'after_cutoff':'기준일 이전 공시 버전 미확보','revision_pending':'정정공시 재무 수치 미확보'}.get(status)
            if payload.recheck:
                before=previous['receipt']
                after=r.get('latest_receipt') or r.get('receipt')
                r['revision']={'previous_receipt':before,'checked_receipt':after,
                               'changed':bool(before and after and before!=after)}
            if reason:
                coverage['gaps']=[reason,*coverage['gaps']]
            results.append({'year':year,**r,'coverage':coverage})
        except (DartError,ValueError) as error:
            reason=str(error) if isinstance(error,DartError) else '재무 데이터 형식 검증 실패. 기존 수집 자료는 보존했습니다.'
            results.append({'year':year,'status':'failed','reason':reason})
            if isinstance(error,DartUnavailable):break
    if job_id:await asyncio.to_thread(db.update_job_detail,job_id,{'company_id':payload.company_id,'results':results})
    credit=None
    if payload.include_credit and not any(r['status']=='failed' for r in results):
        try:
            credit=await client.credit_disclosures(payload.company_id,'OFS',date.fromisoformat(as_of))
            credit.pop('latest_period',None)
        except (DartError,ValueError):
            credit={'gaps':['신용사건 공시 추가 확인 필요']}
    collected=[r for r in results if r.get('status')=='collected']
    if collected and collected[-1]['year']==payload.end_year and as_of==today.isoformat():
        from asyncio import to_thread
        run=RiskRun(as_of=datetime.now(KST).date().isoformat(),
                    year=payload.end_year,quarter=payload.quarter,scope=payload.scope)
        try:
            monitored=await to_thread(monitor,payload.company_id,run)
            collected[-1]['risk_monitor']=monitored['state']
        except (ValueError,KeyError):
            collected[-1]['risk_monitor']='자료를 보존했습니다. 재무위험 화면에서 판정을 다시 확인하십시오.'
    complete=len(results)==payload.end_year-payload.start_year+1 and all(
        r['status'] in ('reused','collected') and not r['coverage']['gaps'] and not r.get('notes_error')
        and not r.get('business',{}).get('gaps') for r in results)
    return {'results':results,'as_of':as_of,'credit':credit,'status':'completed' if complete and not (credit or {}).get('gaps') else 'partial_or_pending'}


@app.post('/api/dart/collect')
async def collect(payload:CollectRequest):return await collect_range(payload)


async def collect_job(job_id,payload):
    try:
        result=await asyncio.wait_for(collect_range(payload,job_id),timeout=720)
        status=result['status']
    except asyncio.CancelledError:
        reason='수집이 중단되었습니다. 완료된 자료는 유지됩니다.'
        await db.finish_job_reliably(job_id,'interrupted',{'reason':reason,'errors':[reason]})
        raise
    except Exception as e:
        def prior():
            with db.connection() as conn:return conn.execute('SELECT detail FROM jobs WHERE id=?',(job_id,)).fetchone()
        previous=await asyncio.to_thread(prior)
        completed=db.job_detail(previous['detail']).get('results',[]) if previous else []
        result={'status':'partial_or_pending' if completed else 'failed','results':completed,'reason':str(e) if isinstance(e,DartError) else '수집 처리 오류. 완료된 자료는 보존했습니다.'}
        status=result['status']
    await db.finish_job_reliably(job_id,status,result)


@app.post('/api/dart/collect/start')
def start_collect(payload:CollectRequest,tasks:BackgroundTasks):
    if not 0<=payload.end_year-payload.start_year<=9:raise ValueError('최대 10개년 수집')
    context_company(payload.company_id,False)
    if not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):raise DartError('실행 서버에 DART_API_KEY가 없습니다. Render에서 저장 후 재배포하십시오.')
    operation='OpenDART 기간 수집 '+payload.company_id
    fingerprint=hashlib.sha256(json.dumps(payload.model_dump(mode='json',exclude={'request_id'}),sort_keys=True).encode()).hexdigest()
    def response(row):
        return {'job_id':row['id'],'status':row['status'],'operation':operation,'started_at':row['started_at']}
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if payload.request_id:
            # Same explicit request can be safely retried even after completion;
            # never attach a changed as-of/scope/year range to another job.
            match=conn.execute("""SELECT id,status,started_at,detail FROM jobs
                WHERE operation=? AND json_extract(CASE WHEN json_valid(detail) THEN detail ELSE '{}' END,'$.request_id')=?
                ORDER BY id DESC LIMIT 1""",(operation,payload.request_id)).fetchone()
            if match is not None:
                if db.job_detail(match['detail']).get('request_fingerprint')!=fingerprint:
                    raise HTTPException(409,'수집 조건이 다른 요청입니다. 새 수집을 시작하십시오.')
                return response(match)
        running=conn.execute("SELECT id FROM jobs WHERE operation=? AND status='running'",(operation,)).fetchone()
        if running:raise HTTPException(409,'이 기업의 수집 작업이 진행 중입니다. 완료 후 다시 요청하십시오.')
        detail={'company_id':payload.company_id,'results':[]}
        if payload.request_id:detail.update(request_id=payload.request_id,request_fingerprint=fingerprint)
        started_at=db.now()
        job=conn.execute('INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)',
            (started_at,operation,'running',json.dumps(detail))).lastrowid
    tasks.add_task(collect_job,job,payload)
    return {'job_id':job,'status':'running','operation':operation,'started_at':started_at}


@app.get('/api/jobs/{job_id}')
def get_job(job_id:int):
    db.retry_pending_finish(job_id)
    with db.connection() as conn:
        row=conn.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
    if not row:raise HTTPException(404,'수집 작업을 찾지 못했습니다. 무료 서버가 재시작됐는지 확인하십시오.')
    result=dict(row)
    try:result['detail']=json.loads(result['detail'])
    except ValueError:pass
    if result['status']=='running':
        activity=job_progress.snapshot(job_id)
        if activity:result['progress']=activity
    return result


@app.get('/api/jobs')
def jobs():
    with db.connection() as conn:return db.rows(conn,'SELECT * FROM jobs ORDER BY id DESC LIMIT 50')


@app.get('/api/templates')
def templates():
    with db.connection() as conn:data=db.rows(conn,'SELECT id,name,sections,created_at,review_status FROM templates ORDER BY id')
    for t in data:t['sections']=json.loads(t['sections'])
    return data


class TemplateIn(StrictModel):
    name:str=Field(min_length=1,max_length=150)
    docx_base64:str|None=Field(default=None,max_length=7_000_000)
    sections:list[dict]|None=None


@app.post('/api/templates')
def create_template(payload:TemplateIn):return reports.import_template(payload.name,payload.docx_base64,payload.sections)


class ReportRequest(StrictModel):
    company_id:str
    start_year:int=Field(default=2021,ge=1990,le=2100)
    end_year:int=Field(default=2025,ge=1990,le=2100)
    as_of:str='2026-12-14'
    scope:Literal['CFS','OFS']='CFS'
    exclude_news:bool=True
    sections:list[str]|None=None
    peer_ids:list[str]=Field(default_factory=list,max_length=10)
    benchmark_metric:str|None=None
    benchmark_common_only:bool=True
    auto_evidence:bool=False
    template_id:int|None=1


@app.post('/api/reports')
def create_report(payload:ReportRequest):
    timestamp(payload.as_of)
    if payload.sections is not None and (not payload.sections or set(payload.sections)-{key for key,_ in reports.SECTIONS}):
        raise ValueError('보고서 구성 항목을 확인하십시오.')
    if payload.benchmark_metric is not None and payload.benchmark_metric not in benchmark.INDICATORS:
        raise ValueError('비교 지표를 확인하십시오.')
    context=payload.model_dump(exclude={'template_id'})
    return reports.create_report(context,payload.template_id)


@app.get('/api/reports')
def report_list(demo:bool=False):
    with db.connection() as conn:return db.rows(conn,'SELECT r.*,c.name,(SELECT MAX(version) FROM report_versions v WHERE v.report_id=r.id) version FROM reports r JOIN companies c ON c.id=r.company_id WHERE c.demo=? ORDER BY r.id DESC',(int(demo),))


@app.get('/api/reports/{rid}')
def get_report(rid:int,version:int|None=None):return reports.get_version(rid,version)


@app.get('/api/reports/{rid}/versions')
def get_versions(rid:int):
    with db.connection() as conn:return db.rows(conn,'SELECT version,created_at,reason FROM report_versions WHERE report_id=? ORDER BY version',(rid,))


@app.get('/api/reports/{rid}/diff')
def diff(rid:int,v1:int,v2:int):return reports.compare(rid,v1,v2)


class EditReport(StrictModel):
    expected_version:int
    sections:list[dict]
    reason:str=Field(default='사용자 직접 편집',max_length=300)


def validate_blocks(sections):
    allowed={k for k,v in reports.SECTIONS}|{'executive_summary'}
    if len(sections)>20:raise ValueError('보고서 항목 한도')
    for s in sections:
        if s.get('key') not in allowed or not isinstance(s.get('blocks'),list):raise ValueError('보고서 항목 구조 확인')
        if len(s['blocks'])>200:raise ValueError('보고서 블록 한도')
        for b in s['blocks']:
            if b.get('type') not in ('paragraph','table','chart'):raise ValueError('문단·표·차트만 허용')
            if b['type']=='paragraph' and not isinstance(b.get('text'),str):raise ValueError('문단 텍스트 필요')
            if b['type']=='table' and (not b.get('headers') or len(b['headers'])>20 or len(b.get('rows',[]))>500):raise ValueError('표 크기 확인')
            if b['type']=='chart':
                n=len(b.get('categories',[]))
                if not 1<=n<=100 or not 1<=len(b.get('series',[]))<=15:raise ValueError('차트 크기 확인')
                for series in b['series']:
                    if len(series.get('values',[]))!=n:raise ValueError('차트 범주와 값 개수 불일치')
                    import math
                    if any(v is not None and (not isinstance(v,(int,float)) or not math.isfinite(v)) for v in series['values']):raise ValueError('차트 값은 숫자 또는 null')


@app.put('/api/reports/{rid}')
def edit_report(rid:int,payload:EditReport):
    old=reports.get_version(rid);validate_blocks(payload.sections)
    current={s['key']:s for s in old['sections']}
    for section in payload.sections:
        prior=current.get(section['key'],{})
        section.pop('reviewed_at',None)
        if section['blocks']!=prior.get('blocks'):
            section['edited']=True
        elif prior.get('reviewed_at'):
            section['reviewed_at']=prior['reviewed_at']
    sources=sorted({ref for section in payload.sections
                    for version in (section,section.get('refresh_proposal',{}))
                    for block in version.get('blocks',[]) for ref in block.get('source_ids',[])})
    return reports.append_version(rid,old['context'],payload.sections,sources,payload.reason,payload.expected_version)


class RefreshRequest(StrictModel):
    as_of:str|None=None
    keys:list[str]|None=None
    overwrite_edited:bool=False
    expected_version:int|None=None


@app.post('/api/reports/{rid}/refresh')
def refresh_report(rid:int,payload:RefreshRequest):
    return reports.refresh(rid,payload.as_of,payload.keys,payload.overwrite_edited,payload.expected_version)


@app.get('/api/reports/{rid}/sections/{key}/proposal')
def report_section_proposal(rid:int,key:str,expected_version:int):
    report=reports.get_version(rid)
    if report['version']!=expected_version:
        raise ValueError('보고서가 갱신되었습니다. 최신 버전을 열어 주십시오.')
    section=next((item for item in report['sections'] if item['key']==key),None)
    if not section or not section.get('refresh_proposal'):
        raise ValueError('이 항목에 반영할 재분석 후보가 없습니다.')
    current={name:value for name,value in section.items() if name!='refresh_proposal'}
    return reports.section_changes(current,section['refresh_proposal'])


class SectionAction(StrictModel):
    expected_version:int=Field(ge=1)
    action:Literal['review','reopen','keep','replace','append']


@app.post('/api/reports/{rid}/sections/{key}')
def report_section_action(rid:int,key:str,payload:SectionAction):
    return reports.update_section(rid,key,payload.expected_version,payload.action)


class NoteInsert(StrictModel):
    dataset_id:int
    section_key:str='financial'
    include_table:bool=True
    include_chart:bool=True
    include_analysis:bool=True


@app.post('/api/reports/{rid}/insert-note')
def insert_note(rid:int,payload:NoteInsert):
    report=reports.get_version(rid);ds=get_note_dataset(payload.dataset_id);d=ds['data'];a=ds['analysis']
    if ds['company_id']!=report['company_id']:raise ValueError('주석과 보고서의 기업이 다릅니다.')
    if d['scope']!=report['context']['scope']:raise ValueError('연결·별도 범위 불일치')
    with db.connection() as conn:source=conn.execute('SELECT published_at FROM documents WHERE id=?',(d['document_id'],)).fetchone()
    if source['published_at']>timestamp(report['context']['as_of']):raise ValueError('보고서 기준일 이후 공개된 주석')
    target=next((s for s in report['sections'] if s['key']==payload.section_key),None)
    if not target:raise ValueError('보고서 항목 없음')
    sid=[d['document_id']]
    if payload.include_analysis:
        st=a['report_structure']
        for title,text,kind in [('확인된 사실',st['fact'],'fact'),('과거 대비 변화',json.dumps(st['change'],ensure_ascii=False),'calculated'),('변화의 의미',st['interpretation'],'interpretation'),('경쟁사 수준',json.dumps(st['peer'],ensure_ascii=False) or '동일 기준 자료 미확보','interpretation'),('기회 및 위험',st['opportunity_risk'],'interpretation'),('재원산업 시사점',st['jaewon'],'implication'),('추가 확인','; '.join(st['followup']),'interpretation'),('원문 위치',st['source'],'fact')]:
            target['blocks'].append(reports.paragraph(title+': '+text,kind,sid))
    if payload.include_table:target['blocks'].append(reports.table(['항목']+d['periods'],[[r['label']]+[v if v is not None else '미확인' for v in r['values']] for r in d['rows']],'fact',sid))
    if payload.include_chart:
        chart=a['charts'][0];target['blocks'].append({'type':'chart','title':chart['title']+' ('+d['unit']+')','categories':chart['categories'],'series':chart['series'],'source_ids':sid,'classification':'calculated'})
    target['edited']=True
    target.pop('reviewed_at',None)
    return reports.append_version(rid,report['context'],report['sections'],sorted(set(report['source_ids']+sid)),'주석 분석 삽입',report['version'])


def report_filing_choices(report):
    ctx=report['context']
    analysis=filing_analysis.build(report['company_id'],ctx['as_of'],ctx['end_year'],scope=ctx['scope'],
                                    demo=bool(store.company(report['company_id'])['demo']),start_year=ctx['start_year'])
    return report_evidence.filing_blocks(analysis)


@app.get('/api/reports/{rid}/filing-blocks')
def available_filing_blocks(rid:int):
    report=reports.get_version(rid)
    prepared=report_filing_choices(report)
    return {'version':report['version'],'blocks':[{'key':key,'title':b['title'],'type':b['type']}
                                                  for key,b in prepared.items()]}


class FilingInsert(StrictModel):
    expected_version:int=Field(ge=1)
    section_key:str
    keys:list[str]=Field(min_length=1,max_length=12)


@app.post('/api/reports/{rid}/filing-blocks')
def insert_filing_blocks(rid:int,payload:FilingInsert):
    report=reports.get_version(rid)
    if report['version']!=payload.expected_version:raise ValueError('보고서가 갱신되었습니다. 최신 버전을 열어 주십시오.')
    target=next((section for section in report['sections'] if section['key']==payload.section_key),None)
    if target is None:raise ValueError('보고서 항목 없음')
    prepared=report_filing_choices(report)
    keys=list(dict.fromkeys(payload.keys))
    if any(key not in prepared for key in keys):raise ValueError('기준일과 분석 범위에서 확인되는 공시 항목을 선택하십시오.')
    existing={b.get('filing_key') for b in target['blocks']}
    added=[prepared[key] | {'filing_key':key} for key in keys if key not in existing]
    if not added:return report
    target['blocks'].extend(added)
    target['edited']=True
    target.pop('reviewed_at',None)
    validate_blocks(report['sections'])
    sources=sorted(set(report['source_ids']+[source for b in added for source in b['source_ids']]))
    return reports.append_version(rid,report['context'],report['sections'],sources,'공시 분석표·차트 삽입',payload.expected_version)


@app.get('/api/workspace/storage')
def workspace_storage(request: Request):
    return request.app.state.storage.status()


@app.post('/api/workspace/storage/sync')
def sync_workspace_storage(request: Request):
    return request.app.state.storage.sync()


@app.get('/api/workspace/backup')
def backup_workspace(company_id:str|None=None,start_year:int|None=None,end_year:int|None=None):
    if company_id and (start_year is None or end_year is None):
        raise ValueError('기업별 백업은 시작 연도와 종료 연도를 선택하십시오.')
    if not company_id and (start_year is not None or end_year is not None):
        raise ValueError('기간별 백업에는 기업을 선택하십시오.')
    day=datetime.now(KST).date().isoformat()
    return Response(workspace_backup.snapshot(company_id,start_year,end_year),media_type='application/gzip',
                    headers={'Content-Disposition':f'attachment; filename="ci-studio-{day}.ci-backup.gz"'})


@app.post('/api/workspace/restore')
async def restore_workspace(request:Request):
    from asyncio import to_thread
    payload=bytearray()
    async for chunk in request.stream():
        if len(payload)+len(chunk)>workspace_backup.COMPRESSED_LIMIT:
            raise HTTPException(413,'백업 파일 8MB 한도')
        payload.extend(chunk)
    return await to_thread(workspace_backup.restore,bytes(payload),validate_blocks)


@app.get('/api/reports/{rid}/export/{kind}')
def export(rid:int,kind:Literal['docx','pptx','xlsx','pdf'],version:int|None=None,brief:bool=False):
    if brief and kind!='pptx':raise ValueError('경영진 요약은 PowerPoint 형식으로 내보내십시오.')
    report=reports.get_version(rid,version)
    data=export_report(report,kind,brief)
    name='CI_Executive_Brief' if brief else 'CI_Report'
    return Response(data,media_type=MIMES[kind],headers={'Content-Disposition':f'attachment; filename="{name}_{rid}_v{report["version"]}.{kind}"'})


@app.get('/api/financials/{cid}/csv')
def export_csv(cid:str,as_of:str='2026-12-14',scope:Literal['CFS','OFS']='CFS',demo:bool=False):
    import csv
    context_company(cid,demo);stream=io.StringIO();writer=csv.writer(stream)
    keys=['metric','fiscal_year','quarter','basis','scope','value','state','document_id','locator','published_at']
    writer.writerow(keys)
    for f in store.facts(cid,as_of,scope,True,demo):writer.writerow([safe_cell(f[k]) for k in keys])
    return Response(stream.getvalue().encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="financial_facts.csv"'})


@app.get('/')
def index():return FileResponse(STATIC/'index.html')


@app.get('/favicon.ico',include_in_schema=False)
def favicon():return FileResponse(STATIC/'favicon.ico',media_type='image/x-icon')


app.mount('/static',StaticFiles(directory=str(STATIC)),name='static')

