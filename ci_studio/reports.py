"""Evidence-linked report drafts with immutable versions and selective refresh."""
import base64,copy,difflib,io,json,re
from datetime import date
from docx import Document
from .db import connection,rows,now,setting
from .store import company,documents,records,financials
from .risk import evaluate,DEFAULT
from .finance import LABELS,PERCENT,RATIOS,DAYS
from .parsing import safe_zip_entries

SECTIONS=[('overview','기업 개요'),('business','사업 현황'),('financial','재무 현황'),
 ('rd','연구개발 역량'),('technology','기술 경쟁력'),('quality','품질·분석 역량'),
 ('trends','주요 사업동향'),('risks','잠재 위험요인'),('comparison','경쟁력 비교'),
 ('implications','재원산업 경영 시사점')]
DEFAULT_SECTIONS=[{'key':k,'title':v} for k,v in SECTIONS]


def setup():
    with connection() as db:
        if not db.execute('SELECT 1 FROM templates').fetchone():
            db.execute('INSERT INTO templates(name,sections,created_at,review_status) VALUES(?,?,?,?)',
               ('기업조사 기본 양식 (10개 항목)',json.dumps(DEFAULT_SECTIONS,ensure_ascii=False),now(),'기본 양식'))


def import_template(name,docx_base64=None,sections=None):
    sections=sections or DEFAULT_SECTIONS
    allowed={x['key'] for x in DEFAULT_SECTIONS}
    if not sections or len(sections)>10 or len({x['key'] for x in sections})!=len(sections):
        raise ValueError('양식 항목은 중복 없이 1~10개 필요')
    if any(x.get('key') not in allowed or not x.get('title') for x in sections):
        raise ValueError('양식의 항목 키/제목 확인 필요')
    review='사용자 구성'
    if docx_base64:
        data=base64.b64decode(docx_base64,validate=True)
        if len(data)>5_000_000: raise ValueError('Word 양식 5MB 한도')
        entries=safe_zip_entries(data,20_000_000)
        if any(n.endswith('vbaProject.bin') for n,b in entries): raise ValueError('매크로 양식은 지원하지 않습니다.')
        doc=Document(io.BytesIO(data))
        text='\n'.join(p.text for p in doc.paragraphs)
        for t in doc.tables:
            text+='\n'+'\n'.join(c.text for r in t.rows for c in r.cells)
        found=set(re.findall(r'\{\{([a-z_]+)\}\}',text))
        matched=found & (allowed|{'executive_summary','company','report_date','sources'})
        review='위치표시자 인식: '+', '.join(sorted(matched)) if matched else '위치표시자 미인식 / 본문 뒤에 보고서 추가'
    with connection() as db:
        c=db.execute('INSERT INTO templates(name,sections,docx_base64,created_at,review_status) VALUES(?,?,?,?,?)',
            (name,json.dumps(sections,ensure_ascii=False),docx_base64,now(),review))
        tid=c.lastrowid
    return {'id':tid,'review_status':review}


def fmt(value,key=None):
    if value is None:return '미확인'
    if key in PERCENT:return f'{value:,.1f}%'
    if key in RATIOS:return f'{value:,.2f}배'
    if key in DAYS:return f'{value:,.1f}일'
    return f'{value/1e8:,.1f}'


def paragraph(text,kind='interpretation',sources=None):
    return {'type':'paragraph','text':text,'classification':kind,'source_ids':sources or []}


def table(headers,body,kind='fact',sources=None):
    return {'type':'table','headers':headers,'rows':body,'classification':kind,'source_ids':sources or []}


def draft_sections(ctx,template_sections=None):
    cid=ctx['company_id'];c=company(cid);demo=bool(c['demo'])
    asof=ctx['as_of'];scope=ctx['scope'];exclude=ctx['exclude_news']
    docs=documents(cid,asof,exclude,demo)
    docs=[d for d in docs if d['scope']==scope]
    recs=records(cid,asof,exclude,demo,scope)
    from .store import additional_credit_records
    credit=additional_credit_records(cid,asof,demo,scope)
    fin=financials(cid,asof,scope,exclude,demo)
    strict=financials(cid,asof,scope,True,demo,True)
    start=ctx['start_year'];end=ctx['end_year']
    docs=[d for d in docs if start<=int(d['reference_date'][:4])<=end]
    recs=[r for r in recs if start<=int(r['reference_date'][:4])<=end]
    years=[fin.report(y,4,'annual') for y in range(start,end+1)]
    doc_ids=[d['id'] for d in docs if d['source_type'] in ('기업 공시','공공기관 공식 데이터')]
    with connection() as db:
        note_data=rows(db,f"SELECT data FROM note_datasets WHERE document_id IN ({','.join('?' for _ in doc_ids) or 'NULL'})",doc_ids)
    from .note_analysis import risk_signals
    reviewed=[json.loads(n['data']) for n in note_data]
    recs+=risk_signals(reviewed,strict,end,4)
    from .filing_analysis import build
    analysis=build(cid,asof,end,4,'annual',scope,demo,start)
    risk_records=sorted([*recs,*credit],key=lambda row:(row.get('published_at',''),row.get('id',0)))
    risk=evaluate(strict,end,4,risk_records,setting('risk_config',DEFAULT),analysis=analysis)
    source_ids=sorted(set(d['id'] for d in docs))
    out=[]
    bycat=lambda cat:[r for r in recs if r['category']==cat]
    def section(key,title,blocks,missing=None):
        item={'key':key,'title':title,'blocks':blocks,'missing':missing or [],'edited':False,
              'generated_at':now(),'engine':'근거 기반 규칙 초안 (AI API 미연결)'}
        out.append(item)
    section('overview','기업 개요',[
      table(['항목','내용'],[['기업명',c['name']],['법인 식별',c['identity_status']],
       ['OpenDART 고유번호',c['corp_code'] or '미확인'],['산업',c['industry']],
       ['분석 기간',f'{start}~{end}년'],['재무 범위','연결' if scope=='CFS' else '별도'],
       ['자료 공개 기준일',asof],['수집 문서',f'{len(docs)}건']],sources=source_ids[-1:]),
      paragraph('가상 기업 및 모든 수치는 기능 검증용입니다.' if demo else '공개자료에서 확인되지 않은 항목은 미확인으로 남겼습니다.','fact',source_ids[-1:])],
      [] if c['corp_code'] or demo else ['공식 고유번호 목록에서 법인 식별 확인'])
    business=bycat('profile')
    section('business','사업 현황',[
      table(['항목','공개된 내용','출처 번호'],[[r['record_key'],str(r['payload'].get('description',r['payload'].get('products','미확인'))),str(r['document_id'])] for r in business],sources=[r['document_id'] for r in business])],
      [] if business else ['사업부문별 제품·고객산업·생산능력·가동률 공식 근거 확보'])
    metrics=['revenue','operating_profit','operating_margin','net_income','cash','debt','cfo','capex','fcf']
    body=[[LABELS[m]]+[fmt(y['values'][m],m) for y in years] for m in metrics]
    financial_sources=sorted(set(s for y in years for s in y['source_ids']))
    chart={'type':'chart','title':'매출액 및 영업이익 추이 (억원)','categories':[str(y) for y in range(start,end+1)],
      'series':[{'name':LABELS[m],'values':[y['values'][m]/1e8 if y['values'][m] is not None else None for y in years]} for m in ['revenue','operating_profit']],
      'classification':'calculated','source_ids':financial_sources}
    blocks=[paragraph('금액 단위는 억원이며 비율은 %입니다. 미확인은 0과 다릅니다. 중단영업·범위 변경은 원문 확인이 필요합니다.','fact'),
      table(['지표']+[str(y) for y in range(start,end+1)],body,'calculated',financial_sources),chart]
    with connection() as db:
        notes=rows(db,f"SELECT * FROM notes WHERE document_id IN ({','.join('?' for _ in source_ids) or 'NULL'}) AND scope=? ORDER BY id",source_ids+[scope])
    for n in [n for n in notes if n['standard_key'] in ('차입금','만기','재고','연구개발')][:3]:
        blocks.append(paragraph(f'주석 {n["title"]} / {n["review_status"]}','extracted',[n['document_id']]))
        for t in json.loads(n['tables_json'])[:1]:
            if t['rows']:blocks.append(table(t['rows'][0],t['rows'][1:15],'extracted',[n['document_id']]))
    missing=[f'{year}: '+', '.join(LABELS[m] for m in metrics if result['values'][m] is None) for year,result in zip(range(start,end+1),years) if any(result['values'][m] is None for m in metrics)]
    section('financial','재무 현황',blocks,missing)
    workforce=bycat('workforce');tech=bycat('technology');patents=bycat('patent');quality=bycat('quality')
    rdb=[table(['직군','인원','집계범위','기준일','출처'],[[r['payload'].get('role','미확인'),str(r['payload'].get('count','미확인')),r['payload'].get('population','미확인'),r['payload'].get('as_of','미확인'),str(r['document_id'])] for r in workforce],sources=[r['document_id'] for r in workforce]),
      paragraph('연구개발비·특허·채용공고 건수를 연구원 수로 환산하지 않았습니다.','interpretation')]
    rd_vals=[y['values']['rd_expense'] for y in years]
    rdb.append(table(['지표']+[str(y) for y in range(start,end+1)],[['연구개발비 (억원)']+[fmt(v) for v in rd_vals]],'calculated',financial_sources))
    section('rd','연구개발 역량',rdb,[] if workforce and any(v is not None for v in rd_vals) else ['연구개발 인원·학위·직군 중복·비용 및 자산화 범위 확인'])
    section('technology','기술 경쟁력',[
      table(['구분','기술/특허','법적 상태','출처'],[[r['category'],r['payload'].get('title',r['record_key']),r['payload'].get('legal_status','미확인'),str(r['document_id'])] for r in tech+patents],sources=[r['document_id'] for r in tech+patents]),
      paragraph('특허 건수는 출원·등록·유효 상태와 패밀리를 구분해야 하며, 건수만으로 기술 우위를 확정하지 않습니다.','interpretation')],
      [] if tech or patents else ['KIPRIS Plus 사용 승인 및 출원인/법적 상태/패밀리 검증'])
    section('quality','품질·분석 역량',[
      table(['항목','분석대상/방법','공개 범위','출처'],[[r['record_key'],str(r['payload'].get('analyte','미확인'))+' / '+str(r['payload'].get('method','미확인')),str(r['payload'].get('description',r['payload'].get('value','미확인'))),str(r['document_id'])] for r in quality],sources=[r['document_id'] for r in quality]),
      paragraph('분석대상·매질·방법·단위·검출한계 정의가 다른 자료는 직접 비교하지 않습니다. 장비 보유만으로 실제 분석능력을 확정하지 않습니다.','interpretation')],
      [] if quality else ['QC/QA 인원, 장비 모델, 검출한계, 인증 유효기간 및 인정범위 확인'])
    events=bycat('event')
    section('trends','주요 사업동향',[
      table(['발생일','내용','진행상태','자료 유형','출처'],[[r['payload'].get('occurred_at','미확인'),r['payload'].get('title',r['record_key']),r['payload'].get('stage','미확인'),r['source_type'],str(r['document_id'])] for r in events],sources=[r['document_id'] for r in events])],
      [] if events else ['생산증설·신제품·조달·투자 사건의 공식 원문과 진행상태 확보'])
    signals=risk['signals']
    event=risk['event_state']
    event_label=(event.get('title') or '신용사건 공시') if event else '확인된 신용사건 없음'
    if event and event.get('occurred_at'):event_label+=' · 발생일 '+event['occurred_at']
    section('risks','잠재 위험요인',[
      paragraph(f'규칙 기반 위험등급: {risk["grade"]}. 평가 가능 범위 {risk["coverage"]:.1f}%. 실증 검증 전이며 부도확률을 의미하지 않습니다.','calculated'),
      table(['위험신호','판정기준','근거'],[[s['title'],s['criterion'],', '.join(map(str,s['source_ids']))] for s in signals],'calculated',sorted(set(i for s in signals for i in s['source_ids']))),
      paragraph(event_label,'fact',[event['document_id']] if event and event.get('document_id') else [])],
      ['만기·사용제한현금·감사의견·CB 조건을 확인하여 평가 가능 범위 확대'] if risk['coverage']<100 else [])
    selected=template_sections or DEFAULT_SECTIONS
    chosen=ctx.get('sections') or [s['key'] for s in selected]
    if 'comparison' in chosen:
        from . import benchmark, report_evidence
        peer_analyses=[build(peer,asof,end,scope=scope,demo=demo,start_year=start)
                       for peer in dict.fromkeys(ctx.get('peer_ids',[]))
                       if peer!=cid and bool(company(peer)['demo'])==demo]
        comparison_text=paragraph(f'{start}~{end}년 {"연결" if scope=="CFS" else "별도"}재무제표 · 공개 기준일 {asof}','fact')
        blocks=[comparison_text]
        if peer_analyses:
            data=benchmark.compare([analysis,*peer_analyses])
            keys=[ctx['benchmark_metric']] if ctx.get('benchmark_metric') else ['revenue','operating_margin','cfo','capex','fcf']
            additions=report_evidence.benchmark_blocks(data,keys,ctx.get('benchmark_common_only',True))
            blocks.extend(additions.values())
        section('comparison','경쟁력 비교',blocks,
                [] if peer_analyses else ['비교 대상 기업을 지정하고 동일 기간의 공식 자료 확보'])
    relations=bycat('relation')
    impl=[]
    for r in relations:
        p=r['payload'];confirmed=p.get('confirmed',False)
        impl += [paragraph('확인된 사실: '+str(p.get('fact','미확인')),'fact',[r['document_id']]),
         paragraph(f'재원산업 연관성: {p.get("relation_type","미확인")} / {p.get("product","제품 미확인")} / '+('근거 확인' if confirmed else '잠재적 연관성'),'implication',[r['document_id']]),
         paragraph('예상 영향 및 검토사항: '+str(p.get('action','관계와 제품별 노출 규모 확인 후 판단')),'implication',[r['document_id']])]
    if not impl:impl=[paragraph('재원산업과의 제품별 연관성 및 거래관계를 확인할 근거가 부족합니다. 구체적 매출 영향이나 경쟁 우위를 단정하지 않습니다.','implication')]
    section('implications','재원산업 경영 시사점',impl,[] if relations else ['공식 제품·공정 프로필 및 기업 간 관계 근거 확인'])
    result=[]
    lookup={x['key']:x for x in out}
    for s in selected:
        if s['key'] in chosen:
            item=lookup[s['key']];item['title']=s['title'];result.append(item)
    gaps=sum(len(s['missing']) for s in result)
    summary=[paragraph(f'{c["name"]}의 {start}~{end}년 자료를 기준으로 작성한 검토용 초안입니다. '+('가상 데이터가 포함되어 있습니다.' if demo else '공식 공시·공식 발표와 보충자료의 출처를 구분했습니다.'),'fact',financial_sources)]
    base=years[-1]
    v=base['values']
    if v['revenue'] is not None:
        summary.append(paragraph(f'{end}년 매출액은 {fmt(v["revenue"])}억원, 영업이익은 {fmt(v["operating_profit"])}억원, 영업이익률은 {fmt(v["operating_margin"],"operating_margin")}입니다.','calculated',base['source_ids']))
    summary.append(paragraph(f'재무위험 평가는 {risk["grade"]}이며 평가 가능 범위는 {risk["coverage"]}%입니다. '+('주요 신호: '+', '.join(s['title'] for s in signals) if signals else '탐지 신호가 없는 경우에도 미확인 위험의 부재를 의미하지 않습니다.'),'calculated'))
    summary.append(paragraph(f'추가 확인 항목 {gaps}건. 항목별 근거를 보완한 뒤 경영 판단에 활용해야 합니다.','interpretation'))
    linked=[]
    for f in analysis['findings'][:8]:
        linked.extend([paragraph(f['title']+': '+f['fact'],'calculated',f['source_ids']),
                       paragraph(f['interpretation'],'interpretation',f['source_ids']),
                       paragraph('추가 확인: '+f['follow_up'],'interpretation',f['source_ids'])])
    summary=summary[:1]+linked[:12]+summary[1:]
    for item in result:
        if item['key']=='financial':item['blocks']=linked+item['blocks'];item['missing']+=analysis['gaps']
    result.insert(0,{'key':'executive_summary','title':'Executive Summary','blocks':summary,'missing':[], 'edited':False,'generated_at':now(),'engine':'규칙 기반 요약'})
    used=sorted(set(i for section in result for block in section['blocks'] for i in block.get('source_ids',[])))
    return result,used


def get_version(report_id,version=None):
    with connection() as db:
        report=db.execute('SELECT * FROM reports WHERE id=?',(report_id,)).fetchone()
        if not report:raise ValueError('보고서 없음')
        if version is None:
            v=db.execute('SELECT * FROM report_versions WHERE report_id=? ORDER BY version DESC LIMIT 1',(report_id,)).fetchone()
        else:v=db.execute('SELECT * FROM report_versions WHERE report_id=? AND version=?',(report_id,version)).fetchone()
    if not v:raise ValueError('보고서 버전 없음')
    out={**dict(report),**dict(v)}
    out['report_id']=report_id
    for k in ('context','sections','source_ids'):out[k]=json.loads(out[k])
    return out


def append_version(report_id,ctx,sections,source_ids,reason,expected_version=None):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        last=db.execute('SELECT MAX(version) FROM report_versions WHERE report_id=?',(report_id,)).fetchone()[0] or 0
        if expected_version is not None and last!=expected_version:raise ValueError('다른 버전이 저장되었습니다. 새로고침 후 변경을 병합하십시오.')
        version=last+1
        db.execute('INSERT INTO report_versions(report_id,version,created_at,reason,context,sections,source_ids) VALUES(?,?,?,?,?,?,?)',
            (report_id,version,now(),reason,json.dumps(ctx,ensure_ascii=False),json.dumps(sections,ensure_ascii=False),json.dumps(source_ids)))
    return get_version(report_id,version)


def create_report(ctx,template_id=None):
    if ctx['end_year']<ctx['start_year'] or ctx['end_year']-ctx['start_year']>9:
        raise ValueError('분석 기간은 1~10개년이어야 합니다.')
    ts=None
    if template_id:
        with connection() as db:t=db.execute('SELECT * FROM templates WHERE id=?',(template_id,)).fetchone()
        if not t:raise ValueError('양식 없음')
        ts=json.loads(t['sections'])
    sections,sources=draft_sections(ctx,ts)
    with connection() as db:
        cur=db.execute('INSERT INTO reports(title,company_id,template_id,created_at) VALUES(?,?,?,?)',
          (company(ctx['company_id'])['name']+' 기업조사 보고서',ctx['company_id'],template_id,now()))
        rid=cur.lastrowid
    return append_version(rid,ctx,sections,sources,'최초 초안 생성')


def refresh(report_id,as_of=None,keys=None,overwrite_edited=False):
    old=get_version(report_id);ctx=old['context'];ctx['as_of']=as_of or ctx['as_of']
    ts=None
    if old['template_id']:
        with connection() as db:t=db.execute('SELECT sections FROM templates WHERE id=?',(old['template_id'],)).fetchone()
        if t:ts=json.loads(t[0])
    fresh,sources=draft_sections(ctx,ts)
    lookup={s['key']:s for s in fresh};out=[]
    official_blocks=None
    for section in old['sections']:
        key=section['key']
        if keys and key not in keys:out.append(section);continue
        proposal=copy.deepcopy(lookup.get(key,section))
        selected_blocks=[block for block in section['blocks'] if block.get('filing_key')]
        if selected_blocks:
            from .report_evidence import filing_blocks
            from .filing_analysis import build
            if official_blocks is None:
                official_blocks=filing_blocks(build(ctx['company_id'],ctx['as_of'],ctx['end_year'],
                    scope=ctx['scope'],demo=bool(company(ctx['company_id'])['demo']),start_year=ctx['start_year']))
            proposal['blocks'].extend((official_blocks[block['filing_key']]|{'filing_key':block['filing_key']})
                if block['filing_key'] in official_blocks else block for block in selected_blocks)
        if section.get('edited') and not overwrite_edited:
            preserved=copy.deepcopy(section)
            preserved['refresh_proposal']=proposal
            out.append(preserved)
        else:out.append(proposal)
    refreshed_ids={ref for source in out for state in (source,source.get('refresh_proposal',{}))
                   for block in state.get('blocks',[]) for ref in block.get('source_ids',[])}
    return append_version(report_id,ctx,out,sorted(set(sources+old['source_ids'])|refreshed_ids),'자료 갱신 / 편집 내용 보존',old['version'])


def compare(report_id,v1,v2):
    a=get_version(report_id,v1);b=get_version(report_id,v2)
    old={x['key']:x for x in a['sections']};out=[]
    for s in b['sections']:
        before=json.dumps(old.get(s['key'],{}),ensure_ascii=False,sort_keys=True,indent=2)
        after=json.dumps(s,ensure_ascii=False,sort_keys=True,indent=2)
        # Generation timestamps alone are not substantive report changes.
        normalize=lambda x:{k:v for k,v in x.items() if k not in ('generated_at','engine')}
        changed=normalize(old.get(s['key'],{}))!=normalize(s)
        out.append({'key':s['key'],'title':s['title'],'changed':changed,'diff':'\n'.join(difflib.unified_diff(before.splitlines(),after.splitlines(),fromfile=f'v{v1}',tofile=f'v{v2}',lineterm='')) if changed else ''})
    return {'from_version':v1,'to_version':v2,'sections':out}
