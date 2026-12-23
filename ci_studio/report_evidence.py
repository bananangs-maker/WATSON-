"""Selectable filing tables and charts for an existing report version."""

from .finance import DAYS, LABELS


def evidence_cells(analysis, refs):
    evidence=analysis['evidence']
    cells=[]
    seen=set()
    for ref in dict.fromkeys(refs):
        item=evidence.get(ref)
        if not item:
            continue
        for cell in item.get('cells',[item]):
            key=(cell['document_id'],cell.get('locator',''),cell['year'],item['label'])
            if key in seen:
                continue
            seen.add(key)
            cells.append({'document_id':key[0],'locator':key[1],'year':key[2],'label':key[3],
                          'receipt':cell.get('receipt',''),'value':cell.get('value'),
                          'unit':cell.get('original_unit') or cell.get('unit') or item.get('unit',''),
                          'raw':cell.get('raw'),'note_title':cell.get('note_title') or item.get('title','')})
    return cells


def sourced(analysis, block, refs):
    cells=evidence_cells(analysis,refs)
    if cells:
        block['evidence_cells']=cells
        block['source_ids']=sorted(set(block.get('source_ids',[]))|{c['document_id'] for c in cells})
    return block


def filing_blocks(analysis):
    selections = {}
    pending={row['year'] for row in analysis.get('benchmark_series',[]) if row.get('revision_pending')}

    def choice(key, title, block, refs, note=''):
        sourced(analysis,block,refs)
        if not block.get('evidence_cells') or len(block.get('rows',[]))>500:
            return
        block.update(classification=block.get('classification','calculated'),title=title,description=note,
                     evidence_as_of=analysis['as_of'])
        selections[key] = block

    def quoted(point, scale=1e8):
        value = point and point['value']
        return '미확인' if value is None else round(value/scale,2)

    for group in analysis.get('business', []):
        body, refs = [], []
        for snapshot in group['years']:
            year = snapshot['year']
            if year in pending:
                continue
            for row in snapshot['rows']:
                sales, op = row['revenue'], row['profit']
                body.append([str(year),row['name'],quoted(sales),quoted(op),
                             '미확인' if row['margin'] is None else round(row['margin'],2),
                             snapshot['basis'],snapshot['status']])
                refs += sales['evidence_ids'] + (op['evidence_ids'] if op else [])
            if snapshot.get('total'):
                refs += snapshot['total']['evidence_ids']
        key, label = group['key'], group['label']
        choice(key+'_table',label+' 연도별 실적',{'type':'table',
            'headers':['연도','구분','매출(억원)','영업손익(억원)','이익률(%)','집계 기준','검증'], 'rows':body},refs)
        trend = []
        for item in reversed(group['years']):
            if item['year'] in pending or not item['rows']:
                if trend:
                    break
                continue
            trend.insert(0,item)
            if not item['joined']:
                break
        if len(trend) >= 2:
            latest = [row['name'] for row in trend[-1]['rows'] if row['name']!='내부거래 조정'][:6]
            by_year = [{row['name']:row['revenue'] for row in point['rows']} for point in trend]
            lines = [{'name':name,'values':[column[name]['value']/1e8 if name in column else None for column in by_year]}
                     for name in latest]
            choice(key+'_chart',label+' 매출 추이 (억원)',{'type':'chart','chart_kind':'line',
                'categories':[str(item['year']) for item in trend],'series':lines},
                [ref for column in by_year for name in latest if name in column for ref in column[name]['evidence_ids']],
                '같은 분류와 공시 비교 금액이 확인된 연도 구간입니다.')
    periods = analysis.get('cash_details', [])
    if periods:
        labels = LABELS | analysis.get('cash_labels', {})
        keys = ('cfo','capex','fcf','wc_total','wc_receivables','wc_inventory','wc_payables','inventory_raw',
                'inventory_wip','inventory_goods','inventory_allowance','receivable_overdue','receivable_allowance',
                'dso','dio','dpo','ccc','cip','cip_additions','cip_transfers','cash','debt_due_12m','debt_contract')
        headers = ['항목',*(str(period['year']) for period in periods)]
        body, refs = [], []
        for key in keys:
            points = [item['metrics'].get(key) if item['year'] not in pending else None for item in periods]
            if not any(points):
                continue
            unit, scale = ('일',1) if key in DAYS else ('억원',1e8)
            body.append([labels[key]+' ('+unit+')',*(quoted(point,scale) for point in points)])
            refs += [ref for point in points if point for ref in point['evidence_ids']]
        choice('cash_table','영업현금흐름과 투자·운전자본',{'type':'table','headers':headers,'rows':body},refs,
               'CAPEX는 유형·무형자산 취득 현금지출입니다. 건설중인자산 취득·대체는 장부 변동입니다.')
        lines, refs = [], []
        for key in ('cfo','capex','fcf'):
            points = [item['metrics'].get(key) if item['year'] not in pending else None for item in periods]
            if any(points):
                lines.append({'name':labels[key],'values':[round(p['value']/1e8,2) if p else None for p in points]})
                refs += [ref for point in points if point for ref in point['evidence_ids']]
        if len(lines)>1:
            choice('cash_chart','영업현금흐름·CAPEX·FCF (억원)',{'type':'chart','chart_kind':'line',
                'categories':headers[1:],'series':lines},refs)
    rd_rows, rd_refs, production_rows, production_refs=[],[],[],[]
    for item in analysis.get('operations', []):
        if item['year'] in pending:
            continue
        for key, point in item['rd'].items():
            if key=='rd_ratio' and not item['rd_ratio_verified']:
                continue
            unit,scale=('%',1) if key=='rd_ratio' else ('억원',1e8)
            rd_rows.append([str(item['year']),analysis['rd_labels'][key],quoted(point,scale),unit])
            rd_refs.extend(point['evidence_ids'])
        for point in item['production']:
            production_rows.append([str(item['year']),' / '.join(dict.fromkeys(v for v in (point['branch'],point['product'],point.get('site')) if v)),
                                    point['metric'],quoted(point,1),point['unit'],point['basis']])
            production_refs.extend(point['evidence_ids'])
    production_headers=['연도','사업·품목','항목','수치','단위','측정 기준']
    choice('production_table','생산능력·생산실적·가동률',{'type':'table','headers':production_headers,
           'rows':production_rows},production_refs)
    choice('rd_table','연구개발비 및 개발비 자산화',{'type':'table',
           'headers':['연도','항목','수치','단위'],'rows':rd_rows},rd_refs)
    combined=[[row[0],'연구개발',*row[1:],'사업보고서'] for row in rd_rows]+production_rows
    choice('operations_table','생산 및 연구개발',{'type':'table','headers':production_headers,
           'rows':combined},rd_refs+production_refs)
    commercial=analysis.get('business_metrics', [])
    sales,projects,sales_refs,project_refs=[],[],[],[]
    for entry in commercial:
        if entry['year'] in pending:
            continue
        mix=entry['sales_mix']
        if mix:
            sales.append([str(entry['year']),quoted(mix['exports']),quoted(mix['domestic']),
                          quoted(mix['total']),round(mix['share'],2)])
            sales_refs.extend(ref for key in ('exports','domestic','total') for ref in mix[key]['evidence_ids'])
        for p in entry['projects']:
            title={'contract':'수주총액','backlog':'수주잔고','delivered':'기납품액','investment':'시설투자'}.get(p['metric'],p['metric'])
            projects.append([str(entry['year']),p['title'],title,quoted(p,1e8 if p['unit']=='원' else 1),
                             '억원' if p['unit']=='원' else p['unit'],
                             ' · '.join(label+' '+value for label,value in p['dates'])])
            project_refs+=p['evidence_ids']
    choice('exports_table','내수·수출 매출 비교',{'type':'table','headers':['회계연도','수출(억원)','내수(억원)','매출(억원)','수출 비중(%)'],
        'rows':sales},sales_refs,'재무제표 매출과 일치하는 사업보고서 표시 기준입니다.')
    if len(projects)<=500:
        choice('projects_table','수주·주요 시설투자',{'type':'table','headers':['공시연도','공시 항목','금액 유형','금액','단위','기간'],
            'rows':projects},project_refs,'공시상 수주총액, 기납품액, 수주잔고 및 시설투자액은 서로 다른 범위의 수치입니다.')
    priorities=('debt','guarantee','receivable','inventory','cost','intangible','ppe','fx','related','customer','segment','geography')
    for topic in (() if analysis['year'] in pending else priorities):
        candidates=[t for t in analysis.get('note_tables',[]) if t['topic']==topic]
        candidates.sort(key=lambda t:(not t['sum_verified'],-sum(r['change'] is not None for r in t['rows'])))
        for t in candidates[:2]:
            rows=[];refs=[]
            for row in t['rows'][:24]:
                if not row.get('evidence_id'):
                    continue
                value=lambda amount:round(amount/1e8,2) if amount is not None else '미확인'
                rows.append([row['label'],*(value(x) for x in row['values']),value(row['change']),
                             round(row['shares'][1],2) if row['shares'][1] is not None else '—'])
                refs.append(row['evidence_id'])
            if rows:
                name=t['title']+(f" · {t['column']}" if t['column'] else '')
                choice('note_'+t['id'],name,{'type':'table','classification':'extracted',
                       'headers':['항목',*(str(y)+'년 (억원)' for y in t['periods']),'증감 (억원)','당기 비중 (%)'],
                       'rows':rows,'topic':topic},refs,
                       ('공시 표 합계 확인' if t['sum_verified'] else '합계 및 계층 구조 추가 확인')+
                       (' · 상위 24개 행 표시' if len(t['rows'])>24 else ''))
    return selections


def benchmark_blocks(data, metrics, common_only):
    blocks={}
    companies=data['companies']
    names=[company['name'] for company in companies]
    years=data['years']
    scope='연결' if data['scope']=='CFS' else '별도'
    for key in metrics:
        indicator=data['indicators'][key]
        label=indicator['label']
        unit='억원' if indicator['unit']=='원' else indicator['unit']
        scale=1e8 if indicator['unit']=='원' else 1
        checks=data['coverage'][key]
        points=[[row['metrics'].get(key) for row in company['series']] for company in companies]
        cells=[]
        chart_cells=[]
        categories=[]
        values=[[] for _ in companies]
        rows=[]
        breaks=False
        for index,year in enumerate(years):
            include=not common_only or checks[index]['common']
            # Native charts break at an empty category. All lines stop at a
            # basis transition so no interpolated values enter the workbook.
            if index and any(c['series'][index]['discontinued']!=c['series'][index-1]['discontinued']
                             for c in companies):
                categories.append('')
                for line in values:line.append(None)
                breaks=True
            categories.append(str(year))
            row=[str(year)]
            for line,company,observations in zip(values,companies,points):
                point=observations[index]
                value=round(point['value']/scale,2) if point is not None else None
                line.append(value if include else None)
                row.append(value if value is not None else '미확인')
                if point:
                    for ref in point['evidence_ids']:
                        item=company['evidence'][ref]
                        observations_cells=[{'document_id':cell['document_id'],'year':cell['year'],
                             'label':company['name']+' '+item['label'],'receipt':cell.get('receipt',''),
                             'locator':cell['locator']} for cell in item.get('cells',[item])]
                        cells.extend(observations_cells)
                        if include:chart_cells.extend(observations_cells)
            rows.append(row+[f"{checks[index]['available']}/{len(companies)}"])
        description=f"{scope} 기준 · 공개 기준일 {data['as_of']} · {indicator['definition']}"
        def metadata(title, refs):
            unique=[dict(items) for items in dict.fromkeys(tuple(cell.items()) for cell in refs)]
            return {'title':title,'classification':'calculated','description':description,
                    'source_ids':sorted({cell['document_id'] for cell in unique}),'evidence_cells':unique}
        blocks[f'benchmark_{key}_table']={'type':'table','headers':['연도',*(name+' ('+unit+')' for name in names),'확보 기업'],
                                         'rows':rows,**metadata(label+' 기업 비교',cells)}
        if chart_cells:
            chart={'type':'chart','chart_kind':'line','categories':categories,
                   'series':[{'name':name,'values':line} for name,line in zip(names,values)],
                   **metadata(label+' 기업별 추이 ('+unit+')',chart_cells)}
            chart['description']+=' · '+('모든 기업의 관측값이 있는 연도 표시' if common_only else '기업별 확보값 표시')
            if breaks:chart['description']+=' · 중단영업 표시 변경 구간에서 선을 끊음'
            blocks[f'benchmark_{key}_chart']=chart
    return blocks


def location_lines(block):
    """Stable, deduplicated source addresses for screen and document output."""
    return list(dict.fromkeys(
        f"[{cell['document_id']}] {cell['year']}년 {cell['label']} · 접수 {cell['receipt'] or '문서 ID'} · {cell['locator']}"
        for cell in block.get('evidence_cells', [])
    ))
