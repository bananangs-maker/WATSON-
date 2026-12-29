"""Extract known financial sections from the official DART public viewer."""
import math
import calendar
from datetime import date, timedelta
import re
from collections import defaultdict

from lxml import html

from .note_analysis import UNITS
from .statement_profiles import BANK_LABELS,bank_shape
from .parsing import CAPEX_COMPONENTS, acquisition_outflow, add_capex_total, capex_row, expand_table, number


# A viewer node is a literal declaration issued by DART. Do not execute report JS.
NODE = re.compile(r"var (node\d+)\s*=\s*\{\};(.*?)(?=var node\d+\s*=\s*\{\};|\Z)", re.S)
PROPERTY = re.compile(r"""\[['"](text|rcpNo|dcmNo|eleId|offset|length|dtd)['"]\]\s*=\s*"([^"\r\n]*)" """.strip())
NUMBER = re.compile(r'^\d{1,14}$')
HEADING_PREFIX = re.compile(r'^\s*(?:\(?첨부\)?\s*|[\dIVXⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+[.．)\-]\s*)+')


def compact(text):
    return re.sub(r'\s+', '', text)


def viewer_sections(page, receipt):
    """Return validated, receipt-bound viewer parameters keyed by TOC heading."""
    for match in NODE.finditer(page):
        fields = dict(PROPERTY.findall(match[2]))
        if fields.get('rcpNo') != receipt or fields.get('dtd') not in ('dart4.xsd', 'dart3.xsd'):
            continue
        if not all(NUMBER.fullmatch(fields.get(key, '')) for key in ('dcmNo', 'eleId', 'offset', 'length')):
            continue
        title = compact(HEADING_PREFIX.sub('', fields.pop('text', '')).strip())
        yield title, fields


    # Exchange notices use one literal HTML view rather than a DART XML TOC.
    html_views=set(re.findall(r'viewDoc\("'+re.escape(receipt)+r'",\s*"(\d{1,14})",\s*"0",\s*"0",\s*"0",\s*"HTML"',page))
    if len(html_views)==1:
        yield '',{'rcpNo':receipt,'dcmNo':html_views.pop(),'eleId':'0','offset':'0','length':'0','dtd':'HTML'}


STATEMENTS = {
    '재무상태표': 'BS', '대차대조표': 'BS',
    '포괄손익계산서': 'CIS', '손익계산서': 'IS', '현금흐름표': 'CF',
}
STATEMENT_HEADINGS = tuple(
    (prefix + title, prefix, kind)
    for prefix in ('연결', '')
    for title, kind in (STATEMENTS | {'자본변동표': 'SCE'}).items()
)
YEAR_IN_DATE = re.compile(r'(?<!\d)(20\d{2})(?=년|[./-]\d)')
AMOUNT_UNIT = re.compile(r'단위[:：](백만원|천원|억원|원)(?:\)|$)')
AUDIT_ACCOUNTS = {
    'BS': {
        '자산총계': 'assets', '부채총계': 'liabilities', '자본총계': 'equity',
        '유동자산': 'current_assets', '유동부채': 'current_liabilities',
        '재고자산': 'inventory', '현금및현금성자산': 'cash', '현금및현금성자산(주석)': 'cash',
        '매출채권': 'receivables', '매입채무': 'payables', '유동매출채권':'receivables','유동매입채무':'payables','유동재고자산':'inventory',

        '단기차입금': 'short_debt', '장기차입금': 'long_debt', '유동성장기차입금': 'current_long_debt',
    },
    'IS': {
        '매출액': 'revenue', '수익(매출액)': 'revenue', '매출액(수익)': 'revenue', '영업수익': 'revenue', '영업이익': 'operating_profit',
        '영업이익(손실)': 'operating_profit', '영업이익(영업손실)': 'operating_profit', '영업손익': 'operating_profit', '영업손실(이익)': 'operating_profit', '영업손실': 'operating_profit',
        '당기순이익': 'net_income', '당기순이익(손실)': 'net_income', '당기순이익(당기순손실)': 'net_income', '당기순손익': 'net_income', '당기순손실(이익)': 'net_income', '당기순손실': 'net_income',
        '매출원가': 'cogs', '판매비와관리비': 'sga', '판매비및관리비': 'sga', '법인세비용': 'tax',
    },
    'CF': {
        '영업활동으로인한현금흐름': 'cfo', '영업활동현금흐름': 'cfo',
        '투자활동으로인한현금흐름': 'cfi', '투자활동현금흐름': 'cfi',
        '재무활동으로인한현금흐름': 'cff', '재무활동현금흐름': 'cff',
    },
}


def table_text(element):
    return ' '.join(' '.join(element.itertext()).split())


ABSENCE = re.compile(r'(?:해당\s*사항|해당\s*내용|작성\s*대상)(?:\s*이|\s*은|\s*가)?\s*(?:없습니다|없음|없으므로|아닙니다|아님)')

def statement_absent(content):
    """Only accept an explicit absence notice in a statement section, not a
    missing attachment, a table of zeros, or an unrelated footnote."""
    root=html.fromstring(content,parser=html.HTMLParser(no_network=True))
    for node in root.xpath('//script|//style|//noscript'):
        node.drop_tree()
    for table in root.xpath('//table'):
        grid,_=expand_table(table)
        if any(len(row)>1 and any(number(cell) is not None for cell in row[1:]) for row in grid):
            return False
    body=table_text(root)
    return len(body)<=650 and bool(ABSENCE.search(body))

def statement_has_amounts(content):
    root=html.fromstring(content,parser=html.HTMLParser(no_network=True))
    if statement_absent(content):return False
    for table in root.xpath('//table'):
        grid,_=expand_table(table)
        if len(grid)>=2 and any(len(row)>1 and any(number(cell) is not None for cell in row[1:]) for row in grid):
            return True
    return False

def statement_foreign_currencies(content):
    """Identify expressly foreign monetary units, not currencies mentioned in
    narrative. This is diagnostic only; never reinterpret them as won."""
    root=html.fromstring(content,parser=html.HTMLParser(no_network=True))
    for node in root.xpath('//script|//style|//noscript'):
        node.drop_tree()
    return sorted(set(re.findall(r'단위\s*[:：]\s*(USD|EUR|JPY|CNY|HKD|GBP|SGD|TWD|CAD|AUD|미국달러|미화|달러|유로|엔화|위안)(?=\b|\s|[)（(])',table_text(root),re.I)))


def annual_cash_flow(content, year, scope):
    """Read current-year cash flows from a DART cash-flow TOC section."""
    root=html.fromstring(content,parser=html.HTMLParser(no_network=True))
    tables=root.xpath('//body/table')
    title='연결현금흐름표' if scope=='CFS' else '현금흐름표'
    context=[(index,compact(table_text(table))) for index,table in enumerate(tables)
             if compact(table_text(table)).startswith(title)]
    if len(context)!=1:
        return []
    index,label=context[0]
    term=re.match(rf'제(\d+)기{year}[.\-/]0?1[.\-/]0?1부터{year}[.\-/]12[.\-/]31까지',label[len(title):])
    units=AMOUNT_UNIT.findall(label)
    if not term or len(units)!=1 or index+1>=len(tables):
        return []
    grid, paths=expand_table(tables[index+1])
    if not grid:
        return []
    columns=[column for column,value in enumerate(grid[0]) if compact(value)==f'제{term[1]}기']
    if len(columns)!=1:
        return []
    column=columns[0]
    investing=False
    values=defaultdict(list)
    for index,row in enumerate(grid[1:],1):
        if column>=len(row) or not row[0]:
            continue
        name=compact(row[0])
        cash=AUDIT_ACCOUNTS['CF'].get(name)
        if cash:
            investing=cash=='cfi'
        metric='cfo' if cash=='cfo' else capex_row(name) if investing and not cash else None
        if not metric:
            continue
        amount=acquisition_outflow(row[column]) if metric in CAPEX_COMPONENTS else number(row[column])
        if amount is None or not math.isfinite(amount):
            continue
        values[metric].append((amount*UNITS[units[0]],paths[index][column]))
    facts=[]
    for metric,observed in values.items():
        if len(observed)==1:
            amount,locator=observed[0]
            facts.append({'metric':metric,'fiscal_year':year,'quarter':4,'scope':scope,'basis':'ytd','value':amount,'currency':'KRW',
                          'state':'산출' if metric in CAPEX_COMPONENTS else '확인','locator':locator,
                          'method':'DART 현금흐름표 회계기간·기수 및 금액 단위 확인'})
    return add_capex_total(facts)


def audit_statements(content, year, scope, fiscal_month=12, fx_rates=None):
    """Extract validated annual values and raw statement rows from an audit attachment.

    A merged period header may cover multiple display cells. Each period must
    resolve to at most one nonblank cell. No name-only search across the notes.
    """
    root = html.document_fromstring(content, parser=html.HTMLParser(no_network=True))
    tree = root.getroottree()
    statements = []
    observations = defaultdict(list)
    header = None
    context = []
    scope_prefix = '연결' if scope == 'CFS' else ''
    # Fiscal years are named by their actual ending year, not their starting year.
    ends=[date(y,fiscal_month,calendar.monthrange(y,fiscal_month)[1]) for y in (year,year-1)]
    def dates(text):
        return [date(int(y),int(m),int(d)) for y,m,d in re.findall(r'(20\d{2})(?:년|[./-])(\d{1,2})(?:월|[./-])(\d{1,2})(?:일)?',text)
                if 1<=int(m)<=12 and 1<=int(d)<=calendar.monthrange(int(y),int(m))[1]]
    def account_name(label):
        label=compact(label)
        label=re.sub(r'^(?:[IVXLCDMⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+[.．]|\(?\d+[.)])+','',label)
        return re.sub(r'\((?:주석?|Note)[^)]*\)$','',label,flags=re.I)

    for element in root.xpath('//body//*[self::table or self::p or self::h1 or self::h2 or self::h3 or self::h4][not(ancestor::table)]'):
        text = table_text(element)
        if compact(text) in ('주석','연결재무제표주석','재무제표주석'):
            break
        if element.tag == 'table' and header and (element.xpath('.//th') or len(element.xpath('.//tr'))>2):
            if not header:
                continue
            statement_title, kind = header
            metadata = ''.join(context)
            date_values=dates(metadata)
            units = set(AMOUNT_UNIT.findall(metadata))
            if fx_rates and not units and re.search(r'단위[:：]USD(?:\)|$)',metadata,re.I):
                units={'USD'}
            if not all(end in date_values for end in ends) or len(units) != 1:
                # A layout table can contain the period/unit rather than values.
                context.append(compact(text))
                continue
            header = None
            amount_unit = units.pop()
            multiplier = 1 if amount_unit=='USD' else UNITS[amount_unit]
            grid, paths = expand_table(element)
            if not grid:
                continue
            if kind=='SCE':
                # SCE often uses years as row blocks rather than columns.
                # Require explicit total-equity column and dated boundaries.
                if amount_unit=='USD':continue
                totals={(i,j) for i,row in enumerate(grid[:4]) for j,cell in enumerate(row)
                        if compact(cell) in ('자본합계','자본총계','총자본')}
                cols={j for _,j in totals}
                if len(cols)!=1:continue
                col=next(iter(cols));active=False;closed=False;selected=[]
                for i,row in enumerate(grid):
                    if not row or col>=len(row):continue
                    name=compact(row[0]);ds=dates(name)
                    if '기초자본' in name and ds:
                        active=(ds[0]==ends[1]+timedelta(days=1) or ds[0]==ends[1]);selected=[] if active else selected
                    if not active:continue
                    raw=row[col];value=number(raw)
                    if value is not None and math.isfinite(value):
                        selected.append({'sj_div':'SCE','sj_nm':statement_title,'account_nm':row[0],
                            'account_detail':'자본 [member]','currency':'KRW','thstrm_nm':str(year),
                            'thstrm_amount':str(value*multiplier),'locator':paths[i][col],
                            'amount_cells':[{'locator':paths[i][col],'value':value*multiplier,'raw':raw,'original_unit':amount_unit}]})
                    if '기말자본' in name and ds:
                        if ds[0]==ends[0]:closed=True;break
                        active=False;selected=[]
                if closed:statements.extend(selected)
                continue
            curr = [i for i, cell in enumerate(grid[0]) if re.search(r'당\)?기', compact(cell))]
            prev = [i for i, cell in enumerate(grid[0]) if re.search(r'전\)?기', compact(cell))]
            if not curr or not prev:
                # XBRL-viewer financial tables use numbered fiscal terms.
                terms=[int(m) for m in re.findall(r'제(\d+)(?:\(당\)|\(전\))?기',metadata)]
                if len(terms)>=2 and terms[0]==terms[1]+1:
                    curr=[i for i, cell in enumerate(grid[0]) if re.fullmatch(rf'제{terms[0]}기',compact(cell))]
                    prev=[i for i, cell in enumerate(grid[0]) if re.fullmatch(rf'제{terms[1]}기',compact(cell))]
            if not curr or not prev or set(curr) & set(prev):
                continue
            mapping = AUDIT_ACCOUNTS['IS' if kind == 'CIS' else kind]
            if kind in ('IS','CIS') and bank_shape([account_name(row[0]) for row in grid[1:] if row]):
                mapping=mapping|BANK_LABELS
            cash_activity = None
            for row_index, row in enumerate(grid[1:], 1):
                if not row[0]:
                    continue
                name = account_name(row[0])
                metric = mapping.get(name)
                if kind == 'CF':
                    if metric in ('cfo', 'cfi', 'cff'):
                        cash_activity = metric
                    if cash_activity == 'cfi' and not metric:
                        metric = capex_row(name)
                capex_line = metric in CAPEX_COMPONENTS
                values = []
                for cols in (curr, prev):
                    occupied = list(dict.fromkeys((row[i], paths[row_index][i]) for i in cols if row[i].strip()))
                    if len(occupied) == 1:
                        raw, locator = occupied[0]
                        value = number(raw)
                        values.append((value * multiplier if value is not None and math.isfinite(value) else None, locator, raw))
                    else:
                        values.append((None, '', ''))
                if not any(value is not None or (capex_line and acquisition_outflow(raw) is not None) for value, _, raw in values):
                    continue
                statements.append({'sj_div': kind, 'sj_nm': statement_title, 'account_nm': row[0],
                    'currency': 'USD' if amount_unit=='USD' else 'KRW', 'thstrm_nm': str(year), 'frmtrm_nm': str(year - 1),
                    'thstrm_amount': f'{values[0][0]:,.0f}' if values[0][0] is not None else values[0][2],
                    'frmtrm_amount': f'{values[1][0]:,.0f}' if values[1][0] is not None else values[1][2],
                    'locator': values[0][1] or values[1][1],
                    'amount_cells': [{'locator': locator, 'value': value, 'raw': raw,
                                      'original_unit': amount_unit}
                                     for value, locator, raw in values]})
                if not metric:
                    continue
                for index, (value, locator, raw) in enumerate(values):
                    method = 'DART 감사보고서 재무제표 당기·전기 열과 단위 확인'
                    if capex_line:
                        outflow = acquisition_outflow(raw)
                        value = outflow * multiplier if outflow is not None else None
                        method = f'DART 감사보고서 현금흐름표 취득 지출. 공시 표시값 {raw} {amount_unit}'
                    if value is None:
                        continue
                    if amount_unit=='USD':
                        rate_row=(fx_rates or {}).get(year-index,{})
                        rate=rate_row.get('BS') if kind=='BS' else rate_row.get('CF',rate_row.get('FLOW')) if kind=='CF' else rate_row.get('FLOW')
                        if rate is None:continue
                        original=value
                        value=round(value*rate)
                        method=f'동일 공시 요약재무정보 환율(USD/KRW) 적용 · 원문 {original} USD × {rate} ({year-index}년 '+('기말' if kind=='BS' else '평균')+'환율) · 원화 참고 환산'
                        locator+=' + 요약재무정보 환율표'
                    if metric in ('cogs','sga') and value<0:
                        value=abs(value);method+=' · 비용 지출액 양수 표시 (원문 부호 보존)'
                    if name in ('영업손실', '당기순손실'):
                        value = -abs(value)
                    observations[metric, year - index].append((value, locator, method))
            continue
        clean = compact(text)
        heading = next((item for item in STATEMENT_HEADINGS if clean.startswith(item[0])), None)
        if heading:
            title, prefix, kind = heading
            header = (title, kind) if kind and prefix == scope_prefix else None
            context = [clean[len(title):]]
        elif header and clean:
            # Older audits put the heading in a paragraph, then put dates and
            # the amount unit in one or more layout tables above the data table.
            context.append(clean)
            if sum(map(len, context)) > 3000:
                header = None

    facts = []
    for (metric, fiscal_year), pairs in observations.items():
        # A directly disclosed KRW amount takes precedence over a rounded
        # conversion from the same scoped statement; conflicts between direct
        # observations remain unresolved.
        direct=[p for p in pairs if 'USD/KRW' not in p[2]]
        pairs=direct or pairs
        values = {value for value, _, _ in pairs}
        if len(values) != 1:
            continue
        value, locator, method = pairs[0]
        facts.append({'metric': metric, 'fiscal_year': fiscal_year, 'quarter': 4,
                      'basis': 'instant' if metric in AUDIT_ACCOUNTS['BS'].values() else 'ytd',
                      'scope': scope, 'currency': 'KRW', 'value': value, 'unit': 'KRW 원',
                      'state': '산출' if metric in CAPEX_COMPONENTS or 'USD/KRW' in method else '확인', 'locator': locator, 'method': method})
    return statements, add_capex_total(facts)
