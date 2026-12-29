"""Evidence-gated extensions. Descriptive associations are not causal proof."""
import math
import re
from collections import defaultdict
from statistics import median, mean
from . import disclosure_detail as dd
from .performance import valid, ratio, diff, ids, normalize, statement_cell, bridge

# Only entire-equity dimensions. Parent equity, retained earnings, and equity
# components of the same SCE row must never be added to total equity.
EQUITY_DIMENSIONS={'자본','자본합계','자본총계','총자본','total equity','equity'}
OPENING={'기초자본','기초자본합계','기초자본총계','기초','기초잔액','기초자본잔액','기초자본금액'}
CLOSING={'기말자본','기말자본합계','기말자본총계','기말','기말잔액','기말자본잔액','기말자본금액'}
MOVEMENTS={
 '당기순이익':'당기순이익','당기순손익':'당기순이익','당기순이익(손실)':'당기순이익','당기순손실':'당기순이익',
 '기타포괄손익':'기타포괄손익','기타포괄손익합계':'기타포괄손익',
 '총포괄손익':'총포괄손익','총포괄이익':'총포괄손익','당기총포괄손익':'총포괄손익','당기총포괄이익':'총포괄손익','당기총포괄손실':'총포괄손익',
 '배당':'배당','배당금':'배당','배당금의지급':'배당','연차배당':'배당','배당금지급':'배당',
 '유상증자':'유상증자','신주발행':'신주발행','자기주식의취득':'자기주식 취득','자기주식취득':'자기주식 취득',
 '자기주식의처분':'자기주식 처분','자기주식처분':'자기주식 처분','자기주식의소각':'자기주식 소각',
 '비지배지분의변동':'비지배지분 변동','비지배지분변동':'비지배지분 변동','비지배주주의납입자본금':'비지배주주 납입자본금','비지배지분의유상증자':'비지배주주 납입자본금',
 '연결범위의변동':'연결범위 변동','연결범위변동':'연결범위 변동',
 '전환사채의전환':'전환사채 전환','전환사채전환':'전환사채 전환',
 '주식기준보상':'주식기준보상','주식매수선택권':'주식매수선택권',
 '회계정책변경효과':'회계정책 변경','오류수정':'오류 수정',
}
ACCOUNT_MOVEMENTS={'ifrs-full_ProfitLoss':'당기순이익','ifrs-full_OtherComprehensiveIncome':'기타포괄손익',
                   'ifrs-full_ComprehensiveIncome':'총포괄손익'}


def total_equity_dimension(detail):
    # Empty dimensions and arbitrary combined members are intentionally rejected.
    members=[re.sub(r'\s*\[member\]\s*','',x,flags=re.I).strip().casefold() for x in str(detail).split('|')]
    return bool(members) and all(x in EQUITY_DIMENSIONS for x in members)


def equity_bridge(rows,year,opening,closing,docs,evidence,refs=()):
    if not valid(opening,closing):return None
    candidates=defaultdict(lambda:defaultdict(list))
    for row in rows:
        if row.get('sj_div')!='SCE' or not total_equity_dimension(row.get('account_detail','')):continue
        name=normalize(row.get('account_nm',''))
        name=re.sub(r'^20\d{2}[./-]\d{1,2}[./-]\d{1,2}\((기초자본|기말자본)\)$',r'\1',name)
        name=re.sub(r'\((?:주석?|Note)[^)]*\)$','',name,flags=re.I)
        category=('opening' if name in OPENING else 'closing' if name in CLOSING else
                  MOVEMENTS.get(name) or ACCOUNT_MOVEMENTS.get(row.get('account_id')))
        if not category:continue
        cell=statement_cell(row,year,docs)
        if cell:
            candidates[(cell['receipt'],cell['document_id'])][category].append(cell)
    if len(candidates)!=1:return None
    categories=next(iter(candidates.values()))
    one={k:rs[0] for k,rs in categories.items() if len({r['value'] for r in rs})==1}
    if not all(k in one for k in ('opening','closing')):return None
    if not dd.close_amount(one['opening']['value'],opening,[one['opening']]) or not dd.close_amount(one['closing']['value'],closing,[one['closing']]):return None
    # Comprehensive income is a parent of the two disjoint earnings rows.
    derived_oci=None
    if '총포괄손익' in one:
        if '당기순이익' in one and '기타포괄손익' in one and dd.close_amount(one['당기순이익']['value']+one['기타포괄손익']['value'],one['총포괄손익']['value'],[one[k] for k in ('당기순이익','기타포괄손익','총포괄손익')]):
            one.pop('총포괄손익')
        elif '당기순이익' in one and '기타포괄손익' not in one:
            total=one.pop('총포괄손익')
            derived_oci=('기타포괄손익 (총포괄손익−순이익)',total['value']-one['당기순이익']['value'],
                         ids(dd.register(evidence,'총포괄손익',total)['evidence_ids'],dd.register(evidence,'당기순이익',one['당기순이익'])['evidence_ids']))
        else:
            one.pop('당기순이익',None);one.pop('기타포괄손익',None)
    if '신주발행' in one and '유상증자' in one:
        # Both may describe the same movement. Withhold rather than double count.
        one.pop('신주발행');one.pop('유상증자')
    # Signed changes must be shown on the statement, not inferred from the name.
    for k in ('배당','자기주식 취득'):
        if k in one and one[k]['value']>0:one.pop(k)
    refs=ids(refs,*(dd.register(evidence,k,one[k])['evidence_ids'] for k in ('opening','closing')))
    effects=[]
    for k,cell in one.items():
        if k in ('opening','closing'):continue
        effects.append((k,cell['value'],dd.register(evidence,k,cell)['evidence_ids']))
    if derived_oci:effects.append(derived_oci)
    b=bridge('자기자본 변동',opening,closing,effects,method='동일 자본변동표 총자본 열 · 기초/기말 재무상태표 대조',refs=refs)
    if b:
        b['classification']='공시 자본변동 항목 및 미설명 잔차'
        b['coverage_complete']=abs(b['residual'])<=1
    return b


def price_context(series):
    """Matched *reported branch* changes, not product-input causal pairs."""
    groups=defaultdict(list)
    for period in series:
        for row in period['rows']:
            sale,inp=row.get('sale',{}),row.get('input',{})
            if not valid(sale.get('value'),inp.get('value')) or sale.get('receipt')!=inp.get('receipt'):continue
            if not sale.get('receipt'):continue
            groups[row['branch']].append(dict(year=period['year'],sale=sale['value'],input=inp['value'],
                approximate=bool(sale.get('approximate') or inp.get('approximate')),relative_ratio=ratio(sale['value'],inp['value'],100) if inp['value']>0 and not(sale.get('approximate') or inp.get('approximate')) else None,
                spread=sale['value']-inp['value'],evidence_ids=ids(sale['evidence_ids'],inp['evidence_ids'])))
    return [dict(branch=k,points=sorted(v,key=lambda x:x['year']),classification='공시 사업부문 가격 변화 비교',lag_association=lag_association(v),
                 limitation='부문 내 제품·원재료의 직접 투입 관계 및 수량·원가 구성 미확인. 가격변동률 비와 시차 상관은 실제 전가율이나 이익 기여율이 아님.') for k,v in groups.items()]


def lag_association(points):
    """Exploratory Pearson correlation at 0/1/2-year lags only with 8
    complete exact observations PER lag. No selection of a winning lag."""
    byyear={p['year']:p for p in points if not p['approximate']}
    out=[]
    for lag in (0,1,2):
        years=sorted(y for y in byyear if y-lag in byyear)
        if len(years)<8 or years!=list(range(years[0],years[-1]+1)):continue
        a=[byyear[y-lag]['input'] for y in years];b=[byyear[y]['sale'] for y in years]
        va=sum((x-mean(a))**2 for x in a);vb=sum((x-mean(b))**2 for x in b)
        if min(va,vb)<=1e-9:continue
        r=sum((x-mean(a))*(y-mean(b)) for x,y in zip(a,b))/math.sqrt(va*vb)
        out.append({'lag_years':lag,'n':len(years),'correlation':max(-1,min(1,r)),'evidence_ids':ids(*(byyear[y-lag]['evidence_ids']+byyear[y]['evidence_ids'] for y in years))})
    return out


def investment_timeline(years,get,proof,operations,business,scope):
    """Year-level observed events, with project-specific labels and no assumed lag."""
    result=[]
    for year in years:
        metrics={}
        for key in ('capex','cip','cip_additions','cip_transfers','ppe','pnl_da','ppe_turnover','cfo','revenue','roic_proxy','fcf'):
            value=get(year,key);refs=proof(year,key) if valid(value) else []
            if not refs:continue
            prior=get(year-1,key)
            metrics[key]=dict(value=value,change=diff(value,prior),evidence_ids=ids(refs,proof(year-1,key) if valid(prior) else []))
        ops=next((r.get('production',[]) for r in operations if r['year']==year),[])
        verified=[r for r in ops if r.get('report_scope')==scope and r.get('status') in ('공시','공시량으로 산출','검산 일치') and valid(r.get('value')) and r.get('evidence_ids')]
        projects=[p for p in next((r.get('projects',[]) for r in business if r['year']==year),[]) if p.get('metric')=='investment' and p.get('evidence_ids')]
        if metrics or verified or projects:
            result.append({'year':year,'metrics':metrics,'production':verified,'projects':projects})
    return result


def segment_exposure(analysis, labels, year):
    """Exact matched declared product/segment labels from a reconciled, joined
    same-filing external-revenue table. Never sum overlapping classifications."""
    for group in analysis.get('business',[]):
        if group.get('key') not in ('segment','product'):continue
        prev=next((r for r in group['years'] if r['year']==year-1),{})
        cur=next((r for r in group['years'] if r['year']==year),{})
        if not cur.get('joined') or prev.get('basis')!=cur.get('basis'):continue
        old={x['name']:x for x in prev.get('rows',[])}
        rows=[]
        for x in cur.get('rows',[]):
            if x['name'] not in labels or x['name'] not in old or x.get('share') is None:continue
            b=x['revenue'];a=old[x['name']]['revenue']
            g=ratio(diff(b.get('value'),a.get('value')),a.get('value'),100)
            if g is not None and b.get('evidence_ids') and a.get('evidence_ids'):
                rows.append({'label':x['name'],'share':x['share'],'growth':g,'classification':group['key'],
                             'evidence_ids':ids(b['evidence_ids'],a['evidence_ids'],cur.get('total',{}).get('evidence_ids',[]))})
        if rows:return rows
    return []


def industry_cross(industry,analysis):
    """Calendar-year index averages; historical vintage is expressly not claimed."""
    if analysis.get('period')!='annual' or analysis.get('quarter')!=4:return []
    # Current revised KOSIS figures are not point-in-time evidence.
    series={r['year']:r for r in analysis.get('benchmark_series',[]) if not r.get('revision_pending')}
    out=[]
    for dataset in industry.get('data',[]):
        for item in dataset.get('series',[]):
            if not re.search(r'생산\s*지수|출하\s*지수',item.get('item_name') or ''):continue
            buckets=defaultdict(list)
            for r in item.get('rows',[]):
                if re.fullmatch(r'\d{4}(?:0[1-9]|1[0-2])',r.get('month','')) and valid(r.get('value')) and r['value']>0:
                    buckets[r['month']].append(r['value'])
            avgs={}
            for y in series:
                months=[buckets.get(f'{y}{m:02}',[]) for m in range(1,13)]
                if all(len(x)==1 for x in months):avgs[y]=mean(x[0] for x in months)
            for y in sorted(avgs):
                if y-1 not in avgs or y-1 not in series:continue
                a,b=series[y-1],series[y]
                if a.get('discontinued')!=b.get('discontinued'):continue
                ma,mb=a['metrics'],b['metrics']
                r0,r1=ma.get('revenue',{}),mb.get('revenue',{})
                m0,m1=ma.get('operating_margin',{}),mb.get('operating_margin',{})
                growth=ratio(diff(r1.get('value'),r0.get('value')),r0.get('value'),100)
                if growth is None or not r0.get('evidence_ids') or not r1.get('evidence_ids'):continue
                index_growth=(avgs[y]/avgs[y-1]-1)*100
                # Company's reporting year must be calendar-aligned, not inferred by year label alone.
                if not (a.get('calendar_verified') and b.get('calendar_verified')):continue
                margin=diff(m1.get('value'),m0.get('value')) if m0.get('evidence_ids') and m1.get('evidence_ids') else None
                exposure=segment_exposure(analysis,dataset.get('match',{}).get('business',[]),y)
                out.append(dict(year=y,exposure=exposure,sector=dataset.get('match',{}).get('sector',''),relation=dataset.get('match',{}).get('relation',''),
                    series=item['name'],item_code=item.get('item_code'),org=dataset.get('org'),table=dataset.get('table'),
                    industry_growth=index_growth,revenue_growth=growth,margin_change=margin,growth_gap=growth-index_growth,
                    evidence_ids=ids(r0['evidence_ids'],r1['evidence_ids'],m0.get('evidence_ids',[]),m1.get('evidence_ids',[]),*(r['evidence_ids'] for r in exposure)),
                    limitation='KOSIS 최신 개정 월 지수 평균의 전년비와 기업 명목 매출 전년비 비교. 산업 노출도·가격·수량·외화 및 시차 차이 때문에 원인 귀속이나 과거 시점 예측에는 사용 불가.'))
    return out


def wacc_inputs(get,proof,year):
    """Partial automatic inputs with no assumed market risk premium."""
    out={}
    for key,name,scale in [('debt','debt',1e-8),('effective_tax','tax',100)]:
        v=get(year,key)
        if valid(v) and v>=0 and proof(year,key) and (name!='tax' or v<=1):
            out[name]={'value':v*scale,'evidence_ids':proof(year,key)}
    d0,d1,interest=get(year-1,'debt'),get(year,'debt'),get(year,'interest')
    d=(d0+d1)/2 if valid(d0,d1) and min(d0,d1)>0 else None
    rate=ratio(interest,d,100)
    if rate is not None and rate>=0:
        refs=ids(proof(year,'interest','debt'),proof(year-1,'debt'))
        if refs:out['debtRate']={'value':rate,'evidence_ids':refs}
    return out


def operating_cost_context(nature):
    if not nature:return []
    # Cost behavior is only identified when the filing labels it explicitly.
    names={'전력비','동력비','수도광열비','수선비','유지보수비','종업원 급여','외주가공비','감가·무형상각','감가상각','무형자산상각'}
    return [{**r,'change':r['current']-r['previous'],
             'classification':'명시된 고정비' if re.fullmatch(r'고정(?:제조간접비|비)',r['raw_label']) else '비용 성격 확인 · 고정/변동 미확인'}
            for r in nature['rows'] if r['label'] in names or re.fullmatch(r'고정(?:제조간접비|비)',r['raw_label'])]
