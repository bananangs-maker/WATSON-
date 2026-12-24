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
    if re.search(r'(?:각법인|판매법인|종속기업|회사)(?:의)?소재지.{0,10}기준', body):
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


def business_candidates(notes, year):
    tables = defaultdict(lambda: defaultdict(dict))
    for note in notes:
        hier,handled=hierarchical_revenue_candidates(note,year)
        tables.update(hier)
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


def breakdown_series(history, reports, totals_evidence, evidence):
    groups = []
    for kind, label in [('segment', '영업부문'), ('product', '제품·사업별 매출'), ('geography', '지역별 매출')]:
        years = []
        for year, values in reports.items():
            candidates = history.get(year, {})
            current = select_breakdown(candidates, kind, year, values)
            newer = select_breakdown(history.get(year + 1, {}), kind, year, values)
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
                margin = div(profit['value'], cell['value'], 100) if profit and name != '내부거래 조정' else None
                points.append({'name': name, 'revenue': sale, 'share': share, 'profit': op, 'margin': margin})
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
            def matches(snapshot, breakdown):
                return {item['name']: item['revenue']['value'] for item in snapshot['rows']} == {
                    key: cell['value'] for key, cell in breakdown['revenue'].items()}
            current['joined'] = (previous.get('basis') == current.get('basis')
                                 and matches(previous, before) and matches(current, after))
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
    '정부보조금': 'rd_subsidy', '국고보조금': 'rd_subsidy', '정부보조금차감액': 'rd_subsidy',
    '인건비': 'rd_personnel', '원재료비': 'rd_materials', '감가상각비': 'rd_depreciation',
    '연구개발비용총계': 'rd_total', '연구개발비총계': 'rd_total',
    '연구개발비(비용)': 'rd_expense', '연구개발비용(비용)': 'rd_expense',
    '개발비(무형자산)': 'rd_capitalized', '개발비자산화': 'rd_capitalized',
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


def operations(notes, statements, reports, totals_evidence, evidence, scope='CFS'):
    "Read production quantities only with an explicit unit and preserve the denominator of reported utilization."
    rd = defaultdict(lambda: defaultdict(list))
    production = defaultdict(lambda: defaultdict(list))
    for year, year_notes in notes.items():
        terms = filing_terms(year_notes, statements.get(year, []), year)
        for note in year_notes:
            declared_scope=None
            body=clean(note['body'])
            if re.search(r'연구개발비.{0,35}매출액비율.{0,25}별도재무제표',body):
                declared_scope='OFS'
            elif re.search(r'연구개발비.{0,35}매출액비율.{0,25}연결재무제표',body):
                declared_scope='CFS'
            for table, grid, h, col, y, headers, unit in table_columns(note, year, terms):
                if y not in reports:
                    continue
                context = clean(table['context'])
                if '연구개발' in context and unit:
                    explicit_total=any(account(cell) in ('연구개발비총계','연구개발비용총계')
                                       for row in grid[h:] for cell in row[:2])
                    for i in range(h, len(grid)):
                        if col >= len(grid[i]) or not col:
                            continue
                        labels=[account(raw) for raw in grid[i][:col] if raw.strip() not in ('','-','—') and number(raw.strip().rstrip('%').replace('△','-')) is None]
                        if not labels:
                            continue
                        name=labels[-1]
                        key=RD_ACCOUNTS.get(name)
                        if not explicit_total and name in ('연구개발비계','연구개발비용계'):
                            key='rd_total'
                        if re.match(r'^연구개발비(?:용)?/?매출액(?:비율|대비)', name) and re.search(r'연구개발비(?:용)?(?:총계|계)÷',name):
                            key='rd_ratio'
                        if not key:
                            continue
                        cell = note_cell(note, table, grid, i, col, y, '%' if key == 'rd_ratio' else unit)
                        if cell and (cell['value'] >= 0 or key=='rd_subsidy') and (key != 'rd_ratio' or '%' in cell['raw']):
                            rd[y][key].append((year, cell|{'declared_scope':declared_scope}))
                last = headers[-1] if headers else ''
                if col < 2 or not re.search('가동[률율]|생산능력|생산실적', context):
                    continue
                if re.search('가동[률율]',last) and ('시간대비' in context or '가동시간' in context):
                    metric, basis = '가동률', '가동시간 기준'
                elif re.search('가동[률율]',last) and ('생산실적' in context and '생산능력' in context):
                    metric, basis = '가동률', '생산량 ÷ 생산능력'
                elif re.search('가동[률율]',last):
                    metric, basis = '가동률', '가동률 산식 미확인'
                elif re.search(r'^생산능력(?:대수|개수)?$|^가동가능시간$', last):
                    metric, basis = '생산능력' if '시간' not in last else '가동 가능 시간', '공시 산정 기준'
                elif re.search(r'^(?:생산실적|실제생산(?:대수|개수)?|실제가동시간)$', last):
                    metric, basis = '생산실적' if '시간' not in last else '실제 가동 시간', '공시 산정 기준'
                else:
                    # Some issuers report separate capacity and volume tables.
                    # Match just the last explicit section caption.
                    captions = re.findall(r'\((생산능력|생산실적)\)', context)
                    if not captions or last:
                        continue
                    metric, basis = captions[-1], '공시 산정 기준'
                unit_matches = re.findall(r'단위[:：](천대|천개|만개|백만개|대|개|톤|천톤|시간|kg|Kg|M/T|MT|EA)(?=[)\]]|$)', context)
                measure = '%' if metric == '가동률' else unit_matches[-1] if unit_matches else None
                item_kind=next((kind for kind in ('품목','제품','사업장')
                               if any(kind in clean(row[1]) for row in grid[:h] if len(row)>1)),None)
                if item_kind is None:
                    continue
                for i in range(h, len(grid)):
                    row = grid[i]
                    if len(row) <= col or not row[0] or not row[1] or TOTAL.fullmatch(account(row[0])):
                        continue
                    row_measure=measure
                    if not row_measure:
                        hint=re.search(r'\((?:단위[:：])?(ton|톤|kg|천톤|EA|M/T)\)',clean(row[1]),re.I)
                        row_measure='톤' if hint and hint[1].lower() in ('ton','m/t','톤') else hint[1] if hint else None
                    if not row_measure or row_measure=='%' and '%' not in row[col]:
                        continue
                    row_basis=basis
                    if metric=='가동률' and row_basis=='가동률 산식 미확인':
                        fields={clean(label):i for i,label in enumerate(grid[h-1])}
                        cap=number(row[fields['생산능력']]) if '생산능력' in fields else None
                        out=number(row[fields['생산실적']]) if '생산실적' in fields else None
                        shown=number(row[col].strip('%'))
                        found=div(out,cap,100)
                        if found is not None and shown is not None:
                            precision=len(row[col].strip('%').split('.')[-1]) if '.' in row[col] else 0
                            if math.isclose(found,shown,rel_tol=0,abs_tol=.5*10**(-precision)+.0001):
                                row_basis='생산량 ÷ 생산능력'
                    cell = note_cell(note, table, grid, i, col, y, row_measure)
                    if cell and cell['value'] >= 0:
                        production[y][(row[0], row[1], metric, row_basis, row_measure, item_kind)].append((year, cell))
    data = []
    for year, fin in reports.items():
        research = {}
        ratio_basis=None
        ratio_precision=1
        for key, observations in rd[year].items():
            newest = max(y for y, _ in observations)
            cell = unique_cell([c for y, c in observations if y == newest])
            if cell:
                research[key] = register(evidence, RD_LABELS[key], cell)
                if key=='rd_ratio':
                    ratio_basis=cell.get('declared_scope')
                    raw=cell['raw'].strip('% ')
                    ratio_precision=len(raw.split('.')[-1]) if '.' in raw else 0
        total, ratio = research.get('rd_total'), research.get('rd_ratio')
        ratio_test = div(total['value'], fin['revenue'], 100) if total and ratio else None
        ratio_ok=(ratio_basis in (None,scope) and ratio_test is not None
                  and math.isclose(ratio_test,ratio['value'],rel_tol=0,abs_tol=.5*10**(-ratio_precision)+.0001))
        if ratio_ok:
            ratio['evidence_ids'] += total['evidence_ids'] + totals_evidence('revenue', year)
        output = []
        for (branch, product, metric, basis, unit, item_kind), observations in production[year].items():
            newest = max(y for y, _ in observations)
            cell = unique_cell([c for y, c in observations if y == newest])
            if cell:
                output.append({'branch': branch, 'product': product, 'metric': metric, 'basis': basis, 'unit': unit, 'item_kind': item_kind,
                               **register(evidence, product + ' ' + metric, cell)})
        from .production import extract as extract_production, scope_of as production_scope
        modern=extract_production(notes.get(year,[]),year,4,scope,evidence,statements.get(year,[]))
        # Rather than allowing the old two-column key to collapse multiple sites,
        # prefer site-aware production points from this year's original report.
        if modern or production_scope(notes.get(year,[])) not in (None,scope):output=modern
        data.append({'year': year, 'rd': research, 'rd_ratio_verified': ratio_ok, 'rd_ratio_scope': ratio_basis, 'production': output,
                     'collected': bool(notes.get(year)), 'sources': sorted({note['document_id'] for note in notes.get(year, [])})})
    return data


def business_report_candidates(notes, year):
    """Explicit sales tables in II. 사업의 내용, including merged domestic/export rows.

    Current-period product tables may omit a year column. The receipt supplies
    the period, and the result must later reconcile to that period's revenue.
    """
    candidates={}
    for note in notes:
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
