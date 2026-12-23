"""Point-in-time, evidence-gated debt stress tests. Amounts are KRW.

A scenario quantifies exposure, not the probability of a contractual trigger.
No subsidiary cash, unknown credit line, or uncommitted funding is assumed.
"""
import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

HORIZONS=(30,90,180,365)
THRESHOLDS={'coverage_warning_pct':100,'coverage_critical_pct':25,'near_term_days':90}
LABELS={'rehabilitation':'회생절차 신청','default':'원리금 미지급','bankruptcy':'파산 신청',
        'covenant':'재무약정 위반','payment_stop':'지급정지·지급불능','security':'담보·보증 의무 위반',
        'cross_default':'교차 채무불이행','cross_acceleration':'교차 기한이익 상실','other':'기타 기한이익 상실'}
PATTERNS={
 'rehabilitation':r'회생절차.{0,25}(?:신청|개시)|회생.{0,12}신청',
 'bankruptcy':r'파산.{0,25}(?:신청|선고)',
 'default':r'(?:원금|원리금|이자).{0,30}(?:미지급|지급하지|상환하지|연체)',
 'covenant':r'(?:재무약정|재무비율|부채비율|이자보상배율).{0,40}(?:위반|미달|초과|불이행)',
 'payment_stop':r'지급정지|지급불능',
 'security':r'(?:담보|지급보증).{0,35}(?:위반|불이행)',
 'cross_acceleration':r'(?:다른|타|기타).{0,15}(?:채무|차입금|사채).{0,50}기한.{0,5}이익.{0,5}상실',
 'cross_default':r'(?:다른|타|기타).{0,15}(?:채무|차입금|사채).{0,50}(?:불이행|미지급|연체)',
}
MONEY=re.compile(r'([\d,]+(?:\.\d+)?)\s*(억원|백만원|천원|원)')
def clause_candidates(raw):
    """Exact excerpts near EOD language. Ambiguous scope/activation stays unknown.

    Only explicit automatic clauses can be used for automatic EOD scenarios.
    Cross clauses are evidence candidates unless a named round and threshold
    are both unambiguously written in the same clause.
    """
    clauses=[]
    for m in re.finditer(r'기한\s*(?:의\s*)?이익\s*(?:의\s*)?상실|기한\s*(?:의\s*)?이익을\s*상실',raw):
        # Bound to a short local clause; avoid importing other sections.
        lo=max(0,m.start()-220);hi=min(len(raw),m.end()+260)
        snippet=raw[lo:hi].strip()
        automatic=bool(re.search(r'당연히|당연\s*기한|별도.{0,12}(?:통지|최고|청구).{0,12}(?:없이|불요)|자동으로',snippet))
        notice=bool(re.search(r'(?:청구|통지|최고).{0,15}(?:의하여|에\s*따라|하는\s*경우|있을\s*때)',snippet))
        mode='자동' if automatic and not notice else '청구·통지' if notice and not automatic else '미확인'
        if re.search(r'정정\s*전|삭제\s*예정|변경\s*예정',snippet):mode='미확인'
        kinds=[k for k,p in PATTERNS.items() if re.search(p,snippet)] or ['other']
        # Broad excerpt can span clauses; don't infer one activation mode applies to multiple events.
        if len(kinds)>1:mode='미확인'
        for k in kinds:
            thresholds=[]
            for a,u in MONEY.findall(snippet):
                thresholds.append(int(Decimal(a.replace(',',''))*{'원':1,'천원':1000,'백만원':1000000,'억원':100000000}[u]))
            named=re.findall(r'제\s*(\d{1,4})\s*회\s*(전환사채|교환사채|신주인수권부사채)',snippet)
            grace=re.findall(r'(\d+)\s*(?:영업)?일\s*(?:이내|간).{0,20}(?:치유|해소|시정)',snippet)
            edge=None
            if k.startswith('cross_') and len(named)==1 and len(set(thresholds))==1 and re.search(r'이상|초과',snippet) and re.search(r'(?:다른|타|기타).{0,10}제\s*\d{1,4}\s*회\s*(?:전환사채|교환사채|신주인수권부사채)',snippet):
                n,t=named[0];edge={'round':int(n),'kind':{'전환사채':'CB','교환사채':'EB','신주인수권부사채':'BW'}[t],
                  'threshold':thresholds[0],'threshold_inclusive':'이상' in snippet}
            entry={'condition':k,'label':LABELS[k],'activation':mode,'excerpt':snippet,
                   'grace_days':int(grace[0]) if len(set(grace))==1 and grace else None,'cross_target':edge,
                   'automatic_confirmed':bool(k not in ('other','cross_default','cross_acceleration') and mode=='자동' and not grace and len(kinds)==1 and not re.search(r'예외|단,|단서|제외|유예|정정|예정|협의|제안|치유|해소|시정',snippet)),
                   'verified':bool(edge and mode=='자동' and not grace and len(kinds)==1 and not re.search(r'예외|단,|단서|제외|유예|정정|예정|협의|제안',snippet))}
            if not any(x['condition']==k and x['excerpt']==snippet for x in clauses):clauses.append(entry)
    return clauses[:30]

def key(row):return (row['kind'],row['round'])
def amount(row):return row.get('amount')
def known_sum(rows):
    return sum(row['amount'] for row in rows if row.get('amount') is not None) if rows else 0

def exposure(scheduled, alternative):
    """Replace, never add to, a bond's normal schedule in a scenario."""
    normal=defaultdict(int)
    for r in scheduled:
        if r.get('amount') is not None:normal[key(r)]+=r['amount']
    for r in alternative:
        if r.get('amount') is not None:normal[key(r)]=max(normal[key(r)],r['amount'])
    return sum(normal.values())

def compare(due,cash):
    return {'due':due,'coverage':cash/due*100 if due and cash is not None else None,
            'gap':max(0,due-cash) if due is not None and cash is not None else None}

def cascade(seed,edges,by_key):
    """Confirmed/explicit structured edges only. Each instrument is visited once.
    A threshold and event type must be satisfied; no inference from a missing clause.
    Edges without verified status are not used for a monetary conclusion.
    """
    reached={key(x):x for x in seed}
    queue=list(seed)
    used=[]
    while queue:
        src=queue.pop(0);src_key=key(src)
        for edge in edges:
            target=tuple(edge['to'])
            if not edge.get('verified') or tuple(edge['from'])!=src_key or target in reached:continue
            if edge.get('activation')!='자동' or edge.get('grace_days'):continue
            if edge['condition']=='cross_default' and src.get('event_type')!='default':continue
            if edge['condition']=='cross_acceleration' and src.get('event_type')!='acceleration':continue
            a=src.get('amount');limit=edge.get('threshold')
            if a is None or limit is None or (a<limit if edge.get('threshold_inclusive') else a<=limit):continue
            target_inst=by_key.get(target)
            if target_inst is None:continue
            new=target_inst|{'amount':target_inst['balance'],'event_type':'acceleration','source_id':edge['source_id']}
            reached[target]=new;queue.append(new);used.append(edge)
    return list(reached.values()),used

def stress(instruments,scheduled,puts,immediate,cash_snapshot,cutoff,inventory_known,past=()):
    cash=cash_snapshot.get('available_cash')
    cash_type='확인된 가용 현금'
    if cash is None:
        cash=cash_snapshot.get('cash');cash_type='현금성자산 상한' if cash is not None else '미확인'
    candidates=[];edges=[]
    by_key={key(x):x for x in instruments}
    for x in instruments:
        if key(x) in {key(r) for r in immediate}:continue
        t=x.get('terms') or {}
        for clause in t.get('eod_clauses',[]):
            e={**clause,'kind':x['kind'],'round':x['round'],'amount':x['balance'],
               'source_id':t['source_id'],'status':'확인 불가'}
            candidates.append(e)
            if target:=clause.get('cross_target'):
                if key(target) in by_key and key(target)!=key(x):
                    edges.append({'from':key(target),'to':key(x),'threshold':target['threshold'],
                        'threshold_inclusive':target['threshold_inclusive'],'condition':clause['condition'],
                        'activation':clause['activation'],'source_id':t['source_id'],'verified':bool(clause.get('verified')),'grace_days':clause['grace_days'],
                        'status':'명시 조항 · 조건부' if clause.get('verified') else '계약 원문 검토 후보'})
    # Only review candidates: do not assert propagation from regex alone.
    eod=[e for e in candidates if not e['condition'].startswith('cross_') and e['activation']=='자동' and e['grace_days'] is None]
    covenant=[e for e in eod if e['condition']=='covenant']
    # Separate non-contractual concentration sensitivity: largest single bond, not assumed due.
    top=max((x for x in instruments if key(x) not in {key(r) for r in immediate}),key=lambda x:x['balance'],default=None)
    bands=[]
    for h in HORIZONS:
        end=str(cutoff+timedelta(days=h))
        base=[r for r in scheduled if r['date']<=end]+immediate
        future_put=[r for r in puts if r['next_confirmed'] and str(cutoff)<=r['date']<=end]
        known=bool(base) or inventory_known
        def scenario(name,alternative,conditional):
            if not known and not alternative:return {'name':name,'due':None,'coverage':None,'gap':None,'source_ids':[],'conditional':conditional}
            total=exposure(base,alternative)
            return {'name':name,**compare(total,cash),'conditional':conditional,'source_ids':sorted({r['source_id'] for r in base+alternative if r.get('source_id') is not None})}
        normal=scenario('기본 · 공시 확인분',[],False)
        # Past purchase obligations and matured bonds are not silently assumed paid.
        # No separate amount is added for instruments already in an identified credit event.
        overdue=[r for r in past if r.get('status')=='이행 여부 별도 확인' and key(r) not in {key(x) for x in immediate}]
        # Sensitivity excludes known future scheduled amortisation only up to outstanding principal.
        overdue_by_key={}
        for r in overdue:
            k=key(r)
            if k not in by_key:continue
            old=overdue_by_key.get(k,{}).get('amount',0)
            scheduled_now=sum(a['amount'] for a in base if key(a)==k and a.get('amount') is not None)
            overdue_by_key[k]=r|{'amount':min(by_key[k]['balance'],old+r['amount']+scheduled_now) if old==0 else min(by_key[k]['balance'],old+r['amount'])}
        overdue_s=scenario('기한 경과 미확인 채무 상환 가정',list(overdue_by_key.values()),True) if overdue_by_key else {'name':'기한 경과 미확인 채무 상환 가정','due':None,'coverage':None,'gap':None,'source_ids':[],'conditional':True}
        put=scenario('풋옵션 전액 행사',future_put,True) if future_put else {'name':'풋옵션 전액 행사','due':None,'coverage':None,'gap':None,'source_ids':[],'conditional':True}
        def single_worst(name,rows):
            # Each clause is a separate trigger; never assume every EOD fires together.
            if not rows:return {'name':name,'due':None,'coverage':None,'gap':None,'source_ids':[],'conditional':True}
            return max((scenario(name,[r],True) for r in rows),key=lambda r:r['due'])
        cov=single_worst('재무약정 위반 가정',covenant)
        eod_s=single_worst('계약상 단일 EOD 스트레스',eod)
        concentration=scenario('최대 단일 사채 즉시상환 민감도', [top|{'amount':top['balance']}] if top else [],True) if top else {'name':'최대 단일 사채 즉시상환 민감도','due':None,'coverage':None,'gap':None,'source_ids':[],'conditional':True}
        cross={'name':'교차 채무불이행 연쇄','due':None,'coverage':None,'gap':None,'source_ids':[],'conditional':True}
        # Hypothetical failure of each named source bond, then traverse only explicit links.
        chain_scenarios=[]
        for e in edges:
            if not e['verified']:continue
            origin=by_key.get(tuple(e['from']))
            if not origin:continue
            ev='default' if e['condition']=='cross_default' else 'acceleration'
            seed=origin|{'amount':origin['balance'],'event_type':ev}
            chain,used=cascade([seed],edges,by_key)
            if used:chain_scenarios.append(scenario('교차 채무불이행 연쇄 · 단일 시발점',chain,True))
        if chain_scenarios:cross=max(chain_scenarios,key=lambda x:x['due'])
        # Historical average CFO is sensitivity only; never assume it is available today.
        cfo=cash_snapshot.get('cfo')
        est_cfo=round(cfo*h/365) if cfo is not None else None
        # Horizon CFO sensitivity only; not an immediate-payment forecast.
        flow_gap=max(0,normal['due']-cash-est_cfo) if normal['due'] is not None and cash is not None and est_cfo is not None else None
        bands.append({'days':h,'due':normal['due'],'coverage':normal['coverage'],'cash_gap':normal['gap'],
          'put_exposure':exposure([],future_put) if future_put else None,
          'stress_due':put['due'] if future_put else normal['due'],'stress_gap':put['gap'] if future_put else None,
          'source_ids':normal['source_ids'],'cash_basis':cash_type,'cash_used':cash,
          'immediate_due':known_sum(immediate) if immediate else None,
          'expected_cfo':est_cfo,'cfo_sensitivity_gap':flow_gap,'equity':cash_snapshot.get('equity'),
          'confirmed_credit_line':cash_snapshot.get('credit_line'),
          'funding_sensitivity_gap':max(0,normal['due']-cash_snapshot['available_cash']-cash_snapshot['credit_line']) if normal['due'] is not None and cash_snapshot.get('available_cash') is not None and cash_snapshot.get('credit_line') is not None and not immediate else None,
          'scenarios':[normal,put,cov,eod_s,cross,overdue_s,concentration],
          'status':'공시 확인분 부족 (현금 기준)' if normal['gap'] and normal['gap']>0 else '확인분만 0 (전체 채무 미확인)' if normal['gap']==0 else '산출 보류'})
    return bands,candidates,edges
