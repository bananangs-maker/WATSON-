"""Source-linked production capacity/volume/utilization, independent of financial statements.
Preserve site, product, report period, unit, and disclosed vs calculated rates.
"""
from collections import defaultdict
from datetime import date
import math,re
from . import db
from .models import timestamp
from .parsing import parse_notes, number, period_of
from .disclosure_detail import clean, account, TOTAL, note_cell, register, filing_terms
from .v2_analysis import period_end

SECTION='원재료및생산설비'
IDENTITIES={
    '사업부문':'branch','사업부':'branch','부문':'branch','구분':'branch','사업':'branch','사업구분':'branch',
    '대상회사':'entity','회사':'entity','회사명':'entity','법인명':'entity','종속회사':'entity','종속기업':'entity',
    '품목':'product','제품':'product','제품명':'product','품목명':'product','생산품목':'product',
    '사업소':'site','사업장':'site','사업장명':'site','공장':'site','공장명':'site','지역':'site','법인':'site','생산거점':'site',
}
UNIT_RX=r'백만개|천개|만개|천톤|만톤|천대|만대|천시간|시간|킬로그램|kg|ton|톤|M/T|MT|EA|개|대|매|㎡|m²|m3|㎥|m³|L|리터'
METRICS={'cap':'생산능력','out':'생산실적','rate':'가동률','available':'가동 가능 시간','actual':'실제 가동 시간'}
QUANTITY={'cap','out','available','actual'}

def unit_name(value):
    return {'ton':'톤','m/t':'톤','mt':'톤','킬로그램':'kg','ea':'개','m3':'㎥','m³':'㎥','m²':'㎡'}.get(value.lower(),value)

def physical_unit(text, row_text=''):
    # Prefer the closest explicit unit or an explicit product-unit annotation.
    found=re.findall(r'단위[:：]('+UNIT_RX+r')(?![A-Za-z가-힣])',clean(text),re.I)
    if found:return unit_name(found[-1])
    found=re.findall(r'\(('+UNIT_RX+r')\)',clean(row_text),re.I)
    return unit_name(found[-1]) if found else None

def metric_of(label):
    s=clean(label)
    if re.search(r'(?:평균|당기|실제)?가동[률율]',s):return 'rate'
    if re.search(r'(?:가동가능시간|가능가동시간|총가동가능시간)',s):return 'available'
    if re.search(r'(?:실제가동시간|실가동시간|실제조업시간)',s):return 'actual'
    if re.search(r'(?:당기)?생산능력',s):return 'cap'
    if re.search(r'(?:당기)?(?:생산실적|실제생산량|생산량)',s):return 'out'
    return None

def local_metric(note,table):
    # A table with only year columns needs its own nearest subheading.
    # Never infer from the root report title or a preceding unrelated table.
    candidates=[]
    for line in [note['title'],*table.get('context','').splitlines()]:
        s=clean(line)
        for m in re.finditer(r'(?:^|[.)])\s*(생산능력|생산실적|가동률|가동율)(?:\(단위|$|\s|[:：])',line):
            candidates.append(metric_of(m[1]))
        if re.fullmatch(r'(?:(?:[가-힣0-9]+[.)])|(?:\([0-9]+\)))*(생산능력|생산실적|생산량|가동률|가동율)(?:\(단위[:：][^)]*\))?',s):
            candidates.append(metric_of(s))
    return candidates[-1] if candidates else None

def current_period(label,year,quarter,terms):
    # Explicit year dominates "제N기" aliases. Comparative prior-year columns never
    # stand in for the requested period's own report.
    s=clean(label)
    years={int(x) for x in re.findall(r'(?<!\d)(20\d{2})(?=년|[./-]|$)',s)}
    if years:
        if years!={year}:return False
        m=re.search(r'([1-4])분기',s)
        if m and int(m[1])!=quarter:return False
        if quarter<4 and (re.search(r'연간|년말|12월말',s) or (quarter!=2 and '반기' in s)):return False
        return True
    term=re.search(r'제\d+기',s)
    if term and terms.get(term[0]) is not None:return terms[term[0]]==year
    if re.search(r'전전기|전기|전년|전분기|전반기',s):return False
    return period_of(s,year)==year or s in ('당해연도','당해사업연도','당기','당분기','당반기','당기말')

def header_shape(table):
    grid=table.get('expanded_rows') or table.get('rows') or []
    if table.get('layout') or len(grid)<2:return None
    h=table.get('header_rows',0)
    if not h:
        # DART viewer tables commonly use TD even for header rows.
        h=next((i for i,r in enumerate(grid) if i and any(number(str(v).strip().rstrip('%')) is not None for v in r)
            and not any(clean(v) in IDENTITIES for v in r[:3])),0)
    if not 0<h<len(grid):return None
    headers=[list(dict.fromkeys(clean(r[i]) for r in grid[:h] if i<len(r) and r[i])) for i in range(len(grid[0]))]
    ids={}
    for i,labels in enumerate(headers):
        for label in labels:
            kind=IDENTITIES.get(label)
            if kind and kind not in ids:ids[kind]=i
    if not ids:return None
    return grid,h,headers,ids

def scope_of(notes):
    # Scope is explicitly taken from the report text rather than the selected
    # financial statement toggle. Conflicting declarations remain unknown.
    body=' '.join(n['body']+' '+n['title']+' '+' '.join(t.get('context','') for t in n['tables']) for n in notes)
    matches=set(re.findall(r'(연결|별도|개별)\s*재무제표\s*기준',body))
    if matches=={'연결'}:return 'CFS'
    if matches and matches<={'별도','개별'}:return 'OFS'
    return None

def rate_precision(raw):
    val=str(raw).strip().rstrip('%').replace(',','')
    return len(val.split('.')[-1]) if '.' in val else 0

def same_number(a,b):
    return math.isclose(a,b,rel_tol=0,abs_tol=1e-8)

def extract(notes,year,quarter,scope,evidence,statements=()):
    """Extract report-period snapshots. Always preserve conflicting source cells."""
    declared=scope_of(notes)
    if declared and declared!=scope:return []
    terms=filing_terms(notes,statements,year)
    pool=defaultdict(lambda:defaultdict(list))
    for note in notes:
        for table in note['tables']:
            shape=header_shape(table)
            if not shape:continue
            grid,h,headers,ids=shape
            cols={}
            explicit={i:metric_of(labels[-1]) for i,labels in enumerate(headers) if labels and i not in ids.values()}
            known_metrics={m for m in explicit.values() if m}
            metric_context=local_metric(note,table)
            if not known_metrics and not metric_context:continue
            # Explicit year/term evidence from the metric columns qualifies an
            # unlabelled average-rate column only if other periods aren't mixed.
            period_columns={i for i,labels in enumerate(headers) if i not in ids.values()
                      and any(current_period(x,year,quarter,terms) for x in labels)}
            has_period_marker={i for i,labels in enumerate(headers) if i not in ids.values() and any(
                re.search(r'20\d{2}|제\d+기|당기|전기|전전기|당분기|당반기|전분기',x) for x in labels)}
            different_period=bool(has_period_marker-period_columns)
            combined=bool(known_metrics)
            for i,labels in enumerate(headers):
                if i in ids.values() or not labels:continue
                if i in has_period_marker and i not in period_columns:continue
                m=explicit.get(i)
                if m:
                    if i not in period_columns and different_period:continue
                    cols[i]=m
                elif not combined and i in period_columns and metric_context:
                    cols[i]=metric_context
            if not cols:continue
            context=table.get('context','')+' '+note['title']
            if not re.search(r'생산능력|생산실적|생산량|가동[률율]|가동시간',clean(context+' '+' '.join(' '.join(x) for x in headers))):continue
            for ri,row in enumerate(grid[h:],h):
                vals={k:row[i].strip() for k,i in ids.items() if i<len(row)}
                if not any(vals.values()) or any(clean(v) in IDENTITIES for v in vals.values() if v):continue
                total=any(TOTAL.fullmatch(account(v)) for v in vals.values() if v)
                branch='합계' if total else vals.get('branch','')
                product='합계' if total else vals.get('product') or branch or vals.get('site','') or vals.get('entity','')
                site='' if total else ' · '.join(dict.fromkeys(v for v in (vals.get('entity',''),vals.get('site','')) if v))
                # Missing site in a site-classified row is never merged with
                # another facility. Rowspans are already expanded by parse_notes.
                if not total and (('site' in ids and not vals.get('site')) or ('entity' in ids and not vals.get('entity')) or not product):continue
                kind='품목' if 'product' in ids else '사업장' if 'site' in ids else '사업부문'
                ident=(branch or product,product,site,kind,total)
                unit=physical_unit(context+' '+' '.join(' '.join(x) for x in headers),product)
                for col,metric in cols.items():
                    if col>=len(row):continue
                    measure='%' if metric=='rate' else '시간' if metric in ('available','actual') else unit
                    if not measure:continue
                    # A caption alone must not turn a physical quantity into a percentage.
                    # Explicit percentage columns may be bare numeric (e.g. 104.5%).
                    raw=str(row[col]).strip()
                    if metric=='rate' and not explicit.get(col):
                        local_units=' '.join(table.get('context','').splitlines()[-2:])
                        if '%' not in raw and not re.search(r'단위[:：][^)]*%',clean(local_units)):
                            continue
                        if unit and '%' not in raw and not re.search(r'단위[:：][^)]*%',clean(local_units)):
                            continue
                    if metric!='rate' and '%' in raw:continue
                    cell=note_cell(note,table,grid,ri,col,year,measure)
                    if not cell or cell['value']<0:continue
                    if metric=='rate' and cell['value']>1000 and '%' not in raw:continue
                    # Source-group ID distinguishes the three columns of the
                    # same utilization table from separately printed tables.
                    pool[ident][metric].append({'cell':cell,'unit':measure,'group':(note['document_id'],table['locator'],ri),
                                                 'combined':len(known_metrics)>1,'context':context})
    output=[]
    for (branch,product,site,kind,total),metrics in pool.items():
        rates=metrics.get('rate',[])
        # Explicit conflicting rates are shown in the evidence table rather than
        # arbitrarily selecting one. No rate is silently overwritten.
        rate_vals={x['cell']['value'] for x in rates}
        rate=rates[0] if len(rate_vals)==1 else None
        numeric={}
        alternatives={}
        for key in QUANTITY:
            items=metrics.get(key,[])
            if not items:continue
            groups={(x['unit'],x['cell']['value']) for x in items}
            chosen=next((x for x in items if rate and x['group']==rate['group']),None)
            if chosen is None and len(groups)==1:chosen=items[0]
            if chosen is not None:numeric[key]=chosen
            # Keep different quantities visible in their own source-linked row.
            if len(groups)>1:alternatives[key]=items
        numerator=numeric.get('actual') if 'actual' in numeric and 'available' in numeric else numeric.get('out')
        denominator=numeric.get('available') if 'actual' in numeric and 'available' in numeric else numeric.get('cap')
        basis='가동시간 기준' if numerator and numerator['unit']=='시간' else '생산량 ÷ 생산능력'
        check=None
        if numerator and denominator and numerator['unit']==denominator['unit'] and denominator['cell']['value']>0:
            check=numerator['cell']['value']/denominator['cell']['value']*100
        if check is None:basis='가동률 산식 미확인'
        conflict=bool(alternatives or len(rate_vals)>1)
        label=' · '.join(dict.fromkeys(x for x in (branch,product,site) if x))
        common={'branch':branch,'product':product,'site':site,'item_kind':kind,'total':total,
                'report_scope':declared or '미명시','date':str(period_end(year,quarter))}
        def point(key,item,status='공시',method='공시'):
            return common|{'metric':METRICS[key],'basis':basis if key=='rate' else '공시 산정 기준',
                  'unit':item['unit'],'method':method,'status':status,'calculated':None,
                  **register(evidence,label+' '+METRICS[key],item['cell'])}
        for key in ('cap','out','available','actual'):
            if key in numeric:
                output.append(point(key,numeric[key],'원문 수치 불일치' if key in alternatives else '공시'))
            if key in alternatives:
                chosen=numeric.get(key)
                seen=set()
                for item in alternatives[key]:
                    marker=(item['unit'],item['cell']['value'])
                    if marker in seen or chosen and marker==(chosen['unit'],chosen['cell']['value']):continue
                    seen.add(marker)
                    output.append(point(key,item,'원문 수치 불일치','대체 공시'))
        if rate:
            ok=check is not None and abs(check-rate['cell']['value'])<=10**(-rate_precision(rate['cell']['raw']))+1e-8
            status='원문 수치 불일치' if conflict else '검산 일치' if ok else '검산 불일치' if check is not None else '공시 · 산식 미확인'
            result=point('rate',rate,status)
            result['calculated']=check
            if check is not None:
                for key in ('actual','available') if basis=='가동시간 기준' else ('out','cap'):
                    result['evidence_ids']+=register(evidence,label+' '+METRICS[key],numeric[key]['cell'])['evidence_ids']
            output.append(result)
        elif rates:
            for val in dict.fromkeys(x['cell']['value'] for x in rates):
                item=next(x for x in rates if x['cell']['value']==val)
                output.append(point('rate',item,'공시 가동률 불일치','대체 공시'))
        elif check is not None and not conflict:
            refs=[]
            for key in ('actual','available') if basis=='가동시간 기준' else ('out','cap'):
                refs+=register(evidence,label+' '+METRICS[key],numeric[key]['cell'])['evidence_ids']
            output.append(common|{'metric':'가동률','unit':'%','basis':basis,'method':'산출','status':'공시량으로 산출',
                                 'value':check,'calculated':check,'evidence_ids':refs})
    return output

def read_source(doc,scope):
    # Parse the raw saved business section afresh (including merged cells).
    receipt=doc['external_id'].split(':')[0]
    return [n|{'document_id':doc['id'],'receipt':receipt,'url':doc['url']} for n in parse_notes(doc['content'],scope)]

def series(cid,as_of,year,quarter,period,scope,start_year,demo=False):
    evidence={};snapshots={}
    endq=4 if period=='annual' else quarter
    with db.connection() as conn:
        # Select the same latest publicly available revision per period
        # using metadata first. Read one chosen raw body at a time.
        conn.execute('BEGIN')
        docs=db.rows(conn,"SELECT id,external_id,reference_date,published_at,url FROM documents WHERE company_id=? AND provider='DART 사업보고서' AND scope=? AND demo=? AND published_at<=? AND external_id LIKE ? AND reference_date>=? AND reference_date<=? ORDER BY published_at,id",
            (cid,scope,int(demo),timestamp(str(as_of)),'%:business:'+SECTION,f'{start_year}-01-01',str(min(as_of,period_end(year,endq)))))
        for doc in docs:
            d=date.fromisoformat(doc['reference_date']);q=(d.month+2)//3
            if not start_year<=d.year<=year or (d.year,q)>(year,endq) or d>as_of:continue
            if period=='annual' and q!=4:continue
            snapshots[d.year,q]=doc
        points=[]
        for y in range(start_year,year+1):
            for q in ([4] if period=='annual' else range(1,5)):
                if (y,q)>(year,endq) or period_end(y,q)>as_of:continue
                doc=snapshots.get((y,q))
                values=[];qualitative=[]
                if doc:
                    body=conn.execute('SELECT content FROM documents WHERE id=?',(doc['id'],)).fetchone()[0]
                    notes=read_source(doc|{'content':body},scope)
                    values=extract(notes,y,q,scope,evidence)
                    # Preserve explicitly disclosed manufacturing method as a
                    # qualitative fact; it cannot stand in for a capacity number.
                    if not values:
                        for note in notes:
                            for line in note['body'].splitlines():
                                if 12<=len(line)<=1500 and re.search(r'외주\s*생산|위탁\s*생산|자체.{0,30}생산.{0,16}(?:없|하지않|하지 않)',line):
                                    qualitative.append({'text':line,'document_id':doc['id'],'locator':note['locator']})
                    del body
                points.append({'year':str(y) if period=='annual' else f'{y}.{q*3:02d}',
                    'date':str(period_end(y,q)),'quarter':q,'production':values,'collected':bool(doc),'qualitative':qualitative[:6]})
    return {'points':points,'evidence':evidence,'basis':'연간 공시 기준' if period=='annual' else '각 정기보고서 공시 기간 기준 (누적·개별 기간 원문 기준)'}
