"""Evidence-linked report drafts with immutable versions and selective refresh."""
import base64,copy,difflib,io,json,re
from docx import Document
from .db import connection,rows,now,setting
from .store import additional_credit_records,company,documents,records,financials
from .risk import evaluate,DEFAULT
from . import report_evidence
from .finance import LABELS,PERCENT,RATIOS,DAYS
from .parsing import safe_zip_entries
from .models import timestamp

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
    visible_records=records(cid,asof,exclude,demo,scope)
    credit=additional_credit_records(cid,asof,demo,scope)
    strict=financials(cid,asof,scope,True,demo,True)
    start=ctx['start_year'];end=ctx['end_year']
    docs=[d for d in docs if start<=int(d['reference_date'][:4])<=end]
    recs=[r for r in visible_records if start<=int(r['reference_date'][:4])<=end]
    years=[strict.report(y,4,'annual') for y in range(start,end+1)]
    doc_ids=[d['id'] for d in docs if d['source_type'] in ('기업 공시','공공기관 공식 데이터')]
    with connection() as db:
        note_data=rows(db,f"SELECT data FROM note_datasets WHERE document_id IN ({','.join('?' for _ in doc_ids) or 'NULL'})",doc_ids)
    from .note_analysis import risk_signals
    reviewed=[json.loads(n['data']) for n in note_data]
    recs+=risk_signals(reviewed,strict,end,4)
    from .filing_analysis import build
    analysis=build(cid,asof,end,4,'annual',scope,demo,start)
    other_events=[r for r in visible_records if r['category']=='event' and r not in recs]
    risk_records=sorted([*recs,*other_events,*credit],key=lambda row:(row.get('published_at',''),row.get('id',0)))
    pending={row['year']:row['revision_pending'] for row in analysis['benchmark_series'] if row.get('revision_pending')}
    for year in years:
        if year['year'] in pending:
            year['values']=dict.fromkeys(year['values'])
            year['source_ids']=[]
    risk=evaluate(strict,end,4,risk_records,setting('risk_config',DEFAULT),analysis=analysis)
    source_ids=sorted(set(d['id'] for d in docs))
    out=[]
    bycat=lambda cat:[r for r in recs if r['category']==cat]
    def section(key,title,blocks,missing=None):
        item={'key':key,'title':title,'blocks':blocks,'missing':missing or [],'edited':False,
              'generated_at':now(),'generated_as_of':asof,'engine':'공시 근거 기반 초안'}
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
      'chart_kind':'line','series':[{'name':LABELS[m],'values':[y['values'][m]/1e8 if y['values'][m] is not None else None for y in years]} for m in ['revenue','operating_profit']],
      'classification':'calculated','source_ids':financial_sources}
    blocks=[table(['지표']+[str(y) for y in range(start,end+1)],body,'calculated',financial_sources)]
    blocks[0]['title']='연도별 주요 재무지표 (억원, %)'
    if financial_sources:
        blocks.append(chart)
    if not ctx.get('auto_evidence'):
        with connection() as db:
            notes=rows(db,f"SELECT * FROM notes WHERE document_id IN ({','.join('?' for _ in source_ids) or 'NULL'}) AND scope=? ORDER BY id",source_ids+[scope])
        for n in [n for n in notes if n['standard_key'] in ('차입금','만기','재고','연구개발')][:3]:
            blocks.append(paragraph(f'주석 {n["title"]} / {n["review_status"]}','extracted',[n['document_id']]))
            for t in json.loads(n['tables_json'])[:1]:
                if t['rows']:blocks.append(table(t['rows'][0],t['rows'][1:15],'extracted',[n['document_id']]))
    missing=[f'{year}년 · '+', '.join(LABELS[m] for m in metrics if result['values'][m] is None)
             for year,result in zip(range(start,end+1),years) if any(result['values'][m] is None for m in metrics)]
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
    signals=sorted(risk['signals'],key=lambda signal:-signal['severity'])
    event=risk['event_state']
    event_refs=[event['document_id']] if event and event.get('document_id') else []
    status=risk['headline']['label']
    status_text=status+(f" · 발생일 {event['occurred_at']}" if event and event.get('occurred_at') else '')
    default_rows=event.get('debt_rows',[]) if event else []
    event_brief=''
    if default_rows:
        material=[value for label,value in default_rows if label=='미지급 원리금 합계']
        if material:
            instruments=' · '.join(label.removesuffix(' 발행 권면총액') for label,_ in default_rows if label.endswith(' 발행 권면총액'))
            details=' · '.join(filter(None,[instruments,f'미지급 원리금 {material[0]}']))
            event_brief=details
    signal_rows=[]
    for signal in signals[:12]:
        value=signal['observed']
        if signal['code']=='N07' and isinstance(value,dict):
            value=value.get('공시 문구')
        elif signal['code']=='L02' and isinstance(value,dict):
            value=f"{value['level']} · 유동비율 {value['ratio']:.2f}% · 장부상 부족액 {fmt(value['shortfall'])}억원"
        elif signal['code']=='C03' and isinstance(value,dict):
            value=f"유동비율 {value['유동비율']:.1f}% · {value['기간']} 영업현금흐름 {fmt(value['영업현금흐름'])}억원"
        elif not isinstance(value,str):
            value=''
        signal_rows.append([signal['title'],str(value or '공시 근거 참조'),signal['criterion']])
    risk_blocks=[paragraph(status_text,'fact',event_refs)] if event else []
    if default_rows:
        breakdown=table(['채무 항목','공시 내용'],default_rows,'fact',event_refs)
        breakdown['title']='신용사건 지급 내역과 공시 사유'
        risk_blocks.append(breakdown)
    precursors=[item for item in risk['credit_timeline'] if item.get('event_type') in ('acceleration','covenant_breach')
                and item.get('debt_rows')]
    if precursors:
        history=table(['공개일','사건','공시 내용'],[[row['published_on'],row['title'],
            ' · '.join(f'{label} {value}' for label,value in row['debt_rows'])] for row in precursors[:5]],
            'fact',sorted({row['document_id'] for row in precursors[:5] if row.get('document_id')}))
        history['title']='채무 관련 선행 공시'
        risk_blocks.append(history)
    risk_blocks.append(paragraph(f'재무지표 기반 평가 {risk["grade"]} · 확보율 {risk["coverage"]:.1f}%','calculated'))
    if signal_rows:
        details=table(['위험신호','관측 근거','판정 조건'],signal_rows,'calculated',
                      sorted({ref for signal in signals[:12] for ref in signal['source_ids']}))
        details['title']='공시 기반 주요 위험신호'
        risk_blocks.append(details)
    section('risks','잠재 위험요인',risk_blocks,
      ['차입금 만기, 사용제한 현금, 감사의견 및 조기상환 조건 확인'] if risk['coverage']<100 else [])
    selected=template_sections or DEFAULT_SECTIONS
    chosen=ctx.get('sections') or [s['key'] for s in selected]
    if 'comparison' in chosen:
        from . import benchmark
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
    if event:
        impl.append(paragraph('거래 노출 점검 · 관련 거래가 있다면 재원산업 내부 장부에서 매출채권, 선급금, 보증 및 미이행 계약을 확인하십시오.',
                              'implication',event_refs))
    current_projects=next((entry['projects'] for entry in analysis['business_metrics'] if entry['year']==end),[])
    for project in (p for p in current_projects if p['metric']=='investment' and end not in pending):
        note=paragraph(f'공시 투자 건 · {project["title"]}. 재원산업 제품 적용 가능성을 검토할 때 생산 품목, 납품 규격 및 가동 일정을 대조하십시오.',
                       'implication')
        impl.append(report_evidence.sourced(analysis,note,project['evidence_ids']))
        if len(impl)>=4:break
    if not impl:
        impl=[paragraph('재원산업과의 제품별 연관성 및 거래관계를 확인할 근거가 부족합니다. 구매·판매 품목과 해당 공정을 대조해야 합니다.','implication')]
    section('implications','재원산업 경영 시사점',impl,[] if relations else ['재원산업의 제품·공정·거래관계 공식 근거 확인'])
    result=[]
    lookup={section['key']:section for section in out}
    if ctx.get('auto_evidence'):
        choices=report_evidence.filing_blocks(analysis)
        mapping={'business':('segment_table','geography_table','product_table','exports_table','production_table',
                             'segment_chart','geography_chart'),
                 'financial':('cash_table','cash_chart'),'rd':('rd_table',),'trends':('projects_table',)}
        topics={'business':{'customer','geography','segment'},'financial':{'cost','ppe'},
                'rd':{'intangible'},'risks':{'debt','guarantee','receivable','inventory','fx','related'}}
        for key, keys in mapping.items():
            automatic=[choices[k]|{'filing_key':k,'auto_inserted':True} for k in keys if k in choices]
            if automatic:
                item=lookup[key]
                item['blocks']=[b for b in item['blocks'] if b['type']!='table' or b['rows']]
                if key=='business':
                    item['missing']=[]
                    if not any(k in choices for k in ('segment_table','product_table','exports_table')):
                        item['missing'].append('부문·제품별 매출 구성의 집계 기준 확인')
                    if 'production_table' not in choices:
                        item['missing'].append('생산능력 및 가동률 공시 확인')
                if key=='rd':
                    item['missing']=['연구개발 인력의 직군 정의와 집계 기준 확인'] if not workforce else []
                if key=='trends':
                    item['missing']=['계약·투자 진행상태와 변경공시 확인']
                item['blocks'].extend(automatic)
        for key, allowed in topics.items():
            candidates=[(name,b) for name,b in choices.items() if b.get('topic') in allowed]
            lookup[key]['blocks'].extend(b|{'filing_key':name,'auto_inserted':True} for name,b in candidates[:3])
    for choice in selected:
        if choice['key'] in chosen:
            item=lookup[choice['key']]
            item['title']=choice['title']
            result.append(item)
    latest=years[-1]['values']
    previous=years[-2]['values'] if len(years)>1 else {}
    summary=[paragraph(f'{c["name"]} · {start}~{end}년 · {"연결" if scope=="CFS" else "별도"} · 공개 기준일 {asof}'
                       +(' · 가상 검증 자료' if demo else ''),'fact')]
    if event:
        summary.append(paragraph(' · '.join(filter(None,[status_text,event_brief])),'fact',event_refs))
    elif risk['urgent_codes']:
        summary.append(paragraph(status,'calculated',sorted({s for signal in signals for s in signal['source_ids']})))
    numbers=[]
    for metric in ('revenue','operating_margin','cfo','capex','fcf'):
        val=latest[metric]
        prev=previous.get(metric)
        if val is None:
            continue
        change='—' if prev is None else (f'{val-prev:+,.1f}%p' if metric in PERCENT else f'{(val-prev)/1e8:+,.1f}')
        numbers.append([LABELS[metric],fmt(prev,metric),fmt(val,metric),change])
    if numbers:
        prior_header=str(end-1)+'년' if previous else '비교 연도 미선택'
        scorecard=table(['지표',prior_header,str(end)+'년','증감 (억원, %p)'],numbers,'calculated',
                        sorted({source for year in years[-2:] for source in year['source_ids']}))
        scorecard['title']='경영진 핵심 지표 (억원, %)'
        if end not in pending:
            refs=[ref for point in analysis['scorecard'] if point['metric'] in ('revenue','operating_margin','cfo','capex','fcf')
                  for ref in point['evidence_ids'] if analysis['evidence'][ref]['year'] not in pending]
            report_evidence.sourced(analysis,scorecard,refs)
        summary.append(scorecard)
    if pending:
        msg='정정공시 수치 확인 필요 · '+', '.join(f'{year}년 (접수 {entry["receipt"]})' for year,entry in pending.items())
        summary.append(paragraph(msg,'fact'))
        lookup['financial']['missing'].insert(0,msg)
    linked=[]
    if end not in pending:
        findings=analysis['findings']
        for f in findings[:3]:
            fact=paragraph(f['title']+' · '+f['fact'],'calculated',f['source_ids'])
            summary.append(report_evidence.sourced(analysis,fact,f['evidence_ids']))
        for f in findings[:6]:
            linked.extend([report_evidence.sourced(analysis,paragraph(f['title']+' · '+f['fact'],'calculated',f['source_ids']),
                                                  f['evidence_ids']),
                           paragraph(f['interpretation'],'interpretation',f['source_ids']),
                           paragraph(f['follow_up'],'implication',f['source_ids'])])
    performance=analysis.get('performance',{})
    if end not in pending:
        for b in performance.get('bridges',[]):
            unit='억원' if b['unit']=='원' else b['unit']
            scale=1e8 if b['unit']=='원' else 1
            def input_value(e,key):
                i=e.get('input') or {};v=i.get(key)
                if v is None:return '—'
                u=i['unit'];return str(round(v/(1e8 if u=='원' else 1),2))+('억원' if u=='원' else u)
            def factor_rows(e,depth=0):
                row=[('↳ '*depth)+e['label'],input_value(e,'previous'),input_value(e,'current'),round(e['amount']/scale,2),
                     '—' if depth or e['contribution'] is None else round(e['contribution'],2)]
                return [row]+[r for child in e.get('children',[]) for r in factor_rows(child,depth+1)]
            item=table(['요인 · '+b['label'],'전기 입력','당기 입력','기여 ('+unit+')','기여 비중(%)'],
                       [row for e in sorted(b['effects'],key=lambda e:-abs(e['amount'])) for row in factor_rows(e)], 'calculated')
            item['description']=b['method']+' · 실제 변동 '+str(round(b['change']/scale,2))+unit
            linked.append(report_evidence.sourced(analysis,item,b['evidence_ids']))
        advanced=performance.get('advanced') or {}
        for row in advanced.get('price_context',[]):
            points=row['points']
            if points:
                linked.append(report_evidence.sourced(analysis,table(['연도 · '+row['branch'],'판매가격 변동률(%)','원재료 가격 변동률(%)','스프레드(%p)'],
                    [[p['year'],p['sale'],p['input'],p['spread']] for p in points],'calculated'),[eid for p in points for eid in p['evidence_ids']]))
                linked.append(paragraph(row['limitation'],'interpretation'))
        costs=advanced.get('operating_costs',[])
        if costs:
            linked.append(report_evidence.sourced(analysis,table(['설비 관련 비용','전기(억원)','당기(억원)','변동(억원)','범위'],
                [[r['label'],round(r['previous']/1e8,2),round(r['current']/1e8,2),round(r['change']/1e8,2),r['classification']] for r in costs],'calculated'),
                [e for r in costs for e in r['evidence_ids']]))
    if 'financial' in chosen:
        lookup['financial']['blocks'].extend(linked)
        lookup['financial']['missing']+=performance.get('gaps',[])
        lookup['financial']['missing']+=analysis['gaps']
    risk_gaps=next((section['missing'] for section in result if section['key']=='risks'),[])
    priorities=list(dict.fromkeys([*risk_gaps,*(f['follow_up'] for f in analysis['findings'][:2] if end not in pending)]))
    if priorities:
        summary.append(table(['경영진 확인 안건'],[[p] for p in priorities[:3]],'implication'))
    if not numbers and not event and not risk['urgent_codes'] and not linked:
        summary.append(paragraph('요약할 공식 수치가 확보되지 않았습니다. 공시 수집 후 선택 항목을 재분석하십시오.','fact'))
    gaps=sum(len(s['missing']) for s in result)
    summary.append(paragraph(f'보고서 추가 확인 항목 {gaps}건','fact'))
    result.insert(0,{'key':'executive_summary','title':'Executive Summary','blocks':summary,
                     'missing':[],'edited':False,'generated_at':now(),'generated_as_of':asof,'engine':'공시 근거 기반 요약'})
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


def refresh(report_id,as_of=None,keys=None,overwrite_edited=False,expected_version=None):
    old=get_version(report_id)
    if expected_version is not None and old['version']!=expected_version:
        raise ValueError('다른 버전이 저장되었습니다. 최신 버전을 연 뒤 재분석하십시오.')
    if keys and not set(keys)<={section['key'] for section in old['sections']}:
        raise ValueError('재분석할 보고서 항목을 확인하십시오.')
    ctx=old['context']
    previous_cutoff=ctx['as_of']
    ctx['as_of']=as_of or ctx['as_of']
    timestamp(ctx['as_of'])
    ts=None
    if old['template_id']:
        with connection() as db:t=db.execute('SELECT sections FROM templates WHERE id=?',(old['template_id'],)).fetchone()
        if t:ts=json.loads(t[0])
    ctx.setdefault('auto_evidence',True)
    fresh,sources=draft_sections(ctx,ts)
    lookup={s['key']:s for s in fresh};out=[]
    official_blocks=None
    for section in old['sections']:
        section=section|{'generated_as_of':section.get('generated_as_of',previous_cutoff)}
        key=section['key']
        if keys and key not in keys:out.append(section);continue
        proposal=copy.deepcopy(lookup.get(key,section))
        supplied={b.get('filing_key') for b in proposal['blocks']}
        selected_blocks=[block for block in section['blocks'] if block.get('filing_key') and
                         not block.get('auto_inserted') and block['filing_key'] not in supplied]
        if selected_blocks:
            from .report_evidence import filing_blocks
            from .filing_analysis import build
            if official_blocks is None:
                official_blocks=filing_blocks(build(ctx['company_id'],ctx['as_of'],ctx['end_year'],
                    scope=ctx['scope'],demo=bool(company(ctx['company_id'])['demo']),start_year=ctx['start_year']))
            proposal['blocks'].extend((official_blocks[block['filing_key']]|{'filing_key':block['filing_key']})
                if block['filing_key'] in official_blocks else block for block in selected_blocks)
        if (section.get('edited') or section.get('reviewed_at')) and not overwrite_edited:
            preserved=copy.deepcopy(section)
            preserved['refresh_proposal']=proposal
            out.append(preserved)
        else:out.append(proposal)
    refreshed_ids={ref for source in out for state in (source,source.get('refresh_proposal',{}))
                   for block in state.get('blocks',[]) for ref in block.get('source_ids',[])}
    return append_version(report_id,ctx,out,sorted(set(sources+old['source_ids'])|refreshed_ids),'자료 갱신 / 편집 내용 보존',old['version'])


def update_section(report_id, key, expected_version, action):
    report=get_version(report_id)
    if report['version']!=expected_version:
        raise ValueError('다른 버전이 저장되었습니다. 최신 버전을 연 뒤 작업하십시오.')
    section=next((item for item in report['sections'] if item['key']==key),None)
    if not section:
        raise ValueError('보고서 항목을 확인하십시오.')
    replacement=section.get('refresh_proposal')
    if action=='review':
        if replacement:
            raise ValueError('재분석 후보를 반영하거나 기존 내용을 유지한 뒤 검토를 완료하십시오.')
        if section.get('reviewed_at'):
            return report
        section['reviewed_at']=now()
        reason='항목 검토 완료'
    elif action=='reopen':
        section.pop('reviewed_at',None)
        reason='항목 검토 다시 열기'
    elif replacement:
        if action=='replace':
            report['sections'][report['sections'].index(section)]=replacement
            reason='재분석 내용으로 교체'
        elif action=='append':
            old_keys={block.get('filing_key') for block in section['blocks'] if block.get('filing_key')}
            additions=[b for b in replacement['blocks'] if b.get('filing_key') and b['filing_key'] not in old_keys]
            if not additions:
                raise ValueError('추가할 공시 표·차트가 없습니다. 기존 내용을 유지하거나 재분석 내용으로 교체하십시오.')
            if len(section['blocks'])+len(additions)>200:
                raise ValueError('보고서 항목의 콘텐츠 한도를 초과합니다.')
            section['blocks'].extend(additions)
            section['edited']=True
            section.pop('reviewed_at',None)
            reason='새 공시 표·차트 추가'
        else:
            reason='검토자가 기존 내용 유지'
        section.pop('refresh_proposal',None)
    else:
        raise ValueError('반영할 재분석 후보가 없습니다.')
    return append_version(report_id,report['context'],report['sections'],report['source_ids'],
                          reason+' · '+section['title'],expected_version)


def section_changes(before, after):
    old_blocks=before.get('blocks',[])
    new_blocks=after.get('blocks',[])
    def indexed(blocks):
        index={}
        counts={}
        for block in blocks:
            name=block.get('filing_key') or block.get('title') or block['type']
            counts[name]=counts.get(name,0)+1
            index[(name,counts[name])]=block
        return index
    old=indexed(old_blocks)
    new=indexed(new_blocks)
    changes=[]
    for key in dict.fromkeys([*old,*new]):
        x=old.get(key)
        y=new.get(key)
        block=y or x
        label=block.get('title') or {'paragraph':'문단','chart':'차트','table':'표'}[block['type']]
        if not x or not y:
            changes.append({'label':label,'before':'있음' if x else '—','after':'있음' if y else '—',
                            'kind':'추가' if y else '삭제'})
            continue
        if x==y:
            continue
        if x['type']==y['type']=='paragraph' and x['text']!=y['text']:
            changes.append({'label':label,'before':x['text'][:360],'after':y['text'][:360],'kind':'문단 수정'})
        elif x['type']==y['type']=='table':
            def cells(table):
                results={}
                counts={}
                for row in table['rows']:
                    if not row:
                        continue
                    label=str(row[0])
                    if len(row)>1 and '연도' in table['headers'][0]:
                        label+=' · '+str(row[1])
                    counts[label]=counts.get(label,0)+1
                    for col,(heading,value) in enumerate(zip(table['headers'][1:],row[1:]),1):
                        results[(label,str(heading),counts[label],col)]=value
                return results
            old_cells=cells(x)
            new_cells=cells(y)
            for cell in dict.fromkeys([*old_cells,*new_cells]):
                if old_cells.get(cell)!=new_cells.get(cell):
                    changes.append({'label':f'{label} · {cell[0]} · {cell[1]}','before':old_cells.get(cell),
                                    'after':new_cells.get(cell),'kind':'표 변경'})
            if x['headers']!=y['headers'] or (x['rows']!=y['rows'] and old_cells==new_cells):
                changes.append({'label':label,'before':len(x['rows']),'after':len(y['rows']),'kind':'표 구성 변경'})
        elif x['type']==y['type']=='chart' and (x['series']!=y['series'] or x['categories']!=y['categories']):
            changes.append({'label':label,'before':len(x['categories']),'after':len(y['categories']),'kind':'차트 자료 변경'})
        if set(x.get('source_ids',[]))!=set(y.get('source_ids',[])):
            changes.append({'label':label,'before':', '.join(map(str,x.get('source_ids',[]))),
                            'after':', '.join(map(str,y.get('source_ids',[]))),'kind':'출처 변경'})
    for field,label in (('missing','추가 확인 항목'),('reviewed_at','검토 상태'),('refresh_proposal','재분석 후보')):
        if before.get(field)!=after.get(field):
            changes.append({'label':label,'before':'있음' if before.get(field) else '—',
                            'after':'있음' if after.get(field) else '—','kind':label+' 변경'})
    return {'total_changes':len(changes),'changes':changes[:24]}


def compare(report_id,v1,v2):
    a=get_version(report_id,v1)
    b=get_version(report_id,v2)
    old={section['key']:section for section in a['sections']}
    new={section['key']:section for section in b['sections']}
    out=[]
    for key in dict.fromkeys([*new,*old]):
        before,after=old.get(key,{}),new.get(key,{})
        title=(after or before)['title']
        differences=section_changes(before,after)
        if not before or not after:
            differences['changes'].insert(0,{'label':title,'before':'있음' if before else '—',
                                             'after':'있음' if after else '—','kind':'항목 변경'})
            differences['total_changes']+=1
        normalize=lambda section:{k:v for k,v in section.items() if k not in ('generated_at','engine')}
        changed=normalize(before)!=normalize(after)
        raw=''
        if changed:
            diff=difflib.unified_diff(json.dumps(before,ensure_ascii=False,sort_keys=True,indent=2).splitlines(),
                                     json.dumps(after,ensure_ascii=False,sort_keys=True,indent=2).splitlines(),
                                     fromfile=f'v{v1}',tofile=f'v{v2}',lineterm='')
            from itertools import islice
            raw='\n'.join(islice(diff,150))
        out.append({'key':key,'title':title,'changed':changed,'diff':raw,**differences})
    return {'from_version':v1,'to_version':v2,'sections':out}
