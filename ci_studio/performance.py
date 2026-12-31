"""Evidence-gated annual performance decomposition, without external model calls.

A bridge is an accounting reconciliation, not a causal attribution. Unknown
components are withheld, and any remaining change is an explicit residual.
"""
import math
import re
from collections import defaultdict
from itertools import permutations
from . import disclosure_detail as dd
from .parsing import number
from .finance import METRICS

VERSION = 3


def valid(*xs):
    return all(isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x) for x in xs)


def ratio(a, b, scale=1):
    return a / b * scale if valid(a, b) and b > max(1e-12, abs(a)*1e-15) else None


def diff(a,b):
    return a-b if valid(a,b) else None


def avg(a,b):
    return (a+b)/2 if valid(a,b) and min(a,b)>0 else None


def ids(*sources):
    return list(dict.fromkeys(x for source in sources for x in source))


def bridge(label, before, after, effects, unit='원', method='가감식 항등식', refs=()):
    if not valid(before,after):
        return None
    effects = [dict(label=e[0], amount=e[1], evidence_ids=list(e[2]),
                    **(e[3] if len(e)>3 else {}))
               for e in effects if valid(e[1])]
    if not effects:
        return None
    change = after-before
    residual=change-math.fsum(e['amount'] for e in effects)
    tolerance=max(1e-8, abs(change)*1e-12, abs(before)*1e-14,abs(after)*1e-14)
    if abs(residual)>tolerance:
        effects.append(dict(label='기타 / 미설명 잔차',amount=residual,evidence_ids=list(refs),unexplained=True))
    # A negligible net movement after large offsetting changes has no useful
    # percentage attribution; retain exact monetary/percentage-point amounts.
    share_floor=max(tolerance,1e-8*max(abs(before),abs(after),math.fsum(abs(e['amount']) for e in effects)))
    for rank,effect in enumerate(sorted(effects,key=lambda e:-abs(e['amount'])),1):
        effect['rank']=rank
        effect['direction']='increase' if effect['amount']>0 else 'decrease' if effect['amount']<0 else 'unchanged'
        effect['contribution']=effect['amount']/change*100 if abs(change)>share_floor else None
    relative=ratio(change,before,100)
    return dict(label=label,previous=before,current=after,change=change,unit=unit,
                method=method,effects=effects,residual=residual,change_rate=relative,
                reconciles=abs(math.fsum(e['amount'] for e in effects)-change)<=tolerance,
                evidence_ids=ids(refs,*(e['evidence_ids'] for e in effects)))


def shapley_product(old,new):
    """Symmetric exact decomposition of a product of 2–5 factors."""
    if len(old)!=len(new) or not 2<=len(old)<=5 or not valid(*old,*new):
        return None
    n=len(old); result=[0.0]*n
    for perm in permutations(range(n)):
        values=list(old)
        for i in perm:
            before=math.prod(values)
            values[i]=new[i]
            result[i]+=math.prod(values)-before
    return [v/math.factorial(n) for v in result]


def product_bridge(label,names,old,new,refs,unit='%p',scale=100):
    effects=shapley_product(old,new)
    if effects is None:return None
    return bridge(label,math.prod(old)*scale,math.prod(new)*scale,
                  [(n,v*scale,r,factor_input(a*100,b*100,'%') if ('률' in n and '회전율' not in n) or 'Margin' in n else factor_input(a,b,'배')) for n,v,r,a,b in zip(names,effects,refs,old,new)],
                  unit,'Shapley 대칭 교차효과 배분',ids(*refs))


def factor_input(a,b,unit):
    """Raw factor inputs, kept separate from their impact on the target."""
    return {'input':dict(previous=a,current=b,change=b-a,unit=unit,change_rate=ratio(b-a,a,100))} if valid(a,b) else {}


def variance_extensions(get,proof,year,nature=None):
    """Exact decompositions of matched periods, with no inferred missing zeros."""
    out=[]
    def pair(k):
        return get(year-1,k),get(year,k)
    def sources(*ks):
        return ids(proof(year-1,*ks),proof(year,*ks))
    def known(*ks):
        return all(valid(*pair(k)) and proof(year-1,k) and proof(year,k) for k in ks)
    def emit(label,a,b,es,unit='원',method='가감식 항등식',domain='financial'):
        refs=ids(*(e[2] for e in es))
        entry=bridge(label,a,b,es,unit,method,refs)
        if entry:
            entry['domain']=domain
            out.append(entry)
        return entry
    def raw(k,label,sign=1,scale=1,unit='원'):
        a,b=pair(k)
        return label,sign*(b-a)*scale,sources(k),factor_input(a,b,unit)
    def scale_rate(label,a,b,r0,r1,refs,domain='financial'):
        if not valid(a,b,r0,r1) or min(r0,r1)<=0:return
        t0,t1=a/r0,b/r1
        d=shapley_product([r0,t0],[r1,t1])
        return emit(label,a,b,[('매출 규모 효과',d[0],refs,factor_input(r0,r1,'원')),
                              ('매출 대비 비용률 효과',d[1],refs,factor_input(t0*100,t1*100,'%'))],
                    method='매출 × 비용률 · Shapley 대칭 교차효과 배분',domain=domain)
    r0,r1=pair('revenue')
    if known('revenue') and min(r0,r1)>0:
        for k,label,rate_label in [('cogs','매출원가','매출원가율'),('sga','판관비','판관비율'),
                                   ('rd_expense','연구개발비',None),('pnl_da','손익 반영 상각',None),
                                   ('financial_cost','금융비용',None),('interest','이자비용',None)]:
            if not known(k):continue
            a,b=pair(k); refs=sources(k,'revenue')
            if min(a,b)<0:continue
            scale_rate(label,a,b,r0,r1,refs,'risk' if k in ('interest','financial_cost') else 'financial')
            if rate_label:
                d=shapley_product([a,1/r0],[b,1/r1])
                emit(rate_label,a/r0*100,b/r1*100,[(label+' 변동 효과',d[0]*100,refs,factor_input(a,b,'원')),
                    ('매출 변동 효과',d[1]*100,refs,factor_input(r0,r1,'원'))],'%p','비용 ÷ 매출 · Shapley 대칭 교차효과 배분')
        if known('gross','cogs'):
            g0,g1=pair('gross');c0,c1=pair('cogs')
            # Gross profit must actually follow sales less cost of sales.
            if all(math.isclose(g,r-c,rel_tol=1e-10,abs_tol=1) for g,r,c in [(g0,r0,c0),(g1,r1,c1)]):
                emit('매출총이익률',g0/r0*100,g1/r1*100,[('매출원가율',(c0/r0-c1/r1)*100,sources('cogs','revenue'),factor_input(c0/r0*100,c1/r1*100,'%'))],'%p','1 − 매출원가율')
        if known('performance_ebitda','operating_profit','pnl_da'):
            e0,e1=pair('performance_ebitda');o0,o1=pair('operating_profit');d0,d1=pair('pnl_da')
            if all(math.isclose(e,o+d,rel_tol=1e-10,abs_tol=1) for e,o,d in [(e0,o0,d0),(e1,o1,d1)]):
                emit('EBITDA Margin',e0/r0*100,e1/r1*100,[
                    ('영업이익률',(o1/r1-o0/r0)*100,sources('operating_profit','revenue'),factor_input(o0/r0*100,o1/r1*100,'%')),
                    ('상각 부담률',(d1/r1-d0/r0)*100,sources('pnl_da','revenue'),factor_input(d0/r0*100,d1/r1*100,'%'))],
                    '%p','영업이익률 + 손익 반영 상각률')
        if nature and nature.get('rows'):
            rows=nature['rows']
            n0,n1=nature['previous'],nature['current']
            emit('영업비용 · 성격별',n0,n1,[(r['label'],r['current']-r['previous'],r['evidence_ids'],
                  factor_input(r['previous'],r['current'],'원')) for r in rows],method=nature['method'])
            emit('영업비용률 · 성격별',n0/r0*100,n1/r1*100,[(r['label'],(r['current']/r1-r['previous']/r0)*100,
                  ids(r['evidence_ids'],sources('revenue')),factor_input(r['previous']/r0*100,r['current']/r1*100,'%')) for r in rows],
                  '%p','동일 성격별 비용 합계 ÷ 매출')
            # Only unambiguous categories, not duplicates or a subtotal counted twice.
            counts={r['label']:sum(x['label']==r['label'] for x in rows) for r in rows}
            for r in rows:
                if counts[r['label']]==1 and r['label'] in ('종업원 급여','원재료비','감가상각','무형자산상각','감가·무형상각','연구개발비','경상연구개발비','전력비','수선비','외주가공비'):
                    if min(r['previous'],r['current'])>=0:
                        scale_rate(r['label']+' · 성격별',r['previous'],r['current'],r0,r1,ids(r['evidence_ids'],sources('revenue')))
    for label,ks,names,signs in [
        ('순운전자본',('current_assets','current_liabilities'),('유동자산','유동부채'),(1,-1)),
        ('순영업운전자본',('receivables','inventory','payables'),('매출채권','재고자산','매입채무'),(1,1,-1))]:
        if known(*ks):
            a=sum(pair(k)[0]*sign for k,sign in zip(ks,signs)); b=sum(pair(k)[1]*sign for k,sign in zip(ks,signs))
            emit(label,a,b,[raw(k,n,sign) for k,n,sign in zip(ks,names,signs)],method=' − '.join(['유동자산','유동부채']) if len(ks)==2 else '매출채권 + 재고자산 − 매입채무',domain='risk')
    return out


def production_variance(changes,scope):
    """Output = capacity × actual utilization. No cross-unit/site matching."""
    groups=defaultdict(dict)
    for r in changes:
        if r['scope']!=scope:continue
        key=(tuple(r.get('identity',[r['label']])),r['unit'])
        if r['metric'] in ('생산능력','생산실적') and r['unit'] not in ('%','시간'):
            if r['metric'] in groups[key]:groups[key][r['metric']]=None
            else:groups[key][r['metric']]=r
    out=[]
    for (_,unit),g in groups.items():
        if set(g)!= {'생산능력','생산실적'}:continue
        c,o=g['생산능력'],g['생산실적']
        if not c or not o:continue
        a,b=c['previous'],c['current'];x,y=o['previous'],o['current']
        if not valid(a,b,x,y) or min(a,b)<=0 or min(x,y)<0:continue
        f=shapley_product([a,x/a],[b,y/b]);refs=ids(c['evidence_ids'],o['evidence_ids'])
        v=bridge(o['label']+' · 생산실적',x,y,[('생산능력 효과',f[0],refs,factor_input(a,b,unit)),
             ('생산량 기준 가동률 효과',f[1],refs,factor_input(x/a*100,y/b*100,'%'))],unit,'생산능력 × 생산량 기준 가동률(산출) · Shapley',refs)
        if v:out.append(v|{'domain':'production'})
        d=shapley_product([x,1/a],[y,1/b])
        v=bridge(o['label']+' · 생산량 기준 가동률',x/a*100,y/b*100,[
            ('생산실적 효과',d[0]*100,refs,factor_input(x,y,unit)),
            ('생산능력 효과',d[1]*100,refs,factor_input(a,b,unit))],'%p',
            '생산실적 ÷ 생산능력 · Shapley',refs)
        if v:out.append(v|{'domain':'production'})
    return out


def connect_variance_tree(bridges):
    """Attach only mathematically reconciling child decompositions. Child
    amounts are signed impacts on the parent, never counted a second time."""
    index={b['label']:b for b in bridges}
    links={
       '영업이익':{'매출':('매출 PVM',1),'매출액':('매출 PVM',1),'매출 증감':('매출 PVM',1),'매출원가':('매출원가',-1),'매출원가 증감 효과':('매출원가',-1),'판관비':('판관비',-1),'판매관리비 증감 효과':('판관비',-1),'판매비와관리비':('판관비',-1)},
       '영업이익률':{'매출원가율':('매출원가율',-1),'판관비율':('판관비율',-1)},
       '매출총이익':{'매출':('매출 PVM',1),'매출원가':('매출원가',-1)},
       '매출총이익률':{'매출원가율':('매출원가율',-1)},
       'EBITDA Margin':{'영업이익률':('영업이익률',1)},
       '당기순이익':{'영업이익':('영업이익',1)},'EBITDA':{'영업이익':('영업이익',1)},
       'FCF':{'영업현금흐름':('영업현금흐름',1)},
    }
    for b in bridges:
        if b['label'] in ('영업이익 · 성격별 비용','영업비용 · 성격별'):
            links[b['label']]={e['label']:(e['label']+' · 성격별',-1 if b['label'].startswith('영업이익') else 1) for e in b['effects']}
    def children(b,depth,seen):
        if depth<=0:return
        for e in b['effects']:
            pair=links.get(b['label'],{}).get(e['label'])
            if not pair or pair[0] in seen:continue
            child=index.get(pair[0]);sign=pair[1]
            if not child and pair[0]=='매출 PVM':child=index.get('매출액 · 부문별') or index.get('매출액 · 제품별')
            if not child or child['unit']!=b['unit'] or not child['reconciles'] or not math.isclose(child['change']*sign,e['amount'],rel_tol=1e-9,abs_tol=1e-8):continue
            # Copy before recursion so repeated UI placements cannot mutate the original bridge.
            cc={**child,'effects':[dict(x) for x in child['effects']]}
            for x in cc['effects']:x.pop('children',None)
            children(cc,depth-1,seen|{pair[0]})
            def signed_tree(x):
                v={**x,'amount':x['amount']*sign}
                if x.get('children'):v['children']=[signed_tree(z) for z in x['children']]
                return v
            e['children']=[signed_tree(x) for x in cc['effects']]
            e['child_method']=child['method']
            e.setdefault('input',factor_input(child['previous'],child['current'],'%' if child['unit']=='%p' else child['unit']).get('input'))
            e['evidence_ids']=ids(e['evidence_ids'],child['evidence_ids'])
    for b in bridges:
        children(b,2,{b['label']})
        b['evidence_ids']=ids(b['evidence_ids'],*(e['evidence_ids'] for e in b['effects']))
    return bridges


def normalize(name):
    return re.sub(r'\((?:주)?\d+(?:[,·]\d+)*\)$','',re.sub(r'\s+','',str(name))).strip('：:')


NATURE_TOTAL={'합계','총계','성격별비용합계','비용의성격별분류합계','매출원가및판매비와관리비합계',
              '매출원가및영업비용의합계','매출원가및판매비와관리비의합계','매출원가와판매비와관리비의합계','매출원가와판매비와관리비합계'}
NATURE_ALIASES={
 '원재료비':'원재료비','원재료의사용':'원재료비','원재료사용액':'원재료비',
 '원재료및소모품사용,상품의매입':'원재료·소모품 사용 및 상품매입',
 '원재료및소모품사용및상품의매입':'원재료·소모품 사용 및 상품매입',
 '종업원급여비용':'종업원 급여','종업원급여':'종업원 급여','인건비':'종업원 급여',
 '감가상각비및무형자산상각비':'감가·무형상각','감가상각비및무형상각비':'감가·무형상각',
 '감가상각비와무형자산상각비':'감가·무형상각','감가상각비':'감가상각',
 '무형자산상각비':'무형자산상각','재고자산의변동':'재고자산 변동',
 '전력료':'전력비','전력비':'전력비','동력비':'동력비','수도광열비':'수도광열비',
 '수선비':'수선비','유지보수비':'유지보수비','외주가공비':'외주가공비',
 '지급수수료':'지급수수료','수수료비용':'수수료비용','운반비':'운반비',
 '연구개발비':'연구개발비','경상연구개발비':'경상연구개발비',
}


def cost_nature(notes,year,values,evidence,terms=None):
    """Only accept full P&L cost tables which reconcile to revenue–OP in both
    comparative columns. Preserve raw categories, including combined items."""
    expected={y:diff(values.get(y,{}).get('revenue'),values.get(y,{}).get('operating_profit'))
              for y in (year-1,year)}
    if not valid(*expected.values()):return None
    candidates=[]
    for note in notes:
        group=defaultdict(dict)
        for t,g,h,col,y,headers,unit in dd.table_columns(note,year,terms):
            if y not in expected or not unit or any(h not in ('금액','공시금액','비용','합계','전체') for h in headers):continue
            context=normalize(note['title']+' '+t.get('context',''))
            if not re.search(r'비용의성격별|성격별비용|비용성격별',context):continue
            cells={};total=None;invalid=False
            for i,row in enumerate(g[h:],h):
                if not row or not row[0].strip():continue
                key=normalize(row[0])
                if col>=len(row):invalid=True;break
                cell=dd.note_cell(note,t,g,i,col,y,unit)
                if not cell:invalid=True;break
                if key in NATURE_TOTAL:
                    if total is not None:invalid=True;break
                    total=cell
                else:
                    if key in cells:invalid=True;break
                    cells[key]=cell
            if invalid or total is None or not cells:continue
            if not dd.close_amount(sum(c['value'] for c in cells.values()),total['value'],[*cells.values(),total]):continue
            if not dd.close_amount(total['value'],expected[y],[total]):continue
            if y in group[t['locator']]:group[t['locator']][y]=None
            else:group[t['locator']][y]=(cells,total)
        separate=defaultdict(list)
        for pair in group.values():
            if len(pair)==1:
                z,entry=next(iter(pair.items()))
                if entry:separate[z].append(entry)
        if all(len(separate[z])==1 for z in expected):
            group['separate-comparatives']={z:separate[z][0] for z in expected}
        for pair in group.values():
            if not all(pair.get(y) for y in expected):continue
            (old,total0),(new,total1)=pair[year-1],pair[year]
            if old.keys()!=new.keys():continue
            candidates.append((old,new,total0,total1))
    if not candidates:return None
    signatures={tuple(sorted((k,v['value'],c[1][k]['value']) for k,v in c[0].items())) for c in candidates}
    if len(signatures)!=1:return None
    old,new,total0,total1=candidates[0]
    rows=[]
    for key in old:
        standard=NATURE_ALIASES.get(key,key)
        a=dd.register(evidence,standard,old[key]);b=dd.register(evidence,standard,new[key])
        rows.append(dict(raw_label=key,label=standard,previous=a['value'],current=b['value'],evidence_ids=ids(a['evidence_ids'],b['evidence_ids']),previous_evidence_ids=a['evidence_ids'],current_evidence_ids=b['evidence_ids']))
    totals=[dd.register(evidence,'성격별 비용 합계',t) for t in (total0,total1)]
    return dict(rows=rows,previous=total0['value'],current=total1['value'],evidence_ids=ids(*(t['evidence_ids'] for t in totals)),method='동일 공시의 비교 열 · 매출−영업이익 및 비용 합계 대조')


def nature_da(nature,side):
    """Select exactly one combined row or two disjoint expense rows."""
    rows=nature['rows'];combined=[r for r in rows if r['label']=='감가·무형상각']
    separate=[r for r in rows if r['label'] in ('감가상각','무형자산상각')]
    if len(combined)==1 and not separate:da=combined
    elif not combined and len(separate)==2 and {r['label'] for r in separate}=={'감가상각','무형자산상각'}:da=separate
    else:return None
    if not all(r[side]>=0 for r in da):return None
    return dict(value=sum(r[side] for r in da),evidence_ids=ids(*(r[side+'_evidence_ids'] for r in da)))


PRICE_PATTERN=re.compile(r'(?:또한\s*)?([가-힣A-Za-z0-9][가-힣A-Za-z0-9·ㆍ ()/\-]{0,38}?)의\s*(판매가격|판매단가|원재료\s*(?:매입)?가격|매입가격)(?:은|는|이|가)?\s*전년(?:\s*\(제\s*\d+기\))?\s*대비\s*(약\s*)?(\d+(?:\.\d+)?)\s*%\s*(상승|하락)')


def price_changes(notes,year,evidence):
    found=defaultdict(list)
    for n in notes:
        if not re.search(r'주요\s*제품|원재료|가격|사업의\s*내용',n['title']):continue
        for line in n['body'].splitlines():
            for m in PRICE_PATTERN.finditer(line):
                name=re.sub(r'^또한\s*','',m[1]).strip()
                # The flattened document may prefix prose with a section heading.
                name=re.sub(r'^주요\s*(?:제품|원재료)\s*(?:등의|의)?\s*가격\s*(?:변동\s*)?추이\s*','',name).strip()
                if not name:continue
                kind='sale' if m[2].startswith('판매') else 'input'
                val=float(m[4])*(-1 if m[5]=='하락' else 1)
                cell=dict(value=val,raw=m[0],original_unit='%',year=year,note_title=n['title'],
                          **{k:n[k] for k in ('document_id','receipt','url','locator')})
                found[(name,kind)].append((cell,bool(m[3])))
    rows=defaultdict(dict)
    for (name,kind),options in found.items():
        if len({(x['value'],approx) for x,approx in options})!=1:continue
        cell,approx=options[0]
        rows[name][kind]=dd.register(evidence,name+' '+('판매가격' if kind=='sale' else '원재료 가격')+' 전년비',cell)|{'approximate':approx,'receipt':cell['receipt']}
    return [dict(branch=name,**row,spread=diff(row['sale']['value'],row['input']['value']) if
                 'sale' in row and 'input' in row and row['sale']['receipt']==row['input']['receipt'] else None)
            for name,row in rows.items()]


PRICE_UNIT=re.compile(r'단위\s*[:：]\s*((?:원|달러|USD|EUR|JPY|천원)\s*/\s*(?:kg|KG|Kg|톤|ton|TON|ℓ|L|리터|개|매|m2|㎡|m³|㎥|g|m|EA))(?=\s|\)|,|$)')


def price_levels(notes,year,evidence,terms):
    """Explicit comparable unit prices from business tables, not sales values.
    Keep subsidiary, market and raw caption distinct; never pair unrelated
    raw materials and products solely because both have a price."""
    results=[]
    for n in notes:
        for t,g,h,col,z,headers,_ in dd.table_columns(n,year,terms):
            if headers:continue
            context=t.get('context','')
            captions=[line for line in (n['title']+'\n'+context).splitlines() if re.search(r'가격\s*(?:변동\s*)?추이|판매단가|매입단가',line)]
            if not captions:continue
            caption=captions[-1]
            is_input=bool(re.search(r'원재료|매입',caption))
            if not is_input and not re.search(r'제품|판매',caption):continue
            units=PRICE_UNIT.findall(context+' '+' '.join(' '.join(r) for r in g[:h]))
            if len(set(normalize(u).lower() for u in units))!=1:continue
            unit=normalize(units[-1]).lower()
            # All label columns must precede the first comparable period column.
            first=next((i for i in range(1,len(g[0])) if any(dd.period_of(r[i],year) is not None or terms.get(dd.clean(r[i])) is not None for r in g[:h] if i<len(r))),None)
            if first is None or col<first:continue
            for i,row in enumerate(g[h:],h):
                if col>=len(row):continue
                labels=list(dict.fromkeys(x.strip() for x in row[:first] if x.strip() and x.strip()!='-'))
                if not labels or any(re.search(r'합계|소계|총계',x) for x in labels):continue
                value=number(row[col])
                if not valid(value) or value<0:continue
                cell=dd.note_cell(n,t,g,i,col,z,'원')
                if not cell:continue
                cell.update(value=value,original_unit=unit)
                label=' · '.join(labels)
                results.append((caption,label,'input' if is_input else 'sale',unit,z,cell))
    grouped=defaultdict(lambda:defaultdict(list))
    for caption,label,kind,unit,z,cell in results:grouped[(caption,label,kind,unit)][z].append(cell)
    out=[]
    for (caption,label,kind,unit),years in grouped.items():
        points=[]
        for z,cells in sorted(years.items()):
            if len({c['value'] for c in cells})==1:points.append({'year':z,**dd.register(evidence,label+' 단가',cells[0])})
        if points:
            before=next((p for p in points if p['year']==year-1),{})
            current=next((p for p in points if p['year']==year),{})
            rate=ratio(diff(current.get('value'),before.get('value')),before.get('value'),100)
            out.append(dict(label=label,caption=caption,kind=kind,unit=unit,points=points,yoy=rate))
    return out


EXTRA={
 'ppe':('BS',{'유형자산','유형자산순액'},{'ifrs-full_PropertyPlantAndEquipment'}),
 'pretax':('IS',{'법인세비용차감전순이익','법인세비용차감전순이익(손실)','법인세비용차감전이익','법인세비용차감전계속영업이익','법인세비용차감전계속영업이익(손실)'},{'ifrs-full_ProfitLossBeforeTax'}),
 'financial_cost':('IS',{'금융비용','금융원가'},{'ifrs-full_FinanceCosts'}),
 'pl_rd':('IS',{'연구개발비','경상연구개발비'},set()),
 'pl_logistics':('IS',{'물류비'},set()),
 'pl_other_income':('IS',{'기타영업수익','기타영업수익합계'},set()),
 'pl_other_cost':('IS',{'기타영업비용','기타영업비용합계'},set()),
}
FINANCING={
 '단기차입금차입':'단기차입 유입','장기차입금차입':'장기차입 유입','차입금차입':'신규 차입','전환사채발행':'전환사채 발행','사채발행':'사채 발행','차입금상환':'차입금 상환','자기주식취득':'자기주식 취득','차입금의차입':'신규 차입','단기차입금의증가':'단기차입 유입','장기차입금의증가':'장기차입 유입',
 '단기차입금의차입':'단기차입 유입','장기차입금의차입':'장기차입 유입','차입금의증가':'신규 차입',
 '차입금의상환':'차입금 상환','단기차입금의상환':'단기차입 상환','장기차입금의상환':'장기차입 상환',
 '유동성장기차입금의상환':'유동성장기차입 상환','사채의발행':'사채 발행','전환사채의발행':'전환사채 발행',
 '사채의상환':'사채 상환','전환사채의상환':'전환사채 상환','유상증자':'유상증자',
 '배당금의지급':'배당 지급','배당금지급':'배당 지급','자기주식의취득':'자기주식 취득',
 '자기주식의처분':'자기주식 처분','리스부채의상환':'리스부채 상환','리스부채의원금상환':'리스부채 상환',
 '리스부채상환':'리스부채 상환','비지배지분의증가':'비지배지분 증가',
 '비지배지분의유상증자':'비지배지분 유상증자','비지배지분의자본출자':'비지배지분 출자',
}
INVESTING={'유형자산의취득':'유형자산 취득','무형자산의취득':'무형자산 취득','유형자산의처분':'유형자산 처분',
           '무형자산의처분':'무형자산 처분','종속기업의취득':'종속기업 취득','사업결합으로인한현금유출':'사업결합 유출',
           '금융자산의취득':'금융자산 취득','금융자산의처분':'금융자산 처분'}
def statement_cell(row,y,docs,comparative=False):
    if row.get('currency')!='KRW' or row.get('document_id') not in docs:return None
    field='frmtrm_amount' if comparative else 'thstrm_amount'
    raw=row.get(field,'')
    if row.get('amount_cells') and len(row['amount_cells'])<=int(comparative):return None
    cell=(row['amount_cells'][int(comparative)] if row.get('amount_cells') else
          {'locator':row['locator']+' '+field,'value':number(raw),'raw':str(raw),'original_unit':'원'})
    if not valid(cell.get('value')):return None
    return cell|dict(year=y,note_title='재무제표',document_id=row['document_id'],receipt=row['receipt'],url=docs[row['document_id']]['url'])


def statement_items(statements,y,docs,evidence,comparative=False,expected=None):
    pending=defaultdict(list);section=None;totals=defaultdict(list)
    for row in statements:
        name=re.sub(r'^(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+|[IVX]+|[0-9]+)[.]','',normalize(row.get('account_nm',''))); sj=row.get('sj_div')
        if sj=='CF' and re.fullmatch(dd.CASH_GROUP,name):
            section=name[:2]
            cell=statement_cell(row,y,docs,comparative)
            if cell:totals[section].append(cell)
            continue
        cell=statement_cell(row,y,docs,comparative)
        if not cell:continue
        for key,(kind,names,accounts) in EXTRA.items():
            if (sj==kind or (kind=='IS' and sj=='CIS')) and (name in names or row.get('account_id') in accounts):
                pending[key].append(cell|{'value':abs(cell['value']),'method':'손익계산서 비용의 양수 표시'} if key in ('pl_rd','pl_logistics','pl_other_cost','financial_cost') else cell)
        if sj=='CF' and section in ('재무','투자'):
            labels=FINANCING if section=='재무' else INVESTING
            if name in labels:
                label=labels[name]
                # A directional row with a conflicting displayed sign may be
                # an unsigned expense convention; do not guess a cash sign.
                if any(word in label for word in ('상환','지급','취득','유출')) and cell['value']>0:continue
                if any(word in label for word in ('발행','유입','신규 차입','유상증자','처분','출자','증가')) and cell['value']<0:continue
                pending['cff:' if section=='재무' else 'cfi:'].append((label,cell))
    out={}
    for key,values in pending.items():
        if key.endswith(':'):
            section='재무' if key=='cff:' else '투자'
            total=totals.get(section,[])
            if expected is not None and (not total or not all(dd.close_amount(t['value'],expected.get(key[:-1]),[t]) for t in total)):
                continue
            bylabel=defaultdict(list)
            for label,cell in values:bylabel[label].append(cell)
            for label,cells in bylabel.items():
                if len({c['value'] for c in cells})==1:
                    out[key+label]=dd.register(evidence,label,cells[0])
        elif len({c['value'] for c in values})==1:
            out[key]=dd.register(evidence,key,values[0])
    # Generic borrowing/repayment aggregate and named components can be
    # parent/child rows. Do not count the same cash movement twice.
    for parent,children in (
        ('cff:신규 차입',('cff:단기차입 유입','cff:장기차입 유입')),
        ('cff:차입금 상환',('cff:단기차입 상환','cff:장기차입 상환','cff:유동성장기차입 상환')),
        ('cff:비지배지분 증가',('cff:비지배지분 출자','cff:비지배지분 유상증자')),
    ):
        if parent in out:
            for child in children:out.pop(child,None)
    return out


def pvm(before,after,revenue0,revenue1):
    """Use only same-unit comparable quantity/price sets; preserve uncovered revenue."""
    if not before or before.keys()!=after.keys() or not valid(revenue0,revenue1):return None
    keys=sorted(before)
    if any(not valid(*(d[k].get(x) for x in ('quantity','price'))) or min(d[k]['quantity'],d[k]['price'])<0
           for d in (before,after) for k in keys):return None
    if any(not before[k].get('unit') or before[k].get('unit')!=after[k].get('unit') or
           not before[k].get('currency') or before[k].get('currency')!=after[k].get('currency') for k in keys):return None
    if len({before[k]['unit'] for k in keys})!=1 or len({before[k]['currency'] for k in keys})!=1:return None
    q0=sum(before[k]['quantity'] for k in keys);q1=sum(after[k]['quantity'] for k in keys)
    if min(q0,q1)<=0:return None
    factors=[(q0,[before[k]['quantity']/q0 for k in keys],[before[k]['price'] for k in keys]),
             (q1,[after[k]['quantity']/q1 for k in keys],[after[k]['price'] for k in keys])]
    def calc(x):return x[0]*sum(a*b for a,b in zip(x[1],x[2]))
    if calc(factors[0])>revenue0+max(1,abs(revenue0)*1e-9) or calc(factors[1])>revenue1+max(1,abs(revenue1)*1e-9):return None
    values=[0.0]*3
    for perm in permutations(range(3)):
        state=list(factors[0])
        for i in perm:
            p=calc(state);state[i]=factors[1][i];values[i]+=(calc(state)-p)/6
    refs=ids(*(d[k].get('evidence_ids',[]) for d in (before,after) for k in keys))
    return bridge('매출 PVM',revenue0,revenue1,[(n,v,refs) for n,v in zip(('판매량','제품 믹스','판매가격'),values)],method='Shapley · 동일 단위·제품 집합',refs=refs)


def sales_pvm(notes,year,totals,evidence,terms):
    """Accept explicitly disclosed P/Q/revenue columns within a single table.
    No implied volume from production, no price from revenue / an unrelated
    quantity. The product row totals must match consolidated/separate sales."""
    for n in notes:
        groups=defaultdict(dict)
        for t,g,h,col,z,headers,unit in dd.table_columns(n,year,terms):
            if z not in (year-1,year) or not headers:continue
            if not re.search(r'매출실적|판매실적|제품별매출',normalize(n['title']+' '+t.get('context',''))):continue
            label=headers[-1].lower()
            q=re.fullmatch(r'판매(?:량|수량)\((kg|톤|개|매|l|리터|㎡|ea)\)',label)
            price=re.fullmatch(r'판매(?:단가|가격)\(원/(kg|톤|개|매|l|리터|㎡|ea)\)',label)
            rev=re.fullmatch(r'매출액\((원|천원|백만원|억원)\)',label)
            if q:key='quantity';measure=q[1]
            elif price:key='price';measure=price[1]
            elif rev:key='revenue';measure=rev[1]
            elif label=='매출액' and unit:key='revenue';measure=unit
            else:continue
            marker=(z,key)
            if marker in groups[t['locator']]:groups[t['locator']][marker]=None
            else:groups[t['locator']][marker]=(t,g,h,col,measure)
        for cols in groups.values():
            if not all(cols.get((z,k)) for z in (year-1,year) for k in ('quantity','price','revenue')):continue
            t,g,h,first,_=min(cols.values(),key=lambda c:c[3])
            inputs={};bad=False
            for z in (year-1,year):
                rows={};revenue_cells=[]
                for i,row in enumerate(g[h:],h):
                    label=' · '.join(dict.fromkeys(x for x in row[:first] if x))
                    if not label or re.search(r'합계|소계|총계|내부거래',label):continue
                    if label in rows:bad=True;break
                    cells={};unit=None
                    for k in ('quantity','price','revenue'):
                        _,_,_,col,measure=cols[z,k]
                        if col>=len(row):bad=True;break
                        cell=dd.note_cell(n,t,g,i,col,z,measure if k=='revenue' else '원')
                        if not cell or cell['value']<0:bad=True;break
                        if k!='revenue':
                            cell['original_unit']=measure if k=='quantity' else '원/'+measure
                            if unit is not None and unit!=measure:bad=True;break
                            unit=measure
                        cells[k]=cell
                    if bad:break
                    quantity,price,revenue=(cells[k]['value'] for k in ('quantity','price','revenue'))
                    # Published prices can be rounded to a won per unit.
                    if abs(quantity*price-revenue)>max(1,quantity,dd.UNITS.get(cells['revenue']['original_unit'],1)):bad=True;break
                    revenue_cells.append(cells['revenue'])
                    rows[label]=(cells,unit)
                if bad or not rows or not dd.close_amount(sum(c['value'] for c in revenue_cells),totals.get(z),revenue_cells):bad=True;break
                inputs[z]=rows
            if bad:continue
            final={}
            for z,rows in inputs.items():
                final[z]={}
                for label,(cells,unit) in rows.items():
                    ref=[dd.register(evidence,label+' '+k,cell) for k,cell in cells.items()]
                    final[z][label]=dict(quantity=cells['quantity']['value'],price=cells['price']['value'],unit=unit,currency='KRW',evidence_ids=ids(*(r['evidence_ids'] for r in ref)))
            b=pvm(final[year-1],final[year],totals[year-1],totals[year])
            if b:return b
    return None


def build(result,fin,notes_by_year,statements_by_year,business_by_year,docs,evidence_for):
    y=result['year'];q=result['quarter'];period=result['period'];evidence=result['evidence']
    annual=q==4 and period in ('annual','ttm','ytd')
    bank=result['financials']['statement_profile']=='financial_institution'
    pending={r['year'] for r in result.get('benchmark_series',[]) if r.get('revision_pending')}
    gaps=[]; bridges=[]; snapshots={}; refs={}; extras={}
    if {y,y-1}&pending:
        return dict(version=VERSION,status='unverified',gaps=['정정공시 원문 확인 전 비교 분석을 보류합니다.'],bridges=[],hypotheses=[],series=[],prices=[])
    docs_map={d['id']:d for d in docs}
    # Work on selected dates and the two opening balance dates. All inputs use
    # existing scope/as-of restrictions; no external requests or new writes.
    years=range(min(result['start_year'],y-1),y+1)
    for z in range(min(years)-1,y+1):
        r=fin.report(z,q,period);snapshots[z]=r['values'];refs[z]={}
        extras[z]=statement_items(statements_by_year.get(z,[]),z,docs_map,evidence,expected=snapshots[z]) if annual and z not in pending else {}
        for key,entry in extras[z].items():
            snapshots[z][key]=entry['value'];refs[z][key]=entry['evidence_ids']
    if annual:
        for z in years:
            if z in pending or z-1 in pending:continue
            comparative=statement_items(statements_by_year.get(z,[]),z-1,docs_map,evidence,True,snapshots[z-1])
            for prefix in ('cff:','cfi:'):
                if not any(k.startswith(prefix) for k in comparative):continue
                for k in list(extras[z-1]):
                    if k.startswith(prefix):
                        extras[z-1].pop(k);snapshots[z-1].pop(k,None);refs[z-1].pop(k,None)
                for k,entry in comparative.items():
                    if k.startswith(prefix):
                        extras[z-1][k]=entry;snapshots[z-1][k]=entry['value'];refs[z-1][k]=entry['evidence_ids']
    def get(z,k):return snapshots.get(z,{}).get(k) if z not in pending else None
    def proof(z,*keys):
        out=[]
        for k in keys:
            if k not in refs[z]:
                derived={'operating_margin':('operating_profit','revenue'),'fcf':('cfo','capex'),
                         'capex_ratio':('capex','revenue'),'available_cash':('cash','restricted_cash'),
                         'net_debt':('debt','cash','restricted_cash'),'interest_coverage':('operating_profit','interest'),
                         'roe':('net_income','equity'),'roa':('net_income','assets')}
                refs[z][k]=evidence_for(k,z) if k in METRICS else ids(*(evidence_for(m,z) for m in derived.get(k,())))
                if k in ('roe','roa') and z-1 in snapshots:
                    refs[z][k]=ids(refs[z][k],evidence_for(derived[k][1],z-1))
            out+=refs[z][k]
        return ids(out)
    def put(z,k,v,*sources):
        snapshots[z][k]=v;refs[z][k]=ids(*sources)
    def both(*keys):return ids(proof(y-1,*keys),proof(y,*keys))
    def val(k):return get(y,k)
    def prev(k):return get(y-1,k)
    def change(k):return diff(val(k),prev(k))
    def add(label,before,after,effects,unit='원',method='가감식 항등식',refs=()):
        b=bridge(label,before,after,effects,unit,method,refs)
        if b:bridges.append(b)
    def component(k,label,sign=1):
        d=change(k)
        return label,sign*d if d is not None else None,both(k)

    # Reuse the existing operating-profit bridge rather than recompute its logic.
    op=result['profit_bridge']
    if 'effects' in op:
        add('영업이익',op['previous'],op['current'],[(e['label'],e['amount'],e['evidence_ids']) for e in op['effects']],method=op['method'],refs=op['total_evidence_ids'])
    nature_by_year={}
    for z in years:
        if annual and not bank and z not in pending and z-1 not in pending:
            n=cost_nature(notes_by_year.get(z,[]),z,snapshots,evidence,dd.filing_terms(notes_by_year.get(z,[]),statements_by_year.get(z,[]),z))
            if n:nature_by_year[z]=n
    for z,n in nature_by_year.items():
        for zz,side in ((z-1,'previous'),(z,'current')):
            if get(zz,'pnl_da') is not None:continue
            da=nature_da(n,side)
            if da:
                put(zz,'pnl_da',da['value'],da['evidence_ids'])
    if annual and not bank:
        for z in years:
            if get(z,'pnl_da') is None and z not in pending:
                cells=[dd.combined_da(n,z,get(z,'revenue'),get(z,'operating_profit')) for n in notes_by_year.get(z,[])]
                cells=[c for c in cells if c]
                if cells and len({c['value'] for c in cells})==1:
                    entry=dd.register(evidence,'손익 반영 감가·무형상각비',cells[0])
                    put(z,'pnl_da',entry['value'],entry['evidence_ids'])
    cash_detail={r['year']:r['metrics'] for r in result.get('cash_details',[])}
    for z in years:
        if z in pending:continue
        for k in ('cip','cip_additions','cip_transfers'):
            if k in cash_detail.get(z,{}):
                e=cash_detail[z][k]
                put(z,k,e['value'],e['evidence_ids'])
    for z in years:
        v=snapshots[z]
        def calc(k,fn,keys):
            put(z,k,fn(*(get(z,k) for k in keys)),proof(z,*keys))
        if not bank:
            calc('gross',diff,('revenue','cogs'))
            calc('gross_margin',lambda a,b:ratio(a,b,100),('gross','revenue'))
            calc('sga_ratio',lambda a,b:ratio(a,b,100),('sga','revenue'))
            calc('cost_ratio',lambda a,b:ratio(a,b,100),('cogs','revenue'))
            calc('performance_ebitda',lambda a,b:a+b if valid(a,b) else None,('operating_profit','pnl_da'))
            calc('performance_ebitda_margin',lambda a,b:ratio(a,b,100),('performance_ebitda','revenue'))
            calc('da_ratio',lambda a,b:ratio(a,b,100),('pnl_da','revenue'))
            # Existing CF D&A is not silently promoted to P&L D&A.
            for k,den in [('capex_ocf','cfo'),('capex_ebitda','performance_ebitda'),('capex_da','pnl_da')]:
                calc(k,ratio,('capex',den))
            calc('ocf_capex_coverage',ratio,('cfo','capex'))
            calc('ocf_ebitda',ratio,('cfo','performance_ebitda'))
            calc('net_debt_ebitda_verified',ratio,('net_debt','performance_ebitda'))
            calc('debt_ocf',ratio,('debt','cfo'))
            calc('debt_assets',lambda a,b:ratio(a,b,100),('debt','assets'))
            calc('cash_conversion',ratio,('cfo','net_income'))
            calc('gross_margin',lambda a,b:ratio(a,b,100),('gross','revenue'))
            for key in ('revenue','cogs','sga','operating_profit','gross','capex','ppe'):
                a,b=get(z,key),get(z-1,key)
                put(z,key+'_growth',ratio(diff(a,b),b,100),proof(z,key),proof(z-1,key))
            calc('net_income_after_tax_check',lambda a,b:a-b if valid(a,b) else None,('pretax','tax'))

        if annual or period=='ttm':
            for key,base in [('avg_assets','assets'),('avg_equity','equity'),('avg_ppe','ppe')]:
                put(z,key,avg(get(z,base),get(z-1,base)),proof(z,base),proof(z-1,base))
            calc('leverage',ratio,('avg_assets','avg_equity'))
            calc('asset_turnover_perf',ratio,('revenue','avg_assets'))
            calc('full_net_margin',ratio,('net_income','revenue'))
            if not bank:
                calc('ppe_turnover',ratio,('revenue','avg_ppe'))
                calc('gpa',lambda a,b:ratio(a,b,100),('gross','avg_assets'))
                calc('ebitda_assets',lambda a,b:ratio(a,b,100),('performance_ebitda','avg_assets'))
                calc('op_assets',lambda a,b:ratio(a,b,100),('operating_profit','avg_assets'))
                # Financing-side IC proxy: equity + verified debt – unrestricted cash.
                # All cash removed, not an estimate of excess cash; keep goodwill and leases per debt definition.
                opening=[get(z-1,k) for k in ('equity','debt','cash')]
                closing=[get(z,k) for k in ('equity','debt','cash')]
                ic=avg(opening[0]+opening[1]-opening[2],closing[0]+closing[1]-closing[2]) if valid(*opening,*closing) else None
                put(z,'invested_capital_proxy',ic,proof(z,'equity','debt','cash'),proof(z-1,'equity','debt','cash'))
                calc('effective_tax',ratio,('tax','pretax'))
                tax=get(z,'effective_tax');opv=get(z,'operating_profit')
                put(z,'nopat',opv*(1-tax) if valid(tax,opv) and 0<=tax<=1 else None,proof(z,'operating_profit','tax','pretax'))
                calc('roic_proxy',lambda a,b:ratio(a,b,100),('nopat','invested_capital_proxy'))
                calc('nopat_margin',ratio,('nopat','revenue'))
                calc('ic_turnover',ratio,('revenue','invested_capital_proxy'))
    if annual and not bank:
        for z in years:
            for k in (1,3,5):
                a,b=get(z,'nopat'),get(z-k,'nopat');ca,cb=get(z,'invested_capital_proxy'),get(z-k,'invested_capital_proxy')
                delta=diff(ca,cb)
                value=ratio(diff(a,b),delta,100) if valid(delta,cb) and delta>max(1,abs(cb)*1e-6) else None
                put(z,f'incremental_roic_{k}',value,proof(z,'nopat','invested_capital_proxy'),proof(z-k,'nopat','invested_capital_proxy') if z-k in refs else [])
        for k in ('capex','fcf'):
            cumulative=0;complete=True;inputs=[]
            for z in years:
                v=get(z,k)
                complete=complete and valid(v)
                if complete:cumulative+=v;inputs+=proof(z,k)
                put(z,'cum_'+k,cumulative if complete else None,inputs if complete else [])
    if not bank:
        # Other income and separately presented operating expenses are used only
        # if the complete identity holds at both dates, preventing inclusion of
        # R&D already contained in SG&A, or signed disposal/non-operating items.
        adjustments={'pl_rd':('별도 표시 연구개발비',-1),'pl_logistics':('별도 표시 물류비',-1),
                     'pl_other_income':('기타영업수익',1),'pl_other_cost':('기타영업비용',-1)}
        extra_keys=[k for k in adjustments if valid(prev(k),val(k))]
        def full_identity(z):
            base=[get(z,k) for k in ('revenue','cogs','sga','operating_profit')]
            if not valid(*base):return False
            r,c,s,o=base
            return math.isclose(r-c-s+sum(adjustments[k][1]*get(z,k) for k in extra_keys),o,rel_tol=0,abs_tol=1)
        proven_adjustments=extra_keys if extra_keys and full_identity(y-1) and full_identity(y) else []
        if proven_adjustments and op.get('method')!='손익계산서 항목별 분해':
            bridges[:]=[b for b in bridges if b['label']!='영업이익']
            add('영업이익',prev('operating_profit'),val('operating_profit'),[component('revenue','매출'),component('cogs','매출원가',-1),component('sga','판관비',-1)]+[component(k,*adjustments[k]) for k in proven_adjustments],method='직접 확인된 추가 영업손익 포함 · 두 기간 항등식 일치',refs=both('operating_profit'))
        add('매출총이익',prev('gross'),val('gross'),[component('revenue','매출'),component('cogs','매출원가',-1)],refs=both('gross'))
        add('영업이익률',prev('operating_margin'),val('operating_margin'),[component('cost_ratio','매출원가율',-1),component('sga_ratio','판관비율',-1)]+[(adjustments[k][0]+'율',diff(ratio(val(k),val('revenue'),100*adjustments[k][1]),ratio(prev(k),prev('revenue'),100*adjustments[k][1])),both(k,'revenue')) for k in proven_adjustments if valid(prev(k),val(k))],'%p','1 − 매출원가율 − 판관비율 (차이는 잔차)',both('revenue','operating_profit'))
        n=nature_by_year.get(y)
        if n:
            add('영업이익 · 성격별 비용',prev('operating_profit'),val('operating_profit'),[component('revenue','매출')]+[(r['label'],r['previous']-r['current'],r['evidence_ids']) for r in n['rows']],method=n['method']+' · 위 손익 분해와 별도 관점',refs=ids(n['evidence_ids'],both('operating_profit','revenue')))
        elif annual:gaps.append('두 기간의 손익계산서와 합계가 일치하는 성격별 비용 표 미확인 · 개별 원가 기여도 미산출.')
        add('영업이익 · EBITDA/상각',prev('operating_profit'),val('operating_profit'),[component('performance_ebitda','EBITDA'),component('pnl_da','감가·무형상각',-1)] if valid(prev('performance_ebitda'),val('performance_ebitda')) else [],method='영업이익 = 손익 반영 EBITDA − 상각',refs=both('operating_profit'))
        add('EBITDA',prev('performance_ebitda'),val('performance_ebitda'),[component('operating_profit','영업이익'),component('pnl_da','손익 반영 상각')],refs=both('performance_ebitda'))
        add('당기순이익',prev('net_income'),val('net_income'),[component('operating_profit','영업이익'),('영업외손익',diff(diff(val('pretax'),val('operating_profit')),diff(prev('pretax'),prev('operating_profit'))),both('pretax','operating_profit')),component('tax','법인세비용',-1)],method='영업이익 + 영업외손익 − 법인세 (불명확한 분류는 잔차)',refs=both('net_income'))
        add('FCF',prev('fcf'),val('fcf'),[component('cfo','영업현금흐름'),component('capex','현금 CAPEX',-1)],refs=both('cfo','capex'))
        for k,label,prefix in [('cff','재무활동현금흐름','cff:'),('cfi','투자활동현금흐름','cfi:')]:
            shared=extras[y].keys()&extras[y-1].keys()
            add(label,prev(k),val(k),[component(key,key.split(':',1)[1]) for key in sorted(shared) if key.startswith(prefix)],method='양 기간 공시 현금흐름 항목 · 미확인 및 다른 항목은 잔차',refs=both(k))
        # Net debt uses verified unrestricted cash, not gross cash.
        add('순차입금',prev('net_debt'),val('net_debt'),[component('debt','총이자부부채'),('사용가능현금',-change('available_cash') if change('available_cash') is not None else None,both('cash','restricted_cash'))],refs=both('debt','cash','restricted_cash'))
        cash={r['year']:r['metrics'] for r in result.get('cash_details',[])}
        a,b=cash.get(y-1,{}),cash.get(y,{})
        # Only actual signed cash-flow adjustments, never balance differences.
        wc=[('영업자산·부채 현금효과',diff(b.get('wc_total',{}).get('value'),a.get('wc_total',{}).get('value')),ids(a.get('wc_total',{}).get('evidence_ids',[]),b.get('wc_total',{}).get('evidence_ids',[])))]
        add('영업현금흐름',prev('cfo'),val('cfo'),[component('net_income','당기순이익'),*wc],method='순이익 및 확인된 운전자본 현금효과 · 기타 조정은 잔차',refs=both('cfo'))
        for label,keys,names in [('평균자산 GP/A',('gross_margin','asset_turnover_perf'),('매출총이익률','총자산회전율')),('ROIC (투하자본 대용)',('nopat_margin','ic_turnover'),('NOPAT Margin','투하자본회전율')),('ROA',('full_net_margin','asset_turnover_perf'),('순이익률','총자산회전율'))]:
            old=[prev(k) for k in keys];now=[val(k) for k in keys]
            if label.startswith('평균자산'):
                old[0]=old[0]/100 if old[0] is not None else None;now[0]=now[0]/100 if now[0] is not None else None
            b=product_bridge(label,names,old,now,[both(k) for k in keys])
            if b:bridges.append(b)
    if annual or period=='ttm':
        keys=('full_net_margin','asset_turnover_perf','leverage')
        b=product_bridge('ROE · 3단계 듀퐁',('순이익률','총자산회전율','재무레버리지'),[prev(k) for k in keys],[val(k) for k in keys],[both(k) for k in keys])
        if b:bridges.append(b)
        if not bank:
            def factors(z):
                n,p,o,r=(get(z,k) for k in ('net_income','pretax','operating_profit','revenue'))
                # Negative/zero pretax or EBIT makes burden coefficients misleading.
                return [ratio(n,p),ratio(p,o),ratio(o,r),get(z,'asset_turnover_perf'),get(z,'leverage')]
            b=product_bridge('ROE · 5단계 듀퐁',('세금부담','이자·영업외손익','영업이익률','총자산회전율','재무레버리지'),factors(y-1),factors(y),[both('net_income','pretax'),both('pretax','operating_profit'),both('operating_profit','revenue'),both('asset_turnover_perf'),both('leverage')])
            if b:bridges.append(b)
    business_tables=[n for n in business_by_year.get(y,[]) if n.get('tables')]
    terms=dd.filing_terms(business_tables,statements_by_year.get(y,[]),y) if annual and not bank else {}
    if annual and not bank and valid(prev('revenue'),val('revenue')):
        pvm_result=sales_pvm(business_tables,y,{y-1:prev('revenue'),y:val('revenue')},evidence,terms)
        if pvm_result:bridges.append(pvm_result)
    price_series=[{'year':z,'rows':price_changes(business_by_year.get(z,[]),z,evidence)} for z in years if annual and not bank and z not in pending]
    prices=next((r['rows'] for r in price_series if r['year']==y),[])
    levels=price_levels(business_tables,y,evidence,terms) if annual and not bank else []
    production_changes=[]
    if annual and not bank:
        def comparable_production(z):
            rows=next((r['production'] for r in result.get('operations',[]) if r['year']==z),[])
            groups=defaultdict(list)
            for r in rows:
                if r.get('status') not in ('검산 일치','공시','공시량으로 산출') or not valid(r.get('value')):continue
                if r.get('report_scope') not in ('CFS','OFS'):continue
                key=tuple(r.get(k,'') for k in ('branch','product','site','item_kind','metric','unit','basis','report_scope'))
                groups[key].append(r)
            return {k:rs[0] for k,rs in groups.items() if len(rs)==1}
        a,b=comparable_production(y-1),comparable_production(y)
        for k in sorted(a.keys()&b.keys()):
            production_changes.append({'label':' · '.join(dict.fromkeys(x for x in k[:3] if x)),'metric':k[4],'unit':k[5],'basis':k[6],'scope':k[7],'identity':list(k[:4]),
                                       'previous':a[k]['value'],'current':b[k]['value'],'change':b[k]['value']-a[k]['value'],
                                       'evidence_ids':ids(a[k]['evidence_ids'],b[k]['evidence_ids'])})

    if not bank and not prices:gaps.append('동일 사업부문 판가·원재료 가격 대응 관계 미확인. 가격 전가율 및 시차를 추정하지 않습니다.')
    if not bank and not valid(val('performance_ebitda'),prev('performance_ebitda')):
        gaps.append('손익 반영 감가·무형상각비 비교 미확인. 현금흐름표 상각비를 확정 EBITDA로 사용하지 않습니다.')
    if not bank:gaps.extend(['ROIC 대용: 평균(자본 + 확정 이자부부채 − 전체 현금성자산), 영업용·초과현금 분리가 필요합니다. 영업권은 차감하지 않습니다.','실제 판매량·단가·원가 투입량, 산업 노출도 및 시장 가정 미확보 시 PVM·인과·WACC·EVA 미산출.'])
    hypotheses=[]
    def hypothesis(title,status,reason,keys,extra=(),next_step='관련 주석 및 원문 확인'):
        hypotheses.append(dict(title=title,status=status,reason=reason,evidence_ids=ids(both(*keys),extra),next_step=next_step))
    if not bank:
        da=change('pnl_da');eb=change('performance_ebitda');opd=change('operating_profit')
        if valid(da,eb,opd) and opd<0:
            hypothesis('감가·무형상각 부담 증가','부분 확인' if da>0 else '반증',
                       ('상각 증가분만큼 영업이익에 불리하게 작용했습니다. EBITDA도 감소하여 상각만으로 감소를 설명할 수 없습니다.' if da>0 and eb<0 else '상각비 증감과 EBITDA 증감을 함께 대조했습니다.'),
                       ('pnl_da','performance_ebitda','operating_profit'),next_step='신규 설비 가동일 및 유형자산 변동표 확인')
        else:hypothesis('감가·무형상각 부담 증가','근거 부족','손익 반영 상각비의 동일 범위 비교 또는 영업이익 하락이 확인되지 않았습니다.',('operating_profit','pnl_da'))
        if valid(change('gross_margin'),change('cost_ratio')) and change('gross_margin')<0:
            hypothesis('제조·판매 단계 원가 부담','부분 확인','매출원가율이 상승했습니다.',('revenue','cogs','gross_margin'),next_step='성격별 비용 및 제품별 투입량 대조')
        cap=change('capex');turn=change('asset_turnover_perf')
        if valid(cap,turn) and cap>0 and turn<0:
            hypothesis('투자 회수 지연 가능성','부분 확인','CAPEX가 늘고 평균자산회전율이 하락했습니다.',('capex','asset_turnover_perf','ppe'),next_step='건설중인자산 → 본계정 대체 → 가동률 → 매출 확인')
        else:hypothesis('투자 회수 지연 가능성','근거 부족','투자 확대와 자산회전율 하락의 조합이 확인되지 않았습니다.',('capex','asset_turnover_perf'))
        negative=[r for r in prices if r['spread'] is not None and r['spread']<0 and r['input']['value']>0]
        hypothesis('원재료 가격 전가 지연','부분 확인' if negative else '근거 부족',
                   '일부 부문의 원재료 상승률이 판가 상승률을 초과합니다. 실제 마진 기여나 시차는 입증되지 않았습니다.' if negative else '같은 부문의 대응 가격 및 시계열 부족 또는 역스프레드 미관찰.',('gross_margin',),ids(*(ids(r['sale']['evidence_ids'],r['input']['evidence_ids']) for r in negative)),next_step='실제 원재료 사용량·재고·판매량 및 시차 확인')
        fcf=val('fcf');debt=change('debt');cff=change('cff')
        if valid(fcf,debt,cff) and fcf<0 and debt>0:
            hypothesis('외부자금조달 의존 확대','부분 확인','FCF 부족과 이자부부채 증가가 동시에 확인됩니다. 특정 차입금의 투자 용도는 확인되지 않았습니다.',('fcf','cfo','capex','debt','cff'),next_step='신규 차입·상환·사채·증자 및 자금 용도 대조')
        else:hypothesis('외부자금조달 의존 확대','근거 부족','FCF 부족과 확정 차입금 증가를 함께 확인하지 못했습니다.',('cfo','capex','debt','cff'))
        for title,reason in [('설비 운영비 부담','전력·수선·운영 인건비의 설비별 분리와 수량 비교가 필요합니다.'),('전방산업 침체','동일 기간·제품별 산업 수요와 기업 실적의 대응 관계 필요.'),('산업 호황과 기업 고유 요인','산업 지표 및 비교기업 믹스·회계정책 비교 필요.')]:
            hypothesis(title,'근거 부족',reason,())
    if not bank and valid(prev('leverage'),val('leverage'),change('debt')) and prev('leverage')>0 and abs(val('leverage')/prev('leverage')-1)<=.05 and change('debt')>0:
        hypothesis('레버리지 유지에도 차입 부담 증가','확인','평균자산/평균자본 비율의 상대 변화가 5% 이내이지만 총이자부부채는 증가했습니다.',('leverage','debt','avg_assets','avg_equity'),next_step='이자비용·순차입금·현금흐름 및 만기 구조 확인')
    if not bank and valid(val('cogs_growth'),val('revenue_growth'),change('cost_ratio')) and val('cogs_growth')>val('revenue_growth') and change('cost_ratio')>0:
        hypothesis('비용 성장률과 비용률 괴리','확인','매출원가 증가율이 매출 증가율을 상회하여 매출원가율이 상승했습니다.',('cogs_growth','revenue_growth','cost_ratio'),next_step='제품 믹스·가격·수량·비용 주석 추가 검증')
    eq=change('equity');roe=change('roe')
    if valid(eq,roe) and eq>0 and roe<0:
        issue=extras[y].get('cff:유상증자')
        hypothesis('자기자본 확대와 ROE 희석','부분 확인','자기자본 증가와 ROE 하락이 동반됩니다.'+(' 유상증자 현금 유입 확인.' if issue and issue['value']>0 else ''),('equity','net_income','avg_equity'),issue['evidence_ids'] if issue else [],next_step='자본변동표의 이익잉여금·증자·배당·기타포괄손익 대조')
    metrics={'revenue':'매출','cogs':'매출원가','sga':'판관비','gross':'매출총이익','operating_profit':'영업이익','operating_margin':'영업이익률','cost_ratio':'매출원가율','sga_ratio':'판관비율','pnl_da':'손익 반영 상각','performance_ebitda':'EBITDA(손익 기준)','performance_ebitda_margin':'EBITDA Margin','da_ratio':'상각 부담률','capex':'현금 CAPEX','capex_ratio':'CAPEX/매출','capex_ocf':'CAPEX/OCF','capex_ebitda':'CAPEX/EBITDA','capex_da':'CAPEX/상각','ocf_capex_coverage':'OCF/CAPEX','cfo':'OCF','cfi':'투자현금흐름','cff':'재무현금흐름','fcf':'FCF','ppe':'유형자산','asset_turnover_perf':'총자산회전율','ppe_turnover':'유형자산회전율','gpa':'GP/A(평균)','op_assets':'영업이익/평균자산','ebitda_assets':'EBITDA/평균자산','roe':'ROE','roa':'ROA','nopat':'NOPAT(공시 유효세율 대용)','roic_proxy':'ROIC(대용)','invested_capital_proxy':'평균투하자본(대용)','ic_turnover':'투하자본회전율','leverage':'재무레버리지','debt':'총이자부부채','net_debt':'순차입금','net_debt_ebitda_verified':'순차입금/EBITDA','debt_ocf':'총차입금/OCF','interest_coverage':'이자보상배율','financial_cost':'금융비용','interest':'이자비용'}
    percent={'operating_margin','cost_ratio','sga_ratio','performance_ebitda_margin','da_ratio','capex_ratio','gpa','op_assets','ebitda_assets','roe','roa','roic_proxy'}
    times={'capex_ocf','capex_ebitda','capex_da','ocf_capex_coverage','asset_turnover_perf','ppe_turnover','ic_turnover','leverage','net_debt_ebitda_verified','debt_ocf','interest_coverage'}
    if not bank:
        metrics.update({'cip':'건설중인자산','cip_additions':'건설중인자산 취득','cip_transfers':'건설중인자산 대체','debt_assets':'차입금 의존도','cash_conversion':'OCF/순이익','cum_capex':'선택기간 누적 CAPEX','cum_fcf':'선택기간 누적 FCF',
                        **{k+'_growth':label+' 성장률' for k,label in [('revenue','매출'),('cogs','매출원가'),('sga','판관비'),('operating_profit','영업이익'),('gross','매출총이익'),('capex','CAPEX'),('ppe','유형자산')]},
                        **{f'incremental_roic_{k}':f'{k}개년 증분 ROIC(대용)' for k in (1,3,5)}})
        percent|={'debt_assets',*(k for k in metrics if k.endswith('_growth') or k.startswith('incremental_roic_'))}
        times.add('cash_conversion')
    series=[]
    for k,label in metrics.items():
        if bank and k not in ('revenue','operating_profit','roe','roa','leverage'):continue
        points=[dict(year=z,value=get(z,k),evidence_ids=proof(z,k) if get(z,k) is not None else []) for z in years]
        if not any(p['value'] is not None for p in points):continue
        series.append(dict(key=k,label=label,unit='%' if k in percent else '배' if k in times else '원',points=points))
    advanced={}
    if annual:
        # Optional extensions cannot invalidate the established accounting bridges.
        from . import performance_advanced as advanced_engine
        try:
            eq=advanced_engine.equity_bridge(statements_by_year.get(y,[]),y,prev('equity'),val('equity'),docs_map,evidence,both('equity'))
            if eq:bridges.append(eq)
            advanced['equity_status']='공시 총자본 열 대조' if eq else '총자본 열·기초/기말 일치 확인 필요'
            if not bank:
                advanced['price_context']=advanced_engine.price_context(price_series)
                advanced['investment_timeline']=advanced_engine.investment_timeline(years,get,proof,result.get('operations',[]),result.get('business_metrics',[]),result['scope'])
                advanced['wacc_inputs']=advanced_engine.wacc_inputs(get,proof,y)
                advanced['operating_costs']=advanced_engine.operating_cost_context(nature_by_year.get(y))
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError):
            advanced['status']='부분 검증 실패 · 기존 분석 유지'
    variance_history=[]
    if not bank:
        for z in years:
            if z in pending or z-1 in pending:continue
            # Explicitly withhold when discontinuing operations classification changes.
            calendar={r['year']:r for r in result.get('benchmark_series',[])}
            if z in calendar and z-1 in calendar and calendar[z].get('discontinued')!=calendar[z-1].get('discontinued'):continue
            ext=variance_extensions(get,proof,z,nature_by_year.get(z))
            if z==y:
                bridges.extend(ext)
                bridges.extend(production_variance(production_changes,result['scope']))
            # Compact, source-linked core margin history (not duplicated trees).
            if all(valid(get(zz,k)) and proof(zz,k) for zz in (z-1,z) for k in ('operating_profit','revenue','cost_ratio','sga_ratio','operating_margin')):
                a,b=get(z-1,'operating_margin'),get(z,'operating_margin')
                refs0=ids(proof(z-1,'revenue','operating_profit','cost_ratio','sga_ratio'),proof(z,'revenue','operating_profit','cost_ratio','sga_ratio'))
                h=bridge('영업이익률',a,b,[(label,get(z-1,k)-get(z,k),ids(proof(z-1,k),proof(z,k)),factor_input(get(z-1,k),get(z,k),'%')) for k,label in [('cost_ratio','매출원가율'),('sga_ratio','판관비율')]],'%p','1 − 매출원가율 − 판관비율 (기타 잔차)',refs0)
                if h:ext=[*ext,h]
            for b in ext:
                if b['label'] in ('영업이익률','매출원가','매출원가율','판관비','판관비율','매출총이익률','EBITDA Margin','순운전자본','순영업운전자본'):
                    variance_history.append({**b,'year':z})
    if annual and not bank:
        for group in result.get('business',[]):
            if group.get('key') not in ('segment','product','geography'):continue
            for entry in group.get('bridges',[]):
                if entry['year']!=y or not valid(prev('revenue'),val('revenue')) or not math.isclose(entry['change'],val('revenue')-prev('revenue'),rel_tol=1e-10,abs_tol=1):continue
                label={'segment':'부문별','product':'제품별','geography':'지역별'}[group['key']]
                es=[]
                for e in entry['effects']:
                    ev=[evidence.get(i,{}) for i in e['evidence_ids']]
                    # Effect was calculated from same-filing comparative columns.
                    meta={}
                    if len(ev)==2 and valid(ev[0].get('value'),ev[1].get('value')) and math.isclose(ev[1]['value']-ev[0]['value'],e['value'],rel_tol=1e-10,abs_tol=1):
                        meta=factor_input(ev[0]['value'],ev[1]['value'],'원')
                    es.append((e['name'],e['value'],e['evidence_ids'],meta))
                b=bridge('매출액 · '+label,prev('revenue'),val('revenue'),es,method='동일 공시 비교 열 · 전체 매출 변동 대조',refs=entry['evidence_ids'])
                if b:bridges.append(b|{'domain':'business'})
    for b in bridges:
        if b['label']=='매출 PVM':b['domain']='business'
        if b['label']=='영업이익 · 성격별 비용':
            rows=(nature_by_year.get(y) or {}).get('rows',[])
            for e in b['effects']:
                match=[r for r in rows if r['label']==e['label']]
                if len(match)==1:e.update(factor_input(match[0]['previous'],match[0]['current'],'원'))
        field_map={'매출 증감':'revenue','매출':'revenue','매출원가 증감 효과':'cogs','매출원가':'cogs','판매관리비 증감 효과':'sga','판관비':'sga','당기순이익':'net_income','영업이익':'operating_profit','EBITDA':'performance_ebitda','손익 반영 상각':'pnl_da','영업현금흐름':'cfo','현금 CAPEX':'capex'}
        if b['unit']=='원':
            for e in b['effects']:
                k=field_map.get(e['label'])
                if k and not e.get('input'):e.update(factor_input(prev(k),val(k),'원'))
        if b['label']=='영업이익률':
            for e in b['effects']:
                k={'매출원가율':'cost_ratio','판관비율':'sga_ratio'}.get(e['label'])
                if k:e.update(factor_input(prev(k),val(k),'%'))
    connect_variance_tree(bridges)
    for entry in evidence.values():
        doc=docs_map.get(entry.get('document_id'))
        if doc:
            entry.setdefault('published_at',doc.get('published_at'))
            entry.setdefault('scope',doc.get('scope',result['scope']))
    return dict(version=VERSION,status='available' if bridges else 'unverified',bank=bank,annual=annual,bridges=bridges,series=series,prices=prices,hypotheses=hypotheses,gaps=gaps,
                variance_history=variance_history,advanced=advanced,cost_nature=nature_by_year.get(y),price_series=price_series,price_levels=levels,production_changes=production_changes,classification='회계적 산출 · 가설과 구분',as_of=result['as_of'],scope=result['scope'])


def wacc_eva(nopat,capital,risk_free,beta,market_premium,cost_debt,tax,equity_market,debt_value):
    """Explicitly supplied assumptions; rates are decimal fractions."""
    if not valid(nopat,capital,risk_free,beta,market_premium,cost_debt,tax,equity_market,debt_value) or capital<=0 or not 0<=tax<=1 or min(equity_market,debt_value)<0 or equity_market+debt_value<=0:return None
    ke=risk_free+beta*market_premium
    wacc=(ke*equity_market+cost_debt*(1-tax)*debt_value)/(equity_market+debt_value)
    return dict(wacc=wacc,eva=nopat-wacc*capital,classification='사용자 가정 기반 추정')
