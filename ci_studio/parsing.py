"""Conservative HTML / DART XML table extraction; no active content execution."""
import math
import re
from lxml import etree, html
from .statement_profiles import BANK_LABELS,bank_shape,clean_label

NOTE_KEYS={
 '매출':['매출','수익인식'], '부문':['영업부문','부문정보'], '원가':['성격별','판매비','관리비'],
 '재고':['재고자산'], '채권':['매출채권','대손'], '유형자산':['유형자산','감가상각'],
 '무형자산':['무형자산','개발비'], '연구개발':['연구개발'],
 '차입금':['차입금','사채','전환사채'], '만기':['만기','유동성위험'],
 '리스':['리스'], '관계자':['특수관계자'], '우발약정':['우발','담보','보증','약정'],
 '감사':['계속기업','감사의견'], '후속사건':['보고기간후','후속사건'],
}


def standard(title):
    compact=re.sub(r'\s+','',title)
    return next((k for k,vs in NOTE_KEYS.items() if any(v in compact for v in vs)),'기타')


def safe_zip_entries(data,limit=30_000_000):
    import zipfile,io
    z=zipfile.ZipFile(io.BytesIO(data))
    infos=z.infolist()
    if len(infos)>200 or sum(x.file_size for x in infos)>limit:
        raise ValueError('압축 해제 크기 한도 초과')
    if any(x.file_size>limit or (x.compress_size and x.file_size/x.compress_size>1000) for x in infos):
        raise ValueError('비정상 압축비')
    # Never extract member paths onto the filesystem.
    return [(x.filename,z.read(x)) for x in infos if not x.is_dir()]


def parse_notes(content, default_scope="CFS"):
    raw=content.encode('utf-8')
    if re.search(rb'<!ENTITY\b|<!DOCTYPE\s+[^>]*\bSYSTEM\b',raw,re.I):
        raise ValueError('외부 엔티티/DTD는 허용하지 않습니다.')
    if len(raw)>30_000_000: raise ValueError('문서 크기 한도 초과 (30MB)')
    root=html.fromstring(raw,parser=html.HTMLParser(no_network=True,encoding='utf-8'))
    for node in root.xpath('//script|//style|//iframe|//object'):
        node.drop_tree()
    text_all=' '.join(root.itertext())
    has_note_sections=bool(re.search(r'재무제표\s*주석',text_all)) or any(
        ''.join(''.join(el.itertext()).split())=='주석' for el in root.xpath('//p|//title'))
    # Only the note-section detection needs the whole-document text/bytes.
    del text_all,raw
    tree=root.getroottree()
    in_notes=not has_note_sections
    active_scope=default_scope
    result=[]; current=None
    for el in root.iter():
        tag=str(el.tag).lower()
        heading_text=' '.join(el.itertext()).strip() if tag in ('p','h1','h2','h3','h4','title') else ''
        numbered=bool(re.match(r'^(?:[IVX]+\.|[0-9]{1,2}[.)]|[가-하]\.)\s*',heading_text))
        in_table = tag in ('p','h1','h2','h3','h4','title') and bool(el.xpath('ancestor::table'))
        if not in_table and tag in ('p','h1','h2','h3','h4','title') and len(heading_text)<160:
            compact=''.join(heading_text.split())
            if '연결재무제표주석' in compact:
                active_scope='CFS';in_notes=True;current=None
            elif '재무제표주석' in compact:
                active_scope='OFS';in_notes=True;current=None
            elif compact=='주석':
                active_scope=default_scope;in_notes=True;current=None
            elif 'SECTION-2' in el.get('class','').upper() or tag in ('h1','h2','h3') and re.match(r'^\d+[.]',compact):
                if has_note_sections:in_notes=False;current=None
        if not in_notes:continue
        is_heading=not in_table and (tag in ('h1','h2','h3','h4','title') or (tag=='p' and len(heading_text)<160 and numbered))
        if is_heading:
            title=heading_text
            if not title or len(title)>250: continue
            current={'title':title,'standard_key':standard(title),'body':'','tables':[],
                     'review_status':'사용자 검토 필요','locator':tree.getpath(el),'scope':active_scope}
            result.append(current)
        elif tag=='p' and not in_table and current is not None:
            text=' '.join(el.itertext()).strip()
            if text: current['body']+=(text+'\n')
        elif tag=='table' and not el.xpath('ancestor::table'):
            table=[]; has_spans=False
            for tr in el.xpath('.//tr[not(ancestor::table[2])]'):
                cells=tr.xpath('./td|./th|./te')
                row=[]
                for td in cells:
                    if td.get('rowspan','1')!='1' or td.get('colspan','1')!='1': has_spans=True
                    row.append(' '.join(' '.join(td.itertext()).split()))
                if row: table.append(row)
            if not table: continue
            if current is None:
                current={'title':'제목 미식별 표','standard_key':'기타','body':'','tables':[],
                    'review_status':'사용자 검토 필요','locator':tree.getpath(el),'scope':active_scope}
                result.append(current)
            nearby=[]
            for sibling in el.itersiblings(preceding=True):
                text=' '.join(' '.join(sibling.itertext()).split())
                if not text:continue
                # A previous numeric table is a boundary, not this table's unit/period.
                if str(sibling.tag).lower()=='table':
                    # DART frequently uses TD for every cell. Do not inherit a
                    # former data table as a unit or caption for the next table.
                    if len(sibling.xpath('.//tr'))>1 and any(number(' '.join(c.itertext()).strip().rstrip('%')) is not None
                        for c in sibling.xpath('.//td|.//th|.//te')):break
                    if sibling.xpath('.//th'):break
                nearby.insert(0,text[:1800])
                if len(nearby)>=3:break
            expanded,cell_paths=expand_table(el)
            context='\n'.join(nearby)[-3500:]
            is_layout=not el.xpath('.//th') and len(table)<=5 and not any(number(v) is not None for row in table for v in row)
            if is_layout:
                narrative=' '.join(' '.join(row) for row in table).strip()
                if narrative:current['body']+=(narrative+'\n')
            current['tables'].append({'rows':table,'expanded_rows':expanded,'cell_paths':cell_paths,
                'header_rows':len(el.xpath('./thead/tr')) or leading_header_rows(el),'context':context,'layout':is_layout,'merged_cells':has_spans,
                'locator':tree.getpath(el),
                'status':'병합 셀 수동 확인' if has_spans else '표 추출 / 수치 검증 전'})
    return result


def leading_header_rows(el):
    count=0
    for row in el.xpath('.//tr[not(ancestor::table[2])]'):
        cells=row.xpath('./td|./th|./te')
        if not cells or any(str(c.tag).lower()!='th' for c in cells):break
        count+=1
    return count

def expand_table(el):
    """Expand spans without losing the original cell XPath. Bound malformed spans."""
    grid={};paths={};tree=el.getroottree();height=0;width=0
    for ri,tr in enumerate(el.xpath('.//tr[not(ancestor::table[2])]')):
        ci=0
        for cell in tr.xpath('./td|./th|./te'):
            while (ri,ci) in grid:ci+=1
            try:rs=max(1,min(100,int(cell.get('rowspan','1'))));cs=max(1,min(100,int(cell.get('colspan','1'))))
            except ValueError:rs=cs=1
            text=' '.join(' '.join(cell.itertext()).split());path=tree.getpath(cell)
            # Height and width never shrink. Reject the same oversized
            # expansion *before* allocating its potentially huge cell grid.
            height=max(height,ri+rs);width=max(width,ci+cs)
            if height*width>200000:return [],[]
            for r in range(ri,ri+rs):
                for c in range(ci,ci+cs):grid[(r,c)]=text;paths[(r,c)]=path
            ci+=cs
    return ([[grid.get((r,c),'') for c in range(width)] for r in range(height)],
            [[paths.get((r,c),'') for c in range(width)] for r in range(height)])


def number(s):
    if s is None: return None
    s=str(s).strip().replace(',','').replace(' ','')
    if s in ('','-','—','해당없음'): return None
    if s.startswith('(') and s.endswith(')'): s='-'+s[1:-1]
    try: return float(s)
    except ValueError: return None


# Exact standard IDs only. Extensions and name-based fuzzy matching stay unverified.
CAPEX_ACCOUNTS = {
    'ifrs-full_PurchaseOfPropertyPlantAndEquipment': 'capex_ppe',
    'ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities': 'capex_ppe',
    'ifrs-full_PurchaseOfIntangibleAssets': 'capex_intangible',
    'ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities': 'capex_intangible',
}
CAPEX_LABELS = {
    '유형자산의취득': 'capex_ppe', '유형자산취득': 'capex_ppe',
    '유형자산의취득으로인한현금유출액': 'capex_ppe',
    '무형자산의취득': 'capex_intangible', '무형자산취득': 'capex_intangible',
    '무형자산의취득으로인한현금유출액': 'capex_intangible',
    '유무형자산취득대금의선급': 'capex_advance',
}
CAPEX_COMPONENTS = frozenset(CAPEX_LABELS.values())


def capex_row(label):
    compact=re.sub(r'\s+','',label)
    compact=re.sub(r'\(주\d+(?:[,，·]\d+)*\)$','',compact)
    return CAPEX_LABELS.get(compact)


def acquisition_outflow(raw):
    """Read an identified acquisition outflow. A printed dash is a nil amount."""
    if str(raw).strip() in ('-', '—', '–', '－'):
        return 0.0
    value = number(raw)
    return abs(value) if value is not None and math.isfinite(value) else None


def add_capex_total(facts):
    """Combine the two acquisition rows inside a single filing and period."""
    grouped = {}
    for fact in facts:
        if fact['metric'] not in ('capex_ppe', 'capex_intangible'):
            continue
        key = tuple(fact[k] for k in ('fiscal_year', 'quarter', 'scope', 'basis', 'currency'))
        grouped.setdefault(key, {})[fact['metric']] = fact
    totals = []
    for group in grouped.values():
        if len(group) == 2:
            ppe = group['capex_ppe']
            intangible = group['capex_intangible']
            totals.append({**ppe, 'metric': 'capex', 'value': ppe['value'] + intangible['value'],
                           'state': '산출', 'locator': ppe['locator'] + ' + ' + intangible['locator'],
                           'method': '동일 공시·기간의 유형자산 및 무형자산 취득 현금지출 합계'})
    return facts + totals


ACCOUNT_MAP={
 'ifrs-full_Revenue':'revenue','dart_OperatingIncomeLoss':'operating_profit',
 'ifrs-full_ProfitLoss':'net_income','ifrs-full_ProfitLossFromContinuingOperations':'continuing_income','ifrs-full_ProfitLossFromDiscontinuedOperations':'discontinued_income','ifrs-full_CashFlowsFromUsedInOperatingActivities':'cfo',
 'ifrs-full_CashFlowsFromUsedInInvestingActivities':'cfi',
 'ifrs-full_CashFlowsFromUsedInFinancingActivities':'cff',
 'ifrs-full_CashAndCashEquivalents':'cash','ifrs-full_CurrentAssets':'current_assets',
 'ifrs-full_CurrentLiabilities':'current_liabilities','ifrs-full_Liabilities':'liabilities',
 'ifrs-full_Equity':'equity','ifrs-full_Assets':'assets','ifrs-full_Inventories':'inventory',
 'ifrs-full_TradeReceivables':'receivables','ifrs-full_TradePayables':'payables',
 'ifrs-full_CostOfSales':'cogs','dart_TotalSellingGeneralAdministrativeExpenses':'sga',
 'ifrs-full_InterestExpense':'interest', 'ifrs-full_IncomeTaxExpenseContinuingOperations':'tax',
}

# Strict statement-level total aliases, used only where the standard XBRL
# concept is missing. No fuzzy matches, component or segment aggregation.
STATEMENT_TOTALS={
 'BS':{'자산총계':'assets','부채총계':'liabilities','자본총계':'equity','유동자산':'current_assets',
       '유동부채':'current_liabilities','현금및현금성자산':'cash','재고자산':'inventory'},
 'IS':{'매출액':'revenue','수익(매출액)':'revenue','매출액(수익)':'revenue','영업수익':'revenue',
       '영업이익':'operating_profit','영업이익(손실)':'operating_profit','영업손익':'operating_profit',
       '영업손실':'operating_profit','당기순이익':'net_income','당기순이익(손실)':'net_income',
       '당기순손익':'net_income','당기순손실':'net_income','매출원가':'cogs','판매비와관리비':'sga','판매비및관리비':'sga'},
 'CF':{'영업활동현금흐름':'cfo','영업활동으로인한현금흐름':'cfo','투자활동현금흐름':'cfi',
       '투자활동으로인한현금흐름':'cfi','재무활동현금흐름':'cff','재무활동으로인한현금흐름':'cff'},
}


def dart_facts(items,year,quarter,scope):
    candidates={}; rejected=[]
    cash_activity=None
    banking=bank_shape([i.get("account_nm") for i in items if i.get("sj_div") in ("IS","CIS")])
    # Custom labels are eligible only when the statement contains at least
    # two distinct recognizable standard/total lines in the same scope.
    shape={}
    for item in items:
        if item.get('fs_div') and item['fs_div']!=scope:continue
        if item.get('currency')!='KRW':continue
        sj=item.get('sj_div');section='IS' if sj=='CIS' else sj
        metric=ACCOUNT_MAP.get(item.get('account_id')) or STATEMENT_TOTALS.get(section,{}).get(clean_label(item.get('account_nm')))
        if metric:shape.setdefault(section,set()).add(metric)
    for i,item in enumerate(items):
        sj=item.get('sj_div')
        account_id=item.get('account_id')
        metric=ACCOUNT_MAP.get(account_id)
        label=clean_label(item.get('account_nm') or '')
        if item.get('fs_div') and item['fs_div']!=scope:continue
        section='IS' if sj=='CIS' else sj
        if not metric and item.get('currency')=='KRW' and len(shape.get(section,()))>=2 and not (banking and sj in ('IS','CIS')):
            metric=STATEMENT_TOTALS.get(section,{}).get(label)
        if banking and sj in ("IS","CIS"):
            label=clean_label(item.get("account_nm"))
            metric=BANK_LABELS.get(label,metric)
            if not metric:
                metric={'영업이익':'operating_profit','영업이익(손실)':'operating_profit',
                        '당기순이익':'net_income','당기순이익(손실)':'net_income'}.get(label)
        if sj=='CF' and not metric:
            metric=CAPEX_ACCOUNTS.get(account_id)
            if not metric and cash_activity=='cfi':
                metric=capex_row(item.get('account_nm') or '')
        if sj=='CF' and metric in ('cfo','cfi','cff'):cash_activity=metric
        if not metric or item.get('currency','KRW')!='KRW': continue
        if sj not in ('BS','IS','CIS','CF'): continue
        field='thstrm_amount'; basis='instant' if sj=='BS' else 'ytd'
        if sj in ('IS','CIS') and quarter<4:
            field='thstrm_add_amount'
            if number(item.get(field)) is None:
                # Three-month IS data is valuable but must not be treated as YTD.
                field='thstrm_amount';basis='quarter'
        capex_line=metric in CAPEX_COMPONENTS
        flows = [(year,field)]
        prior_name = item.get('frmtrm_nm') or ''
        current_name = item.get('thstrm_nm') or ''
        prior_term = re.fullmatch(r'제\s*(\d+)\s*기(?:말)?', prior_name.strip())
        current_term = re.fullmatch(r'제\s*(\d+)\s*기(?:말)?', current_name.strip())
        if quarter==4 and (period_of(prior_name, year)==year-1 or
                           (prior_term and current_term and int(prior_term[1])+1==int(current_term[1]))):
            flows.append((year-1,'frmtrm_amount'))
        for fiscal_year, amount_field in flows:
            raw=item.get(amount_field)
            val=acquisition_outflow(raw) if capex_line else number(raw)
            if val is None or not math.isfinite(val):
                continue
            if label in ('영업손실','당기순손실'):val=-abs(val)
            if metric in ('cogs','sga'):val=abs(val)
            method='OpenDART 표준계정 정확 일치' if account_id in ACCOUNT_MAP else 'OpenDART 재무제표 계정명 및 표 구조 검증'
            if capex_line:method=f'OpenDART 현금흐름표 취득 지출. 공시 표시값 {raw}원'
            if fiscal_year<year:method+=' · 연간 공시 비교 열'
            f={'metric':metric,'fiscal_year':fiscal_year,'quarter':quarter,'basis':basis,'scope':scope,
               'currency':'KRW','value':val,'state':'산출' if capex_line else '확인','unit':'KRW 원',
               'locator':f'list[{i}] {account_id} {amount_field}', 'method':method, '_standard':account_id in ACCOUNT_MAP}
            candidates.setdefault((metric,fiscal_year,basis),[]).append(f)
        if sj in ('IS','CIS') and quarter<4 and basis=='ytd':
            q=number(item.get('thstrm_amount'))
            if q is not None and math.isfinite(q):
                if label in ('영업손실','당기순손실'):q=-abs(q)
                if metric in ('cogs','sga'):q=abs(q)
                candidates.setdefault((metric,year,'quarter'),[]).append(
                    {'metric':metric,'fiscal_year':year,'quarter':quarter,'basis':'quarter','scope':scope,
                     'currency':'KRW','value':q,'state':'확인','unit':'KRW 원','method':'OpenDART 표준계정 정확 일치',
                     'locator':f'list[{i}] {account_id} thstrm_amount','_standard':account_id in ACCOUNT_MAP})
    out=[]
    for key,fs in candidates.items():
        # Standard concepts take precedence over exact-label fallback. Ambiguous
        # values within the same priority are still rejected.
        standard=[v for v in fs if v.get('_standard')]
        fs=standard or fs
        if len(set(f['value'] for f in fs))==1:
            out.append({k:v for k,v in fs[0].items() if k!='_standard'})
        else: rejected.append({'metric':key[0],'reason':'동일 표준계정 복수 값: 범위 확인 필요'})
    return add_capex_total(out),rejected

def period_of(text, year):
    """Recognize an explicit fiscal year or a relative period heading."""
    s = re.sub(r'\s+', '', str(text))
    years = set(re.findall(r'(?<!\d)(20\d{2})(?:년|[./-]\d|$)', s))
    if len(years) == 1:
        return int(next(iter(years)))
    if len(years) > 1 or '전분기' in s:
        return None
    if '전전기' in s:
        return year - 2
    current = bool(re.search(r'당기|당분기|당반기|당사업연도', s))
    previous = bool(re.search(r'전기|전반기|전사업연도', s))
    return year if current and not previous else year - 1 if previous and not current else None
