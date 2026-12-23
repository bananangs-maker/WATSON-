"""Point-in-time ownership from explicit DART period-end disclosures.

Never infer a direct equity holding from inclusion in consolidated statements.
Share classes, document versions and missing ratios remain distinct.
"""
import math
import re
from datetime import date
from collections import defaultdict

from .report_blocks import blocks

HOLDER_SECTIONS=('최대주주및특수관계인의주식소유현황','최대주주및그특수관계인의주식소유현황',
                 '최대주주등의주식소유현황','최대주주등주식소유현황','주주에관한사항')
INVEST_SECTIONS=('타법인출자현황(상세)','타법인출자현황')
SUB_SECTIONS=('연결대상종속회사현황(상세)','연결대상종속회사현황')
SUPPLEMENT_SECTIONS=('주주에관한사항','주식소유현황','주식의분포','5%이상주주및우리사주조합등의주식소유현황',
                     '5%이상주주등의주식소유현황','소액주주현황','소액주주현황(상세)')
SECTIONS=tuple(dict.fromkeys(HOLDER_SECTIONS+INVEST_SECTIONS+SUB_SECTIONS+SUPPLEMENT_SECTIONS))
TOTAL=re.compile(r'^(?:합계|총계|소계|계|전체|기타주주합계)(?:\(.*\))?$')

def norm(value):
    return re.sub(r'\s+', '', str(value or '')).casefold()

def identity(value):
    # Only case and whitespace normalization; no fuzzy matching of legal names.
    return norm(value)

def text(value):
    v=str(value or '').strip()
    return v if v not in ('-', '—', '–', '해당없음', '해당사항없음') else ''

def name(value):
    v=text(value)
    return v if v and not TOTAL.fullmatch(norm(v)) and len(v)<=200 else ''

def numeric(value, ratio=False):
    v=str(value if value is not None else '').replace(',','').strip()
    if ratio:v=v.removesuffix('%').strip()
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?',v):return None
    try:n=float(v)
    except ValueError:return None
    if not math.isfinite(n) or n<0 or (ratio and n>100):return None
    return n

def source(entry):
    return {'source_id':entry['source_id'],'url':entry.get('url',''),'receipt':entry.get('receipt',''),
            'published_at':entry.get('published_at',''),'date':entry['date']}

def holder(row,entry):
    n=name(row.get('nm'));stock=text(row.get('stock_knd'))
    if not n or not stock:return None
    ratio=numeric(row.get('trmend_posesn_stock_qota_rt'),True)
    qty=numeric(row.get('trmend_posesn_stock_co'))
    if ratio is None and qty is None:return None
    if (qty==0 and ratio in (0,None)) or (ratio==0 and qty is None):return None
    return {'name':n,'relationship':text(row.get('relate')) or '공시 주주','stock':stock,'ratio':ratio,'quantity':qty,**source(entry)}

def investment(row,entry):
    n=name(row.get('inv_prm'))
    if not n:return None
    ratio=numeric(row.get('trmend_blce_qota_rt'),True);qty=numeric(row.get('trmend_blce_qy'))
    book=numeric(row.get('trmend_blce_acntbk_amount'))
    # A disposed holding with zero shares and ratio is not a current edge.
    if qty==0 and ratio in (0,None):return None
    if ratio is None and not (qty and qty>0 or book and book>0):return None
    if ratio==0 and not (qty and qty>0 or book and book>0):return None
    return {'name':n,'ratio':ratio,'quantity':qty,'purpose':text(row.get('invstmnt_purps')),
            'relationship':'타법인 출자','owner':None,**source(entry)}

def expand(rows):
    grid=[];pending={}
    for r in rows:
        cells={i:v for (i,j),v in pending.items() if j==len(grid)}
        index=0
        for c in r:
            while index in cells:index+=1
            width=max(1,min(100,int(c.get('colSpan',1))));height=max(1,min(100,int(c.get('rowSpan',1))))
            for i in range(index,index+width):
                cells[i]=c['text']
                for j in range(len(grid)+1,len(grid)+height):pending[i,j]=c['text']
            index+=width
        grid.append([cells.get(i,'') for i in range(max(cells,default=-1)+1)])
    width=max(map(len,grid),default=0)
    return [r+['']*(width-len(r)) for r in grid]

def header_columns(grid,kind):
    """Detect a unique explicit period-end column, not a beginning balance."""
    for h in range(1,min(5,len(grid))):
        columns=[''.join(dict.fromkeys(norm(r[i]) for r in grid[:h] if r[i])) for i in range(len(grid[0]))]
        def one(test):
            vals=[i for i,v in enumerate(columns) if test(v)]
            return vals[0] if len(vals)==1 else None
        owner=one(lambda v:v in ('보유주체','보유회사','출자회사','투자회사','주주명','지배회사','직접보유회사'))
        subject=one(lambda v:v in (('성명','주주명','성명(명칭)','성명(법인명)','성명(명칭)(주주명)','주주') if kind=='holder' else
                                  ('법인명','법인명(상장여부)','법인명(상장/비상장)','회사명','상호','종속기업','종속기업명','종속회사','종속회사명','피출자회사','피투자회사','피투자법인','피투자회사명')))
        if subject is None:continue
        def ratio_column():
            cols=[i for i,v in enumerate(columns) if re.search(r'(?:지분율|소유비율|보유비율|지분\(%\))(?:\(%\)|%)?$',norm(grid[h-1][i])) and '및' not in norm(grid[h-1][i])]
            end=[i for i in cols if re.search(r'기말|당기말|보고서기준일|현재',columns[i]) and not re.search(r'기초|전기말',columns[i])]
            if len(end)==1:return end[0]
            if len(cols)==1 and not re.search(r'기초|전기말|증감|취득|처분',columns[cols[0]]):return cols[0]
        ratio=ratio_column()
        def qty_column():
            cols=[i for i,v in enumerate(columns) if re.search(r'(주식수|수량|보유수|소유주식수)(?:\(주\))?$',norm(grid[h-1][i]))]
            end=[i for i in cols if re.search(r'기말|당기말|현재',columns[i]) and not re.search(r'기초|전기말',columns[i])]
            if len(end)==1:return end[0]
            if len(cols)==1 and not re.search(r'기초|전기말|증감|취득|처분',columns[cols[0]]):return cols[0]
        qty=qty_column()
        relation=one(lambda v:v in ('관계','최대주주와의관계','특수관계'))
        stock=one(lambda v:v in ('주식의종류','주식종류','주식구분','주식의종류(종류)','종류'))
        purpose=one(lambda v:v in ('출자목적','투자목적'))
        book=one(lambda v:'기말' in v and '장부가액' in v and '기초' not in v)
        basis=one(lambda v:v in ('지배관계근거','지배력판단근거','지배관계','주요사업'))
        location=one(lambda v:v in ('소재지','본점소재지','본사소재지','국가','소재국가','주요사업장소재지'))
        if kind=='holder' and (stock is None or relation is None or ratio is None and qty is None):continue
        if kind=='investment' and ratio is None and qty is None and book is None:continue
        if kind=='subsidiary' and not (basis is not None or owner is not None or ratio is not None or any('설립일' in v or '주요사업' in v for v in columns)):continue
        yield h,subject,ratio,qty,relation,stock,purpose,book,owner,location,basis
        return

def original_rows(entry,kind):
    found=[]
    for block in entry.get('blocks',[]):
        if block['type']!='table':continue
        grid=expand(block['rows'])
        if len(grid)<2:continue
        for h,subject,r,q,rel,stock,purpose,book,owner,location,basis in header_columns(grid,kind):
            for row in grid[h:]:
                val=lambda i:row[i] if i is not None else ''
                n=name(val(subject))
                if not n or norm(n) in ('성명','성명(명칭)','주주명','주주','법인명','회사명','상호','종속회사명','종속기업명','구분'):continue
                if kind=='holder':
                    point=holder({'nm':n,'stock_knd':val(stock),'relate':val(rel),'trmend_posesn_stock_qota_rt':val(r),'trmend_posesn_stock_co':val(q)},entry)
                elif kind=='investment':
                    point=investment({'inv_prm':n,'trmend_blce_qota_rt':val(r),'trmend_blce_qy':val(q),'trmend_blce_acntbk_amount':val(book),'invstmnt_purps':val(purpose)},entry)
                    if point and owner is not None:point['owner']=name(val(owner)) or None
                else:
                    point={'name':n,'ratio':numeric(val(r),True),'quantity':numeric(val(q)),
                           'owner':name(val(owner)) or None,'relationship':'연결대상 종속회사',**source(entry)}
                if point:
                    if text(val(location)):point['location']=text(val(location))
                    if kind=='subsidiary' and text(val(basis)):point['control_basis']=text(val(basis))
                    found.append(point)
    return found

def disclosed_date(value):
    """Accept an explicit calendar date, not a report publication date."""
    m=re.search(r'(20\d{2})\s*(?:년|[./-])\s*(\d{1,2})\s*(?:월|[./-])\s*(\d{1,2})',str(value or ''))
    try:return date(*map(int,m.groups())).isoformat() if m else None
    except ValueError:return None

def supplementary_rows(entry):
    """Named 5%+ / employee-association rows in the stock distribution table.

    The shareholders' register can have a different date from the report.
    Only use an explicit date in the nearby table or heading.
    """
    found=[];basis=None
    for block in entry.get('blocks',[]):
        if block['type']!='table':
            t=block.get('text','')
            if '기준일' in norm(t):basis=disclosed_date(t)
            # Do not transfer the basis of an unrelated subsection.
            elif re.search(r'최대주주변동|소액주주현황|주가및주식거래',norm(t)):basis=None
            continue
        grid=expand(block['rows'])
        if not grid:continue
        first=' '.join(grid[0])
        if '기준일' in norm(first) and disclosed_date(first):
            basis=disclosed_date(first)
            if len(grid)<=2:continue
            grid=grid[1:]
        if len(grid)<=2:
            flat=' '.join(' '.join(r) for r in grid)
            if '기준일' in norm(flat) and disclosed_date(flat):basis=disclosed_date(flat);continue
        for h in range(1,min(4,len(grid))):
            cols=[''.join(dict.fromkeys(norm(r[i]) for r in grid[:h] if r[i])) for i in range(len(grid[0]))]
            def one(test):
                hits=[i for i,v in enumerate(cols) if test(v)]
                return hits[0] if len(hits)==1 else None
            category=one(lambda v:v in ('구분','주주구분','주주유형'))
            subject=one(lambda v:v in ('주주명','주주명(성명)','성명','성명(명칭)','주주명(법인명)'))
            ratio=one(lambda v:re.fullmatch(r'(?:지분율|소유비율|보유비율)(?:\(%\)|%)?',v) is not None)
            qty=one(lambda v:re.fullmatch(r'(?:소유주식수|보유주식수|주식수)(?:\(주\))?',v) is not None)
            stock=one(lambda v:v in ('주식종류','주식의종류','주식구분'))
            if category is None or subject is None or (ratio is None and qty is None):continue
            category_value=''
            for row in grid[h:]:
                val=lambda i:row[i] if i is not None else ''
                if text(val(category)):category_value=norm(val(category))
                is_major=category_value.startswith(('5%이상주주','5%이상소유주주','5%이상보유주주'))
                is_employee='우리사주조합' in category_value
                if not is_major and not is_employee:continue
                if TOTAL.fullmatch(norm(val(subject))):continue
                n=name(val(subject)) or ('우리사주조합' if is_employee else '')
                if not n:continue
                pct=numeric(val(ratio),True);count=numeric(val(qty))
                if not (pct and pct>0 or count and count>0):continue
                # A source with an unknown/older register date remains a
                # separate disclosure, never part of the contemporaneous graph.
                record_date=basis if basis and basis<=entry['date'] else None
                found.append({'name':n,'ratio':pct,'quantity':count,'stock':text(val(stock)),
                              'relationship':'5% 이상 주주' if is_major else '우리사주조합',
                              'record_date':record_date,**source(entry)})
            break
        basis=None
    return found

def minority_rows(entry):
    result=[]
    for row in entry.get('rows',[]):
        if not norm(row.get('se')).startswith('소액주주'):continue
        data={'name':'소액주주(공시 집계)','relationship':'소액주주 집계',
              'ratio':numeric(row.get('hold_stock_rate'),True),'quantity':numeric(row.get('hold_stock_co')),
              'shareholders_count':numeric(row.get('shrholdr_co')),'total_shareholders':numeric(row.get('shrholdr_tot_co')),
              'shareholders_ratio':numeric(row.get('shrholdr_rate'),True),'total_shares':numeric(row.get('stock_tot_co')),
              'record_date':disclosed_date(row.get('stlm_dt')),**source(entry)}
        if any(data[k] is not None for k in ('ratio','quantity','shareholders_count')):result.append(data)
    return result

def minority_original(entry):
    """Fallback only for an explicitly labelled small-shareholder table."""
    basis=None;out=[]
    for block in entry.get('blocks',[]):
        if block['type']!='table':
            if '기준일' in norm(block.get('text')):basis=disclosed_date(block['text'])
            continue
        grid=expand(block['rows'])
        if not grid:continue
        first=' '.join(grid[0])
        if '기준일' in norm(first) and disclosed_date(first):
            basis=disclosed_date(first)
            if len(grid)<=2:continue
            grid=grid[1:]
        for h in range(1,min(4,len(grid))):
            cols=[''.join(dict.fromkeys(norm(r[i]) for r in grid[:h] if r[i])) for i in range(len(grid[0]))]
            def one(test):
                hits=[i for i,v in enumerate(cols) if test(v)]
                return hits[0] if len(hits)==1 else None
            cat=one(lambda v:v in ('구분','주주구분'))
            count=one(lambda v:('주주수' in v or '주주' in v) and '소액' in v and '비율' not in v and '주식' not in v)
            stocks=one(lambda v:'소액' in v and '주식' in v and '비율' not in v)
            total_count=one(lambda v:'주주' in v and ('전체' in v or '총주주' in v) and '주식' not in v and '비율' not in v)
            total_shares=one(lambda v:'주식' in v and ('총발행' in v or '전체주식' in v) and '비율' not in v)
            pct_count=one(lambda v:'주주' in v and '주식' not in v and '비율' in v)
            pct_shares=one(lambda v:'주식' in v and '비율' in v)
            if cat is None or count is None or stocks is None:continue
            for row in grid[h:]:
                val=lambda i:row[i] if i is not None else None
                if not norm(val(cat)).startswith('소액주주'):continue
                a=numeric(val(count));b=numeric(val(stocks))
                if a is None and b is None:continue
                out.append({'name':'소액주주(공시 집계)','relationship':'소액주주 집계','ratio':numeric(val(pct_shares),True),'quantity':b,
                            'shareholders_count':a,'total_shareholders':numeric(val(total_count)),
                            'shareholders_ratio':numeric(val(pct_count),True),'total_shares':numeric(val(total_shares)),
                            'record_date':basis if basis and basis<=entry['date'] else None,**source(entry)})
            break
        basis=None
    return out

def dedupe(points,kind):
    groups=defaultdict(list)
    for p in points:
        key=(identity(p['name']),norm(p.get('stock')),identity(p.get('owner')))
        if kind in ('supplement','minority'):key+=(p.get('record_date'),)
        groups[key].append(p)
    result=[]
    for group in groups.values():
        # A duplicate total/row is not a new stake. Conflicting disclosed ratios
        # are retained as unknown, never summed or replaced by a guessed value.
        p=group[0].copy()
        for k in ('ratio','quantity'):
            vals={v.get(k) for v in group if v.get(k) is not None}
            p[k]=next(iter(vals)) if len(vals)==1 else None
        if len({(v.get('ratio'),v.get('quantity')) for v in group})>1:p['note']='중복 공시 행 대조 필요'
        result.append(p)
    return sorted(result,key=lambda p:(p.get('ratio') is None,-(p.get('ratio') or 0),p['name']))

def best_structured(structured,originals,kind):
    structured=structured or []
    # Prefer the newest receipt with usable evidence. Use raw fallback only
    # within the same or later version, not outdated ratios from earlier filings.
    entries=[]
    newest_source=max((e.get('receipt','') for e in [*structured,*originals]),default='')
    structured=[e for e in structured if e.get('receipt','')==newest_source]
    originals=[e for e in originals if e.get('receipt','')==newest_source]
    for entry in structured:
        points=[p for row in entry['rows'] if (p:=(holder if kind=='holder' else investment)(row,entry))]
        if points:entries.append((entry.get('receipt',''),1,points))
    for entry in originals:
        points=original_rows(entry,kind)
        if points:entries.append((entry.get('receipt',''),0,points))
    if not entries:return []
    newest=max(r for r,_,_ in entries)
    candidates=[(priority,points) for r,priority,points in entries if r==newest]
    preferred=max(priority for priority,_ in candidates)
    # Raw fallback prefers one comprehensive source per period, rather than
    # combining overlapping summary and detail tables with incompatible rows.
    if preferred==1:return dedupe(max((p for pri,p in candidates if pri==1),key=len),kind)
    return dedupe(max((p for pri,p in candidates if pri==0),key=len),kind)

def build(company,disclosures):
    data=disclosures['data']; originals=disclosures.get('originals',[])
    dates=sorted({p['date'] for k in ('major_holders','investments','minor_holders') for p in data.get(k,[])}|{p['date'] for p in originals if p['section'] in SECTIONS})
    periods=[]
    for day in dates:
        h=[p for p in data.get('major_holders',[]) if p['date']==day]
        i=[p for p in data.get('investments',[]) if p['date']==day]
        raw=[p for p in originals if p['date']==day]
        holders=best_structured(h,[p for p in raw if p['section'] in HOLDER_SECTIONS],'holder')
        supp_raw=[p for p in raw if p['section'] in SUPPLEMENT_SECTIONS]
        newest_supp=max((p.get('receipt','') for p in supp_raw),default='')
        supplement=dedupe([r for p in supp_raw if p.get('receipt','')==newest_supp for r in supplementary_rows(p)],'supplement')
        dated={(identity(p['name']),norm(p.get('stock')),p['ratio'],p['quantity']) for p in supplement if p.get('record_date')}
        supplement=[p for p in supplement if p.get('record_date') or (identity(p['name']),norm(p.get('stock')),p['ratio'],p['quantity']) not in dated]
        # Prefer a row with an explicit source date when the summary and
        # parent section repeat it. Duplicates across the largest-holder and
        # 5% tables are still exposed in the supplemental comparison table.
        for r in supplement:
            r['also_major']=any(identity(r['name'])==identity(p['name']) and (not r.get('stock') or norm(r['stock'])==norm(p.get('stock'))) for p in holders)
        additional=[r for r in supplement if r['record_date']==day and not r['also_major']]
        minorities=dedupe([r for p in data.get('minor_holders',[]) if p['date']==day for r in minority_rows(p)],'minority')
        raw_minority=dedupe([r for p in supp_raw if p.get('receipt','')==newest_supp for r in minority_original(p)],'minority')
        if not minorities:minorities=raw_minority
        else:
            # The API's stlm_dt is a filing-period label. Prefer the explicit
            # shareholder-register date if the underlying counts agree.
            for p in minorities:
                matches=[r for r in raw_minority if r.get('record_date') and r['quantity']==p['quantity'] and r['shareholders_count']==p['shareholders_count']]
                if len({r['record_date'] for r in matches})==1:p['record_date']=matches[0]['record_date']

        investments=best_structured(i,[p for p in raw if p['section'] in INVEST_SECTIONS],'investment')
        inv_raw=[p for p in raw if p['section'] in INVEST_SECTIONS]
        latest_inv=max((p.get('receipt','') for p in [*i,*inv_raw]),default='')
        explicit=[v for p in inv_raw if p.get('receipt','')==latest_inv for v in original_rows(p,'investment') if v.get('owner')]
        # Restore only the explicit holder relations omitted by the summary API.
        investments=dedupe(investments+explicit,'investment')
        subs_raw=[p for p in raw if p['section'] in SUB_SECTIONS]
        if subs_raw:
            newest=max(p.get('receipt','') for p in subs_raw)
            subs=dedupe(max((original_rows(p,'subsidiary') for p in subs_raw if p.get('receipt','')==newest),key=len,default=[]),'subsidiary')
        else:subs=[]
        root=identity(company['name'])
        def self_owner(n):
            return re.sub(r'^(?:주식회사|㈜|\(주\))|(?:주식회사|㈜|\(주\))$','',identity(n))==re.sub(r'^(?:주식회사|㈜|\(주\))|(?:주식회사|㈜|\(주\))$','',root)
        direct_rows=[p|{'owner':None} for p in investments if not p.get('owner') or self_owner(p['owner'])]
        direct={identity(p['name']):p for p in dedupe(direct_rows,'investment') if identity(p['name'])!=root}
        # A consolidated list is not evidence of a direct shareholding.
        # Only named holder->investee rows may create additional equity edges.
        indirect=[];unlinked=[]
        for p in subs:
            k=identity(p['name']);owner=identity(p.get('owner'))
            if k in direct:
                direct[k]['relationship']='연결대상 종속회사 · 직접 출자'
                direct[k]['related_source_id']=p['source_id'];direct[k]['related_receipt']=p['receipt']
                for field in ('location','control_basis'):
                    if p.get(field):direct[k][field]=p[field]
            elif owner and self_owner(p.get('owner')) and p.get('ratio') is not None and k!=root:
                p['relationship']='연결대상 종속회사 · 직접 보유';direct[k]=p
            elif owner in direct and owner!=k and p.get('ratio') is not None:
                p['relationship']='공시 보유주체 경유';indirect.append(p)
            else:unlinked.append(p)
        for p in investments:
            owner=identity(p.get('owner'))
            if owner and not self_owner(p.get('owner')) and identity(p['name'])!=owner:
                if owner in direct:indirect.append(p)
                else:unlinked.append(p)
        indirect=dedupe(indirect,'investment')
        unlinked=dedupe([p for p in unlinked if identity(p['name']) not in direct and not any(identity(p['name'])==identity(q['name']) for q in indirect)],'subsidiary')
        if holders or direct or indirect or unlinked or supplement or minorities:
            periods.append({'date':day,'shareholders':holders+additional,'largest_shareholders':holders,'supplementary_shareholders':supplement,'minority_shareholders':minorities,'investments':list(direct.values()),'indirect':indirect,'unlinked':unlinked})
    return {'company':company['name'],'company_id':company['id'],'periods':periods}
