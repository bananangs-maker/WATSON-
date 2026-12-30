"""CI Studio v2 endpoints; explicit external collection and conservative cutoffs."""
import asyncio, json, re, os, hashlib, logging, time
import httpx
from contextlib import asynccontextmanager, AsyncExitStack
from datetime import date, timedelta, datetime, timezone
from typing import Literal
from fastapi import APIRouter, Query, BackgroundTasks
from pydantic import Field
from . import db, store, job_progress, deep_analysis, supplemental, v2_analysis, external_data, filing_analysis, v2_business, industry_auto, production, ownership, debt_intelligence, executive_intelligence, research_workforce, research_import, public_data, public_analysis, patent_intelligence
from .dart import DartClient, DartError, DartUnavailable, REPORT_CODES, remember
from .models import StrictModel, BundleIn, timestamp
from .report_blocks import blocks

router=APIRouter(prefix='/api/v2')
Period=Literal['annual','quarter','ttm','ytd']
Scope=Literal['CFS','OFS']
ENDPOINTS={
 'employees':'empSttus.json','executives':'exctvSttus.json',
 'executive_pay':'drctrAdtAllMendngSttusMendngPymntamtTyCl.json',
 'unregistered_pay':'unrstExctvMendngSttus.json','investments':'otrCprInvstmntSttus.json',
 'dividends':'alotMatter.json','shares':'stockTotqySttus.json','major_holders':'hyslrSttus.json','minor_holders':'mrhlSttus.json'}
BUSINESS_SECTIONS=('사업의개요','주요제품및서비스','원재료및생산설비','매출및수주상황','주요계약및연구개발활동','기타참고사항')
STAFF_SECTIONS=('임원및직원등의현황','임원현황','직원현황','임원의보수등')
INVESTMENT_SECTIONS=('타법인출자현황(상세)','타법인출자현황','연결대상종속회사현황(상세)','연결대상종속회사현황')
DETAIL_SECTIONS=tuple(dict.fromkeys(STAFF_SECTIONS+INVESTMENT_SECTIONS+ownership.SECTIONS))
STAFF_KINDS={'staff-employees':('employees',),'staff-executives':('executives',),'staff-pay':('executive_pay','unregistered_pay'),'staff-originals':()}


class Context(StrictModel):
    company_id:str
    as_of:date
    year:int=Field(ge=2015,le=2100)
    quarter:int=Field(ge=1,le=4)
    period:Period='annual'
    scope:Scope='CFS'
    start_year:int=Field(ge=2015,le=2100)
    demo:bool=False

def company(cid,demo=False):
    c=store.company(cid)
    if bool(c['demo'])!=demo:raise ValueError('실제/가상 데이터 영역 불일치')
    return c

def actual(ctx):
    c=company(ctx.company_id,ctx.demo)
    if ctx.demo:raise ValueError('가상 자료에서는 외부 API를 호출하지 않습니다.')
    if not 0<=ctx.year-ctx.start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    return c

@router.get('/integrations')
def integrations():return external_data.statuses()

@router.post('/integrations/check')
async def check_integrations():return await external_data.check_all()

@router.get('/financial/{cid}')
def financial(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
              period:Period='annual',scope:Scope='CFS',start_year:int=Query(ge=2015,le=2100),demo:bool=False):
    data=v2_analysis.build(cid,str(as_of),year,quarter,period,scope,demo,start_year)
    quotes=db.setting('v2_quotes:'+cid,{}) if not demo else {}
    quotes={k:v for k,v in quotes.items() if k<=str(as_of) and v['date']<=str(as_of)}
    data=v2_analysis.merge_market(data,quotes)
    errors=db.setting('v2_market_errors:'+cid,{}) if not demo else {}
    for row in data['rows']:
        if row['date']<=str(as_of) and not row.get('market'):
            row['market_error']=errors.get(row['date'])
    return data

def job_start(tasks,operation,func,*args):
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        old=conn.execute("SELECT id,started_at FROM jobs WHERE operation=? AND status='running'",(operation,)).fetchone()
        if old:return {'job_id':old['id'],'status':'running','operation':operation,'started_at':old['started_at']}
        started_at=db.now()
        jid=conn.execute("INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)",(started_at,operation,'running','{}')).lastrowid
    tasks.add_task(job_run,jid,func,*args)
    return {'job_id':jid,'status':'running','operation':operation,'started_at':started_at}

async def job_run(jid,func,*args):
    with job_progress.track(jid):
        job_progress.step('operation','수집 작업 실행 중')
        await _job_run(jid,func,*args)

async def _job_run(jid,func,*args):
    started=time.monotonic()
    try:
        detail=await asyncio.wait_for(func(*args),timeout=720);status='completed' if not detail.get('errors') else ('partial' if detail.get('collected') or any(r.get('core_status') in ('complete','partial') for r in detail.get('results',[])) else 'failed')
    except asyncio.CancelledError:
        reason='수집이 중단되었습니다. 다시 확인하면 저장된 자료를 재사용합니다.'
        await db.finish_job_reliably(jid,'interrupted',{'errors':[reason],'reason':reason})
        raise
    except asyncio.TimeoutError:detail={'errors':['수집 대기 시간이 초과되었습니다. 기존 저장 자료를 유지하고 다시 확인하십시오.']};status='failed'
    except (ValueError,DartError,external_data.SourceError) as e:detail={'errors':[str(e)]};status='failed'
    except Exception as exc:
        logging.getLogger(__name__).error('ARGUS job %s failed: %s',jid,type(exc).__name__)
        detail={'errors':['시스템 처리 오류 · '+type(exc).__name__]};status='failed'
    job_progress.step('operation','수집 결과 상태 저장 중',replace=True)
    persisted=await db.finish_job_reliably(jid,status,detail)
    operation=getattr(func,"__name__",type(func).__name__)
    if operation=="prepare_data" and len(args)>1:operation+=":"+str(args[1])
    logging.getLogger("uvicorn.error").info("ARGUS collection timing job=%s operation=%s status=%s elapsed_ms=%d",jid,operation,status if persisted else "finalization_pending_or_terminal",round((time.monotonic()-started)*1000))


PublicGroup=Literal['profile','finance','groups','factories','employment']

@router.get('/public-data/status')
def public_sources(company_id:str|None=None,year:int=Query(default=date.today().year,ge=2015,le=2100),demo:bool=False):
    sources=public_data.statuses()
    if company_id:
        company(company_id,demo)
        if not demo:
            for source in sources:
                snap=public_data.snapshot(company_id,source['id'],year)
                source.update({k:snap.get(k) for k in ('status','collected_at','reference','last_error')})
    return sources

@router.get('/public-data/{cid}/{group}')
def public_snapshot(cid:str,group:PublicGroup,year:int=Query(ge=2015,le=2100),demo:bool=False,
                    start_year:int|None=Query(default=None,ge=2015,le=2100),as_of:date|None=None):
    company(cid,demo)
    start=year if start_year is None else start_year
    if not 0<=year-start<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    return {'sources':[] if demo else public_data.read(cid,group,year),'demo':demo,
            'analysis':{} if demo else public_analysis.analyze(cid,group,start,year,as_of or date.today())}

@router.get('/public-insight/{cid}/{group}')
def public_insight(cid:str,group:PublicGroup,year:int=Query(ge=2015,le=2100),
                   start_year:int=Query(ge=2015,le=2100),as_of:date|None=None,demo:bool=False):
    company(cid,demo)
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    return {'analysis':{} if demo else public_analysis.preview(cid,group,start_year,year,as_of or date.today()),'demo':demo}

class FactoryHint(StrictModel):
    park:str=Field(default='',max_length=100)
    factory_id:str=Field(default='',max_length=30)

@router.put('/public-factory-hint/{cid}')
def public_factory_hint(cid:str,payload:FactoryHint):
    company(cid,False)
    return public_data.save_factory_hint(cid,payload.park,payload.factory_id)

@router.post('/public-data/collect/{group}')
def public_collect(group:PublicGroup,ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    return job_start(tasks,public_data.operation_key(ctx,group),public_data.collect,ctx,c,group)


@router.get('/patents/config')
def patent_config(company_id:str|None=None,demo:bool=False):
    if company_id:company(company_id,demo)
    return {'rules':patent_intelligence.rule_list(),'aliases':patent_intelligence.aliases(company_id) if company_id and not demo else [],
            'configured':patent_intelligence.configured(),'source_url':patent_intelligence.SOURCE}

@router.put('/patents/rules')
def patent_rules(payload:patent_intelligence.RulesIn):
    return {'rules':patent_intelligence.save_rules(payload)}

@router.put('/patents/aliases/{cid}')
def patent_aliases(cid:str,payload:patent_intelligence.AliasesIn):
    company(cid,False)
    return {'aliases':patent_intelligence.save_aliases(cid,payload)}

@router.get('/patents/{cid}')
def patent_dashboard(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),
                     start_year:int=Query(ge=2015,le=2100),scope:Scope='CFS',
                     demo:bool=False,peer_ids:list[str]=Query(default=[],max_length=4)):
    c=company(cid,demo)
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    if demo:return {'demo':True,'configured':False}
    peers=[company(i,False) for i in dict.fromkeys(peer_ids) if i!=cid]
    data=patent_intelligence.dashboard(c,peers,start_year,year,as_of)
    # Existing, stored financial facts only. Never trigger DART when opening a patent page.
    fin=store.financials(cid,str(as_of),scope,True,False,strict=True)
    data['rd_cost']=[{'year':y,'value':fin.report(y,4,'annual')['values'].get('rd_expense') if date(y,12,31)<=as_of else None}
                     for y in range(start_year,year+1)]
    data['rd_scope']=scope
    return data

@router.post('/patents/collect')
def patent_collect(ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    return job_start(tasks,f'patent:{ctx.company_id}:{ctx.start_year}:{ctx.year}',patent_intelligence.collect,ctx,c)

async def collect_market(ctx,c):
    # One bounded connection pool per collection; each period still runs in
    # the same order with the same source fallback and date checks.
    async with AsyncExitStack() as stack:
        return await _collect_market(ctx,c,stack)

async def _collect_market(ctx,c,stack):
    client=None
    logger=logging.getLogger(__name__)
    cid=ctx.company_id
    if not c.get('stock_code'):
        await DartClient().ensure_catalog();c=await asyncio.to_thread(store.company,cid)
    job_progress.step('market','보관 시세 확인 중')
    quotes=await asyncio.to_thread(db.setting,'v2_quotes:'+cid,{})
    dates=[v2_analysis.period_end(y,q) for y in range(ctx.start_year,ctx.year+1) for q in ([4] if ctx.period=='annual' else range(1,5)) if (y,q)<=(ctx.year,4 if ctx.period=='annual' else ctx.quarter)]
    errors=[];count=0;known=next((q.get('market') for q in quotes.values() if q.get('market')),None)
    global_error=None
    for d in reversed(dates):
        if d>ctx.as_of or d>date.today():continue
        day=d.isoformat();job_progress.step('market','보관 시세 확인 중',period=day);cached=quotes.get(day,{})
        if cached.get('date','')<=str(ctx.as_of) and (cached.get('market_cap') or 0)>0:
            await asyncio.to_thread(external_data.remember_market_error,cid,day,None);continue
        reason=None
        if not c.get('stock_code'):reason='비상장 또는 종목코드 미부여 · 거래시세 해당 없음'
        elif global_error:reason=global_error
        else:
            try:
                if client is None:
                    client=await stack.enter_async_context(httpx.AsyncClient(timeout=25,follow_redirects=False,limits=httpx.Limits(max_connections=2,max_keepalive_connections=2)))
                job_progress.step('market','거래소·공식 시세 조회 중',period=day)
                quote=await external_data.quote_at(c['stock_code'],d,preferred=known,client=client)
                if quote:
                    quotes[day]=quote;count+=1;known=quote['market']
                    await asyncio.to_thread(external_data.remember_market_quote,cid,day,quote)
                    logger.info('ARGUS market %s %s %s %s ok',cid,day,known,quote.get('provider','KRX'))
                else:reason='해당 종목 거래자료 미확인'
            except external_data.SourceError as e:
                reason=str(e)
                if e.code in ('permission','missing_key','limit','network','format','endpoint'):global_error=reason
        if reason:
            errors.append(day+' '+reason)
            logger.warning('ARGUS market %s %s %s',cid,day,reason)
        await asyncio.to_thread(external_data.remember_market_error,cid,day,reason)
    job_progress.step('market','시세 조회 처리 종료')
    logger.info('ARGUS market %s collected=%s failures=%s',cid,count,len(errors))
    return {'collected':count,'errors':errors,'provider':'FSC' if external_data.key_config('FSC') else 'KRX'}

@router.post('/market/collect')
async def market_collect(ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    return await asyncio.to_thread(job_start,tasks,'V2 시세 '+ctx.company_id,collect_market,ctx,c)

@router.post('/market/wacc/collect')
async def wacc_market_collect(ctx:Context,tasks:BackgroundTasks):
    from . import market_cost
    c=actual(ctx)
    if ctx.period!='annual' or ctx.quarter!=4:raise ValueError('완료된 연간 보고기간을 선택하십시오.')
    data=await asyncio.to_thread(filing_analysis.build,ctx.company_id,str(ctx.as_of),ctx.year,4,'annual',ctx.scope,False,ctx.start_year)
    if data.get('financials',{}).get('statement_profile')=='financial_institution' or not any(r['year']==ctx.year and r.get('calendar_verified') for r in data.get('benchmark_series',[])):
        raise ValueError('금융업 또는 결산 기간 미확인 기업에는 자동 시장 입력을 적용하지 않습니다.')
    return await asyncio.to_thread(job_start,tasks,'V2 WACC '+ctx.company_id+':'+str(ctx.year),market_cost.collect,ctx,c)


@router.get('/business/{cid}')
def business(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
             period:Period='annual',scope:Scope='CFS',start_year:int=Query(ge=2015,le=2100),demo:bool=False,view:Literal['all','overview','production']='all'):
    company(cid,demo)
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    # Operations remain annual until interim capacity denominators are validated.
    last=min(year,as_of.year)
    if period!='annual' and quarter<4:last=min(last,year-1)
    data=filing_analysis.build(cid,str(as_of),last,4,'annual',scope,demo,start_year) if last>=start_year and (view!='production' or demo) else {}
    result={k:data.get(k) for k in ('business','operations','rd_labels','business_metrics','evidence','cash_details','cash_labels','note_tables','financials','year','scope','deep_analysis','performance')}
    for k in ('business','operations','business_metrics','cash_details','note_tables','financials'):
        if result[k] is None:result[k]=[]
    for k in ('rd_labels','evidence','cash_labels'):
        if result[k] is None:result[k]={}
    if period!='annual' and view!='production':
        interim=v2_business.interim_breakdown(cid,str(as_of),year,quarter,period,scope,demo,start_year)
        result['business']=interim['business'];result['evidence']=(result['evidence'] or {})|interim['evidence']
        result['note']='사업별 매출: 누적·분기·TTM 재무 합계 및 분류 대조 통과값만 표시. 생산·연구개발은 검증된 연간 자료 기준.'
    else:result['note']='검증된 연간 공시 비교'
    # Production uses the exact reporting period; it is not dependent on financial
    # ratios, and cumulative interim reports must never be called single quarters.
    if not demo and view!='overview':
        try:
            prod=production.series(cid,as_of,year,quarter,period,scope,start_year,demo)
            result['production_series']=prod['points'];result['production_basis']=prod['basis']
            result['evidence']|=prod['evidence']
        except (ValueError,TypeError,KeyError,IndexError) as exc:
            logging.getLogger(__name__).error('ARGUS production analysis: %s',type(exc).__name__)
            result['production_series']=[];result['production_basis']='가동률 분석 처리 오류 · '+type(exc).__name__
    if view=='overview':
        # The charts use only these groups. Do not ship note tables, cash
        # details or every other analysis evidence record to business tabs.
        result={k:result[k] for k in ('business','operations','rd_labels','evidence','note','year','scope','deep_analysis','performance')}
        if result.get('performance'):
            p=result['performance']
            result['performance']={k:p.get(k) for k in ('version','status','bank','scope','as_of','prices','price_levels','gaps')}|{'bridges':[b for b in p.get('bridges',[]) if b.get('domain')=='business'],'advanced':{'price_context':p.get('advanced',{}).get('price_context',[])},'hypotheses':[h for h in p.get('hypotheses',[]) if any(word in h['title'] for word in ('산업','원가','전가'))]}
        def evidence_ids(value):
            if isinstance(value,dict):
                for k,v in value.items():
                    if k=='evidence_ids' and isinstance(v,list):yield from v
                    else:yield from evidence_ids(v)
            elif isinstance(value,list):
                for v in value:yield from evidence_ids(v)
        needed=set(evidence_ids(result['business']))|set(evidence_ids(result['operations']))|set(evidence_ids(result.get('performance')))
        result['evidence']={k:v for k,v in result['evidence'].items() if k in needed}
    return result

async def collect_disclosures(ctx,c,kind):
    async with DartClient() as client:
        return await _collect_disclosures(ctx,c,kind,client)

async def _collect_disclosures(ctx,c,kind,client):
    if not c.get('corp_code'):raise ValueError('공식 기업 고유번호가 없습니다.')
    errors=[];count=0
    logger=logging.getLogger('uvicorn.error')
    keys=['major_holders','investments','minor_holders'] if kind=='ownership' else list(ENDPOINTS) if kind=='all' else ['employees','executives','executive_pay','unregistered_pay'] if kind=='staff' else STAFF_KINDS.get(kind,[kind])
    with db.connection() as conn:
        saved={(r['reference_date'],r['external_id'].split(':')[-1]) for r in db.rows(conn,"SELECT reference_date,external_id FROM documents WHERE company_id=? AND provider='OpenDART 정기보고서 주요정보' AND published_at<=?",(ctx.company_id,timestamp(str(ctx.as_of))))}
    periods=[(y,q) for y in range(ctx.start_year,ctx.year+1) for q in ([4] if ctx.period=='annual' else range(1,5)) if (y,q)<=(ctx.year,4 if ctx.period=='annual' else ctx.quarter)]
    for y,q in reversed(periods):
        end=v2_analysis.period_end(y,q)
        if end>ctx.as_of:continue
        if q==4 and date(y+1,1,1)>ctx.as_of:continue
        job_progress.step(kind,'정기보고서 주요정보 및 보관 자료 확인 중',period=f'{y}년 Q{q}')
        report_receipt=None
        if kind=='ownership':
            try:
                filing=await client.periodic_filing(c['corp_code'],y,q,ctx.as_of.strftime('%Y%m%d'))
                report_receipt=filing.get('rcept_no') if filing else None
            except DartError:pass
        missing=[]
        for key in keys:
            if kind!='ownership' and (str(end),key) in saved:count+=1;continue
            try:
                label={'employees':'직원 인원·급여·근속','executives':'경영진 명단·경력·학력','executive_pay':'등기임원 보수','unregistered_pay':'미등기임원 보수','investments':'타법인 출자','dividends':'배당','shares':'주식 총수','major_holders':'최대주주','minor_holders':'소액주주'}.get(key,key)
                job_progress.step(kind,label+' 공시 API 조회 중',period=f'{y}년 Q{q}')
                data=await client.request(ENDPOINTS[key],{'corp_code':c['corp_code'],'bsns_year':str(y),'reprt_code':REPORT_CODES[q]})
                job_progress.step(kind,f'{label} {len(data.get("list",[]))}행 · 접수번호·공개일·법인 검증 중',period=f'{y}년 Q{q}')
                by_receipt={}
                for row in data.get('list',[]):
                    receipt=str(row.get('rcept_no',''))
                    stated=str(row.get('stlm_dt') or '').replace('.','-')
                    if kind=='ownership' and stated and (stated>str(end) or (key!='minor_holders' and stated!=str(end))):continue
                    if kind=='ownership' and report_receipt and receipt!=report_receipt:continue
                    if re.fullmatch(r'\d{14}',receipt) and receipt[:8]<=ctx.as_of.strftime('%Y%m%d') and (not row.get('corp_code') or str(row.get('corp_code')).zfill(8)==str(c['corp_code']).zfill(8)):
                        by_receipt.setdefault(receipt,[]).append(row)
                if not by_receipt:
                    missing.append(key);errors.append(f'{y} Q{q} {key}: 기준일 이전 자료 없음')
                    logger.info('ARGUS disclosure %s %s Q%s %s status=%s rows=%s eligible=0',ctx.company_id,y,q,key,data.get('status'),len(data.get('list',[])))
                    continue
                receipt=max(by_receipt)
                report_receipt=max(report_receipt or '',receipt)
                day=receipt[:8]
                bundle=BundleIn(document={'company_id':ctx.company_id,'provider':'OpenDART 정기보고서 주요정보',
                  'title':f'{y} Q{q} {key}','url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,
                  'external_id':receipt+':v2:'+key,'source_type':'기업 공시','reference_date':str(end),
                  'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','scope':'OFS',
                  'content':json.dumps({'list':by_receipt[receipt]},ensure_ascii=False)},parse_notes=False)
                await asyncio.to_thread(store.save_bundle,bundle);count+=1
                logger.info('ARGUS disclosure %s %s Q%s %s saved=%s',ctx.company_id,y,q,key,len(by_receipt[receipt]))
            except (DartError,ValueError) as e:
                missing.append(key);errors.append(f'{y} Q{q} {key}: {e}')
                logger.warning('ARGUS disclosure %s %s Q%s %s failed (%s)',ctx.company_id,y,q,key,type(e).__name__)
        # Subsidiary list and equity-investment list are not interchangeable.
        # Use independent receipt lookup if structured API is missing, including non-listed companies.
        headings=ownership.SECTIONS if kind=='ownership' else INVESTMENT_SECTIONS if kind=='investments' else STAFF_SECTIONS if kind=='staff-originals' or kind=='staff' and missing else ()
        if missing and kind in STAFF_KINDS:
            headings={'staff-employees':('직원현황','임원및직원등의현황'),'staff-executives':('임원현황','임원및직원등의현황'),'staff-pay':('임원의보수등','임원및직원등의현황')}.get(kind,headings)
        if headings:
            try:
                if not report_receipt:
                    filing=await client.periodic_filing(c['corp_code'],y,q,ctx.as_of.strftime('%Y%m%d'))
                    report_receipt=filing.get('rcept_no') if filing else None
                if report_receipt and re.fullmatch(r'\d{14}',report_receipt) and report_receipt[:8]<=ctx.as_of.strftime('%Y%m%d'):
                    nodes=await client.viewer_nodes(report_receipt)
                    found=[h for h in headings if sum(t==h for t,_ in nodes)==1]
                    if kind=='ownership':
                        # One detailed source per subject; don't download a
                        # parent and its overlapping child sections.
                        chosen=[]
                        for family,needed in [(ownership.HOLDER_SECTIONS,'major_holders' in missing),
                                              (ownership.INVEST_SECTIONS,True),(ownership.SUB_SECTIONS,True)]:
                            if needed:
                                candidate=next((h for h in family if h in found),None)
                                if candidate:chosen.append(candidate)
                        # The 5%+ and employee holdings are commonly tables
                        # in the parent shareholder section, not API rows.
                        parent=next((h for h in ownership.SUPPLEMENT_SECTIONS if h in found),None)
                        if parent:chosen.append(parent)
                        for h in found:
                            if h in ownership.SUPPLEMENT_SECTIONS and h!='주주에관한사항':chosen.append(h)
                        found=list(dict.fromkeys(chosen))
                    if found:
                        result=await client.business_sections(ctx.company_id,y,report_receipt,'OFS',q,found,detail=True)
                        count+=len(result['document_ids'])
                        logger.info('ARGUS disclosure %s %s Q%s original sections=%s',ctx.company_id,y,q,','.join(found))
                    elif kind=='staff-originals':errors.append(f'{y} Q{q} 임직원 원문 절 미확인')
                elif kind=='staff-originals':errors.append(f'{y} Q{q} 정기보고서 미확인')
            except (DartError,ValueError) as e:
                errors.append(f'{y} Q{q} 원문 절 미확인')
                logger.warning('ARGUS disclosure %s %s Q%s fallback %s',ctx.company_id,y,q,type(e).__name__)
    if kind=='ownership':
        # API absence and original fallback success are not the same thing.
        graph=ownership.build(c,disclosures(ctx.company_id,ctx.as_of,ctx.year,ctx.quarter,ctx.period,ctx.start_year,False,True))
        errors=[]
        points={p['date']:p for p in graph['periods']}
        for y,q in periods:
            end=v2_analysis.period_end(y,q)
            if end>ctx.as_of or (q==4 and date(y+1,1,1)>ctx.as_of):continue
            point=points.get(str(end),{})
            if not point.get('shareholders'):errors.append(f'{end} 최대주주 자료 미확인')
            if not any(point.get(k) for k in ('investments','indirect','unlinked')):errors.append(f'{end} 출자·종속회사 자료 미확인')
        count=sum(bool(p['shareholders'])+bool(p['investments'] or p['indirect'] or p['unlinked']) for p in graph['periods'])
    return {'collected':count,'errors':errors,'provider':'OpenDART'}

@router.post('/disclosures/collect/{kind}')
async def disclosures_collect(kind:str,ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    if kind not in (*ENDPOINTS,'all','staff','ownership'):raise ValueError('허용되지 않은 공시 유형')
    return await asyncio.to_thread(job_start,tasks,'V2 공시 '+ctx.company_id+' '+kind,collect_disclosures,ctx,c,kind)

@router.get('/disclosures/{cid}')
def disclosures(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
                period:Period='annual',start_year:int=Query(ge=2015,le=2100),demo:bool=False,ownership_only:bool=False,
                view:Literal['all','employees','executives','executive-pay','staff-originals','staff','investments']='all',original_date:date|None=None):
    company(cid,demo)
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    choices={'employees':('employees',),'executives':('executives',),'executive-pay':('executive_pay','unregistered_pay'),
             'staff':('employees','executives','executive_pay','unregistered_pay'),'staff-originals':(),'investments':('investments',)}
    keys=('major_holders','investments','minor_holders') if ownership_only else choices.get(view,tuple(ENDPOINTS))
    sections=ownership.SECTIONS if ownership_only else {'employees':(),'executives':('임원및직원등의현황','임원현황'),
        'executive-pay':(),'staff-originals':STAFF_SECTIONS,'staff':('임원및직원등의현황','임원현황'),
        'investments':INVESTMENT_SECTIONS}.get(view,DETAIL_SECTIONS)
    # Select date/section metadata before loading payloads. Parsing historical
    # revisions and unrelated sections was the main avoidable read cost.
    first=f'{start_year:04d}-01-01'
    last=str(min(as_of,v2_analysis.period_end(year,4 if period=='annual' else quarter)))
    cutoff=timestamp(str(as_of))
    def selected(conn,provider,allowed,scope=None):
        if not allowed:return {}
        query="SELECT id,external_id,reference_date,published_at,url FROM documents WHERE company_id=? AND provider=? AND demo=? AND published_at<=? AND reference_date BETWEEN ? AND ?"
        params=[cid,provider,int(demo),cutoff,first,last]
        if scope:query+=" AND scope=?";params.append(scope)
        # Fetch only metadata for relevant section names. Exact suffix matching
        # is applied in Python, including date/quarter validation.
        query+=" AND ("+" OR ".join("external_id LIKE ?" for _ in allowed)+") ORDER BY published_at,id"
        params.extend('%:'+k for k in allowed)
        latest={}
        for d in db.rows(conn,query,tuple(params)):
            kind=d['external_id'].split(':')[-1]
            if kind not in allowed:continue
            ref=date.fromisoformat(d['reference_date']);q=(ref.month+2)//3
            if period=='annual' and q!=4:continue
            latest[(kind,ref.year,q) if provider=='OpenDART 정기보고서 주요정보' else (kind,str(ref),0)]=d
        return latest
    def contents(conn,docs):
        ids=[d['id'] for d in docs.values()]
        if not ids:return {}
        return {r['id']:r['content'] for r in db.rows(conn,"SELECT id,content FROM documents WHERE id IN ("+','.join('?' for _ in ids)+")",tuple(ids))}
    with db.connection() as conn:
        latest=selected(conn,'OpenDART 정기보고서 주요정보',keys)
        fallback=selected(conn,'DART 정기보고서 상세',sections,'OFS')
        # In executive views structured rows are authoritative; avoid reading
        # fallback blobs for covered periods. The original reader returns
        # metadata for every period but only materializes the chosen period.
        raw=contents(conn,latest)
        structured_dates={d['reference_date'] for k,d in latest.items() if k[0]=='executives' and json.loads(raw[d['id']]).get('list')}
        chosen_date=str(original_date) if original_date else max((d['reference_date'] for d in fallback.values()),default='')
        selected_originals={k:d for k,d in fallback.items() if not (
            view in ('executives','staff') and d['reference_date'] in structured_dates or
            view=='staff-originals' and d['reference_date']!=chosen_date)}
        original_raw=contents(conn,selected_originals)
    result={key:[] for key in ENDPOINTS}
    for (key,y,q),d in sorted(latest.items()):
        result[key].append({'date':d['reference_date'],'source_id':d['id'],'url':d['url'],'receipt':d['external_id'].split(':')[0],
            'published_at':d['published_at'],'rows':json.loads(raw[d['id']]).get('list',[])})
    originals=[]
    for (section,y,q),d in sorted(fallback.items()):
        # Keep every original in full/default and raw-original views. On the
        # dedicated executive views only parse periods lacking structured data.
        if view in ('executives','staff') and d['id'] not in original_raw:continue
        originals.append({'section':section,'date':d['reference_date'],'source_id':d['id'],'blocks':blocks(original_raw[d['id']]) if d['id'] in original_raw else None,'url':d['url'],
            'receipt':d['external_id'].split(':')[0],'published_at':d['published_at']})
    intelligence=executive_intelligence.build(result,originals,period) if not ownership_only and view in ('all','executives','staff') else None
    deep=deep_analysis.governance(intelligence,store.documents(cid,str(as_of),True,demo),str(as_of)) if intelligence else None
    return {'data':result,'originals':originals,'executive_intelligence':intelligence,'deep_analysis':deep,'note':'정기보고서에 공시된 해당 법인 기준 · 연결 지표와 직접 합산하지 않습니다.'}

@router.get('/ownership/{cid}')
def ownership_graph(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
                    period:Period='annual',start_year:int=Query(ge=2015,le=2100),demo:bool=False):
    c=company(cid,demo)
    return ownership.build(c,disclosures(cid,as_of,year,quarter,period,start_year,demo,True))

async def collect_narrative(ctx,c):
    async with DartClient() as client:
        return await _collect_narrative(ctx,c,client)

async def _collect_narrative(ctx,c,client):
    q=4 if ctx.period=='annual' else ctx.quarter
    cutoff=ctx.as_of.strftime('%Y%m%d')
    with db.connection() as conn:
        docs=db.rows(conn,"SELECT external_id FROM documents WHERE company_id=? AND scope=? AND reference_date=? AND published_at<=? AND provider IN ('OpenDART','DART 공시 버전') ORDER BY published_at DESC,id DESC",(ctx.company_id,ctx.scope,str(v2_analysis.period_end(ctx.year,q)),timestamp(str(ctx.as_of))))
    receipt=next((d['external_id'] for d in docs if re.fullmatch(r'\d{14}',d['external_id']) and d['external_id'][:8]<=cutoff),None)
    if not receipt and c.get('corp_code'):
        filing=await client.periodic_filing(c['corp_code'],ctx.year,q,cutoff)
        receipt=filing.get('rcept_no') if filing else None
    if not receipt:raise ValueError('선택 기간 정기보고서 미확인')
    result=await client.business_sections(ctx.company_id,ctx.year,receipt,ctx.scope,q,BUSINESS_SECTIONS)
    return {'collected':len(result['document_ids']),'errors':result['gaps']}

@router.post('/narrative/collect')
async def narrative_collect(ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    return await asyncio.to_thread(job_start,tasks,'V2 사업내용 '+ctx.company_id,collect_narrative,ctx,c)

@router.get('/narrative/{cid}')
def narrative(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),scope:Scope='CFS',demo:bool=False,period:Period='quarter'):
    company(cid,demo)
    if period=='annual':quarter=4
    with db.connection() as conn:
        docs=db.rows(conn,"SELECT id,external_id,title,url,published_at,content FROM documents WHERE company_id=? AND demo=? AND scope=? AND reference_date=? AND published_at<=? AND provider='DART 사업보고서' ORDER BY published_at,id",(cid,int(demo),scope,str(v2_analysis.period_end(year,quarter)),timestamp(str(as_of))))
        # Only the latest receipt in this period, not mixed old and corrected sections.
        receipt=max((d['external_id'].split(':')[0] for d in docs),default='')
        latest={d['external_id'].split(':')[-1]:d for d in docs if d['external_id'].startswith(receipt+':')}
    result=[]
    for key in BUSINESS_SECTIONS:
        d=latest.get(key)
        if not d:continue
        result.append({'section':key,'blocks':blocks(d['content']),'source_id':d['id'],'url':d['url'],
                       'date':str(v2_analysis.period_end(year,quarter)),'published_at':d['published_at'][:10]})
    return result

def industry_key(ctx):
    return 'v2_industry_v1:'+hashlib.sha256(json.dumps(ctx.model_dump(mode='json'),sort_keys=True).encode()).hexdigest()

@router.get('/industry/auto/{cid}')
def industry_result(cid:str,as_of:date,year:int,quarter:int,period:Period='annual',scope:Scope='CFS',start_year:int=Query(ge=2015,le=2100),demo:bool=False):
    ctx=Context(company_id=cid,as_of=as_of,year=year,quarter=quarter,period=period,scope=scope,start_year=start_year,demo=demo)
    company(cid,demo)
    result=db.setting(industry_key(ctx),{'data':[],'matches':[],'errors':[]})
    if result.get('data') and not demo and period=='annual' and quarter==4:
        from .performance_advanced import industry_cross
        try:
            analysis=filing_analysis.build(cid,str(as_of),year,quarter,period,scope,demo,start_year)
            cross=industry_cross(result,analysis)
            result={**result,'cross':cross,
                    'cross_evidence':{e:analysis['evidence'][e] for e in {eid for r in cross for eid in r['evidence_ids']} if e in analysis['evidence']}}
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            result={**result,'cross':[],'cross_error':'동일 기준 연간 공시 비교 미확인'}
    return result

async def collect_industry(ctx):
    c=store.company(ctx.company_id)
    if not c.get('corp_code'):
        await DartClient().ensure_catalog();c=store.company(ctx.company_id)
    # Prefer verified product/segment lines for the selected report period.
    def labels_from_business():
        d=business(ctx.company_id,ctx.as_of,ctx.year,ctx.quarter,ctx.period,ctx.scope,ctx.start_year,ctx.demo)
        return list(dict.fromkeys(str(r['name']) for g in d['business'] if g.get('key') in ('product','segment')
          for y in [next((y for y in reversed(g['years']) if y['rows']),{'rows':[]})] for r in y['rows']))
    labels=await asyncio.to_thread(labels_from_business)
    # If financial comparison data are unavailable, look for product names in the latest official product section.
    if not industry_auto.classify(labels) and c.get('corp_code'):
        client=DartClient()
        for y,q in prepare_periods(ctx,'business')[:4]:
            filing=await client.periodic_filing(c['corp_code'],y,q,ctx.as_of.strftime('%Y%m%d'))
            if not filing:continue
            await client.business_sections(ctx.company_id,y,filing['rcept_no'],ctx.scope,q,('주요제품및서비스',))
            with db.connection() as conn:
                row=conn.execute("SELECT content FROM documents WHERE company_id=? AND provider='DART 사업보고서' AND scope=? AND external_id=? ORDER BY id DESC LIMIT 1",(ctx.company_id,ctx.scope,filing['rcept_no']+':business:주요제품및서비스')).fetchone()
            if row:
                for block in blocks(row['content']):
                    if block['type']=='table':
                        labels.extend(cell['text'] for row in block['rows'] for cell in row if 0<len(cell['text'])<=60)
                if industry_auto.classify(labels):break
    cutoff=min(ctx.as_of,v2_analysis.period_end(ctx.year,4 if ctx.period=='annual' else ctx.quarter),date.today())
    try: result=await industry_auto.collect(labels,str(ctx.start_year)+'01',cutoff.strftime('%Y%m'))
    except external_data.SourceError as e:result={'data':[],'matches':industry_auto.classify(labels),'errors':[str(e)]}
    remember(industry_key(ctx),result)
    return {'collected':sum(len(d['series']) for d in result['data']),'errors':result['errors']}

class KosisRequest(StrictModel):
    org:str; table:str; item:str; objects:list[str]=Field(max_length=8)
    start:str=Field(pattern=r'^\d{6}$');end:str=Field(pattern=r'^\d{6}$')
class EcosRequest(StrictModel):
    table:str;item:str;cycle:Literal['D','M','Q','A'];start:str;end:str

@router.get('/industry/search')
async def industry_search(q:str=Query(min_length=2,max_length=80)):
    try:return await external_data.kosis_search(q)
    except external_data.SourceError as e:raise ValueError(str(e)) from None

@router.post('/industry/kosis')
async def industry_kosis(payload:KosisRequest):
    try:return await external_data.kosis_series(payload.org,payload.table,payload.item,payload.objects,payload.start,payload.end)
    except external_data.SourceError as e:raise ValueError(str(e)) from None

@router.post('/industry/ecos')
async def industry_ecos(payload:EcosRequest):
    try:return await external_data.ecos_series(payload.table,payload.item,payload.cycle,payload.start,payload.end)
    except external_data.SourceError as e:raise ValueError(str(e)) from None

# Automatic, bounded preparation of data behind each dashboard. Existing
# authenticated read APIs remain fast and display data already collected.
class PreparationLanes:
    """Serialize all preparation for one company; at most two companies at once."""
    def __init__(self):
        self.loop=None
        self.capacity=None
        self.entries={}

    @asynccontextmanager
    async def hold(self,cid):
        loop=asyncio.get_running_loop()
        if self.loop is not loop:
            # A server uses one event loop; tests/restarts may create a new one.
            if self.entries:raise RuntimeError('Preparation lanes are active on another loop')
            self.loop=loop
            self.capacity=asyncio.Semaphore(2)
        entry=self.entries.setdefault(cid,[asyncio.Lock(),0])
        entry[1]+=1
        try:
            # Same-company waiters must not consume slots for other companies.
            async with entry[0]:
                async with self.capacity:
                    yield
        finally:
            entry[1]-=1
            if not entry[1]:self.entries.pop(cid,None)

PREPARE_LANES=PreparationLanes()

def prepare_periods(ctx,kind):
    endq=4 if ctx.period=='annual' else ctx.quarter
    first=max(2015,ctx.start_year-(1 if ctx.period in ('ttm','quarter','ytd') else 0))
    periods=[(y,q) for y in range(first,ctx.year+1)
             for q in ([4] if ctx.period=='annual' else range(1,5))
             if (y,q)<=(ctx.year,endq) and (date(y,1,1) if ctx.period=='annual' else v2_analysis.period_end(y,q))<=min(ctx.as_of,date.today())]
    if kind=='narrative':return [(ctx.year,endq)] if (ctx.year,endq) in periods else []
    return list(reversed(periods))

async def prepare_filing_data(ctx,kind):
    async with DartClient() as client:
        return await _prepare_filing_data(ctx,kind,client)

async def _prepare_filing_data(ctx,kind,client):
    errors=[];count=0;results=[]
    # Prevent simultaneous duplicate syncs while switching views.
    track='financial' if kind=='financial' else kind
    job_progress.step(track,'동시 공시 수집 작업 순서 대기 중')
    async with PREPARE_LANES.hold(ctx.company_id):
        job_progress.step(track,'기업 고유번호 및 저장 자료 확인 중')
        c=store.company(ctx.company_id)
        if not c.get('corp_code'):
            await client.ensure_catalog()
            c=store.company(ctx.company_id)
        if not c.get('corp_code'):return {'collected':0,'errors':['기업 고유번호 미확인']}
        periods=prepare_periods(ctx,kind)
        # First guarantee statement coverage for EVERY requested period before
        # any optional narrative or notes collection can exhaust API capacity.
        ready=[];provider_blocked=None
        for index,(y,q) in enumerate(periods,1):
            period=f'{y}년' if ctx.period=='annual' else f'{y}년 Q{q}'
            try:
                job_progress.step(track,f'기본 재무정보 {index}/{len(periods)}기간 · 보관 공시 및 필수 계정 확인 중',period=period)
                coverage=await asyncio.to_thread(client.period_coverage,ctx.company_id,y,q,ctx.scope,False,False,str(ctx.as_of))
                receipt=coverage.get('receipt')
                status='reused'
                result=coverage
                if coverage.get('scope_status')=='scope_mismatch':
                    status='scope_mismatch'
                    result=coverage|{'message':'공시 원문에서 확인된 재무 범위 불일치'}
                elif not receipt or coverage.get('core_gaps',coverage['gaps']):
                    job_progress.step(track,'공식 재무제표 조회·수치 추출 중',period=period)
                    if provider_blocked and not receipt:
                        result={'status':'source_unavailable','core_status':coverage.get('core_status','unverified'),
                                'core_gaps':coverage.get('core_gaps',[]),'message':provider_blocked}
                    else:result=await client.sync(ctx.company_id,y,q,ctx.scope,as_of=str(ctx.as_of))
                    receipt=result.get('receipt') or receipt
                    status=result.get('status','source_error')
                core_status=result.get('core_status')
                if status in ('collected','reused') and core_status in ('partial','unverified'):
                    status='partial'
                message=result.get('message','')
                if core_status in ('partial','unverified') and status!='scope_mismatch':
                    message='기본 재무정보 미확보: '+', '.join(result.get('core_gaps',[]))+((' · '+message) if message else '')
                entry={'year':y,'quarter':q,'status':status,'message':message,
                       'available_scope':result.get('available_scope'),'receipt':receipt,
                       'core_status':core_status,'core_gaps':result.get('core_gaps',[]),
                       'optional_gaps':result.get('optional_gaps',[]),'balance_check':result.get('balance_check')}
                results.append(entry)
                if status=='collected':count+=1
                elif status=='partial':
                    count+=int(bool(result.get('facts')));errors.append(f'{y}.{q*3:02d} {message}')
                elif status!='reused':errors.append(f'{y}.{q*3:02d} {message or status}')
                if result.get('balance_check')=='review':
                    errors.append(f'{y}.{q*3:02d} 자산·부채·자본 합계 불일치 · 원문 검토 필요')
                if receipt and receipt[:8]<=ctx.as_of.strftime('%Y%m%d') and status!='scope_mismatch':
                    ready.append((y,q,receipt,entry,result.get('basis')=='audit' or result.get('provider')=='DART 감사보고서'))
            except DartUnavailable as e:
                provider_blocked=str(e)
                errors.append(str(e))
                results.append({'year':y,'quarter':q,'status':'source_unavailable','message':str(e),'core_status':'unverified'})
                # Continue with stored periods. Do not consume further authenticated
                # capacity once the provider is unavailable; known receipts may
                # still be recovered through the viewer by the collector.
                continue
            except (DartError,ValueError) as e:
                errors.append(f'{y}.{q*3:02d} {e}')
                results.append({'year':y,'quarter':q,'status':'source_error','message':str(e),'core_status':'unverified'})
            except Exception as exc:
                logging.getLogger(__name__).error('ARGOS core period %s/%s %s %s',y,q,kind,type(exc).__name__)
                errors.append(f'{y}.{q*3:02d} 시스템 처리 오류 · {type(exc).__name__}')
                results.append({'year':y,'quarter':q,'status':'system_error','message':type(exc).__name__,'core_status':'unverified'})
        for y,q,receipt,entry,is_audit in ready:
            period=f'{y}년' if ctx.period=='annual' else f'{y}년 Q{q}'
            try:
                # Retry optional financial accounts only after the core pass.
                if entry['status']=='reused' and entry.get('optional_gaps'):
                    job_progress.step(track,'현금흐름·투자계정 추가 확인 중',period=period)
                    supplemental=await client.sync(ctx.company_id,y,q,ctx.scope,as_of=str(ctx.as_of))
                    if supplemental.get('receipt')==receipt:
                        entry['optional_gaps']=supplemental.get('optional_gaps',entry['optional_gaps'])
                if entry.get('optional_gaps'):
                    errors.append(f'{y}.{q*3:02d} '+', '.join(entry['optional_gaps']))
                if is_audit:continue
                if kind in ('business','narrative','deep'):
                    headings=BUSINESS_SECTIONS if kind in ('narrative','deep') else ('주요제품및서비스','매출및수주상황','원재료및생산설비','주요계약및연구개발활동') if q==4 else ('주요제품및서비스','매출및수주상황','원재료및생산설비')
                    job_progress.step(track,'사업보고서 원문 수집·표 구조화 중',period=period)
                    section=await client.business_sections(ctx.company_id,y,receipt,ctx.scope,q,headings)
                    count+=len(section['document_ids'])
                    errors.extend(f'{y}.{q*3:02d} {x}' for x in section['gaps'])
                    if kind in ('business','deep'):
                        job_progress.step(track,'재무제표 주석 보관 상태 확인 중',period=period)
                        notes=await asyncio.to_thread(client.period_coverage,ctx.company_id,y,q,ctx.scope,True,False,str(ctx.as_of))
                        if not notes.get('notes'):
                            try:
                                job_progress.step(track,'재무제표 주석 원문 수집·파싱 중',period=period)
                                await client.document(ctx.company_id,receipt,ctx.scope,prefer_viewer=True);count+=1
                            except (DartError,ValueError):errors.append(f'{y}.{q*3:02d} 주석 미확인')
                    if kind=='business' and (y,q)==periods[0]:
                        # Fill narrative gaps only for the focal filing. The
                        # standard receipt cache skips sections already saved.
                        with db.connection() as conn:
                            cached=conn.execute("""SELECT n.body,n.locator,n.document_id FROM notes n JOIN documents d ON d.id=n.document_id
                                WHERE d.company_id=? AND d.scope=? AND d.provider='DART 사업보고서'
                                AND d.external_id LIKE ? AND d.published_at<=? ORDER BY n.id LIMIT 35""",
                                (ctx.company_id,ctx.scope,receipt+':business:%',timestamp(str(ctx.as_of)))).fetchall()
                        if not any(deep_analysis.REASON.search(row['body']) and deep_analysis.CHANGE.search(row['body']) for row in cached):
                            additional=tuple(k for k in ('사업의개요','기타참고사항') if k not in headings)
                            if additional:
                                job_progress.step(track,'심층 분석 관련 사업 문맥 확인 중',period=period)
                                extra=await client.business_sections(ctx.company_id,y,receipt,ctx.scope,q,additional)
                                count+=len(extra['document_ids'])
                                errors.extend(f'{y}.{q*3:02d} 심층 문맥 {x}' for x in extra['gaps'])
            except (DartError,ValueError) as e:
                errors.append(f'{y}.{q*3:02d} 보충 자료: {e}')
                if isinstance(e,DartUnavailable):break
            except Exception as exc:
                logging.getLogger(__name__).error('ARGOS supplemental period %s/%s %s %s',y,q,kind,type(exc).__name__)
                errors.append(f'{y}.{q*3:02d} 보충 자료 처리 오류 · {type(exc).__name__}')
    job_progress.step(track,'기간별 공시 확인 처리 종료')
    return {'collected':count,'errors':errors,'results':results}

async def collect_production(ctx):
    async with DartClient() as client:
        return await _collect_production(ctx,client)

async def _collect_production(ctx,client):
    actual(ctx)
    count=0;errors=[]
    logger=logging.getLogger('uvicorn.error')
    # Direct periodic-report discovery; no need to re-collect the financial
    # statements simply to access the manufacturing section.
    c=store.company(ctx.company_id)
    if not c.get('corp_code'):
        await client.ensure_catalog();c=store.company(ctx.company_id)
    if not c.get('corp_code'):return {'collected':0,'errors':['기업 고유번호 미확인']}
    for y,q in prepare_periods(ctx,'production'):
        if y<ctx.start_year:continue
        if q==4 and date(y+1,1,1)>ctx.as_of:continue
        try:
            job_progress.step('production','정기보고서 생산설비 항목 탐색 중',period=f'{y}년 Q{q}')
            filing=await client.periodic_filing(c['corp_code'],y,q,ctx.as_of.strftime('%Y%m%d'))
            if not filing:continue
            receipt=str(filing.get('rcept_no',''))
            if not re.fullmatch(r'\d{14}',receipt) or receipt[:8]>ctx.as_of.strftime('%Y%m%d'):continue
            job_progress.step('production','생산설비 원문 수집·표 구조화 중',period=f'{y}년 Q{q}')
            result=await client.business_sections(ctx.company_id,y,receipt,ctx.scope,q,(production.SECTION,))
            count+=len(result['document_ids'])
            errors.extend(f'{y}.{q*3:02d} {e}' for e in result['gaps'])
            logger.info('ARGUS production %s %s Q%s source=%s',ctx.company_id,y,q,len(result['document_ids']))
        except DartUnavailable as e:
            errors.append(str(e));break
        except (DartError,ValueError) as e:
            errors.append(f'{y}.{q*3:02d} {e}')
    return {'collected':count,'errors':errors}

@router.get('/research-workforce/{cid}')
def research_workforce_view(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
                            period:Period='annual',scope:Scope='CFS',start_year:int=Query(ge=2015,le=2100),
                            demo:bool=False,peer_ids:list[str]=Query(default=[],max_length=4)):
    return research_workforce.build(cid,as_of,year,quarter,period,scope,start_year,demo,peer_ids)

class ResearchImport(StrictModel):
    csv_text:str=Field(min_length=1,max_length=250_000)
    confirmed:bool=False

@router.post('/research-workforce/{cid}/import')
def register_research_workforce(cid:str,payload:ResearchImport):
    return research_import.register(cid,payload.csv_text,payload.confirmed)


async def collect_research_workforce(ctx):
    """Only the annual R&D section and, when necessary, the entity staff source.
    No peer network collection, no concurrent external requests.
    """
    c=actual(ctx);count=0;errors=[];receipts={}
    last=research_workforce.last_year(ctx.year,ctx.quarter,ctx.period,ctx.as_of)
    if last<ctx.start_year:return {'collected':0,'errors':[]}
    async with DartClient() as client:
        if not c.get('corp_code'):
            await client.ensure_catalog();c=store.company(ctx.company_id)
        if not c.get('corp_code'):return {'collected':0,'errors':['기업 고유번호 미확인']}
        for y in range(last,ctx.start_year-1,-1):
            try:
                filing=await client.periodic_filing(c['corp_code'],y,4,ctx.as_of.strftime('%Y%m%d'))
                receipt=str(filing.get('rcept_no','')) if filing else ''
                if not re.fullmatch(r'\d{14}',receipt) or receipt[:8]>ctx.as_of.strftime('%Y%m%d'):
                    errors.append(f'{y}년 사업보고서 미확인');continue
                receipts[y]=receipt
                # Reuse other-scope copies of the identical receipt: the
                # actual scope is determined from the report, not its saved label.
                with db.connection() as conn:
                    saved=conn.execute("""SELECT id FROM documents WHERE company_id=? AND provider='DART 사업보고서'
                        AND source_type='기업 공시' AND external_id=? AND published_at<=? LIMIT 1""",
                        (ctx.company_id,receipt+':business:'+research_workforce.SECTION,timestamp(str(ctx.as_of)))).fetchone()
                if saved:count+=1;continue
                result=await client.business_sections(ctx.company_id,y,receipt,ctx.scope,4,(research_workforce.SECTION,))
                count+=len(result['document_ids'])
                errors.extend(f'{y}년 {e}' for e in result['gaps'])
            except DartUnavailable as e:
                errors.append(str(e));return {'collected':count,'errors':errors}
            except (DartError,ValueError) as e:errors.append(f'{y}년 연구개발 원문 미확인: {e}')
        if ctx.scope=='OFS':
            history=await asyncio.to_thread(research_workforce.saved_inputs,ctx.company_id,max(2015,ctx.start_year-3),last,ctx.as_of,ctx.scope,ctx.demo)
            for y,receipt in receipts.items():
                info=history.get(y,{})
                if info.get('actual') or info.get('conflict'):continue
                # An existing valid historical estimate needs no additional
                # payroll source. Otherwise look for the actual research job family first.
                if research_workforce.calculate(info,history,[],ctx.scope)['value'] is not None:continue
                try:
                    annual=ctx.model_copy(update={'year':y,'quarter':4,'period':'annual','start_year':y})
                    staff=await _collect_disclosures(annual,c,'staff-employees',client)
                    count+=staff['collected']
                    # If employee data established a research count, stop.
                    current=await asyncio.to_thread(research_workforce.saved_inputs,ctx.company_id,y,y,ctx.as_of,ctx.scope,ctx.demo)
                    point=current.get(y,{})
                    if point.get('actual') or point.get('conflict') or point.get('salary'):continue
                    if not any(point.get(k) and point[k]['scope']=='OFS' and point[k]['value']>0 for k in ('rd_personnel','rd_total')):continue
                    # Use the original salary table only, not undocumented
                    # monetary units in the staff API. Prefer the narrow section.
                    nodes=await client.viewer_nodes(receipt)
                    heading=next((h for h in ('직원현황','임원및직원등의현황') if sum(t==h for t,_ in nodes)==1),None)
                    if heading:
                        ret=await client.business_sections(ctx.company_id,y,receipt,'OFS',4,(heading,),detail=True)
                        count+=len(ret['document_ids'])
                except DartUnavailable as e:
                    errors.append(str(e));break
                except (DartError,ValueError) as e:
                    errors.append(f'{y}년 직원 자료 보완 미확인: {e}')
    return {'collected':count,'errors':errors}


SUPPLEMENTAL_LOCK=asyncio.Lock()
async def collect_supplemental(ctx):
    # Separate admission control: do not queue optional jobs behind the core lock.
    try:await asyncio.wait_for(SUPPLEMENTAL_LOCK.acquire(),timeout=2)
    except asyncio.TimeoutError:return {'collected':0,'errors':['다른 추가 탐색이 진행 중입니다. 기존 자료는 유지됩니다.']}
    try:
        def labels():
            c=store.company(ctx.company_id)
            out=[c.get('industry') or '']
            # Reuse verified focal product/segment names. No issuer-name guesses.
            try:
                d=filing_analysis.build(ctx.company_id,str(ctx.as_of),ctx.year,ctx.quarter,ctx.period,ctx.scope,ctx.demo,ctx.start_year)
                out.extend(str(r['name']) for g in d.get('business',[]) if g.get('key') in ('product','segment')
                    for y in g.get('years',[]) if y.get('year')==ctx.year for r in y.get('rows',[]) if r.get('name'))
            except (ValueError,KeyError,TypeError):pass
            # Product section can exist even without a numerical breakdown.
            with db.connection() as conn:
                row=conn.execute("SELECT content FROM documents WHERE company_id=? AND scope=? AND provider='DART 사업보고서' AND external_id LIKE '%:business:주요제품및서비스' AND reference_date LIKE ? AND published_at<=? ORDER BY published_at DESC LIMIT 1",
                    (ctx.company_id,ctx.scope,str(ctx.year)+'-%',timestamp(str(ctx.as_of)))).fetchone()
            if row:
                for block in blocks(row['content']):
                    if block['type']=='table':
                        out.extend(cell['text'] for row in block['rows'] for cell in row if 0<len(cell['text'])<=60)
            return list(dict.fromkeys(out))[:200]
        return await supplemental.collect(ctx,await asyncio.to_thread(labels))
    finally:SUPPLEMENTAL_LOCK.release()

async def prepare_data(ctx,kind):
    if kind=='deep-sources':return await collect_supplemental(ctx)
    if kind=='deep':
        # Bound supplementary investigation to the focal period and comparable
        # prior period. Reuse receipts and the existing collection lock.
        focused=ctx.model_copy(update={'start_year':max(ctx.start_year,ctx.year-1)})
        base=await prepare_filing_data(focused,'deep')
        extra=await collect_supplemental(ctx)
        return {'collected':base['collected']+extra['collected'],'errors':base['errors']+extra['errors'],'results':base.get('results',[])}
    if kind=='market':
        # Market prices and monetary denominators are independent; retain partial results.
        async def safe(operation):
            try:return await operation
            except (DartError,external_data.SourceError,ValueError) as e:return {'collected':0,'errors':[str(e)]}
        financial,market=await asyncio.gather(safe(prepare_filing_data(ctx,'financial')),safe(collect_market(ctx,store.company(ctx.company_id))))
        return {'collected':financial['collected']+market['collected'],
                'errors':financial['errors']+market['errors'],'results':financial.get('results',[])}
    if kind=='research-workforce':
        async with PREPARE_LANES.hold(ctx.company_id):
            return await collect_research_workforce(ctx)
    if kind=='debt':
        job_progress.step('debt','동시 공시 수집 작업 순서 대기 중')
        async with PREPARE_LANES.hold(ctx.company_id):
            return await debt_intelligence.collect(ctx.company_id,ctx.as_of)
    if kind in ('industry','production'):
        job_progress.step(kind,'동시 공시 수집 작업 순서 대기 중')
        async with PREPARE_LANES.hold(ctx.company_id):
            job_progress.step(kind,'공식 산업·생산 자료 확인 중')
            return await (collect_industry(ctx) if kind=='industry' else collect_production(ctx))
    if kind=='narrative':
        job_progress.step(kind,'동시 공시 수집 작업 순서 대기 중')
        async with PREPARE_LANES.hold(ctx.company_id):
            job_progress.step(kind,'사업보고서 원문 조회 중')
            c=store.company(ctx.company_id)
            if not c.get('corp_code'):
                await DartClient().ensure_catalog();c=store.company(ctx.company_id)
            return await collect_narrative(ctx,c)
    if kind in ('staff','investments','ownership',*STAFF_KINDS):
        job_progress.step(kind,'동시 공시 수집 작업 순서 대기 중')
        async with PREPARE_LANES.hold(ctx.company_id):
            job_progress.step(kind,'기업 고유번호 및 공시 확인 중')
            c=store.company(ctx.company_id)
            if not c.get('corp_code'):
                await DartClient().ensure_catalog();c=store.company(ctx.company_id)
            return await collect_disclosures(ctx,c,kind)
    return await prepare_filing_data(ctx,kind)

@router.post('/prepare/{kind}')
async def prepare(kind:Literal['deep','deep-sources','financial','market','business','narrative','staff','staff-employees','staff-executives','staff-pay','staff-originals','investments','industry','production','ownership','debt','research-workforce','patents','public-profile','public-factories','public-employment','public-finance'],ctx:Context,tasks:BackgroundTasks,refresh:bool=False):
    c=actual(ctx)
    if kind=='patents':
        # Automatic and explicit collection use the same operation key so they
        # cannot overlap for a company and patent search range.
        operation=f'patent:{ctx.company_id}:{ctx.start_year}:{ctx.year}'
        with db.connection() as conn:
            running=conn.execute("SELECT id,started_at FROM jobs WHERE operation=? AND status='running'",(operation,)).fetchone()
        if running:return {'job_id':running['id'],'status':'running','operation':operation,'started_at':running['started_at']}
        reused=patent_intelligence.auto_reuse(ctx,c)
        if reused is not None:return reused
        return await asyncio.to_thread(job_start,tasks,operation,patent_intelligence.collect_auto,ctx,c)
    if kind.startswith('public-'):
        group=kind.removeprefix('public-')
        operation=public_data.operation_key(ctx,group)
        with db.connection() as conn:
            running=conn.execute("SELECT id,started_at FROM jobs WHERE operation=? AND status='running'",(operation,)).fetchone()
        if running:return {'job_id':running['id'],'status':'running','operation':operation,'started_at':running['started_at']}
        due,errors=public_data.auto_plan(ctx,c,group)
        if not due:return {'status':'failed' if errors else 'completed','detail':{'collected':0,'errors':errors}}
        return await asyncio.to_thread(job_start,tasks,operation,public_data.collect_auto,ctx,c,group)
    fingerprint=hashlib.sha256(json.dumps(ctx.model_dump(mode='json'),sort_keys=True).encode()).hexdigest()[:20]
    operation=f'V2 자동 수집 {ctx.company_id} {kind} {fingerprint}'+(' market-v5' if kind=='market' else ' detail-v6' if kind in ('staff','investments','narrative','industry','production',*STAFF_KINDS) else ' ownership-v2' if kind=='ownership' else ' debt-v4' if kind=='debt' else '')+(' collection-v9' if kind in ('business','market','financial') else '')
    if kind=='deep-sources':operation=f'V2 심층 추가 탐색 {ctx.company_id} {ctx.scope} {ctx.year} {ctx.as_of} v3'
    with db.connection() as conn:
        existing=conn.execute("SELECT id,status,started_at,finished_at,detail FROM jobs WHERE operation=? ORDER BY id DESC LIMIT 1",(operation,)).fetchone()
    if existing:
        if existing['status']=='running':return {'job_id':existing['id'],'status':'running','operation':operation,'started_at':existing['started_at']}
        if not refresh and existing['status'] in (('completed','partial','failed') if kind=='deep-sources' else ('completed','partial')) and existing['finished_at']:
            try:finished=datetime.fromisoformat(existing['finished_at'].replace('Z','+00:00'))
            except (ValueError,TypeError):finished=None
            detail=db.job_detail(existing['detail'])
            if finished is not None:
                if finished.tzinfo is None:finished=finished.replace(tzinfo=timezone.utc)
                age=datetime.now(timezone.utc)-finished
                incomplete_core=any(r.get('core_status') in ('partial','unverified') or r.get('status') in
                                    ('source_unavailable','source_error','parse_error','currency_unverified','system_error','revision_pending','after_cutoff','no_data')
                                    for r in detail.get('results',[])) if detail else False
                ttl=timedelta(minutes=2) if incomplete_core else timedelta(hours=6)
                if detail and timedelta(0)<=age<ttl:
                    return {'job_id':existing['id'],'status':existing['status'],'detail':detail}
    return await asyncio.to_thread(job_start,tasks,operation,prepare_data,ctx,kind)

async def probe_collection_regression():
    """Bounded deployment smoke test; test targets are not parser exceptions."""
    logger=logging.getLogger('uvicorn.error')
    if db.setting('v2_collection_probe_v7') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    remember('v2_collection_probe_v7',True)
    today=date.today()
    # Use the most recently available annual filings; for non-December audits
    # test the current ending year as well as the prior year if not yet filed.
    annual=today.year-1
    def legal_name(n):return re.sub(r'주식회사|\(주\)|㈜|\s','',n)
    targets=[(('엔켐',),annual), (('한국알콜','한국알콜산업'),annual), (('퓨릿',),annual),
             (('동우화인켐',),today.year), (('삼성전자',),annual)]
    try:
        await DartClient().ensure_catalog()
        with db.connection() as conn:
            catalog=db.rows(conn,"SELECT id,name,corp_code,stock_code FROM companies WHERE demo=0 AND corp_code IS NOT NULL AND (name LIKE '%엔켐%' OR name LIKE '%한국알콜%' OR name LIKE '%퓨릿%' OR name LIKE '%동우화인켐%' OR name LIKE '%삼성전자%')")
        for names,year in targets:
            candidates=[c for c in catalog if legal_name(c['name']) in names]
            if len(candidates)!=1:
                logger.warning('ARGUS collection probe %s identity matches=%s',names[0],len(candidates));continue
            c=candidates[0]
            try:
                ctx=Context(company_id=c['id'],as_of=today,year=year,quarter=4,period='annual',scope='CFS',start_year=year)
                result=await prepare_filing_data(ctx,'business')
                if any(x.get('available_scope')=='OFS' for x in result.get('results',[])):
                    ctx=ctx.model_copy(update={'scope':'OFS'})
                    result=await prepare_filing_data(ctx,'business')
                data=await asyncio.to_thread(v2_analysis.build,c['id'],str(today),year,4,'annual',ctx.scope,False,year)
                row=data['rows'][0]
                if c.get('stock_code'):
                    breakdown=await asyncio.to_thread(business,c['id'],today,year,4,'annual',ctx.scope,year,False)
                    counts={g['key']:sum(len(y['rows']) for y in g['years']) for g in breakdown['business']}
                else:counts={}
                logger.info('ARGUS collection probe %s corp=%s scope=%s date=%s revenue=%s OP=%s breakdown=%s status=%s',names[0],c['corp_code'],ctx.scope,row['date'],row['values']['revenue'],row['values']['operating_profit'],counts,[x.get('status') for x in result.get('results',[])])
            except Exception as exc:
                logger.warning('ARGUS collection probe %s failed (%s)',names[0],type(exc).__name__)
    except Exception as exc:
        logger.warning('ARGUS collection probe unavailable (%s)',type(exc).__name__)


async def probe_production_services():
    logger=logging.getLogger('uvicorn.error')
    if db.setting('v2_production_probe_v1') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    remember('v2_production_probe_v1',True)
    today=date.today();y=today.year-1 if today.month>=4 else today.year-2
    try:
        for year,q in [(y,4),(today.year,1),(today.year,2),(today.year,3)]:
            if q==4 and date(year+1,1,1)>today or v2_analysis.period_end(year,q)>today:continue
            ctx=Context(company_id='enchem',as_of=today,year=year,quarter=q,period='annual' if q==4 else 'quarter',scope='CFS',start_year=year)
            c=store.company(ctx.company_id)
            client=DartClient()
            if not c.get('corp_code'):
                await client.ensure_catalog();c=store.company(ctx.company_id)
            filing=await client.periodic_filing(c['corp_code'],year,q,today.strftime('%Y%m%d'))
            if not filing:continue
            report=await client.business_sections(ctx.company_id,year,filing['rcept_no'],ctx.scope,q,(production.SECTION,))
            data=await asyncio.to_thread(production.series,'enchem',today,year,q,ctx.period,'CFS',year,False)
            point=next((p for p in data['points'] if p['date']==str(v2_analysis.period_end(year,q))),{})
            rates=[(p['branch'],p['site'],p['value'],p['status']) for p in point.get('production',[]) if p['metric']=='가동률']
            logger.info('ARGUS production probe enchem %s Q%s sections=%s rates=%s',year,q,len(report['document_ids']),rates)
    except Exception as e:
        logger.warning('ARGUS production probe failed (%s)',type(e).__name__)

async def probe_ownership_services():
    """Verify one annual and latest filed quarter with actual DART data."""
    logger=logging.getLogger('uvicorn.error')
    if db.setting('v2_ownership_probe_v2') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    remember('v2_ownership_probe_v2',True)
    today=date.today();y=today.year-1 if today.month>=4 else today.year-2
    try:
        client=DartClient();c=store.company('enchem')
        if not c.get('corp_code'):
            await client.ensure_catalog();c=store.company('enchem')
        for year,q in [(y,4),(today.year,3)]:
            if v2_analysis.period_end(year,q)>today:continue
            ctx=Context(company_id='enchem',as_of=today,year=year,quarter=q,period='annual' if q==4 else 'quarter',scope='CFS',start_year=year)
            result=await collect_disclosures(ctx,c,'ownership')
            graph=ownership_graph('enchem',today,year,q,ctx.period,year,False)
            point=next((p for p in graph['periods'] if p['date']==str(v2_analysis.period_end(year,q))),{})
            logger.info('ARGUS ownership probe enchem %s Q%s holders=%s direct=%s indirect=%s unlinked=%s supplement=%s minority=%s errors=%s',year,q,len(point.get('shareholders',[])),len(point.get('investments',[])),len(point.get('indirect',[])),len(point.get('unlinked',[])),len(point.get('supplementary_shareholders',[])),len(point.get('minority_shareholders',[])),len(result['errors']))
    except Exception as e:
        logger.warning('ARGUS ownership probe failed (%s)',type(e).__name__)

async def probe_detail_services():
    logger=logging.getLogger('uvicorn.error')
    if db.setting('v2_detail_probe_v1'):return
    remember('v2_detail_probe_v1',True)
    today=date.today()
    y=today.year-1 if today.month>=4 else today.year-2
    ctx=Context(company_id='enchem',as_of=today,year=y,quarter=4,period='annual',scope='CFS',start_year=y)
    if os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY'):
        try:
            client=DartClient()
            await client.ensure_catalog()
            c=store.company('enchem')
            if c.get('corp_code'):
                for kind in ('staff','investments'):
                    result=await collect_disclosures(ctx,c,kind)
                    logger.info('ARGUS detail probe enchem %s collected=%s errors=%s',kind,result['collected'],len(result['errors']))
        except Exception as e:
            logger.warning('ARGUS detail probe enchem failed (%s)',type(e).__name__)
    if external_data.key_config('KOSIS'):
        try:
            # Use the example business products only as a connectivity/metadata test;
            # company dashboard mapping itself always derives from official disclosures.
            result=await industry_auto.collect(['전해액','NMP'],str(y)+'01',str(y)+'12')
            logger.info('ARGUS industry probe data=%s errors=%s',sum(len(d['series']) for d in result['data']),'; '.join(result['errors']))
        except external_data.SourceError as e:logger.warning('ARGUS industry probe %s',e)
        except Exception as e:logger.warning('ARGUS industry probe failed (%s)',type(e).__name__)

@router.get('/debt/{cid}')
def debt_report(cid:str,as_of:date,demo:bool=False):
    company(cid,demo)
    return debt_intelligence.build(cid,as_of,demo)

class LiquiditySettings(StrictModel):
    as_of:date
    demo:bool=False
    cfo_decline:float=Field(default=30,ge=0,le=100)
    collection_delay_days:int=Field(default=60,ge=0,le=365)
    refinance_pct:float=Field(default=0,ge=0,le=100)
    put_pct:float=Field(default=100,ge=0,le=100)
    receivable_recovery_pct:float=Field(default=0,ge=0,le=100)
    receivable_days:int=Field(default=30,ge=0,le=365)

@router.post('/liquidity/{cid}')
def liquidity_projection(cid:str,payload:LiquiditySettings):
    company(cid,payload.demo)
    settings={k:getattr(payload,k) for k in ('cfo_decline','collection_delay_days','refinance_pct','put_pct','receivable_recovery_pct','receivable_days')}
    return debt_intelligence.build(cid,payload.as_of,payload.demo,replay=False,settings=settings)['dynamic']

async def probe_debt_services():
    logger=logging.getLogger('uvicorn.error')
    if db.setting('v2_debt_probe_v3') or not (os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')):return
    remember('v2_debt_probe_v3',True)
    try:
        today=date.today()
        result=await debt_intelligence.collect('enchem',today)
        for cutoff in [date(2025,12,31),date(2026,3,31),date(2026,6,30),date(2026,9,30),date(2026,11,16),date(2026,12,8),today]:
            if cutoff>today:continue
            d=await asyncio.to_thread(debt_intelligence.build,'enchem',cutoff,False,False)
            logger.info('ARGUS debt probe enchem %s grade=%s rounds=%s terms=%s cash=%s 30d=%s coverage=%s events=%s errors=%s',
                        cutoff,d['grade'],d['coverage']['count'],d['coverage']['terms'],d['cash'].get('cash'),d['bands'][0]['due'],d['bands'][0]['coverage'],
                        [e['event_type'] for e in d['events']],len(result['errors']))
            logger.info('ARGUS dynamic probe enchem %s note_tables=%s note_status=%s first_gap=%s max_gap=%s full30=%s',cutoff,len(d['dynamic']['contractual'].get('tables',[])),d['dynamic']['contractual'].get('status'),d['dynamic']['summary']['first_gap'],d['dynamic']['summary']['max_gap'],d['dynamic']['full_horizons'][0]['gap'])
            logger.info('ARGUS debt probe enchem %s instruments=%s schedule=%s',cutoff,
                        [(x['round'],x['kind'],x['balance'],x['put_status']) for x in d['instruments']],
                        [(x['round'],x['date'],x['amount']) for x in d['scheduled']][:12])
        peer='dongjin'
        r=await debt_intelligence.collect(peer,today)
        p=await asyncio.to_thread(debt_intelligence.build,peer,today,False,False)
        logger.info('ARGUS dynamic peer probe %s grade=%s note_tables=%s note_status=%s first_gap=%s full30=%s errors=%s',peer,p['grade'],len(p['dynamic']['contractual'].get('tables',[])),p['dynamic']['contractual'].get('status'),p['dynamic']['summary']['first_gap'],p['dynamic']['full_horizons'][0]['gap'],len(r['errors']))
    except Exception as e:
        logger.warning('ARGUS debt probe failed (%s)',type(e).__name__)

