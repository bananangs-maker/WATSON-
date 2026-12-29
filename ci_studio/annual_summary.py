"""Annual report summary and explicitly disclosed FX basis.

The summary's KRW values are reference amounts, not the audited USD ledger.
No inferred rate, cross-company currency, arbitrary FX service or silent scope
fallback. Only the same receipt's verified annual statement and summary.
"""
import math,re
from collections import defaultdict
from lxml import html
from .dart_viewer import AUDIT_ACCOUNTS, compact, table_text
from .parsing import expand_table, number, period_of
from .statement_profiles import BANK_LABELS, bank_shape

def _root(content):
    root=html.fromstring(content,parser=html.HTMLParser(no_network=True))
    for el in root.xpath('//script|//style|//iframe|//object'):el.drop_tree()
    return root

def _year_columns(grid,year):
    # Explicit fiscal years only; never guess column order from a numeric row.
    for idx,row in enumerate(grid[:4]):
        slots=[(period_of(v,year),i) for i,v in enumerate(row) if re.search(r'(?<!\d)20\d{2}년',v)]
        found=dict(slots)
        if len(found)!=len(slots):continue
        if year in found and year-1 in found and len(found)>=2 and len(set(found.values()))==len(found):
            return idx,found
    return None,{}

def disclosed_usd_rates(content,year):
    root=_root(content); text=compact(table_text(root))
    if not ('USD로표시' in text and re.search(r'재무상태표(?:항목)?(?:은|는)(?:각)?기말환율',text)
            and re.search(r'손익계산서(?:[,，·및과와]*현금흐름표)?(?:항목)?(?:은|는)(?:각해당기간의|각|해당기간의)?평균환율',text)):
        return {}
    cf_disclosed=bool(re.search(r'현금흐름표(?:항목)?(?:은|는)(?:각해당기간의|각|해당기간의)?평균환율',text))
    candidates=[]
    for table in root.xpath('//table[not(ancestor::table)]'):
        grid,paths=expand_table(table)
        idx,columns=_year_columns(grid,year)
        if idx is None:continue
        # A rate is only usable when the rate table's preceding context
        # explicitly establishes the quote in won per stated USD.
        previous=table.getprevious()
        nearby=compact(table_text(previous)) if previous is not None else ''
        if not re.search(r'단위[:：]원(?:/[$]|/USD)?(?:[)）]|$)|USD/KRW|원/[$]',nearby):continue
        rate_rows={}
        for row in grid[idx+1:]:
            if row and compact(row[0]) in ('기말환율','평균환율'):
                label='BS' if compact(row[0])=='기말환율' else 'FLOW'
                if label in rate_rows:rate_rows={};break
                rate_rows[label]={y:number(row[c]) if c<len(row) else None for y,c in columns.items()}
        if set(rate_rows)=={'BS','FLOW'}:
            rates={y:{k:v[y] for k,v in rate_rows.items()} for y in columns}
            if all(all(x is not None and math.isfinite(x) and x>0 for x in rr.values()) for rr in rates.values()):
                if not cf_disclosed:
                    for rr in rates.values():rr['CF']=None
                candidates.append(rates)
    return candidates[0] if candidates and all(c==candidates[0] for c in candidates) else {}

def krw_summary(content,year,scope,*,scope_verified=False):
    """Extract source-disclosed KRW annual summary only when scope is explicit
    or the caller has independently confirmed this is the sole statement scope."""
    root=_root(content); result=defaultdict(list)
    # The same section may contain KRW and foreign currency tables, separate
    # statements and consolidated statements. Nearest explicit heading wins.
    for table in root.xpath('//table[not(ancestor::table)]'):
        grid,paths=expand_table(table)
        idx,columns=_year_columns(grid,year)
        if idx is None:continue
        context=[]
        for sibling in table.itersiblings(preceding=True):
            if sibling.tag=='table':
                layout=compact(table_text(sibling))
                if len(layout)>80 or len(sibling.xpath('.//tr'))>2:break
                if '단위' in layout:context.insert(0,layout);continue
                break
            if sibling.tag not in ('p','h1','h2','h3','h4','div','title'):continue
            text=compact(table_text(sibling))
            if text:context.insert(0,text[:400])
            if len(context)>=5:break
        text=''.join(context)
        # The nearest explicit unit is authoritative, including a foreign
        # amount unit (never inherit KRW across a subsequent USD table).
        units=re.findall(r'단위[:：](백만원|천원|억원|원|USD|EUR|JPY|CNY|달러|미화)(?=[)）]|\||$)', '|'.join(context),re.I)
        if units and units[-1] not in ('원','천원','백만원','억원'):continue
        unit=units[-1:]
        # Units often live inside a one-cell preceding layout table.
        if not unit:
            prev=table.getprevious()
            if prev is not None and prev.tag=='table':
                layout=compact(table_text(prev))
                if len(layout)<=80:unit=re.findall(r'단위[:：](백만원|천원|억원|원)(?=[)）]|$)',layout)
        if len(set(unit))!=1:continue
        # A foreign-currency table often precedes the KRW counterpart.
        # Walk back within this summary section for the nearest explicit
        # scope heading even when an intervening amount table exists.
        explicit_scope=None
        for sibling in table.itersiblings(preceding=True):
            if sibling.tag not in ('p','h1','h2','h3','h4','div','title'):continue
            label=compact(table_text(sibling))
            m=re.fullmatch(r'(?:[가-힣A-Za-z0-9]+[.、)]|\d+-\d+[.]?)?요약(연결|별도)재무정보(?:[()])?',label)
            if m:
                explicit_scope='CFS' if m.group(1)=='연결' else 'OFS';break
            if re.fullmatch(r'(?:\d+[.、)]?)?요약재무정보',label):break
        if explicit_scope is None:
            if '요약연결' in text and '요약별도' not in text:explicit_scope='CFS'
            elif '요약별도' in text and '요약연결' not in text:explicit_scope='OFS'
        if explicit_scope and explicit_scope!=scope:continue
        if not scope_verified and explicit_scope!=scope:continue
        mul={'원':1,'천원':1000,'백만원':1000000,'억원':100000000}[unit[0]]
        # Summary is not a note table; require balance sheet identities or
        # recognizable statement totals, and only exact row names.
        mapping=AUDIT_ACCOUNTS['BS']|AUDIT_ACCOUNTS['IS']|AUDIT_ACCOUNTS['CF']
        labels=[compact(row[0]).strip('[]') for row in grid if row]
        if bank_shape(labels):mapping=mapping|BANK_LABELS
        accounts={mapping.get(label) for label in labels}
        if not ({'assets','liabilities','equity'}<=accounts or {'operating_profit','net_income'}<=accounts or {'cfo','cfi','cff'}<=accounts):continue
        for ri,row in enumerate(grid[idx+1:],idx+1):
            if not row:continue
            label=compact(row[0]).strip('[]')
            metric=mapping.get(label)
            if not metric:continue
            for y,col in columns.items():
                if col>=len(row):continue
                v=number(row[col])
                if v is None or not math.isfinite(v):continue
                basis='instant' if metric in AUDIT_ACCOUNTS['BS'].values() else 'ytd'
                if label in ('영업손실','당기순손실'):v=-abs(v)
                if metric in ('cogs','sga'):v=abs(v)
                result[metric,y,basis].append({'metric':metric,'fiscal_year':y,'quarter':4,'scope':scope,'basis':basis,
                    'value':v*mul,'currency':'KRW','state':'확인','unit':'KRW 원','locator':'요약재무정보 '+paths[ri][col],
                    'method':'동일 접수번호·연도·회계 범위의 공시 원화 요약재무정보 (원문 표시 단위 '+unit[0]+')'})
    output=[vals[0] for vals in result.values() if len({v['value'] for v in vals})==1]
    # Reject contradictory summary balances for the relevant year; no false data.
    for y in {f['fiscal_year'] for f in output}:
        b={f['metric']:f['value'] for f in output if f['fiscal_year']==y}
        if {'assets','liabilities','equity'}<=b.keys() and abs(b['assets']-b['liabilities']-b['equity'])>max(1,abs(b['assets'])*.00001):
            output=[f for f in output if f['fiscal_year']!=y or f['basis']!='instant']
    return output
