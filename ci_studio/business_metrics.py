"""Structured sales mix, orders and investment projects from annual filing sections."""

import re
from collections import defaultdict

from .disclosure_detail import (
    MONEY_UNIT, account, clean, close_amount, filing_terms, note_cell, register, table_columns,
)

TOTAL_ROWS = {'합계','총합계','총계','계','연결합계','전체합계'}
END_MARKET = {'수출':'exports','내수':'domestic',**dict.fromkeys(TOTAL_ROWS,'total')}
AGGREGATE = {'수주총액':'contract','수주금액':'contract','수주잔고':'backlog',
             '기납품액':'delivered','납품액':'delivered','투자액':'investment'}
ORDER_LABELS = {'contract':'수주총액','backlog':'수주잔고','delivered':'기납품액','investment':'사업보고서 투자액'}
USD_UNIT = re.compile(r'단위\s*[:：]\s*(백만\s*달러|천\s*달러|USD)(?=\s|[),\]]|$)')


def scope_total(label):
    items=[account(part) for part in label if part]
    return bool(items) and all(part in TOTAL_ROWS for part in items)


def sales_mix(note, year, totals, terms):
    """Use a published export/domestic/total triple and tie it to statement revenue."""
    for table, grid, h, col, y, headers, unit in table_columns(note, year, terms):
        if y not in totals or not unit or col<2 or not re.search('매출실적|매출현황', clean(table['context'])):
            continue
        if any('%' in label for label in headers):
            continue
        routes=[i for i in range(col) if {'수출','내수'}<={account(row[i]) for row in grid[h:] if i<len(row)}]
        if len(routes)!=1:
            continue
        route=routes[0]
        values = {}
        ambiguous = set()
        for i in range(h, len(grid)):
            row = grid[i]
            if col>=len(row) or not scope_total(row[:route]):
                continue
            key=END_MARKET.get(account(row[route]))
            if not key:
                continue
            if key in values:
                ambiguous.add(key)
            values[key]=note_cell(note,table,grid,i,col,y,unit,nil=True)
        if ambiguous or not all(values.get(key) for key in ('exports','domestic','total')):
            continue
        export, domestic, total = (values[key] for key in ('exports','domestic','total'))
        if total['value']>0 and min(export['value'],domestic['value'])>=0 and close_amount(
            export['value']+domestic['value'],total['value'],[export,domestic,total]
        ) and close_amount(total['value'],totals[y]['revenue'],[total]):
            yield y,values


def date_year(text):
    match=re.search(r'(?<!\d)(20\d{2})(?=[.년/-])',text)
    return int(match[1]) if match else None


def row_projects(note, year):
    """Keep customer contracts and facilities spending in their own stated units."""
    for table in note['tables']:
        grid=table.get('expanded_rows') or table['rows']
        if table.get('layout') or not grid:
            continue
        h=table.get('header_rows') or 1
        if len(grid)<=h:
            continue
        context=table.get('context','')
        headers=[' '.join(dict.fromkeys(clean(row[i]) for row in grid[:h] if i<len(row) and row[i]))
                 for i in range(len(grid[0]))]
        keys=[AGGREGATE.get(label.split()[-1] if label else '') for label in headers]
        if not any(keys):
            continue
        investment='investment' in keys and bool(re.search('시설투자|생산설비|설비투자', clean(note['title']+context)))
        order=any(key in ('contract','backlog','delivered') for key in keys) and '수주' in clean(note['title']+context)
        if not (investment or order):
            continue
        units=USD_UNIT.findall(context)
        money=MONEY_UNIT.findall(context)
        if bool(units)==bool(money):
            continue
        unit=clean(units[-1]) if units else money[-1]
        identify={'사업부','사업부문','구분','품목','발주처','거래처','내용','대상자산'}
        row_columns=[i for i, label in enumerate(headers) if label in identify]
        ends={'계약체결일','수주일자','계약종료일','납기','투자기간'}
        date_columns=[i for i, label in enumerate(headers) if label in ends]
        if not row_columns:
            continue
        for i,row in enumerate(grid[h:],h):
            if len(row)!=len(headers):
                continue
            names=list(dict.fromkeys(row[col] for col in row_columns if row[col] and row[col]!='-'))
            if not names or scope_total(names):
                continue
            dates=[(headers[col],row[col]) for col in date_columns if row[col] and row[col]!='-']
            investment_period=next((value for title,value in dates if title=='투자기간'), '')
            if investment and date_year(investment_period) not in (None,year):
                continue
            title=' · '.join(names)
            for col,key in enumerate(keys):
                if not key or (key=='investment' and not investment) or (key!='investment' and not order):
                    continue
                cell=note_cell(note,table,grid,i,col,year,unit)
                if not cell or cell['value']<0:
                    continue
                basis='공시 계약 내역'
                if key=='investment':
                    basis='시설투자 실적' if re.search(r'투자(?:가)?(?:이루어졌|집행하였)|투자실적',clean(context)) else '시설투자 공시 내역'
                yield {'title':title,'metric':key,'basis':basis,'dates':dates,'unit':unit if units else '원'},cell


def business_metrics(notes_by_year, statements, reports, evidence_for, evidence):
    candidates=defaultdict(list)
    projects=defaultdict(list)
    for filing_year,notes in notes_by_year.items():
        terms=filing_terms(notes,statements.get(filing_year,[]),filing_year)
        for note in notes:
            for y,values in sales_mix(note,filing_year,reports,terms):
                candidates[y].append((filing_year,values))
            if filing_year in reports:
                for row,cell in row_projects(note,filing_year):
                    point=register(evidence,row['title']+' '+ORDER_LABELS[row['metric']],cell)
                    projects[filing_year].append(row|point)
    periods=[]
    for year in reports:
        options=candidates.get(year,[])
        mix=None
        if options:
            new=max(filing for filing,_ in options)
            choices=[row for filing,row in options if filing==new]
            unique={tuple(row[key]['value'] for key in ('exports','domestic','total')) for row in choices}
            if len(unique)==1:
                row=choices[0]
                labels={'exports':'수출 매출','domestic':'내수 매출','total':'사업보고서 매출 합계'}
                mix={key:register(evidence,labels[key],cell) for key,cell in row.items()}
                mix['total']['evidence_ids']+=evidence_for('revenue',year)
                mix['share']=mix['exports']['value']/mix['total']['value']*100
                mix['filing_year']=new
        periods.append({'year':year,'sales_mix':mix,'projects':projects[year]})
    return periods
