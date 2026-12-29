"""Read-only regression-cohort audit, independent of production parsers."""
import json
from collections import Counter
import sqlite3
from pathlib import Path
from .finance import Financials, METRICS

def compare(actual,expected,tolerance):
    if actual is None:return 'missing'
    if isinstance(expected,(float,int)):
        return 'matched' if isinstance(actual,(float,int)) and abs(actual-expected)<=tolerance else 'incorrect'
    return 'matched' if actual==expected else 'incorrect'

def audit(conn,manifest,as_of):
    conn.row_factory=sqlite3.Row
    out=[]
    for issuer in manifest['issuers']:
        key='corp_code' if 'corp_code' in issuer else 'stock_code'
        companies=conn.execute(f'SELECT id FROM companies WHERE {key}=? AND demo=0',(issuer[key],)).fetchall()
        company_id=companies[0]['id'] if len(companies)==1 else None
        for check in issuer['checks']:
            item={'issuer':issuer['name'],**check,'actual':None,'status':'uncollected'}
            out.append(item)
            if check['published']>as_of:
                item['status']='after_cutoff';continue
            if not company_id:
                item['status']='identity_unresolved' if len(companies)>1 else 'uncollected'
                continue
            if check.get('kind')=='event':
                # Exchange and DART accession numbers may differ; use the known
                # DART accession, not text matching across unrelated events.
                rows=conn.execute("""SELECT r.payload,d.external_id,d.url,d.published_at FROM records r JOIN documents d ON r.document_id=d.id
                    WHERE r.company_id=? AND r.category='event' AND d.source_type='기업 공시' AND d.demo=0
                    AND substr(d.published_at,1,10)<=? AND d.external_id=? ORDER BY d.id DESC""",(company_id,as_of,check['receipt'])).fetchall()
                if rows:
                    source=rows[0];value=json.loads(source['payload'])
                    for component in check['metric'].split('.'):
                        value=value.get(component) if isinstance(value,dict) else None
                    item.update(actual=value,observed_receipt=source['external_id'],observed_url=source['url'],
                                status=compare(value,check['expected'],check.get('tolerance',0)))
            else:
                sql="""SELECT f.*,d.published_at,d.external_id,d.url,d.provider FROM facts f JOIN documents d ON f.document_id=d.id
                    WHERE f.company_id=? AND f.fiscal_year=? AND f.quarter=4 AND f.scope=? AND d.scope=f.scope
                    AND d.source_type='기업 공시' AND d.demo=0 AND f.currency='KRW' AND f.state IN ('확인','산출')
                    AND substr(d.published_at,1,10)<=?"""
                rows=[dict(r) for r in conn.execute(sql,(company_id,check['year'],check['scope'],as_of))]
                fin=Financials(rows)
                metric=check['metric'];basis='ytd' if METRICS[metric][1]=='flow' else 'instant'
                obs=fin.index.get((metric,check['year'],4,basis))
                if obs:
                    item.update(actual=obs['value'],observed_receipt=obs['external_id'],observed_url=obs['url'],locator=obs['locator'])
                if check.get('kind')=='absence':
                    # Missing data alone is not evidence of confirmed absence.
                    item['status']='no_contradiction' if not obs else 'incorrect_scope'
                elif obs:
                    item['status']=compare(obs['value'],check['expected'],check.get('tolerance',0))
                    if item['status']=='incorrect' and obs['published_at'][:10]>check['published']:
                        item['status']='revision_review'
                    if not obs['locator'] or not obs['url']:item['status']='provenance_missing'
                    if check.get('receipt') and obs['external_id'].split(':')[0]!=check['receipt']:
                        item['status']='revision_review'
                elif rows:item['status']='missing'
            if check.get('source_status')=='secondary_pending_original':
                item['comparison_status']=item['status'];item['status']='source_pending'
    counts=Counter(r['status'] for r in out)
    return {'as_of':as_of,'counts':dict(counts),'checks':out}

def run(conn,as_of):
    manifest=json.loads(Path(__file__).with_name('cohort_expected.json').read_text())
    result=audit(conn,manifest,as_of)
    from .dart import DartClient
    coverage=[]
    for issuer in manifest['issuers']:
        key='corp_code' if 'corp_code' in issuer else 'stock_code'
        companies=conn.execute(f'SELECT id FROM companies WHERE {key}=? AND demo=0',(issuer[key],)).fetchall()
        cid=companies[0]['id'] if len(companies)==1 else None
        observations=conn.execute("""SELECT f.fiscal_year,f.quarter,f.scope,COUNT(DISTINCT f.metric) AS n
            FROM facts f JOIN documents d ON d.id=f.document_id
            WHERE f.company_id=? AND f.fiscal_year BETWEEN 2021 AND 2026 AND d.scope=f.scope
            AND d.demo=0 AND d.source_type='기업 공시' AND f.state IN ('확인','산출') AND f.value IS NOT NULL
            AND substr(d.published_at,1,10)<=? AND COALESCE(d.url,'')!='' AND COALESCE(f.locator,'')!=''
            GROUP BY f.fiscal_year,f.quarter,f.scope""",(cid,as_of)).fetchall() if cid else []
        indexed={(r['fiscal_year'],r['quarter'],r['scope']):r['n'] for r in observations}
        periods=[{'year':y,'quarter':q,'scopes':{s:indexed.get((y,q,s),0) for s in ('CFS','OFS')}}
                 for y in range(2021,2027) for q in (range(1,4) if y==2026 else (4,))]
        for period in periods:
            y,q=period['year'],period['quarter']
            period['core']={}
            for scope in ('CFS','OFS'):
                state=DartClient.period_coverage(cid,y,q,scope,False,False,as_of,conn=conn) if cid else {}
                period['core'][scope]={k:state.get(k) for k in ('core_status','core_gaps','core_metrics','receipt','balance_check','scope_status','available_scope')}
                if not cid:period['core'][scope]['core_status']='identity_unresolved'
        coverage.append({'issuer':issuer['name'],'registered':bool(cid),'holdout':bool(issuer.get('holdout')),'periods':periods})
    result['coverage']=coverage
    result['core_coverage']={str(y):dict(Counter(
        'complete' if any(v['core_status']=='complete' and v.get('balance_check')!='review' for v in p['core'].values()) else
        'review' if any(v['core_status'] in ('complete','partial') for v in p['core'].values()) else 'unverified'
        for c in coverage for p in c['periods'] if p['year']==y and p['quarter']==4))
        for y in range(2021,2026)}
    result['limitation']='저장된 공시 수치의 독립 기대값 표본 검증 및 기간별 확보 현황. 확보 건수는 원문 전체의 정확도나 공시 부재를 증명하지 않습니다.'
    return result


def startup_summary():
    # Read-only, bounded diagnostic. Log aggregated public-issuer checks,
    # never stored passwords, keys, raw financials or company-private data.
    import logging
    from datetime import date
    from . import db
    with db.connection(timeout=2) as conn:
        conn.execute('PRAGMA query_only=ON')
        r=run(conn,date.today().isoformat())
    log=logging.getLogger('uvicorn.error')
    log.info('ARGOS generic core coverage %s',json.dumps(r['core_coverage'],sort_keys=True))
    log.info('ARGOS cohort audit checks=%s registered=%s/%s period_cells_with_facts=%s/%s status=%s',
             len(r['checks']),sum(x['registered'] for x in r['coverage']),len(r['coverage']),
             sum(any(p['scopes'].values()) for c in r['coverage'] for p in c['periods']),
             sum(len(c['periods']) for c in r['coverage']),json.dumps(r['counts'],sort_keys=True))


async def verify_basic_regression():
    """Deployment smoke test for two reported failures. No values inserted
    from the validation manifest: all observations use the normal collector."""
    import asyncio, logging, os
    from datetime import date
    from . import db, store, v2_analysis
    from .dart import DartClient, DartError, daily_limits, remember
    log=logging.getLogger('uvicorn.error')
    if db.setting('basic_regression_probe_v1') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    remember('basic_regression_probe_v1',True)
    cutoff=date.today().isoformat()
    with db.connection() as conn:
        usage=conn.execute('SELECT calls FROM usage WHERE day=?',(cutoff,)).fetchone()
    log.info('ARGOS financial budget calls=%s total=%s optional=%s',usage[0] if usage else 0,*daily_limits())
    targets=('015760','950160')
    manifest=json.loads(Path(__file__).with_name('cohort_expected.json').read_text())
    try:
        async with DartClient() as client:
            for stock in targets:
                issuer=next(i for i in manifest['issuers'] if i.get('stock_code')==stock)
                with db.connection() as conn:
                    found=conn.execute('SELECT id FROM companies WHERE stock_code=? AND demo=0',(stock,)).fetchall()
                if len(found)!=1:
                    log.warning('ARGOS basic probe stock=%s identity_matches=%s',stock,len(found));continue
                cid=found[0][0]
                # Start with the actual summary default selected by the user.
                scope='CFS'
                focal=max(c['year'] for c in issuer['checks'] if c.get('scope'))
                try:
                    result=await asyncio.wait_for(client.sync(cid,focal,4,scope,cutoff),timeout=100)
                    log.info('ARGOS basic probe stock=%s year=%s scope=%s status=%s reason=%s',stock,focal,scope,result.get('status'),result.get('message',''))
                    if result.get('status')=='scope_mismatch' and result.get('available_scope')=='OFS':
                        scope='OFS'
                        result=await asyncio.wait_for(client.sync(cid,focal,4,scope,cutoff),timeout=100)
                        log.info('ARGOS basic probe stock=%s year=%s scope=%s status=%s reason=%s',stock,focal,scope,result.get('status'),result.get('message',''))
                    response=await asyncio.to_thread(v2_analysis.build,cid,cutoff,focal,4,'annual',scope,False,focal-1)
                    values=response['rows'][-1]['values']
                    log.info('ARGOS basic endpoint probe stock=%s selected_scope=%s core=%s',
                             stock,scope,','.join(k+'='+('present' if values.get(k) is not None else 'missing') for k in ('revenue','operating_profit','net_income','assets','liabilities','equity')))
                except (DartError,ValueError,asyncio.TimeoutError) as exc:
                    log.warning('ARGOS basic probe stock=%s result=%s',stock,str(exc) if isinstance(exc,DartError) else type(exc).__name__)
        with db.connection() as conn:
            result=audit(conn,manifest,cutoff)
        for stock in targets:
            name=next(i['name'] for i in manifest['issuers'] if i.get('stock_code')==stock)
            log.info('ARGOS basic reference audit stock=%s status=%s',stock,json.dumps({r['metric']+':'+str(r.get('year'))+':'+r.get('scope',''):r['status'] for r in result['checks'] if r['issuer']==name},sort_keys=True))
    except Exception as exc:
        log.warning('ARGOS basic regression probe interrupted: %s',type(exc).__name__)


async def verify_recovery_window():
    """Bounded real-service regression on both reported companies. First
    inspect the deep result for the focal year, then check older periods
    with the same production collection function; never import expectations."""
    import asyncio, logging, os
    from datetime import date
    from . import db, store, filing_analysis, supplemental
    from .dart import DartClient, DartError, remember
    from .v2_routes import Context, prepare_filing_data
    log=logging.getLogger('uvicorn.error')
    if db.setting('basic_recovery_window_v2') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    remember('basic_recovery_window_v2',True)
    cutoff=date.today()
    targets=[]
    with db.connection() as conn:
        for ticker in ('015760','950160'):
            matches=conn.execute('SELECT id FROM companies WHERE stock_code=? AND demo=0',(ticker,)).fetchall()
            if len(matches)==1:targets.append((ticker,matches[0][0]))
    verified=[]
    for ticker,cid in targets:
        for scope in ('CFS','OFS'):
            data=await asyncio.to_thread(store.financials,cid,str(cutoff),scope,True,False,True)
            if all(data.value(k,2025,4,'annual') is not None for k in ('revenue','operating_profit')):
                verified.append((ticker,cid,scope))
                break
        else:continue
        context=Context(company_id=cid,as_of=cutoff,year=2025,quarter=4,period='annual',scope=scope,start_year=2024)
        try:
            async with DartClient() as client:
                outcome=await asyncio.wait_for(supplemental.collect_dart(context,store.company(cid),client),timeout=35)
            d=await asyncio.to_thread(filing_analysis.build,cid,str(cutoff),2025,4,'annual',scope,False,2024)
            bridge=d['profit_bridge'];causes=d.get('deep_analysis',{}).get('cases',{}).get('financial',{}).get('direct_causes',[])
            direct=sum(bool(x.get('sources')) and '회계적 기여분' not in x['text'] for x in causes)
            log.info('ARGOS deep endpoint probe stock=%s scope=%s collected=%s bridge=%s business_explanations=%s',ticker,scope,outcome['collected'],bool(bridge.get('effects')),direct)
        except (DartError,ValueError,asyncio.TimeoutError) as exc:
            log.warning('ARGOS deep endpoint probe stock=%s status=%s',ticker,type(exc).__name__)
    for y in range(2024,2020,-1):
        for ticker,cid,scope in verified:
            try:
                fin=await asyncio.to_thread(store.financials,cid,str(cutoff),scope,True,False,True)
                keys=('revenue','operating_profit','net_income','assets','liabilities','equity')
                missing=[k for k in keys if fin.value(k,y,4,'annual') is None]
                if missing:
                    ctx=Context(company_id=cid,as_of=cutoff,year=y,quarter=4,period='annual',scope=scope,start_year=y)
                    await asyncio.wait_for(prepare_filing_data(ctx,'financial'),timeout=45)
                fin=await asyncio.to_thread(store.financials,cid,str(cutoff),scope,True,False,True)
                log.info('ARGOS basic history probe stock=%s year=%s scope=%s core=%s/6',ticker,y,scope,sum(fin.value(k,y,4,'annual') is not None for k in keys))
            except (DartError,ValueError,asyncio.TimeoutError) as exc:
                log.warning('ARGOS basic history probe stock=%s year=%s status=%s',ticker,y,type(exc).__name__)


async def verify_generic_cohort():
    """One bounded deployment check over the entire independent test manifest.
    Names/codes select audit subjects only; all use the same production collector.
    No fabricated values or bulk multi-year collection on a free server."""
    import asyncio,logging,os,time
    from datetime import date
    from . import db,v2_analysis
    from .dart import DartClient,DartError,DartUnavailable,remember,daily_limits
    from .v2_routes import PREPARE_LANES
    log=logging.getLogger('uvicorn.error')
    if db.setting('generic_core_probe_v2') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    cutoff=date.today().isoformat()
    manifest=json.loads(Path(__file__).with_name('cohort_expected.json').read_text())
    year=date.today().year-1
    # Always leave sufficient quota for real user requests.
    deadline=time.monotonic()+240
    checked=0
    async with DartClient() as client:
        for issuer in manifest['issuers']:
            if time.monotonic()>deadline:break
            key='corp_code' if 'corp_code' in issuer else 'stock_code'
            code=issuer[key]
            with db.connection() as conn:
                ids=conn.execute(f'SELECT id FROM companies WHERE {key}=? AND demo=0',(code,)).fetchall()
                calls=conn.execute('SELECT calls FROM usage WHERE day=?',(cutoff,)).fetchone()
                active=conn.execute("SELECT COUNT(*) FROM jobs WHERE status='running'").fetchone()[0]
            if active or (calls and calls[0]>=daily_limits()[0]-100):
                log.info('ARGOS generic probe deferred active_jobs=%s',active);break
            if len(ids)!=1:log.warning('ARGOS generic probe issuer=%s identity_unresolved',code);continue
            cid=ids[0][0]
            try:
                async with PREPARE_LANES.hold(cid):
                    scope='CFS'
                    current=await asyncio.to_thread(client.period_coverage,cid,year,4,scope,False,False,cutoff)
                    separate=await asyncio.to_thread(client.period_coverage,cid,year,4,'OFS',False,False,cutoff)
                    if current['core_status']!='complete':
                        if current.get('scope_status')=='scope_mismatch' and separate['core_status']=='complete':
                            scope='OFS';current=separate
                        else:
                            outcome=await asyncio.wait_for(client.sync(cid,year,4,scope,cutoff),timeout=28)
                            if outcome.get('status')=='scope_mismatch' and outcome.get('available_scope')=='OFS':
                                scope='OFS'
                                if separate['core_status']!='complete':await asyncio.wait_for(client.sync(cid,year,4,scope,cutoff),timeout=28)
                            current=await asyncio.to_thread(client.period_coverage,cid,year,4,scope,False,False,cutoff)
                    response=await asyncio.to_thread(v2_analysis.build,cid,cutoff,year,4,'annual',scope,False,year)
                    values=response['rows'][-1]['values']
                    covered=sum(values.get(k) is not None for k in current['core_metrics'])
                    log.info('ARGOS generic probe issuer=%s year=%s scope=%s core=%s endpoint=%s/%s balance=%s gaps=%s',
                             code,year,scope,current['core_status'],covered,len(current['core_metrics']),current['balance_check'],json.dumps(current['core_gaps'],ensure_ascii=False))
                    checked+=1
            except (DartError,asyncio.TimeoutError,ValueError) as exc:
                log.warning('ARGOS generic probe issuer=%s result=%s detail=%s',code,type(exc).__name__,json.dumps([{'loc':e['loc'],'msg':e['msg']} for e in exc.errors(include_input=False,include_url=False,include_context=False)][:5],ensure_ascii=False) if hasattr(exc,'errors') else '')
                if isinstance(exc,DartUnavailable):break
            await asyncio.sleep(.25)
    with db.connection() as conn:
        result=run(conn,cutoff)
    log.info('ARGOS generic probe summary checked=%s/%s core=%s comparisons=%s',checked,len(manifest['issuers']),
        json.dumps(result['core_coverage'],sort_keys=True),json.dumps(result['counts'],sort_keys=True))
    for issuer in manifest['issuers']:
        if issuer.get('holdout'):
            log.info('ARGOS generic holdout issuer=%s comparisons=%s',issuer['stock_code'],json.dumps({r['metric']:r['status'] for r in result['checks'] if r['issuer']==issuer['name']},sort_keys=True))
    # A deferred/interrupted run remains visibly incomplete and may be retried
    # after the next deployment; no claim of universal coverage.
    if checked==len(manifest['issuers']):remember('generic_core_probe_v2',True)
