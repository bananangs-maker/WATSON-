"""Structured, source-linked analyses of explicitly labelled annual disclosures."""

import hashlib
import math
import re
from collections import defaultdict

from .finance import div
from .note_analysis import UNITS
from .parsing import number, period_of


def clean(text):
    return re.sub(r'\s+|\((?:\*|주)\d*\)', '', text)


def account(text):
    return clean(re.sub(r'^\s*(?:\(?\d+[.)]|[ⅠⅡⅢⅣⅤ]+[.])\s*', '', text))


MONEY_UNIT = re.compile(r'단위\s*[:：]\s*(백만원|천원|억원|원)(?![가-힣])')
TOTAL = re.compile(r'^(?:기업전체총계(?:합계)?|연결(?:합계|조정후)|지역합계|제품과용역합계|합계|총합계|총계|계)$')
REVENUE = {'매출', '매출액', '수익(매출액)', '매출액(수익)', '순매출액', '영업수익',
           '외부고객으로부터의수익', '외부고객에대한매출액', '외부고객매출액', '외부매출액', '외부매출',
           '고객과의계약에서생기는수익', '고객과의계약에서발생하는수익', '고객과의계약으로부터의수익'}
EXTERNAL_REVENUE = {x for x in REVENUE if x.startswith(('외부','고객과의계약'))}
PROFIT = {'영업이익', '영업이익(손실)', '영업손익', '영업손실', '영업손실(이익)'}
GEO = re.compile(r'지역별|지역에대한|지리적|국가별|^지역$')
SEGMENT = re.compile(r'영업부문|보고부문|사업부문|부문별보고|부문정보|제품별|품목별')
ADJUSTMENT = re.compile(r'내부거래|연결조정|부문간거래|연결실체내')
PERIOD_LABEL = re.compile(r'^(?:당기|전기|전전기)(?:초|말)?$')


def table_columns(note, year, terms=None):
    """Read local headers and period markers while preserving original cells."""
    for table in note['tables']:
        grid = table.get('expanded_rows') or table['rows']
        h = table.get('header_rows', 0)
        if not grid or table.get('layout'):
            continue
        if not h:
            h = next((i for i, row in enumerate(grid) if any(number(v) is not None for v in row[1:])), 0)
        if not 0 < h < len(grid):
            continue
        context = table.get('context', '')
        fallback = next((p for line in reversed(context.splitlines())
                         if (p := period_of(line, year)) is not None), None)
        periods = [period_of(cell, year) for cell in (row[0] for row in grid[:h]) if cell]
        fallback = next((p for p in reversed(periods) if p is not None), fallback)
        if fallback is None and re.search(r'당해사업연도|당해연도',clean(context)):
            fallback=year
        headers = [list(dict.fromkeys(row[i] for row in grid[:h] if i < len(row) and row[i]))
                   for i in range(len(grid[0]))]
        units = MONEY_UNIT.findall(context + ' ' + ' '.join(' '.join(row) for row in grid[:h]))
        unit = units[-1] if units else None
        for i, header in enumerate(headers[1:], 1):
            if not header:
                continue
            header_periods = []
            for label in header:
                p=period_of(label,year) or (terms or {}).get(clean(label))
                short=re.search(r'(?<!\d)(\d{2})[.]0?1[.]0?1\s*[~～]\s*(?:20\d{2}[.])?12[.]31',label)
                if p is None and short:
                    p=2000+int(short[1])
                header_periods.append(p)
            p = next((p for p in reversed(header_periods) if p is not None), fallback)
            if p not in (year, year - 1, year - 2):
                continue
            labels = []
            for label, period in zip(header, header_periods):
                if MONEY_UNIT.search(label):
                    continue
                label = clean(label)
                if period is not None:
                    label = re.sub(r'\(?(?:20)?\d{2}[.]0?1[.]0?1[~～](?:20\d{2}[.])?12[.]31\)?|(?:당기|전전기|전기)(?:초|말)?|제\d+기|20\d{2}(?:년|[.-]\d{1,2}(?:[.-]\d{1,2})?)', '', label)
                if label:
                    labels.append(label)
            yield table, grid, h, i, p, labels, unit


def note_cell(note, table, grid, row, col, year, unit, *, nil=False):
    raw = grid[row][col]
    value = number(raw.strip('%').replace('△', '-'))
    if value is None and nil and raw.strip() in ('-', '−', '–', '—'):
        value = 0
    if value is None or not math.isfinite(value):
        return None
    paths = table.get('cell_paths')
    locator = paths[row][col] if paths else f'{table["locator"]}/row[{row+1}]/cell[{col+1}]'
    return {'value': value * UNITS.get(unit, 1), 'raw': raw, 'original_unit': unit,
            'year': year, 'table_locator': table['locator'], 'locator': locator, 'note_title': note['title'],
            **{key: note[key] for key in ('document_id', 'receipt', 'url')}}


def register(evidence, label, cell):
    identity = [cell['document_id'], cell['locator'], cell['year'], label]
    key = 'D' + hashlib.sha256(repr(identity).encode()).hexdigest()[:20]
    evidence[key] = {'label': label, 'kind': 'disclosure', 'id': key, **cell}
    return {'value': cell['value'], 'evidence_ids': [key]}


def close_amount(left, right, cells):
    return left is not None and right is not None and math.isclose(
        left, right, rel_tol=0, abs_tol=max(1, sum(UNITS.get(c['original_unit'], 1) for c in cells)))


def region_basis(note):
    # Use the note's own definition. The phrase "external customer revenue"
    # describes the revenue type and does not establish geographic attribution.
    body = clean(note['body'])
    if re.search(r'(?:고객|거래처)(?:의)?(?:소재지|위치|소재국가)', body):
        return '고객 소재지'
    if re.search(r'(?:각법인|판매법인|종속기업|회사)(?:의)?소재지.{0,10}기준|지배기업및종속기업의소재국가', body):
        return '법인 소재지'
    return '집계 기준 미확인'


def hierarchical_revenue_candidates(note, year):
    """Extract explicit external revenue from crossed region/segment headers.

    Use the full header path rather than the final cell name alone. Region
    subtotals and country leaves are different views of the same revenue;
    never count both. For interim tables select cumulative columns, and never
    fill empty published cells with zero.
    """
    grouped = defaultdict(list)
    for table, grid, h, col, y, headers, unit in table_columns(note, year):
        if not unit or not headers or '%' in ''.join(headers):
            continue
        if any(x in ('3개월','당분기3개월','전분기3개월') or re.fullmatch(r'당?분기\(3개월\)',x) for x in headers):
            continue
        path = [x for x in headers if x not in ('누적','당분기','전분기','당반기','전반기','당기','전기','기간')]
        if not path:
            continue
        key=(table['locator'],y)
        grouped[key].append((table,grid,h,col,path,unit))
    output={};handled=set()
    for (locator,y),cols in grouped.items():
        table,grid,h,_,_,unit=cols[0]
        paths=[c[4] for c in cols]
        if not any('지역' in p for p in paths):
            continue
        # Only the rows explicitly describing outside-customer revenue.
        # Generic sales and internal transactions remain in the older parser.
        revrows=[i for i in range(h,len(grid)) if grid[i] and account(grid[i][0]) in EXTERNAL_REVENUE]
        if len(revrows)!=1:
            continue
        i=revrows[0]
        totals={};leaves={};subtotals={};invalid=False
        crossed=any('부문' in p for p in paths)
        # The full enterprise/segment/intersegment cube is not the external-
        # customer table. Do not infer external totals by adding gross data.
        if any(any(ADJUSTMENT.search(t) or t=='부문간수익' for t in p) for p in paths):
            continue
        for _,g,_,col,path,colunit in cols:
            if colunit!=unit or col>=len(g[i]):
                invalid=True;break
            cell=note_cell(note,table,g,i,col,y,unit)
            if cell is None:
                if g[i][col].strip() not in ('','-','–','—','−'):
                    invalid=True;break
                continue
            last=path[-1]
            if TOTAL.fullmatch(last):
                # A country subtotal can itself have a parent. Keep only the
                # explicitly identified final region/overall total.
                if last not in ('지역합계','합계','총합계','총계','계','기업전체총계','기업전체총계합계','연결합계','연결조정후'):
                    continue
                if totals:
                    invalid=True;break
                totals['합계']=cell
                continue
            if crossed:
                if '지역' not in path or len(path)<3:
                    invalid=True;break
                parent=path[path.index('지역')+1]
                if last=='부문합계':
                    if parent in subtotals:invalid=True;break
                    subtotals[parent]=cell
                    continue
                if '부문' not in path or parent in ('부문','지역합계','지역'):
                    invalid=True;break
                name=' · '.join((parent,last))
            else:
                if '지역' not in path:
                    invalid=True;break
                # Leaf country names derive from the original header; a
                # separate "외국" subtotal is not a country.
                if last in ('외국합계','해외합계','외국','해외') and len(path)>2:
                    continue
                name=last
            if name in leaves:
                invalid=True;break
            leaves[name]=cell
        if invalid or not totals or not leaves:
            continue
        total=totals['합계']
        if not close_amount(sum(c['value'] for c in leaves.values()),total['value'],[total,*leaves.values()]):
            continue
        if crossed:
            if subtotals:
                # If published, each region subtotal must also reconcile.
                parents=set(n.split(' · ',1)[0] for n in leaves)
                if set(subtotals)!=parents or any(not close_amount(sum(c['value'] for n,c in leaves.items() if n.split(' · ',1)[0]==p),s['value'],[s,*[c for n,c in leaves.items() if n.split(' · ',1)[0]==p]]) for p,s in subtotals.items()):
                    continue
            output[('segment',y,note['document_id'],locator,'공시 영업부문')]={
                'revenue':totals|leaves,'specificity':1}
            if subtotals and close_amount(sum(c['value'] for c in subtotals.values()),total['value'],[total,*subtotals.values()]):
                output[('geography',y,note['document_id'],locator,region_basis(note))]={
                    'revenue':totals|subtotals,'specificity':1}
        else:
            output[('geography',y,note['document_id'],locator,region_basis(note))]={
                'revenue':totals|leaves,'specificity':2 if any(len(p)>=3 and p[-2] in ('외국','해외','해외지역') for p in paths) else 1}
        handled.add(locator)
    return output,handled


def is_adjustment(value):
    return bool(re.search(r'내부거래|연결조정|부문간(?:거래|제거)|중요한조정사항',account(value)))


def add_cell(items,key,cell):
    if cell is None:return
    if key in items and (not items[key] or items[key]['value']!=cell['value']):
        items[key]={}
    elif key not in items:items[key]=cell


def verified_amounts(items):
    total=items.get('합계')
    parts=[c for n,c in items.items() if n!='합계']
    return bool(total and parts and all(parts) and close_amount(sum(c['value'] for c in parts),total['value'],[total,*parts]))


def structured_note_candidates(note,year):
    """Read row/column XBRL cubes by complete hierarchy, including signed
    eliminations. Ignore nested subtotal and empty cells; never infer zeros."""
    output={}
    for table,grid,h,col,y,headers,unit in table_columns(note,year):
        if not unit or not headers or any('%' in a or '3개월' in a for a in headers):continue
        path=[account(a) for a in headers]
        # Vertical XBRL table: enterprise > segments/regions > labels.
        if path[-1] in REVENUE|PROFIT:
            for axis,kind in [('부문','segment'),('지역','geography')]:
                items={}
                for ri,row in enumerate(grid[h:],h):
                    if col>=len(row):continue
                    leading=[account(v) for v in row[:col] if v.strip()]
                    if not leading or not leading[0].startswith('기업전체총계'):continue
                    cell=note_cell(note,table,grid,ri,col,y,unit)
                    if cell is None:continue
                    if axis not in leading and axis+'합계' not in leading:
                        if leading[-1]=='기업전체총계합계':add_cell(items,'합계',cell)
                        continue
                    if any(is_adjustment(v) for v in leading):
                        if leading[-1]==axis+'합계':add_cell(items,'내부거래 조정',cell)
                    elif '영업부문' in leading and axis in leading:
                        n=leading[-1]
                        if n not in (axis,axis+'합계') and not TOTAL.fullmatch(n):add_cell(items,n,cell)
                if not verified_amounts(items):continue
                basis=region_basis(note) if kind=='geography' else '공시 영업부문'
                if kind=='geography' and basis=='집계 기준 미확인':
                    snippet=''.join(''.join(row[col+1:]) for row in grid[h:])
                    if re.search('지배기업및종속기업의소재국가|법인소재지',clean(snippet)):basis='법인 소재지'
                key=(kind,y,note['document_id'],table['locator'],basis)
                output.setdefault(key,{'specificity':3})['operating_profit' if path[-1] in PROFIT else 'revenue']=items
        # Horizontal XBRL table: full header path identifies the grand total,
        # gross segment leaves, and the single adjustment subtotal.
        for axis,kind in [('부문','segment'),('지역','geography')]:
            if not any(a in ('기업전체총계','기업전체총계합계') for a in path):continue
            adjustment=any(is_adjustment(a) for a in path)
            if path[-1]=='기업전체총계합계':name='합계'
            elif axis not in path and axis+'합계' not in path:continue
            elif adjustment:
                if path[-1] not in (axis+'합계','합계','조정합계'):continue
                name='내부거래 조정'
            elif path[-1] in (axis,axis+'합계') or TOTAL.fullmatch(path[-1]):continue
            elif '영업부문' in path:name=path[-1]
            else:continue
            basis=region_basis(note) if kind=='geography' else '공시 영업부문'
            key=(kind,y,note['document_id'],table['locator'],basis)
            for ri,row in enumerate(grid[h:],h):
                if col>=len(row) or not row:continue
                label=account(row[0])
                if label not in REVENUE|PROFIT:continue
                if kind=='geography' and label in PROFIT:continue
                items=output.setdefault(key,{'specificity':3}).setdefault('operating_profit' if label in PROFIT else 'revenue',{})
                add_cell(items,name,note_cell(note,table,grid,ri,col,y,unit))
    return {k:v for k,v in output.items() if verified_amounts(v.get('revenue',{}))}


def structured_report_candidates(note,year):
    """Sales by explicit product/group hierarchy, including duplicated
    'other' labels under separate divisions and consolidated adjustments."""
    output={}
    branch_headers={'사업부문','사업구분','사업부','사업','부문'}
    product_headers={'품목','제품','제품명','주요생산품목','주요제품','생산품목','주요품목'}
    for table,grid,h,col,y,headers,unit in table_columns(note,year):
        if not unit or not headers or any('%' in a or '비중' in a or '비율' in a for a in headers):continue
        hs=[{account(r[i]) for r in grid[:h] if i<len(r)} for i in range(len(grid[0]))]
        branch=next((i for i,a in enumerate(hs[:col]) if a&branch_headers),None)
        product=next((i for i,a in enumerate(hs[:col]) if a&product_headers),None)
        if branch is None or product is None:continue
        # Product sales tables explicitly label revenue and include per-item ratios.
        explicit_sales=headers[-1] in REVENUE and any(any('비중' in a or '비율' in a for a in labels) for labels in hs)
        # Sales-by-business with domestic/export rows uses period-only amount
        # columns and the preceding sales-type header.
        domestic_export=any(any('매출유형' in a for a in labels) for labels in hs)
        if not (explicit_sales or domestic_export):continue
        groups=defaultdict(dict);subtotals={};adj=None;net=None;gross=None;geo={}
        for ri,row in enumerate(grid[h:],h):
            if col>=len(row) or max(branch,product)>=len(row):continue
            b,p=account(row[branch]),account(row[product])
            labels=[account(v) for v in row[:col] if v.strip()]
            cell=note_cell(note,table,grid,ri,col,y,unit)
            if cell is None:continue
            if is_adjustment(b):
                if adj is not None:adj={}
                else:adj=cell
                continue
            if TOTAL.fullmatch(b):
                if domestic_export and any(v in ('내수','수출','국내','해외') for v in labels):
                    category=next(v for v in labels if v in ('내수','수출','국내','해외'))
                    add_cell(geo,'내수' if category in ('내수','국내') else '수출',cell)
                elif domestic_export and labels[-1] in ('합계','소계') and not b.startswith('총'):
                    gross=cell
                else:net=cell
                continue
            if not b:continue
            if domestic_export:
                if labels[-1] in ('합계','소계','계','총계'):add_cell(subtotals,b,cell)
            elif p in ('소계','합계','계','총계'):
                add_cell(subtotals,b,cell)
            elif p:
                add_cell(groups[b],p,cell)
        if net is None:continue
        # For product tables, every branch subtotal must reconcile to leaves.
        if explicit_sales:
            if not groups or set(groups)!=set(subtotals):continue
            if any(not sub or not all(groups[b].values()) or not close_amount(sum(i['value'] for i in groups[b].values()),sub['value'],[sub,*groups[b].values()]) for b,sub in subtotals.items()):continue
            products={b+' · '+p:c for b,g in groups.items() for p,c in g.items()}
        else:products={}
        for kind,items in [('segment',dict(subtotals)),('product',products),('geography',geo)]:
            if not items or not all(items.values()):continue
            if kind=='geography' and (set(items)!= {'내수','수출'} or not gross or not close_amount(sum(i['value'] for i in items.values()),gross['value'],[gross,*items.values()])):continue
            if adj is not None:
                if not adj:continue
                items['내부거래 조정']=adj
            items['합계']=net
            if not verified_amounts(items):continue
            basis={'segment':'공시 사업부문별 매출','product':'공시 제품·사업별 매출','geography':'공시 내수·수출 구분'}[kind]
            output[kind,y,note['document_id'],table['locator'],basis]={'revenue':items,'specificity':3}
    return output


def business_candidates(notes, year):
    tables = defaultdict(lambda: defaultdict(dict))
    for note in notes:
        hier,handled=hierarchical_revenue_candidates(note,year)
        tables.update(hier)
        structured=structured_note_candidates(note,year)
        tables.update(structured)
        handled.update(k[3] for k in structured)
        for table, grid, h, col, y, headers, unit in table_columns(note, year):
            if table['locator'] in handled:
                continue
            if not unit or any('%' in label for label in headers):
                continue
            title = clean(note['title'])
            context = clean(table['context'])
            # Mixed quarter/YTD columns repeat the same label; use the
            # explicitly cumulative amount for the downstream YTD comparison.
            if any(x in ('3개월','당분기3개월','전분기3개월') for x in headers):
                continue
            headers=[x for x in headers if x not in ('누적','당분기','전분기','당반기','전반기')]
            last = headers[-1] if headers else ''
            matches = [account(grid[i][0]) for i in range(h, len(grid)) if grid[i] and grid[i][0]]
            region = any(GEO.search(token) for token in [*headers, context, title])
            segment = any(SEGMENT.search(token) for token in [*headers, context, title])
            row_metric = last in REVENUE or last in PROFIT or (
                last in ('', '구분', '공시금액') and (
                    segment and '매출액' in context or region and '지역별영업현황' in context)
                and not any(label in REVENUE | PROFIT for label in matches))
            # Major-customer concentration is not a product/region breakdown.
            if not region and re.search(r'주요고객|주요거래처|고객별|거래처별', title+context):
                continue
            if not (region or segment):
                continue
            # A parent heading can span both geographic and product tables.
            if not row_metric and not any(label in REVENUE | PROFIT for label in matches):
                continue
            if region:
                group = 'geography'
                basis = region_basis(note)
            else:
                single = '단일부문' in context or '단일부문' in clean(note['body'])
                group = 'product' if single or re.search('제품별|품목별|재화및용역|제품과용역|주요생산물및용역', ''.join(headers) + context) else 'segment'
                basis = '재화·용역별 매출' if group == 'product' else '공시 영업부문'
            location = (group, y, note['document_id'], table['locator'], basis)
            # A segment-in-columns table may contain both segment sales and
            # intersegment eliminations. Keep the elimination out of shares.
            adjusts = any(ADJUSTMENT.search(label) for label in headers)
            for i in range(h, len(grid)):
                if col >= len(grid[i]) or not grid[i][0]:
                    continue
                label = account(grid[i][0])
                metric = 'operating_profit' if (last if row_metric else label) in PROFIT else 'revenue'
                if (not row_metric and label not in REVENUE | PROFIT) or (group != 'segment' and metric != 'revenue'):
                    continue
                cell = note_cell(note, table, grid, i, col, y, unit)
                if cell is None:
                    continue
                name = label if row_metric else last
                if not name:
                    continue
                if row_metric and ADJUSTMENT.search(name) or adjusts:
                    if not TOTAL.fullmatch(name) and name not in ('부문합계', '내부거래조정', '연결조정', '내부거래', '부문간거래'):
                        continue
                    name = '내부거래 조정'
                elif name == '부문합계':
                    continue
                elif TOTAL.fullmatch(name):
                    name = '합계'
                group_cells = tables[location][metric]
                if name in group_cells and group_cells[name] != cell:
                    group_cells[name] = {}
                else:
                    group_cells[name] = cell
    return tables


def select_breakdown(candidates, group, year, totals):
    choices = []
    for (kind, y, doc_id, locator, basis), metrics in candidates.items():
        if kind != group or y != year:
            continue
        sales = metrics.get('revenue', {})
        total = sales.get('합계')
        details = {name: c for name, c in sales.items() if name != '합계'}
        if not total or not details or not all(details.values()):
            continue
        value = total['value']
        raw_cells = [total, *details.values()]
        additive = close_amount(sum(c['value'] for c in details.values()), value, raw_cells)
        reconciled = close_amount(value, totals['revenue'], [total])
        if not additive:
            continue
        profit = metrics.get('operating_profit', {})
        profit_total = profit.get('합계')
        profit_details = {name: c for name, c in profit.items() if name != '합계'}
        profit_ok = bool(profit_total and all(profit_details.values()) and
                         close_amount(profit_total['value'], totals['operating_profit'], [profit_total]))
        profit_complete = bool(profit_ok and close_amount(sum(c['value'] for c in profit_details.values()),
                                                          profit_total['value'], list(profit.values())))
        # Do not infer external revenue or composition from gross sales
        # when the disclosure also carries an elimination.
        gross = '내부거래 조정' in details
        choices.append({'basis': basis, 'total': total, 'revenue': details,
                        'profit': profit_details if profit_ok else {}, 'profit_total': profit_total if profit_ok else None,
                        'profit_complete': profit_complete, 'gross': gross, 'reconciled': reconciled,
                        'specificity':metrics.get('specificity',0)})
    if not choices:
        return None
    rank = lambda c: (c['reconciled'], not c['gross'], c['basis'] != '집계 기준 미확인', c['specificity'], bool(c['profit']), -UNITS.get(c['total']['original_unit'],1))
    best = max(rank(c) for c in choices)
    choices = [c for c in choices if rank(c) == best]
    signatures = {(c['basis'], tuple(sorted((k, v['value']) for k, v in c['revenue'].items())),
                   tuple(sorted((k, v['value']) for k, v in c['profit'].items()))) for c in choices}
    return choices[0] if len(signatures) == 1 else None


def comparable(current, previous):
    return (current and previous and current['reconciled'] and previous['reconciled']
            and current['basis'] == previous['basis'] and current['gross'] == previous['gross']
            and current['revenue'].keys() == previous['revenue'].keys())


def _series_name_key(name):
    # Only superficial label suffixes. Keep a distinct "other" bucket.
    key=clean(name).lower()
    other=bool(re.search(r'(?:기타|등|외)$',key))
    if other:key=re.sub(r'(?:기타|등|외)$','',key)
    key=re.sub(r'(?:사업부문|사업부|부문|사업|소재)$','',key)
    return (key,other) if len(key)>=2 else None


def _snapshot_mapping(snapshot, breakdown, kind):
    """Verify renames by a complete one-to-one same-period comparison."""
    names={r['name']:r['revenue']['value'] for r in snapshot['rows']}
    reference={k:v['value'] for k,v in breakdown['revenue'].items()}
    if names==reference:return {k:k for k in names}
    if kind!='segment' or len(names)!=len(reference):return None
    out={}
    for name,value in names.items():
        key=_series_name_key(name)
        matches=[k for k,v in reference.items() if v==value and (k==name or key is not None and key==_series_name_key(k))]
        if len(matches)!=1:return None
        out[name]=matches[0]
    if len(set(out.values()))!=len(reference):return None
    return out


def breakdown_series(history, reports, totals_evidence, evidence):
    groups = []
    for kind, label in [('segment', '영업부문'), ('product', '제품·사업별 매출'), ('geography', '지역별 매출')]:
        years = []
        for year, values in reports.items():
            candidates = history.get(year, {})
            current = select_breakdown(candidates, kind, year, values)
            # Annual reports can restate both comparative years. Use the latest
            # eligible filing that still reconciles with the selected statements.
            newer = next((candidate for yy in (year+2,year+1)
                          if (candidate:=select_breakdown(history.get(yy,{}),kind,year,values)) and candidate['reconciled']),None)
            if not current and not (newer and newer['reconciled']):
                years.append({'year': year, 'rows': [], 'status': '합계가 확인되는 공시 표 미확보'})
                continue
            selected = newer if newer and newer['reconciled'] else current
            same = comparable(current, selected) and all(
                cell['value'] == selected['revenue'][k]['value'] for k, cell in current['revenue'].items())
            status = '재무제표 매출과 일치' if selected['reconciled'] else '주석 합계와 재무제표 대조 필요'
            if selected is newer and not same:
                status += ' · 이후 공시의 비교표 적용'
            elif same:
                selected = current
            total = register(evidence, label + ' 주석 합계', selected['total'])
            total['evidence_ids'] += totals_evidence('revenue', year)
            basis = selected['basis']
            if selected['gross']:
                basis += ' · 부문 매출은 내부거래 제거 전'
            points = []
            show_share = (not selected['gross'] and selected['reconciled'] and
                          all(cell['value'] >= 0 for cell in selected['revenue'].values()))
            for name, cell in selected['revenue'].items():
                profit = selected['profit'].get(name)
                sale = register(evidence, name + ' 매출', cell)
                op = register(evidence, name + ' 영업손익', profit) if profit else None
                share = div(cell['value'], total['value'], 100) if show_share else None
                contribution_share=div(cell['value'],total['value'],100) if selected['gross'] and selected['reconciled'] else None
                margin = div(profit['value'], cell['value'], 100) if profit and name != '내부거래 조정' else None
                points.append({'name': name, 'series_name':name, 'revenue': sale, 'share': share, 'contribution_share':contribution_share, 'profit': op, 'margin': margin})
            profit_total = selected['profit_total']
            if profit_total and not selected['profit_complete']:
                status += ' · 부문 영업손익 합계와 연결 영업이익에 차이 있음'
            profit_check = register(evidence, label + ' 공시 전체 영업이익', profit_total) if profit_total else None
            if profit_check:
                profit_check['evidence_ids'] += totals_evidence('operating_profit', year)
            years.append({'year': year, 'basis': basis, 'status': status, 'total': total, 'profit_total': profit_check, 'rows': points,
                          'joined': False})
        bridges = []
        for previous, current in zip(years, years[1:]):
            y = current['year']
            if y - 1 not in reports:
                continue
            this_filing = history.get(y, {})
            before = select_breakdown(this_filing, kind, y - 1, reports[y - 1])
            after = select_breakdown(this_filing, kind, y, reports[y])
            if not comparable(after, before):
                continue
            old_map=_snapshot_mapping(previous,before,kind)
            new_map=_snapshot_mapping(current,after,kind)
            current['joined'] = bool(previous.get('basis') == current.get('basis')
                                 and old_map and new_map)
            if current['joined']:
                previous_series={old_map[r['name']]:r['series_name'] for r in previous['rows']}
                for row in current['rows']:
                    row['series_name']=previous_series[new_map[row['name']]]
            current['profit_joined'] = bool(current['joined'] and before['profit'] and after['profit']
                and all({item['name']: item['profit']['value'] for item in snapshot['rows'] if item['profit']}
                        == {key: cell['value'] for key, cell in snapshot_profit.items() if key in breakdown['revenue']}
                        for snapshot, snapshot_profit, breakdown in
                        ((previous, before['profit'], before), (current, after['profit'], after))))
            effects = []
            for name, cell in after['revenue'].items():
                prior = before['revenue'][name]
                effect = cell['value'] - prior['value']
                ids = [register(evidence, name + ' 매출', c)['evidence_ids'][0] for c in (prior, cell)]
                effects.append({'name': name, 'value': effect, 'evidence_ids': ids})
            change = after['total']['value'] - before['total']['value']
            bridges.append({'year': y, 'change': change, 'effects': sorted(effects, key=lambda e: -abs(e['value'])),
                            'evidence_ids': totals_evidence('revenue', y - 1) + totals_evidence('revenue', y)})
        groups.append({'key': kind, 'label': label, 'years': years, 'bridges': bridges})
    return groups


DA_TOTAL={'감가상각비및무형상각비','감가상각비및무형자산상각비','감가상각비와무형자산상각비','감가상각비와상각비','감가상각비및상각비'}


def combined_da(note,year,revenue,profit):
    """A verified enterprise-level D&A total in the same operating-scope
    table as revenue and operating profit. Never sum unclassified expenses."""
    found=[]
    for t,g,h,col,y,headers,unit in table_columns(note,year):
        if y!=year or not unit or any('%' in x or '3개월' in x for x in headers):continue
        if not headers or account(headers[-1]) not in ('기업전체총계합계','기업전체총계','연결합계','합계','총계'):continue
        rows=defaultdict(list)
        for i,row in enumerate(g[h:],h):
            if not row or col>=len(row):continue
            label=account(row[0])
            key='da' if label in DA_TOTAL else 'revenue' if label in REVENUE else 'op' if label in PROFIT else None
            if key:
                cell=note_cell(note,t,g,i,col,y,unit)
                if cell:rows[key].append(cell)
        if not all(len(rows[k])==1 for k in ('da','revenue','op')):continue
        d,r,p=(rows[k][0] for k in ('da','revenue','op'))
        if d['value']>=0 and close_amount(r['value'],revenue,[r]) and close_amount(p['value'],profit,[p]):
            found.append(d)
    return unique_cell(found)


WC_TOTAL = re.compile(r'^(?:영업활동으로인한)?(?:영업)?자산[·ㆍ,.및과]*부채(?:의)?변동(?:합계|계)?$|^운전자본(?:의)?변동$')
WC_ITEMS = {
    'wc_receivables': ('매출채권 현금효과', '매출채권'),
    'wc_inventory': ('재고자산 현금효과', '재고자산'),
    'wc_payables': ('매입채무 현금효과', '매입채무'),
}
CASH_LABELS = {
    'wc_total': '영업활동 자산·부채 변동',
    **{key: label for key, (label, _) in WC_ITEMS.items()},
    'inventory_raw': '재고 주석 · 원재료 장부금액',
    'inventory_wip': '재고 주석 · 재공품 장부금액',
    'inventory_goods': '재고 주석 · 제품 장부금액',
    'inventory_allowance': '재고 주석 · 평가손실 충당금 잔액',
    'receivable_allowance': '연령 분석표 · 매출채권 손실충당금',
    'receivable_overdue': '연령 분석표 · 연체 매출채권 총액',
    'cip': '건설중인자산 기말 장부금액',
    'cip_additions': '건설중인자산 당기 취득',
    'cip_transfers': '건설중인자산 대체 증감',
    'debt_contract': '1년 미만 차입금 계약 현금흐름',
}
CASH_GROUP = r'^(?:영업활동(?:으로인한)?현금흐름|투자활동(?:으로인한)?현금흐름|재무활동(?:으로인한)?현금흐름)$'


def working_capital_item(labels, active=False):
    label = labels[-1]
    if WC_TOTAL.fullmatch(label):
        return 'wc_total'
    if not active and not any(WC_TOTAL.fullmatch(s) for s in labels[:-1]):
        return None
    for key, (_, prefix) in WC_ITEMS.items():
        suffix = label.removeprefix(prefix)
        if suffix != label and re.fullmatch(r'(?:의)?(?:감소|증가|증감)(?:\((?:감소|증가)\))?', suffix):
            return key
    return None


def cash_statement_cells(statements, year, docs):
    grouped = defaultdict(list)
    operating = False
    active = False
    for row in statements:
        if row['sj_div'] != 'CF' or row.get('currency') != 'KRW':
            continue
        name = account(row['account_nm'])
        if re.match(CASH_GROUP, name):
            operating = name.startswith('영업')
            active = False
        if not operating:
            continue
        if re.match(r'^\s*(?:\d+[.]|\(\d+\))', row['account_nm']):
            active = False
        key = working_capital_item([name], active)
        if key == 'wc_total':
            active = True
        if not key:
            continue
        index = int('amount_cells' in row and year == int(row['frmtrm_nm']))
        raw = row['frmtrm_amount'] if index else row['thstrm_amount']
        amount = number(raw)
        if 'amount_cells' in row:
            cell = row['amount_cells'][index]
        else:
            cell = {'locator': row['locator'] + ' thstrm_amount', 'value': amount, 'raw': raw, 'original_unit': '원'}
        if cell['value'] is not None and math.isfinite(cell['value']):
            grouped[key].append(cell | {'year': year, 'note_title': '현금흐름표',
                                       'document_id': row['document_id'], 'receipt': row['receipt'],
                                       'url': docs[row['document_id']]['url']})
    return grouped


def receivable_aging(note, year, filing_year=None):
    """Use a same-table gross balance check for ageing bands reported as rows by period."""
    for table in note['tables']:
        grid = table.get('expanded_rows') or table['rows']
        if not grid or '매출채권' not in clean(table['context'] + note['title']):
            continue
        headers = [clean(label) for label in grid[0]]
        overdue = [i for i, label in enumerate(headers) if label.endswith('연체')]
        current = [i for i, label in enumerate(headers) if label in ('정상', '미연체', '연체되지않은채권')]
        totals = [i for i, label in enumerate(headers) if TOTAL.fullmatch(label)]
        units = MONEY_UNIT.findall(table['context'])
        if not overdue or len(current) != 1 or len(totals) != 1 or not units:
            continue
        unit = units[-1]
        period = None
        for index, row in enumerate(grid[1:], 1):
            if len(row) != len(headers):
                continue
            label = account(row[0])
            period = period_of(label, filing_year if filing_year is not None else year) or period
            if period != year:
                continue
            if label == '손실충당금':
                reserve = note_cell(note, table, grid, index, totals[0], year, unit)
                if reserve:
                    yield 'receivable_allowance', reserve
            if label not in ('총장부금액-매출채권', '총장부금액–매출채권', '총장부금액'):
                continue
            cells = [note_cell(note, table, grid, index, col, year, unit, nil=True)
                     for col in (*overdue, current[0], totals[0])]
            if not all(cells):
                continue
            total = cells[-1]
            if close_amount(sum(c['value'] for c in cells[:-1]), total['value'], cells):
                yield 'receivable_gross', total
                bands = cells[:len(overdue)]
                yield 'receivable_overdue', total | {'value':sum(c['value'] for c in bands),
                    'cells':bands, 'locator':' + '.join(c['locator'] for c in bands)}

def cash_note_cells(notes, filing_year, year):
    out = defaultdict(list)
    for note in notes:
        if year == filing_year:
            for key, cell in receivable_aging(note, year):
                if key != 'receivable_gross':
                    out[key].append(cell)
        for table, grid, h, col, y, headers, unit in table_columns(note, filing_year):
            if y not in (year, year - 1) or not unit or any('%' in label for label in headers):
                continue
            context = clean(note['title'] + ' ' + table['context'])
            last = headers[-1] if headers else ''
            if y == year and '재고자산' in context and last in ('장부금액','평가손실충당금','평가충당금'):
                for i in range(h, len(grid)):
                    name = account(grid[i][0])
                    key = {'원재료':'inventory_raw','재공품':'inventory_wip','제품':'inventory_goods'}.get(name)
                    if last != '장부금액':
                        key = 'inventory_allowance' if TOTAL.fullmatch(name) else None
                    if key and col < len(grid[i]):
                        cell = note_cell(note, table, grid, i, col, year, unit)
                        if cell:
                            out[key].append(cell)
            aging = '매출채권' in context and bool(re.search('연체|손실충당금', context))
            period = y
            if aging:
                for i in range(h, len(grid)):
                    row = grid[i]
                    if col >= len(row):
                        continue
                    label = account(row[0])
                    # Comparative tables may put the periods between row groups.
                    period = period_of(label, filing_year) or period
                    if period != year:
                        continue
                    key = None
                    if last == '연체채권' and '매출채권' in headers and label == '금융자산':
                        key = 'receivable_overdue'
                    if TOTAL.fullmatch(last) and label == '손실충당금':
                        key = 'receivable_allowance'
                    if key and (cell := note_cell(note, table, grid, i, col, year, unit)):
                        out[key].append(cell)
            if y != year:
                continue
            cash = '현금흐름' in context and not re.search('비현금|현금의유출이없는|수반하지않은', context)
            active = False
            for i in range(h, len(grid)):
                row = grid[i]
                if col >= len(row) or not row[0]:
                    continue
                first = account(row[0])
                if cash:
                    labels = [account(value) for value in row[:col] if value and number(value) is None]
                    if labels and (key := working_capital_item(labels, active and col == 1)):
                        active = active or key == 'wc_total'
                        cell = note_cell(note, table, grid, i, col, year, unit)
                        if cell:
                            out[key].append(cell)
                if first == '건설중인자산' and last in ('장부금액', '기말', '기말장부금액'):
                    cell = note_cell(note, table, grid, i, col, year, unit)
                    if cell and cell['value'] >= 0:
                        key = 'cip_book' if last == '장부금액' else 'cip'
                        out[key].append(cell)
                    # Only disclose separately identified flows when the
                    # beginning balance and all movement cells tie to the end.
                    if last != '기말' or col < 3 or clean(grid[h - 1][1]) != '기초' or not cell:
                        continue
                    movements = [note_cell(note, table, grid, i, j, year, unit, nil=True)
                                 for j in range(1, col)]
                    if not all(movements) or not close_amount(sum(c['value'] for c in movements), cell['value'], movements + [cell]):
                        continue
                    for j, movement in enumerate(movements, 1):
                        header = clean(grid[h - 1][j])
                        if header in ('취득', '취득및자본적지출'):
                            out['cip_additions'].append(movement)
                        elif header in ('대체', '대체증감'):
                            out['cip_transfers'].append(movement)
                if (first == '차입금' and last in ('1년미만', '1년이내', '12개월이내')
                    and re.search('유동성위험|계약상현금흐름', context)):
                    cell = note_cell(note, table, grid, i, col, year, unit)
                    if cell and cell['value'] >= 0:
                        out['debt_contract'].append(cell)
    return out


def unique_cell(cells):
    return cells[0] if cells and len({c['value'] for c in cells}) == 1 else None


def cash_details(notes, statements, reports, docs, fact_evidence, evidence):
    periods = []
    for year, financial in reports.items():
        statement = cash_statement_cells(statements.get(year, []), year, docs)
        disclosures = cash_note_cells(notes.get(year, []), year, year)
        metrics = {}
        for key, label in CASH_LABELS.items():
            candidates = statement.get(key) or disclosures.get(key)
            book = unique_cell(disclosures.get('cip_book'))
            if key == 'cip' and book and (not candidates or all(
                close_amount(book['value'], cell['value'], [book, cell]) for cell in candidates
            )):
                candidates = [book]
            cell = unique_cell(candidates)
            if cell:
                metrics[key] = register(evidence, label, cell)
        # Retain movements from the source statement and inventory/receivable
        # balances as separate facts. Balance deltas are not cash flow.
        for key in ('inventory', 'receivables', 'payables', 'dso', 'dio', 'dpo', 'ccc',
                    'cfo', 'capex', 'fcf', 'cash', 'debt_due_12m', 'short_debt', 'current_long_debt'):
            value = financial[key]
            if value is None:
                continue
            sources = {'fcf': ('cfo', 'capex'), 'dso': ('receivables', 'revenue'),
                       'dio': ('inventory', 'cogs'), 'dpo': ('payables', 'cogs'),
                       'ccc': ('inventory', 'cogs', 'receivables', 'revenue', 'payables')}
            balance_keys = {'inventory', 'receivables', 'payables'}
            ids = []
            for metric in sources.get(key, (key,)):
                ids += fact_evidence(metric, year)
                if key in ('dso', 'dio', 'dpo', 'ccc') and metric in balance_keys:
                    ids += fact_evidence(metric, year - 1)
            metrics[key] = {'value': value, 'evidence_ids': list(dict.fromkeys(ids))}
        periods.append({'year': year, 'metrics': metrics})
    return periods


TERM = re.compile(r'제(\d+)기')
YEAR_TERM = re.compile(r'(20\d{2})년\(제(\d+)기\)')
RD_LABELS = {
    'rd_total': '연구개발비 총액',
    'rd_expense': '연구개발비 당기 비용',
    'rd_capitalized': '개발비 자산화 공시액',
    'rd_ratio': '공시 연구개발비율',
    'rd_subsidy': '연구개발비 관련 정부보조금',
    'rd_personnel': '연구개발 인건비',
    'rd_materials': '연구개발 원재료비',
    'rd_depreciation': '연구개발 감가상각비',
}
RD_ACCOUNTS = {
    '정부보조금': 'rd_subsidy', '국가보조금': 'rd_subsidy', '국고보조금': 'rd_subsidy', '정부보조금차감액': 'rd_subsidy',
    '인건비': 'rd_personnel', '원재료비': 'rd_materials', '감가상각비': 'rd_depreciation',
    '연구개발비용총계': 'rd_total', '연구개발비총계': 'rd_total',
    '연구개발비(비용)': 'rd_expense', '연구개발비용(비용)': 'rd_expense',
    '자산처리': 'rd_capitalized', '자산화': 'rd_capitalized', '개발비(무형자산)': 'rd_capitalized', '개발비자산화': 'rd_capitalized',
    '개발비(자산화)': 'rd_capitalized', '연구개발비(자산화)': 'rd_capitalized',
}


def filing_terms(notes, statements, year):
    terms = set()
    for row in statements:
        if m := TERM.fullmatch(clean(row.get('thstrm_nm') or '')):
            terms.add(int(m[1]))
    for note in notes:
        for text in [note['body'], *(t['context'] for t in note['tables'])]:
            terms.update(int(m[2]) for m in YEAR_TERM.finditer(clean(text)) if int(m[1]) == year)
    if len(terms) != 1:
        return {}
    term = terms.pop()
    return {f'제{term-offset}기': year-offset for offset in range(3)}


def rd_scope(text):
    body=clean(text)
    if re.search(r'연구개발비.{0,35}매출액비율.{0,25}별도재무제표',body):return 'OFS'
    if re.search(r'연구개발비.{0,35}매출액비율.{0,25}연결재무제표',body):return 'CFS'
    return None


def rd_key(name, explicit_total):
    name=account(name)
    if name.startswith('(') and name.endswith(')'):name=name[1:-1]
    if name in ('연구개발비용','연구개발비','연구개발비총액','연구개발비용총액','연구개발비합계','연구개발비용합계'):
        return 'rd_total'
    if not explicit_total and name in ('연구개발비계','연구개발비용계'):
        return 'rd_total'
    if re.match(r'^연구개발비(?:용)?/?매출액(?:비율|대비)',name):
        return 'rd_ratio'
    return RD_ACCOUNTS.get(name)


RD_COMBINED = re.compile(r'^([0-9,]+(?:\.\d+)?)\s*\(\s*([0-9,]+(?:\.\d+)?)\s*%\s*\)$')

def operations(notes, statements, reports, totals_evidence, evidence, scope='CFS'):
    """Select entire R&D tables, never mix subsidiary/parent cells.
    The revenue denominator validates explicit ratios before ranking tables.
    """
    tables=defaultdict(dict)
    for filing_year, year_notes in notes.items():
        terms=filing_terms(year_notes,statements.get(filing_year,[]),filing_year)
        for note in year_notes:
            declared=rd_scope(note['body'])
            for table,grid,h,col,y,headers,unit in table_columns(note,filing_year,terms):
                if y not in reports or not unit or '연구개발' not in clean(note['title']+' '+table['context']):
                    continue
                if any('%' in k or '비중' in k for k in headers):continue
                explicit_total=any(rd_key(cell,True)=='rd_total' for row in grid[h:] for cell in row[:2])
                found={};bad=False;expense_parts={};combined_total=None
                for i,row in enumerate(grid[h:],h):
                    if col>=len(row):continue
                    label_bound=next((j for j in range(1,col+1) if any(j<len(hrow) and (period_of(hrow[j],filing_year) or terms.get(clean(hrow[j]))) is not None for hrow in grid[:h])),col)
                    labels=[account(x) for x in row[:label_bound] if x.strip() not in ('','-','—') and number(x.strip().rstrip('%')) is None]
                    if not labels:continue
                    key=rd_key(labels[-1],explicit_total)
                    # Some reports print the amount and ratio in one cell,
                    # with an explicit total label and ratio in parentheses.
                    if re.fullmatch(r'(?:합계|총계|계)\(매출액대비비율\)',labels[-1]):
                        match=RD_COMBINED.fullmatch(row[col].strip())
                        if match:
                            amount,ratio=match.groups()
                            grid_copy=list(grid);grid_copy[i]=list(row);grid_copy[i][col]=ratio+'%'
                            cell=note_cell(note,table,grid_copy,i,col,y,'%')
                            if cell and math.isfinite(number(amount)):
                                cell['source_raw']=row[col];found['rd_ratio']=cell
                                combined_total=number(amount)*UNITS[unit]
                        continue
                    # Expense subtotals must refer to explicit R&D expense
                    # accounting rows, not generic SG&A elsewhere in the report.
                    if '비용처리' in labels[:-1] and labels[-1] in ('제조원가','판관비','판매비와관리비','판매비및관리비'):
                        cell=note_cell(note,table,grid,i,col,y,unit,nil=True)
                        if cell is None or labels[-1] in expense_parts:bad=True;break
                        expense_parts[labels[-1]]=cell;continue
                    if key is None:continue
                    if key=='rd_ratio' and '%' not in row[col]:continue
                    if key!='rd_ratio' and '%' in row[col]:continue
                    cell=note_cell(note,table,grid,i,col,y,'%' if key=='rd_ratio' else unit)
                    if not cell or (cell['value']<0 and key!='rd_subsidy'):continue
                    if key in found and found[key]['value']!=cell['value']:bad=True;break
                    found[key]=cell
                if bad or 'rd_total' not in found:continue
                if combined_total is not None and not close_amount(combined_total,found['rd_total']['value'],[found['rd_total']]):
                    continue
                if expense_parts and 'rd_expense' not in found:
                    parts=list(expense_parts.values())
                    total_expense=sum(c['value'] for c in parts)
                    # Published expense + capitalized amount must reconcile to
                    # published gross total before creating a combined expense.
                    cap=found.get('rd_capitalized')
                    if cap and close_amount(total_expense+cap['value'],found['rd_total']['value'],[cap,found['rd_total'],*parts]):
                        found['rd_expense']=parts[0]|{'value':total_expense,'raw':' + '.join(c['raw'] for c in parts),'locator':' + '.join(c['locator'] for c in parts),'components':parts}
                marker=(filing_year,note['document_id'],table['locator'])
                local=rd_scope(table['context'])
                tables[y][marker]={'cells':found,'scope':local or declared}
    data=[]
    for year,fin in reports.items():
        candidates=[]
        for marker,item in tables[year].items():
            cells=item['cells'];ratio=cells.get('rd_ratio')
            raw=ratio['raw'].strip('% ') if ratio else ''
            digits=len(raw.split('.')[-1]) if '.' in raw else 0
            calc=div(cells['rd_total']['value'],fin['revenue'],100)
            match=bool(ratio and calc is not None and item['scope'] in (None,scope) and
                       math.isclose(calc,ratio['value'],rel_tol=0,abs_tol=.5*10**(-digits)+.0001))
            candidates.append((marker,item,match))
        # A matching full-company denominator is stronger evidence than
        # newer subsidiary tables. Otherwise only unambiguous source tables.
        matching=[c for c in candidates if c[2]]
        pool=matching or [c for c in candidates if c[1]['scope']==scope] or candidates
        chosen=None
        if pool:
            newest=max(c[0][0] for c in pool)
            eligible=[c for c in pool if c[0][0]==newest]
            signatures={(c[1]['scope'],tuple(sorted((k,v['value']) for k,v in c[1]['cells'].items()))) for c in eligible}
            # Never choose an arbitrary subsidiary when two totals remain.
            if len(signatures)==1:chosen=eligible[0]
        research={};registered={};ratio_ok=False;ratio_basis=None
        status='복수 법인·범위 구분 미확인' if candidates else '공시 표 미확인'
        if chosen:
            _,item,ratio_ok=chosen
            ratio_basis=item['scope']
            # A contradictory scope/denominator is not a company total.
            # Keep the raw observations linked for review, but exclude them
            # from company charts and derived analysis.
            permitted=ratio_ok or ('rd_ratio' not in item['cells'] and ratio_basis==scope)
            status='선택 재무제표 매출액 대조' if ratio_ok else '공시 범위·매출 기준 미검증'
            registered={k:register(evidence,RD_LABELS[k],c) for k,c in item['cells'].items()}
            if permitted:research=registered
            if ratio_ok:
                research['rd_ratio']['evidence_ids']+=research['rd_total']['evidence_ids']+totals_evidence('revenue',year)
        from .production import extract as extract_production
        # One consistent, site-aware extractor; no legacy fallback with
        # unverified percentage identities.
        output=extract_production(notes.get(year,[]),year,4,scope,evidence,statements.get(year,[]))
        data.append({'year':year,'rd':research,'rd_review':registered if not research else {},'rd_status':status,'rd_ratio_verified':ratio_ok,'rd_ratio_scope':ratio_basis,
                     'production':output,'collected':bool(notes.get(year)),
                     'sources':sorted({note['document_id'] for note in notes.get(year,[])})})
    return data


def home_market_candidates(note,year):
    """Resolve a report's own segment-specific definition of '본국내'.
    Do not translate it to Korea by default or invent export destinations."""
    output={}
    definition=clean(note['body'])
    mapping=defaultdict(set)
    for branch,country in re.findall(r'([가-힣A-Za-z0-9·]+?)(?:부문)?의본국내는([가-힣A-Za-z]+?)(?:을|를)뜻합니다?',definition):
        mapping[branch].add(country)
    # Natural-language definition may be joined with a conjunction.
    for branch,country in re.findall(r'([가-힣A-Za-z0-9·]+?)(?:부문)?의본국내는([가-힣A-Za-z]+?)(?:을|를)뜻하며',definition):
        mapping[branch].add(country)
    if not mapping:return output
    for table,grid,h,col,y,headers,unit in table_columns(note,year):
        if not unit:continue
        hs=[{account(r[i]) for r in grid[:h] if i<len(r)} for i in range(len(grid[0]))]
        branch=next((i for i,a in enumerate(hs[:col]) if '사업부문' in a),None)
        if branch is None or not any('매출유형' in a for a in hs[:col]):continue
        leaves=defaultdict(list);segments={};by_branch=defaultdict(dict);total=None;invalid=False;expected=set()
        for ri,row in enumerate(grid[h:],h):
            if col>=len(row) or branch>=len(row):continue
            b=account(row[branch]); labels=[account(v) for v in row[:col] if v.strip()]
            if not labels:continue
            marker=labels[-1]
            if TOTAL.fullmatch(b):
                if marker=='합계':total=note_cell(note,table,grid,ri,col,y,unit)
                continue
            if marker not in ('본국내','수출','합계','소계'):continue
            cell=note_cell(note,table,grid,ri,col,y,unit,nil=True)
            if cell is None:invalid=True;break
            if marker in ('합계','소계'):
                if b in segments:invalid=True;break
                segments[b]=cell;continue
            if marker in by_branch[b]:invalid=True;break
            by_branch[b][marker]=cell
            if marker=='본국내':
                matches={a for k,values in mapping.items() if b==k or b+'부문'==k for a in values}
                if len(matches)!=1:invalid=True;break
                expected.add(b);label=next(iter(matches))
            else:label='수출(국가 미확인)'
            leaves[label].append(cell)
        cells=[c for v in leaves.values() for c in v]
        if invalid or not total or not expected or not cells or set(by_branch)!=set(segments) or expected!=set(segments):continue
        if any(set(parts)!= {'본국내','수출'} or not close_amount(sum(c['value'] for c in parts.values()),segments[b]['value'],[segments[b],*parts.values()]) for b,parts in by_branch.items()):continue
        if not close_amount(sum(c['value'] for c in cells),total['value'],[total,*cells]):continue
        regions={k:v[0]|{'value':sum(c['value'] for c in v),'raw':' + '.join(c['raw'] for c in v),'locator':' + '.join(c['locator'] for c in v),'components':v} for k,v in leaves.items()}
        output['geography',y,note['document_id'],table['locator'],'공시 사업부문별 본국내 정의 및 수출']={'revenue':regions|{'합계':total},'specificity':4}
        if segments and expected==set(segments) and close_amount(sum(c['value'] for c in segments.values()),total['value'],[total,*segments.values()]):
            output['segment',y,note['document_id'],table['locator'],'공시 사업부문별 매출']={'revenue':segments|{'합계':total},'specificity':4}
    return output


def business_report_candidates(notes, year):
    """Explicit sales tables in II. 사업의 내용, including merged domestic/export rows.

    Current-period product tables may omit a year column. The receipt supplies
    the period, and the result must later reconcile to that period's revenue.
    """
    candidates={}
    for note in notes:
        candidates.update(structured_report_candidates(note,year))
        candidates.update(home_market_candidates(note,year))
        for t in note['tables']:
            if t.get('layout'):continue
            grid=t.get('expanded_rows') or t['rows']
            if not grid:continue
            h=t.get('header_rows') or next((i for i,r in enumerate(grid) if any(number(x) is not None for x in r[1:])),0)
            if not 0<h<len(grid):continue
            headers=[''.join(dict.fromkeys(clean(r[i]) for r in grid[:h] if i<len(r))) for i in range(len(grid[0]))]
            unit_matches=MONEY_UNIT.findall(t.get('context','')+' '+' '.join(' '.join(r) for r in grid[:h]))
            if not unit_matches:continue
            unit=unit_matches[-1]
            # Explicit product/business sales and total, not purchase/capacity tables.
            name_col=next((i for i,a in enumerate(headers) if a in ('품목','제품','제품명')),None)
            if name_col is None:
                name_col=next((i for i,a in enumerate(headers) if a=='사업부문'),None)
            sales_columns=[]
            for col in range(len(headers)):
                labels=[clean(r[col]) for r in grid[:h] if col<len(r)]
                if not any(a in REVENUE for a in labels):continue
                yy=next((p for a in labels if (p:=period_of(a,year)) in (year,year-1,year-2)),None)
                if yy is not None:sales_columns.append((col,yy))
                elif len([a for a in headers if a in REVENUE])==1:sales_columns.append((col,year))
            if name_col is not None and sales_columns and any('비율' in a or '비중' in a for a in headers):
                for col,yy in sales_columns:
                    cells={};invalid=False
                    for i in range(h,len(grid)):
                        if max(col,name_col)>=len(grid[i]):continue
                        n=account(grid[i][name_col]);c=note_cell(note,t,grid,i,col,yy,unit)
                        if not n and c is None:continue
                        if TOTAL.fullmatch(n):n='합계'
                        if not n or c is None or n in cells:invalid=True;break
                        cells[n]=c
                    if not invalid and '합계' in cells and len(cells)>1:
                        candidates['product',yy,note['document_id'],t['locator'],'공시 제품·사업별 매출']={'revenue':cells}

            # Domestic/export rows are repeated at the consolidated total in
            # some filings. Select that block exclusively and sum its leaves.
            if not (any('사업부문' in a for a in headers) and any('매출유형' in a for a in headers)):continue
            year_cols=[]
            terms=[]
            for col,a in enumerate(headers):
                m=re.fullmatch(r'제(\d+)기(?:[반분]기)?',a)
                if m:terms.append((col,int(m[1])))
                else:
                    yy=period_of(a,year)
                    if yy is not None and yy in (year,year-1,year-2):year_cols.append((col,yy))
            if not year_cols and terms and [v for _,v in terms]==list(range(terms[0][1],terms[0][1]-len(terms),-1)):
                year_cols=[(c,year-(terms[0][1]-v)) for c,v in terms]
            label_end=min((col for col,_ in year_cols),default=0)
            for col,yy in year_cols:
                if yy<year-2:continue
                selected=[(i,r) for i,r in enumerate(grid[h:],h) if r and TOTAL.fullmatch(account(r[0]))]
                if not selected:continue
                leaves=defaultdict(list);total=None;invalid=False;geographic_labels=set()
                for i,r in selected:
                    if col>=len(r):invalid=True;break
                    labels=[account(x) for x in r[1:col]]
                    cats=set(a for a in labels if a in ('내수','국내','수출','해외'))
                    if cats:
                        if len(cats)!=1:invalid=True;break
                        geographic_labels.update(cats)
                        label='내수' if next(iter(cats)) in ('내수','국내') else '수출'
                        c=note_cell(note,t,grid,i,col,yy,unit,nil=True)
                        if c is None:invalid=True;break
                        leaves[label].append(c)
                    elif any(TOTAL.fullmatch(a) for a in labels):
                        if total is not None:invalid=True;break
                        total=note_cell(note,t,grid,i,col,yy,unit)
                if invalid or total is None or set(leaves)!= {'내수','수출'}:continue
                # Explicit product / business subtotal rows (not leaf transactions).
                # Only use when every subtotal together reconciles to the reported total.
                for group,cols in [('product',[i for i,a in enumerate(headers[:label_end]) if a=='품목']),
                                    ('segment',[i for i,a in enumerate(headers[:label_end]) if a=='사업부문'])]:
                    if not cols:continue
                    parts=defaultdict(list)
                    for i,r in enumerate(grid[h:],h):
                        if not r or TOTAL.fullmatch(account(r[0])) or col>=len(r):continue
                        # The classification marker is the last label before the amount.
                        marker=account(r[label_end-1])
                        if marker not in ('합계','소계','계','총계'):continue
                        labels=[account(r[j]) for j in cols if j<label_end-1 and r[j]]
                        if not labels:continue
                        label=' · '.join(dict.fromkeys(labels))
                        if TOTAL.fullmatch(label):continue
                        cell=note_cell(note,t,grid,i,col,yy,unit,nil=True)
                        if cell is not None:parts[label].append(cell)
                    if len(parts)<2:continue
                    flat=[c for pp in parts.values() for c in pp]
                    if not close_amount(sum(c['value'] for c in flat),total['value'],[total,*flat]):continue
                    items={'합계':total}
                    for label,pp in parts.items():
                        items[label]=pp[0]|{'value':sum(c['value'] for c in pp),'raw':' + '.join(c['raw'] for c in pp),'locator':' + '.join(c['locator'] for c in pp),'components':pp}
                    candidates[group,yy,note['document_id'],t['locator'],'공시 사업부문별 매출' if group=='segment' else '공시 제품·사업별 매출']={'revenue':items}
                cells={'합계':total}
                for label,parts in leaves.items():
                    if label=='수출' and '해외' in geographic_labels:label='해외·수출' if '수출' in geographic_labels else '해외'
                    cells[label]=parts[0]|{'value':sum(c['value'] for c in parts),
                      'raw':' + '.join(c['raw'] for c in parts),
                      'locator':' + '.join(c['locator'] for c in parts),'components':parts}
                if close_amount(sum(c['value'] for a,c in cells.items() if a!='합계'),total['value'],[total,*[p for pp in leaves.values() for p in pp]]):
                    candidates['geography',yy,note['document_id'],t['locator'],'공시 내수·해외(수출 포함) 구분' if '해외' in geographic_labels else '공시 내수·수출 구분']={'revenue':cells}
    return candidates


def add_report_breakdown(primary, secondary, year, totals):
    """Prefer a fully reconciled note; use report tables only as verified fallback."""
    out=dict(primary)
    for group in ('segment','product','geography'):
        original=select_breakdown(primary,group,year,totals)
        other=select_breakdown(secondary,group,year,totals)
        if other and other['reconciled'] and not (original and original['reconciled']):
            out={k:v for k,v in out.items() if not (k[0]==group and k[1]==year)}
            out.update({k:v for k,v in secondary.items() if k[0]==group and k[1]==year})
    return out
