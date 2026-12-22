"""CI Studio v2 endpoints; explicit external collection and conservative cutoffs."""
import asyncio, json, re
from datetime import date, timedelta
from typing import Literal
from fastapi import APIRouter, Query, BackgroundTasks
from pydantic import Field
from . import db, store, v2_analysis, external_data, filing_analysis, v2_business
from .dart import DartClient, DartError, REPORT_CODES, remember
from .models import StrictModel, BundleIn, timestamp

router=APIRouter(prefix='/api/v2')
Period=Literal['annual','quarter','ttm','ytd']
Scope=Literal['CFS','OFS']
ENDPOINTS={
 'employees':'empSttus.json','executives':'exctvSttus.json',
 'executive_pay':'drctrAdtAllMendngSttusMendngPymntamtTyCl.json',
 'unregistered_pay':'unrstExctvMendngSttus.json','investments':'otrCprInvstmntSttus.json',
 'dividends':'alotMatter.json','shares':'stockTotqySttus.json','major_holders':'hyslrSttus.json'}
BUSINESS_SECTIONS=('사업의개요','주요제품및서비스','원재료및생산설비','매출및수주상황','주요계약및연구개발활동','기타참고사항')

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
    return v2_analysis.merge_market(data,quotes)

def job_start(tasks,operation,func,*args):
    with db.connection() as conn:
        old=conn.execute("SELECT id FROM jobs WHERE operation=? AND status='running'",(operation,)).fetchone()
        if old:return {'job_id':old['id'],'status':'running'}
        jid=conn.execute("INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)",(db.now(),operation,'running','{}')).lastrowid
    tasks.add_task(job_run,jid,func,*args)
    return {'job_id':jid,'status':'running'}

async def job_run(jid,func,*args):
    try:
        detail=await func(*args);status='completed' if not detail.get('errors') else ('partial' if detail.get('collected') else 'failed')
    except (ValueError,DartError,external_data.SourceError) as e:detail={'errors':[str(e)]};status='failed'
    except Exception:detail={'errors':['수집 처리 실패 · 서버 상태 확인 필요']};status='failed'
    with db.connection() as conn:conn.execute('UPDATE jobs SET status=?,finished_at=?,detail=? WHERE id=?',(status,db.now(),json.dumps(detail,ensure_ascii=False),jid))

async def collect_market(ctx,c):
    if not c.get('stock_code'):raise ValueError('상장 종목코드가 없습니다.')
    quotes=db.setting('v2_quotes:'+ctx.company_id,{})
    dates=[v2_analysis.period_end(y,q) for y in range(ctx.start_year,ctx.year+1) for q in ([4] if ctx.period=='annual' else range(1,5)) if (y,q)<=(ctx.year,4 if ctx.period=='annual' else ctx.quarter)]
    errors=[];count=0
    for d in dates:
        if d>ctx.as_of or d>date.today():continue
        try:
            quote=await external_data.quote_at(c['stock_code'],d)
            if quote:
                quotes[d.isoformat()]=quote;count+=1
                remember('v2_quotes:'+ctx.company_id,quotes)
            else:errors.append(d.isoformat()+' 거래 미확인')
        except external_data.SourceError as e:errors.append(str(e));break
    return {'collected':count,'errors':errors,'provider':'KRX'}

@router.post('/market/collect')
async def market_collect(ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    return job_start(tasks,'V2 KRX '+ctx.company_id,collect_market,ctx,c)

@router.get('/business/{cid}')
def business(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
             period:Period='annual',scope:Scope='CFS',start_year:int=Query(ge=2015,le=2100),demo:bool=False):
    company(cid,demo)
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    # Operations remain annual until interim capacity denominators are validated.
    last=min(year,as_of.year-1 if as_of.month<4 else as_of.year)
    if period!='annual' and quarter<4:last=min(last,year-1)
    data=filing_analysis.build(cid,str(as_of),last,4,'annual',scope,demo,start_year) if last>=start_year else {}
    result={k:data.get(k) for k in ('business','operations','rd_labels','business_metrics','evidence','cash_details','cash_labels','note_tables','financials','year','scope')}
    if period!='annual':
        interim=v2_business.interim_breakdown(cid,str(as_of),year,quarter,period,scope,demo,start_year)
        result['business']=interim['business'];result['evidence']=(result['evidence'] or {})|interim['evidence']
        result['note']='사업별 매출: 누적·분기·TTM 재무 합계 및 분류 대조 통과값만 표시. 생산·연구개발은 검증된 연간 자료 기준.'
    else:result['note']='검증된 연간 공시 비교'
    return result

async def collect_disclosures(ctx,c,kind):
    if not c.get('corp_code'):raise ValueError('공식 기업 고유번호가 없습니다.')
    client=DartClient();errors=[];count=0
    keys=list(ENDPOINTS) if kind=='all' else [kind]
    periods=[(y,q) for y in range(ctx.start_year,ctx.year+1) for q in ([4] if ctx.period=='annual' else range(1,5)) if (y,q)<=(ctx.year,4 if ctx.period=='annual' else ctx.quarter)]
    for y,q in periods:
        end=v2_analysis.period_end(y,q)
        if end>ctx.as_of:continue
        for key in keys:
            try:
                data=await client.request(ENDPOINTS[key],{'corp_code':c['corp_code'],'bsns_year':str(y),'reprt_code':REPORT_CODES[q]})
                by_receipt={}
                for row in data.get('list',[]):
                    receipt=str(row.get('rcept_no',''))
                    if re.fullmatch(r'\d{14}',receipt) and receipt[:8]<=ctx.as_of.strftime('%Y%m%d') and row.get('corp_code')==c['corp_code']:
                        by_receipt.setdefault(receipt,[]).append(row)
                if not by_receipt:errors.append(f'{y} Q{q} {key}: 기준일 이전 자료 없음');continue
                receipt=max(by_receipt)
                day=receipt[:8]
                bundle=BundleIn(document={'company_id':ctx.company_id,'provider':'OpenDART 정기보고서 주요정보',
                  'title':f'{y} Q{q} {key}','url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,
                  'external_id':receipt+':v2:'+key,'source_type':'기업 공시','reference_date':str(end),
                  'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','scope':'OFS',
                  'content':json.dumps({'list':by_receipt[receipt]},ensure_ascii=False)},parse_notes=False)
                await asyncio.to_thread(store.save_bundle,bundle);count+=1
            except DartError as e:errors.append(f'{y} Q{q} {key}: {e}')
    return {'collected':count,'errors':errors,'provider':'OpenDART'}

@router.post('/disclosures/collect/{kind}')
async def disclosures_collect(kind:str,ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    if kind not in (*ENDPOINTS,'all'):raise ValueError('허용되지 않은 공시 유형')
    return job_start(tasks,'V2 공시 '+ctx.company_id+' '+kind,collect_disclosures,ctx,c,kind)

@router.get('/disclosures/{cid}')
def disclosures(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),
                period:Period='annual',start_year:int=Query(ge=2015,le=2100),demo:bool=False):
    company(cid,demo)
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    with db.connection() as conn:
        docs=db.rows(conn,"SELECT id,external_id,reference_date,published_at,url,content FROM documents WHERE company_id=? AND provider='OpenDART 정기보고서 주요정보' AND demo=? AND published_at<=? ORDER BY published_at,id",(cid,int(demo),timestamp(str(as_of))))
    latest={}
    for d in docs:
        ref=date.fromisoformat(d['reference_date']);q=(ref.month+2)//3
        if not start_year<=ref.year<=year or (period=='annual' and q!=4) or (ref.year==year and q>(4 if period=='annual' else quarter)):continue
        kind=d['external_id'].split(':')[-1]
        if kind not in ENDPOINTS:continue
        latest[kind,ref.year,q]={'date':str(ref),'source_id':d['id'],'url':d['url'],'rows':json.loads(d['content']).get('list',[])}
    result={key:[] for key in ENDPOINTS}
    for (key,y,q),entry in sorted(latest.items()):result[key].append(entry)
    return {'data':result,'note':'정기보고서에 공시된 해당 법인 기준 · 연결 지표와 직접 합산하지 않습니다.'}

async def collect_narrative(ctx,c):
    q=4 if ctx.period=='annual' else ctx.quarter
    cutoff=ctx.as_of.strftime('%Y%m%d')
    with db.connection() as conn:
        docs=db.rows(conn,"SELECT external_id FROM documents WHERE company_id=? AND scope=? AND reference_date=? AND published_at<=? AND provider IN ('OpenDART','DART 공시 버전') ORDER BY published_at DESC,id DESC",(ctx.company_id,ctx.scope,str(v2_analysis.period_end(ctx.year,q)),timestamp(str(ctx.as_of))))
    receipt=next((d['external_id'] for d in docs if re.fullmatch(r'\d{14}',d['external_id']) and d['external_id'][:8]<=cutoff),None)
    if not receipt:raise ValueError('먼저 선택 기간의 정기보고서·재무제표를 수집하십시오.')
    result=await DartClient().business_sections(ctx.company_id,ctx.year,receipt,ctx.scope,q,BUSINESS_SECTIONS)
    return {'collected':len(result['document_ids']),'errors':result['gaps']}

@router.post('/narrative/collect')
async def narrative_collect(ctx:Context,tasks:BackgroundTasks):
    c=actual(ctx)
    return job_start(tasks,'V2 사업내용 '+ctx.company_id,collect_narrative,ctx,c)

@router.get('/narrative/{cid}')
def narrative(cid:str,as_of:date,year:int=Query(ge=2015,le=2100),quarter:int=Query(ge=1,le=4),scope:Scope='CFS',demo:bool=False):
    company(cid,demo)
    with db.connection() as conn:
        docs=db.rows(conn,"SELECT id,external_id,title,url,published_at,content FROM documents WHERE company_id=? AND demo=? AND scope=? AND reference_date=? AND published_at<=? AND provider='DART 사업보고서' ORDER BY published_at,id",(cid,int(demo),scope,str(v2_analysis.period_end(year,quarter)),timestamp(str(as_of))))
        # Only the latest receipt in this period, not mixed old and corrected sections.
        receipt=max((d['external_id'].split(':')[0] for d in docs),default='')
        latest={d['external_id'].split(':')[-1]:d for d in docs if d['external_id'].startswith(receipt+':')}
    from lxml import html
    result=[]
    for key in BUSINESS_SECTIONS:
        d=latest.get(key)
        if not d:continue
        try:
            tree=html.fromstring(d['content'])
            for tag in tree.xpath('//script|//style'):tag.drop_tree()
            body='\n'.join(x.strip() for x in tree.xpath('//p//text()|//td//text()|//th//text()') if x.strip())
            if not body:body=tree.text_content().strip()
        except (ValueError,TypeError):body=''
        result.append({'section':key,'text':body,'source_id':d['id'],'url':d['url']})
    return result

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
