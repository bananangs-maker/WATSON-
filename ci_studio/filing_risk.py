"""Evidence and rules for annual working-capital and maturity disclosures."""
import re
from collections import defaultdict

from .disclosure_detail import (
    TOTAL, account, clean, close_amount, note_cell, receivable_aging, register, table_columns,
)
from .finance import div

SHORT = {'1년미만', '1년이내', '1년이하', '12개월이내', '12개월이하', '12개월미만'}
RANGE = re.compile(r'(\d+)(년|개월)(?:이상|초과|~|∼|～|부터)(\d+)(년|개월)(?:이하|미만|이내|까지)?')
OPEN_END = re.compile(r'(\d+)(년|개월)(?:이상|초과)')
CASH_FLOW = re.compile(r'계약상(?:의)?(?:할인되지않은|할인전|미할인)?현금흐름|미할인현금흐름')
PRINCIPAL = re.compile(r'차입금(?:의)?(?:만기별)?(?:상환)?원금|원금(?:의)?(?:만기별)?상환일정')


def money_label(text):
    return clean(text).replace('(', '').replace(')', '')


def amount_columns(note, year):
    groups = defaultdict(list)
    for table, grid, header, col, observed_year, labels, unit in table_columns(note, year):
        if unit and labels and not any(re.search(r'%|USD|EUR|JPY|CNY', label, re.I) for label in labels):
            groups[table['locator'], observed_year].append((table, grid, header, col, labels, unit))
    return groups


def exposure(note, columns, period):
    """Check gross receivables or an inventory valuation allowance against its own table."""
    table, grid, h, _, _, unit = columns[0]
    context = clean(note['title'] + ' ' + table['context'])
    if any('매출채권' in labels and '연체채권' in labels for *_,labels,unit in columns):
        for i in range(h, len(grid)):
            if account(grid[i][0]) != '금융자산':
                continue
            aging = {}
            for _, _, _, col, labels, _ in columns:
                if '매출채권' not in labels or '총장부금액' not in labels or col >= len(grid[i]):
                    continue
                label = labels[-1]
                if label not in ('연체채권','연체되지않은채권','연체상태합계'):
                    continue
                aging[label] = note_cell(note, table, grid, i, col, period, unit)
            if all(aging.get(label) for label in ('연체채권','연체되지않은채권','연체상태합계')):
                overdue, normal, total = (aging[label] for label in ('연체채권','연체되지않은채권','연체상태합계'))
                if min(overdue['value'], normal['value']) >= 0 and close_amount(
                    overdue['value'] + normal['value'], total['value'], [overdue, normal, total]
                ):
                    yield 'overdue', (overdue, total)
    if '재고자산' in context:
        for i in range(h, len(grid)):
            first=account(grid[i][0])
            aggregate=first=='재고자산' and len(grid[i])>1 and account(grid[i][1])=='재고자산'
            if not TOTAL.fullmatch(first) and not aggregate:
                continue
            items = {}
            for _, _, _, col, labels, _ in columns:
                label = labels[-1]
                aliases={'평가전금액':'취득원가','재고자산평가충당금':'평가손실충당금',
                         '평가충당금':'평가손실충당금','장부금액합계':'장부금액'}
                key=aliases.get(label,label)
                if key in ('취득원가','평가손실충당금','장부금액') and col < len(grid[i]):
                    cell = note_cell(note, table, grid, i, col, period, unit, nil=True)
                    if cell:
                        items.setdefault(key, []).append(cell)
            if any(len(items.get(label, [])) != 1 for label in ('취득원가','평가손실충당금','장부금액')):
                continue
            gross, allowance, net = (items[label][0] for label in ('취득원가','평가손실충당금','장부금액'))
            amount = abs(allowance['value'])
            if 0 <= amount <= gross['value'] and close_amount(gross['value'] - amount, net['value'], [gross, allowance, net]):
                yield 'inventory_allowance', (allowance | {'value':amount}, gross, net)


def maturity_bounds(label):
    if label in SHORT:
        return 0,12
    if interval:=RANGE.fullmatch(label):
        return (int(interval[1])*(12 if interval[2]=='년' else 1),
                int(interval[3])*(12 if interval[4]=='년' else 1))
    if final:=OPEN_END.fullmatch(label):
        return int(final[1])*(12 if final[2]=='년' else 1),None
    return None


def maturity(note, columns, period):
    """Use only non-overlapping bands and the total of the same borrowing row."""
    table, grid, h, _, _, unit = columns[0]
    context = money_label(note['title'] + ' ' + table['context'])
    if CASH_FLOW.search(context):
        basis = 'contract'
    elif PRINCIPAL.search(context) and not re.search(r'원리금|이자포함|미할인', context):
        basis = 'principal'
    else:
        return
    for i in range(h, len(grid)):
        if account(grid[i][0]) not in ('차입금', '차입금합계', '차입원금'):
            continue
        amounts = defaultdict(list)
        for _, _, _, col, labels, _ in columns:
            label = labels[-1]
            interval=maturity_bounds(label)
            if interval is None and not (TOTAL.fullmatch(label) or label in ('계약상현금흐름합계','원금합계')):
                continue
            cell = note_cell(note, table, grid, i, col, period, unit, nil=True)
            if cell and cell['value'] >= 0:
                amounts[interval].append(cell)
        periods=sorted((edge for edge in amounts if edge is not None),key=lambda edge:edge[0])
        if (len(amounts[None])!=1 or len(periods)<2 or periods[0]!=(0,12) or
            any(len(amounts[edge])!=1 for edge in periods) or
            any(prior[1]!=following[0] for prior,following in zip(periods,periods[1:]))):
            continue
        short,total=amounts[periods[0]][0],amounts[None][0]
        bands=[amounts[edge][0] for edge in periods]
        if total['value'] > 0 and close_amount(sum(cell['value'] for cell in bands), total['value'], bands + [total]):
            yield basis, (short, total)


def candidates(notes, year, financial):
    found = defaultdict(list)
    for note in notes:
        for (_, period), columns in amount_columns(note, year).items():
            if period not in financial:
                continue
            for key, cells in exposure(note, columns, period):
                if key == 'inventory_allowance':
                    net = cells[2]
                    if not close_amount(net['value'], financial[period]['inventory'], [net]):
                        continue
                found[key, period].append(cells)
            for key, cells in maturity(note, columns, period):
                found[key, period].append(cells)
        for period in (year - 1, year):
            aging = dict(receivable_aging(note, period, filing_year=year))
            if 'receivable_overdue' in aging and 'receivable_gross' in aging:
                found['overdue', period].append((aging['receivable_overdue'], aging['receivable_gross']))
    return found


def unique_pair(options):
    values = {tuple(cell['value'] for cell in pair) for pair in options}
    return options[0] if len(values) == 1 else None


def observations(notes, year, current, prior, fact_evidence, evidence):
    values = {year:current, year - 1:prior}
    found = candidates(notes, year, values)
    result = {}
    for key, label in [('overdue','연체 매출채권'), ('inventory_allowance','재고 평가충당금')]:
        newer = unique_pair(found[key, year])
        older = unique_pair(found[key, year - 1])
        if not newer or not older:
            continue
        # Comparatives must come from the very same filing section, not a pair
        # of filings with potentially different classification or coverage.
        if newer[0]['document_id'] != older[0]['document_id'] or newer[0]['note_title'] != older[0]['note_title']:
            continue
        new, old = newer[0]['value'], older[0]['value']
        new_rate = div(new, newer[1]['value'], 100)
        old_rate = div(old, older[1]['value'], 100)
        if new_rate is None or old_rate is None or not 0 <= max(new_rate, old_rate) <= 100:
            continue
        labels = [label, '매출채권 총장부금액' if key == 'overdue' else '재고 취득원가', '재고 순장부금액']
        refs = [register(evidence, name, cell)['evidence_ids'][0]
                for pair in (older,newer) for name, cell in zip(labels, pair)]
        if key == 'inventory_allowance':
            refs += fact_evidence('inventory', year - 1) + fact_evidence('inventory', year)
        result[key] = {'value':new, 'previous':old, 'prior_ratio':old_rate, 'ratio':new_rate,
                       'difference_pp':new_rate - old_rate, 'evidence_ids':refs}
    for basis, label in [('principal','차입금 원금'), ('contract','차입금 계약 현금흐름')]:
        pair = unique_pair(found[basis, year])
        if not pair:
            continue
        due, total = (cell['value'] for cell in pair)
        refs = [register(evidence, name, cell)['evidence_ids'][0] for name, cell in
                zip(('12개월 구간 ' + label, '전체 만기 ' + label), pair)]
        result[basis] = {'due':due, 'total':total, 'ratio':due / total, 'evidence_ids':refs}
    available = current['available_cash']
    refs = fact_evidence('cash', year) + fact_evidence('restricted_cash', year)
    if available is not None and refs:
        result['available_cash'] = {'value':available, 'evidence_ids':refs}
    elif current['cash'] is not None:
        refs = fact_evidence('cash', year)
        if refs:
            result['cash_upper_bound'] = {'value':current['cash'], 'evidence_ids':refs}
    return result


def going_concern(notes, year, quarter, evidence):
    for note in notes:
        if '계속기업' not in re.sub(r'\s+', '', note['title']):
            continue
        body=' '.join(note['body'].split())
        match=re.search(r'계속기업으로서의?\s*(?:존속\s*능력|존속\s*가능성)[^.。]{0,90}?'
                        r'(?:유의적(?:인)?|중요한|중대한)\s*불확실성이\s*(?:존재합니다|존재한다|있습니다|있다)',body)
        if not match:
            continue
        text=match[0]
        key=f"G{note['document_id']}-{note.get('id') or note['locator']}"
        evidence[key]={'id':key,'kind':'note','label':note['title'],'raw':text,
            'year':year,'quarter':quarter,'document_id':note['document_id'],'receipt':note['receipt'],
            'locator':note['locator'],'url':note.get('url',''),'note_title':note['title'],
            'note_id':note.get('id'),'value':None,'unit':'','original_unit':''}
        return {'text':text,'evidence_ids':[key]}


def rules(analysis, thresholds):
    observed = analysis.get('risk_observations', {})
    evidence = analysis['evidence']
    evaluated = []

    def emit(code, group, title, point, triggered, severity, values, criterion):
        refs = point['evidence_ids'] if point else []
        evaluated.append({'code':code, 'group':group, 'title':title, 'evaluable':bool(point),
            'triggered':bool(point and triggered), 'severity':severity if point and triggered else 0,
            'observed':values, 'criterion':criterion,
            'source_ids':sorted({evidence[ref]['document_id'] for ref in refs}),
            'evidence':[evidence[ref] for ref in dict.fromkeys(refs)]})

    continuity=observed.get('going_concern')
    emit('N07','accounting','계속기업 존속의 중요한 불확실성 공시',continuity,bool(continuity),95,
         continuity and {'공시 문구':continuity['text']},'선택한 범위의 계속기업 주석에서 중요한 불확실성의 존재를 명시')
    for code, key, title, threshold in [
        ('N01','overdue','연체 매출채권 부담 확대','overdue_ratio_pp'),
        ('N02','inventory_allowance','재고 평가충당금 부담 확대','valuation_ratio_pp'),
    ]:
        point = observed.get(key)
        limit = thresholds[threshold]
        trigger = point and point['value'] > point['previous'] and point['difference_pp'] >= limit
        emit(code,'working_capital',title,point,trigger,60,point and {k:point[k] for k in
            ('previous','value','prior_ratio','ratio','difference_pp')},
            f'동일 공시 비교표 금액 증가 및 총액 대비 비중 +{limit:g}%p 이상')
    for code, basis, label in [('N03','principal','원금'),('N04','contract','계약 지급액')]:
        point = observed.get(basis)
        limit = thresholds['maturity_share']
        emit(code,'debt','12개월 이내 차입금 '+label+' 집중',point,point and point['ratio']>=limit,65,
             point and {k:point[k] for k in ('due','total','ratio')},
             f'공시 차입금 {label}의 12개월 구간 비중 {limit:.0%} 이상 · 동일 표의 합계 검증')
    # Use true available cash when present. Gross cash is an upper bound only:
    # if even that falls short, flag it; otherwise the rule remains unassessed.
    available = observed.get('available_cash')
    upper_bound = observed.get('cash_upper_bound')
    for code, basis, label in [('N05','principal','원금'),('N06','contract','계약 지급액')]:
        point = observed.get(basis)
        cash = available or upper_bound
        limit = thresholds['cash_coverage']
        ratio = div(cash and cash['value'], point and point['due'])
        cash_label = '사용가능현금' if available else '현금및현금성자산 상한'
        tends_short = ratio is not None and ratio < limit
        known = ratio is not None and (available or tends_short)
        refs = {'evidence_ids':point['evidence_ids']+cash['evidence_ids']} if known else None
        emit(code,'liquidity','12개월 차입금 '+label+' 대비 현금 부족',refs,tends_short,80 if available else 70,
             {'현금 기준':cash_label,'현금':cash['value'],'12개월 지급액':point['due'],'비율':ratio} if known else None,
             f'{cash_label} ÷ 공시 12개월 차입금 {label} < {limit:g}배')
    return evaluated
