"""Point-in-time liquidity analysis. Contractual note intervals and dated debt
are separate views of potentially overlapping obligations, never additive."""
from collections import defaultdict
from datetime import date, timedelta
from calendar import monthrange
import re
from . import db, store, debt_stress
from .disclosure_detail import clean, account, MONEY_UNIT, note_cell, close_amount
from .filing_analysis import read_receipt
from .parsing import number

HORIZONS=(30,90,180,365)
DEFAULTS={'cfo_decline':30,'collection_delay_days':60,'refinance_pct':0,'put_pct':100,
          'receivable_recovery_pct':0,'receivable_days':30}
LABELS=('30일 이내','31~90일','91~180일','181~365일','1~2년','2~3년','3~5년','5년 초과')
LIMITS=(30,90,180,365,730,1095,1825)
DURATION=r'(\d+)(일|개월|년)'
CURRENT=re.compile(r'당(?:분기|반기|기)(?:말|현재)?|당기말')
PRIOR=re.compile(r'전(?:분기|반기|기)(?:말|현재)?|전년말')
CONTRACT=re.compile(r'계약상(?:의)?(?:할인되지않은|할인전|미할인)?현금흐름|미할인(?:된)?(?:현금흐름|금액)|할인되지않은(?:계약상)?현금흐름|계약상만기|계약상(?:의)?(?:현금유출|상환금액)|할인전현금흐름')
CONTEXT=re.compile(r'유동성위험|금융위험관리|재무위험관리|금융부채.*만기|만기.*금융부채|차입금.*상환일정|리스부채.*만기')
LIABILITY=re.compile(r'차입금|사채|매입채무|미지급금|미지급비용|기타(?:금융)?부채|리스부채|금융부채|지급채무|예수금|파생상품부채')
TOTAL=re.compile(r'^(?:합계|총계|계|금융부채(?:합계|총계)?|비파생금융부채(?:합계|총계)?)$')

def end_date(origin,n,unit):
    if unit=='일':return origin+timedelta(days=n)
    m=origin.year*12+origin.month-1+n*(12 if unit=='년' else 1)
    y,m=divmod(m,12);m+=1
    return date(y,m,min(origin.day,monthrange(y,m)[1]))

def interval(label,origin):
    s=clean(label).replace('～','~').replace('∼','~').replace('–','~').replace('−','~').replace(' ','')
    s=re.sub(r'^(?:잔존|만기|상환)','',s)
    s=re.sub(r'^(\d+)~(\d+)(일|개월|년)',r'\1\3~\2\3',s).replace('에서','~')
    if m:=re.fullmatch(DURATION+r'(이내|이하|미만)',s):
        e=end_date(origin,int(m[1]),m[2]);return origin,e-timedelta(days=m[3]=='미만')
    if m:=re.fullmatch(DURATION+r'(초과|이상)',s):
        return end_date(origin,int(m[1]),m[2])+timedelta(days=m[3]=='초과'),None
    if m:=re.fullmatch(DURATION+r'(초과|이상|부터)?(?:~|이상|초과|부터)'+DURATION+r'(이내|이하|미만|까지)?',s):
        # A bare range has unspecified inclusive boundary. Retain it and only
        # use it in aggregate after verifying contiguous, nonoverlapping labels.
        a=end_date(origin,int(m[1]),m[2]);b=end_date(origin,int(m[4]),m[5])
        return a+timedelta(days=m[3]=='초과' or '초과' in s),b-timedelta(days=m[6]=='미만')
    return None

def current_marker(s,origin):
    s=clean(s)
    # Explicit dates must match report period. Don't let a current/prior marker
    # from a neighbouring table override the nearer marker.
    dates=list(re.finditer(r'(20\d{2})[년.\-/](\d{1,2})(?:[월.\-/](\d{1,2}))?',s))
    if dates:
        m=dates[-1]
        return int(m[1])==origin.year and int(m[2])==origin.month and (not m[3] or int(m[3])==origin.day)
    markers=list(re.finditer(CURRENT.pattern+'|'+PRIOR.pattern,s))
    return bool(CURRENT.fullmatch(markers[-1][0])) if markers else None

def maturity_tables(notes,origin):
    found=[]
    for note in notes:
        for t in note['tables']:
            grid=t.get('expanded_rows') or t.get('rows') or []
            h=t.get('header_rows',0)
            if not h:h=next((i for i,r in enumerate(grid) if any(number(v) is not None for v in r[1:])),0)
            if t.get('layout') or not 0<h<len(grid):continue
            context=t.get('context','');header=' '.join(' '.join(row) for row in grid[:h])
            if not CONTEXT.search(clean(note['title']+' '+context)):continue
            # Prefer explicit contract cash flow wording, not carrying value.
            contract=bool(CONTRACT.search(clean(context+' '+header)))
            principal=bool(re.search(r'원금(?:의)?(?:만기별)?상환일정|차입원금',clean(context+' '+header)))
            # Even when the amount basis isn't explicit, retain original
            # labelled maturity tables for review; do not use them in totals.
            units=MONEY_UNIT.findall(context+' '+header)
            if not units:continue
            unit=units[-1]
            # Header marker wins; otherwise use nearest explicit context label.
            fallback=next((v for line in reversed(context.splitlines()) if (v:=current_marker(line,origin)) is not None),None)
            header_marker=next((v for r in reversed(grid[:h]) if r and (v:=current_marker(r[0],origin)) is not None),None)
            if header_marker is not None:fallback=header_marker
            bands=[];totals=[];period_unknown=False
            for col in range(1,len(grid[0])):
                labels=list(dict.fromkeys(row[col] for row in grid[:h] if col<len(row) and row[col]))
                marker=next((v for label in reversed(labels) if (v:=current_marker(label,origin)) is not None),fallback)
                if marker is False:continue
                bounds=next(((label,iv) for label in reversed(labels) if (iv:=interval(label,origin)) is not None),None)
                if bounds:
                    bands.append((col,*bounds));period_unknown|=marker is None
                elif any(re.fullmatch(r'합계|총계|계|계약상(?:의)?현금흐름(?:합계)?|미할인현금흐름',clean(label)) for label in labels) and not any('장부' in label for label in labels):totals.append(col)
            if not bands:continue
            bands.sort(key=lambda x:x[2][0])
            if len({iv for _,_,iv in bands})!=len(bands):continue
            # Accept adjacent boundaries only, including conventional shared
            # end points whose precise inclusivity is not given by disclosure.
            complete=bands[0][2][0]==origin and bands[-1][2][1] is None and all(
                a[2][1] is not None and 0<=(b[2][0]-a[2][1]).days<=1 for a,b in zip(bands,bands[1:]))
            rows=[]
            row_marker=True
            for i in range(h,len(grid)):
                if not grid[i]:continue
                name=account(grid[i][0])
                # Vertically stacked comparisons sometimes repeat a period
                # heading inside a table. Never interpret prior rows as current.
                if re.fullmatch(r'(?:<|\[|\()?'+CURRENT.pattern+r'(?:>|\]|\))?',name):row_marker=True;continue
                if re.fullmatch(r'(?:<|\[|\()?'+PRIOR.pattern+r'(?:>|\]|\))?',name):row_marker=False;continue
                if not row_marker:continue
                if not (LIABILITY.search(name) or TOTAL.fullmatch(name)):continue
                if re.search(r'금융자산|매출채권|유동자산',name):continue
                cells=[note_cell(note,t,grid,i,col,origin.year,unit,nil=True) if col<len(grid[i]) else None for col,_,_ in bands]
                if not all(c is not None and c['value']>=0 for c in cells):continue
                checks=[note_cell(note,t,grid,i,col,origin.year,unit,nil=True) for col in totals if col<len(grid[i])]
                checks=[c for c in checks if c is not None]
                valid_total=bool(checks) and any(close_amount(sum(c['value'] for c in cells),c['value'],cells+[c]) for c in checks)
                if checks and not valid_total:continue
                rows.append({'name':name,'is_total':bool(TOTAL.fullmatch(name)),'reconciled':valid_total,'bands':[
                    {'label':label,'start':str(iv[0]) if not period_unknown else None,'end':str(iv[1]) if iv[1] and not period_unknown else None,'amount':cell['value'],'source_id':cell['document_id'],'locator':cell['locator'],'raw':cell['raw'],'unit':unit}
                    for (_,label,iv),cell in zip(bands,cells)]})
            if not rows:continue
            detail_rows=[r for r in rows if not r['is_total']]
            for r in rows:
                if r['is_total'] and not r['reconciled'] and detail_rows:
                    # Missing total column is acceptable only when every
                    # original time-band total reconciles to displayed details.
                    r['reconciled']=all(close_amount(b['amount'],sum(x['bands'][i]['amount'] for x in detail_rows),
                        [{'original_unit':unit}]*(len(detail_rows)+1)) for i,b in enumerate(r['bands']))
            aggregate=[r for r in rows if r['is_total'] and r['reconciled']]
            # Require explicit single total and a full time partition, never sum
            # overlapping subtotals or infer that listed rows cover all liabilities.
            whole=aggregate[0] if contract and not period_unknown and len(aggregate)==1 and complete and any(not r['is_total'] for r in rows) else None
            found.append({'title':note['title'],'basis':('계약상 현금흐름' if contract else '원금 일정' if principal else '현금흐름/장부 기준 미확인')+(' · 기준일 미확인' if period_unknown else ''),'source_id':note['document_id'],'url':note['url'],'locator':t['locator'],'rows':rows,'aggregate':whole,'complete':bool(whole)})
    return found

def bond_maturity_tables(notes,origin):
    """Issuer-only outstanding corporate-bond maturity buckets.
    They are original principal ranges, not the total contractual liabilities."""
    result=[]
    for note in notes:
        for t in note['tables']:
            context=clean(note['title']+' '+t.get('context',''))
            if '회사채미상환잔액' not in context and '회사채미상환잔액' not in clean(note['title']):continue
            # Require the issuer heading, not just a report filed by the parent.
            if not re.search(r'지배회사|당사|발행회사',context) or re.search(r'종속회사|종속기업',context):continue
            grid=t.get('expanded_rows') or t['rows']
            if not grid or t.get('layout'):continue
            units=MONEY_UNIT.findall(t.get('context',''))
            if not units or current_marker(t.get('context',''),origin) is not True:continue
            h=t.get('header_rows') or next((i for i,r in enumerate(grid) if i and any(number(v) is not None for v in r[1:])),0)
            if not 0<h<len(grid):continue
            heads=grid[h-1];bands=[(c,a,interval(a,origin)) for c,a in enumerate(heads) if interval(a,origin)]
            total_col=next((c for c,a in enumerate(heads) if TOTAL.fullmatch(account(a))),None)
            if not bands or total_col is None:continue
            matched=[]
            for i,r in enumerate(grid[h:],h):
                if total_col>=len(r) or not any(TOTAL.fullmatch(account(x)) for x in r[:bands[0][0]]):continue
                total=note_cell(note,t,grid,i,total_col,origin.year,units[-1],nil=True)
                cells=[note_cell(note,t,grid,i,c,origin.year,units[-1],nil=True) if c<len(r) else None for c,_,_ in bands]
                if not total or not all(c is not None and c['value']>=0 for c in cells) or not close_amount(sum(c['value'] for c in cells),total['value'],[total,*cells]):continue
                matched.append({'name':'지배회사 회사채 미상환 잔액','is_total':True,'reconciled':True,'bands':[
                    {'label':label,'start':str(iv[0]),'end':str(iv[1]) if iv[1] else None,'amount':cell['value'],
                     'source_id':cell['document_id'],'locator':cell['locator'],'raw':cell['raw'],'unit':units[-1]}
                    for (_,label,iv),cell in zip(bands,cells)]})
            if len(matched)==1:
                result.append({'title':note['title'],'basis':'공시 회사채 잔존 원금 · 전체 금융부채 아님','source_id':note['document_id'],
                   'url':note['url'],'locator':t['locator'],'rows':matched,'aggregate':None,'complete':False})
    return result


def note_view(cid,cutoff,cash,inventory,demo=False):
    origin=cash.get('date')
    if not origin or demo:return {'reference_date':origin,'tables':[],'horizons':[],'status':'재무 기준일 또는 공시 원문 미확인'}
    all_docs=[d for d in store.documents(cid,str(cutoff),True,demo) if d.get('source_type','기업 공시') in ('기업 공시','공공기관 공식 데이터')]
    docs=[d for d in all_docs if d['scope']=='OFS' and d['provider']=='OpenDART 원문']
    anchors=[d for d in all_docs if d['scope']=='OFS' and d['reference_date']==origin and d['provider'] in ('OpenDART','DART 공시 버전','DART 미상환 사채 원문')]
    receipt=inventory.get('receipt') if inventory and inventory.get('reference_date')==origin else None
    candidates={d['external_id'].split(':')[0] for d in anchors if re.fullmatch(r'\d{14}',d['external_id'].split(':')[0])}
    if receipt:candidates.add(receipt)
    if not candidates:return {'reference_date':origin,'tables':[],'horizons':[],'status':'재무 기준일에 대응하는 공시 접수번호 미확인'}
    receipt=max(candidates)
    selected=[d for d in docs if d['external_id'].split(':')[0]==receipt]
    if any(d['external_id'].endswith(':viewer-notes') for d in selected):selected=[d for d in selected if d['external_id'].endswith(':viewer-notes')]
    with db.connection() as conn:
        notes,_=read_receipt(conn,selected,receipt,int(origin[:4]),'OFS')
    tables=maturity_tables(notes,date.fromisoformat(origin))
    # Principal maturity buckets are separately shown even when aggregate
    # undiscounted cash flows cannot be computed. Never add to dated bonds.
    from .parsing import parse_notes
    inventory_docs=[d for d in all_docs if d['provider']=='DART 미상환 사채 원문' and d['reference_date']==origin and d['external_id'].split(':')[0]==receipt]
    for d in inventory_docs[-1:]:
        with db.connection() as conn:
            body=conn.execute('SELECT content FROM documents WHERE id=?',(d['id'],)).fetchone()
        if body:
            try:
                n=[v|{'document_id':d['id'],'receipt':receipt,'url':d['url']} for v in parse_notes(body[0],'OFS')]
                tables+=bond_maturity_tables(n,date.fromisoformat(origin))
            except (ValueError,TypeError):pass
    totals=[t['aggregate'] for t in tables if t['complete']]
    # If more than one different total exists, avoid choosing an arbitrary scope.
    signatures={tuple((b['start'],b['end'],b['amount']) for b in r['bands']) for r in totals}
    total=totals[0] if len(signatures)==1 else None
    horizons=aggregate_bounds(total['bands'],date.fromisoformat(origin)) if total else []
    # Cash-only gap interval at the original reporting date, not a prediction
    # of present balances. No extrapolation of stale liabilities.
    opening=cash.get('available_cash')
    if opening is None:opening=cash.get('cash')
    for h in horizons:
        h['gap_lower']=max(0,h['lower']-opening) if opening is not None else None
        h['gap_upper']=max(0,h['upper']-opening) if opening is not None else None
    if total:
        current_bounds=[]
        for days in HORIZONS:
            end=str(cutoff+timedelta(days=days))
            # Past/straddling buckets could have been settled; new borrowing
            # after report is not included. A reported upper bound is only
            # potential amount within the original report, not present total.
            lo=sum(b['amount'] for b in total['bands'] if b['start']>=str(cutoff) and b['end'] is not None and b['end']<=end)
            hi=sum(b['amount'] for b in total['bands'] if b['start']<=end and (b['end'] is None or b['end']>=str(cutoff)))
            current_bounds.append({'days':days,'scheduled_lower':lo,'scheduled_upper':hi,'remaining':None})
    else:current_bounds=[]
    return {'reference_date':origin,'receipt':receipt,'published_on':receipt[:4]+'-'+receipt[4:6]+'-'+receipt[6:8],
            'tables':tables,'horizons':horizons,'forward_bounds':current_bounds,'status':'공시 기준일 계약상 현금흐름 · 분석일 현재 잔존/변동 별도 확인' if total else '전체 금융부채 만기 합계 미확인 · 공시 원문 구간만 표시',
            'source_ids':sorted({t['source_id'] for t in tables})}

def aggregate_bounds(bands,origin):
    out=[]
    for days in HORIZONS:
        end=str(origin+timedelta(days=days))
        lo=sum(b['amount'] for b in bands if b['end'] is not None and b['end']<=end)
        hi=sum(b['amount'] for b in bands if b['start']<=end)
        out.append({'days':days,'lower':lo,'upper':hi,'exact':lo if lo==hi else None})
    return out

def day(row,cutoff):return max(0,(date.fromisoformat(row['date'])-cutoff).days)

def replace_schedule(rows,alternatives,cutoff):
    """Apply dated acceleration to residual principal only; retain earlier payments.
    Later repayments are reduced latest-first (explicit modelling assumption).
    """
    rows=[dict(r) for r in rows]
    for a in sorted(alternatives,key=lambda r:r['date']):
        eligible=[r for r in rows if debt_stress.key(r)==debt_stress.key(a) and r['date']>=a['date'] and r.get('type')=='normal']
        amount=min(a['amount'],sum(r['amount'] for r in eligible))
        if amount<=0:continue
        left=amount
        for r in sorted(eligible,key=lambda r:r['date'],reverse=True):
            subtract=min(left,r['amount']);r['amount']-=subtract;left-=subtract
        rows.append(a|{'amount':amount,'type':'conditional'})
    return [r for r in rows if r['amount']>0]

def scenario_timeline(rows,cutoff,cash,known,cfo=None,receipts=(),refinance=0):
    if cash is None or not known:return {'horizons':[],'first_gap':None,'max_gap':None,'status':'미확인','reason':'기초현금 또는 사채 일정 미확인'}
    obligations=defaultdict(float);funding=defaultdict(float)
    for r in rows:
        d=day(r,cutoff)
        if d<=365:
            obligations[d]+=r['amount']
            if r.get('type')=='normal':funding[d]+=r['amount']*refinance/100
    for d,amount in receipts:
        if d<=365:funding[d]+=amount
    balance=cash;due=0;funded=0;first=None;peak=0;out=[]
    for d in range(366):
        if d and cfo is not None:balance+=cfo/365
        due+=obligations[d];funded+=funding[d];balance+=funding[d]-obligations[d]
        gap=max(0,-balance)
        if gap>0.5 and first is None:first=str(cutoff+timedelta(days=d))
        peak=max(peak,gap)
        if d in HORIZONS or d==0:
            # Negative net CFO consumes funds; cash coverage is not floored at a misleading positive value.
            net=cash+funded+(cfo or 0)*d/365
            out.append({'days':d,'date':str(cutoff+timedelta(days=d)),'due':round(due),'resources':round(net),'balance':round(balance),
                        'gap':round(gap),'capacity':max(0,round(net)),'coverage':max(0,net)/due*100 if due else None,'funding':round(funded),'estimated_cfo':round(cfo*d/365) if cfo is not None else None})
    return {'horizons':out,'first_gap':first,'max_gap':round(peak),'status':'부분 추정','reason':'공시 확인 사채 및 최신 보고 현금 기준 · 전체 상환능력 아님'}

def project(debt,cutoff,settings=None):
    s=DEFAULTS| (settings or {})
    cash=debt.get('cash') or {}; opening=cash.get('available_cash')
    if opening is None:opening=cash.get('cash')
    known=bool(debt.get('coverage',{}).get('inventory') or debt.get('scheduled') or debt.get('immediate'))
    rows=[r|{'type':'normal'} for r in debt.get('scheduled',[])]+[r|{'date':str(cutoff),'type':'actual'} for r in debt.get('immediate',[])]
    by_key={debt_stress.key(x):x for x in debt.get('instruments',[])}
    active={debt_stress.key(r) for r in debt.get('immediate',[])}
    # Exclude loans/other liabilities and interest unless the event disclosure
    # explicitly includes it. Aggregate financial-liability note is never added.
    puts=[p|{'amount':p['amount']*s['put_pct']/100} for p in debt.get('puts',[]) if p.get('next_confirmed') and day(p,cutoff)<=365 and debt_stress.key(p) not in active]
    clauses=[c for c in debt.get('contract_clauses',[]) if c.get('automatic_confirmed') and c.get('activation')=='자동' and c.get('grace_days') is None and not c['condition'].startswith('cross_') and debt_stress.key(c) not in active]
    eods=[]
    for c in clauses:
        seed=c|{'event_type':'acceleration'}
        chain,_=debt_stress.cascade([seed],debt.get('cross_edges',[]),by_key)
        eods.append([r|{'date':str(cutoff)} for r in chain if debt_stress.key(r) not in active])
    # A previously confirmed actual event can propagate only through verified
    # explicit automatic links with known thresholds.
    for e in debt.get('immediate',[]):
        chain,used=debt_stress.cascade([e|{'amount':e.get('principal') if e.get('principal') is not None else e['amount']}],debt.get('cross_edges',[]),by_key)
        if used:eods.append([r|{'date':str(cutoff)} for r in chain if debt_stress.key(r) not in active])
    eod=max(eods,key=lambda group:sum(r['amount'] for r in group),default=[])
    # A past scheduled obligation cannot be treated as paid. Model its
    # original face as a conditional remaining amount; never add to total
    # bond principal. An already accelerated/defaulted instrument is excluded.
    overdue=[]
    for r in debt.get('past',[]):
        if r.get('status')!='이행 여부 별도 확인' or debt_stress.key(r) in active:continue
        matches=[e for e in debt.get('events',[]) if e.get('event_type')=='covenant_breach'
            and e.get('debt_details',{}).get('bond_round')==r['round']
            and e.get('debt_details',{}).get('instrument','').startswith({'CB':'전환사채','BW':'신주인수권부사채','EB':'교환사채'}.get(r['kind'],'???'))
            and e.get('debt_details',{}).get('purchase_obligation')==r['amount']
            and str(r['date'])<=e['published_on']]
        overdue.append(r|{'date':str(cutoff),'status':'미이행 사건 공시 · 잔여 금액 미확인' if matches else '기한 경과 · 실제 잔액 미확인',
                          'event_source_ids':[e['source_id'] for e in matches]})
    cfo=cash.get('cfo');decline=s['cfo_decline']/100
    stressed=cfo*(1-decline if cfo>=0 else 1+decline) if cfo is not None else None
    ar=cash.get('receivables');ar_amount=ar*s['receivable_recovery_pct']/100 if ar is not None and s['receivable_recovery_pct']>0 else None
    scenarios=[]
    def add(name,schedule,description,*,flow=None,receipts=(),refinance=0,applicable=True):
        result=scenario_timeline(schedule,cutoff,opening,known,flow,receipts,refinance) if applicable else {'horizons':[],'first_gap':None,'max_gap':None,'status':'미확인','reason':description}
        scenarios.append({'name':name,'assumption':description,**result})
    add('기본',rows,'최근 현금 + TTM 순영업현금흐름 일할 추정 (미확인 시 현금만) · 가정 차환율 적용',flow=cfo,refinance=s['refinance_pct'])
    add('영업 악화',rows,f'TTM 순영업현금흐름 {s["cfo_decline"]}% 악화 · 음수는 유출 확대',flow=stressed,refinance=s['refinance_pct'],applicable=cfo is not None)
    add('회수 지연',rows,'사용자 가정 채권 회수액 및 지연일 적용 · 순영업현금흐름 중복 제외 · 다른 영업 유출 미확인',receipts=[(s['receivable_days']+s['collection_delay_days'],ar_amount)] if ar_amount is not None else [],refinance=s['refinance_pct'],applicable=ar_amount is not None)
    add('차환 실패',rows,'차환율 0% · 기본부터 0%인 경우 동일',flow=cfo)
    add('조기상환',replace_schedule(rows,puts,cutoff),f'확인된 풋옵션 일정에 잔존 원금의 설정 비율({s["put_pct"]}%) 가정 · 미래 원금 대체',flow=cfo,refinance=s['refinance_pct'],applicable=bool(puts))
    add('기한이익 상실',replace_schedule(rows,eod,cutoff),'확인된 자동 발동 조항/교차 연결의 단일 사건 최댓값 가정 · 실제 사건과 구별',flow=cfo,applicable=bool(eod))
    add('복합 위기',replace_schedule(rows,eod+overdue+puts,cutoff),'영업 악화 + 차환 실패 + 확인 가능한 EOD·풋옵션 및 기한 경과 미확인 약정액 상환 가정 · 회수 가정은 CFO와 중복되어 제외',flow=stressed,applicable=bool(eod or puts or overdue or cfo is not None or s['refinance_pct']))
    # Separate overdue sensitivity. No count if the current principal is
    # absent; a matured instrument without remaining schedule is still an
    # unresolved exposure and is already identified in the underlying report.
    overdue_result=scenario_timeline(replace_schedule(rows,overdue,cutoff),cutoff,opening,known) if overdue else None
    partial=scenario_timeline(rows,cutoff,opening,known)
    bins=[{'label':label,'normal':0,'actual':0,'put':0,'source_ids':[]} for label in LABELS]
    calendar_limits=(*HORIZONS,*((end_date(cutoff,n,'년')-cutoff).days for n in (2,3,5)))
    def index(d):return next((i for i,h in enumerate(calendar_limits) if d<=h),7)
    for r in rows:
        b=bins[index(day(r,cutoff))];b[r['type']]+=r['amount'];b['source_ids'].append(r.get('source_id'))
    # Put exposure is an alternative; separate from normal due amounts.
    for r in debt.get('puts',[]):
        if r.get('next_confirmed'):
            b=bins[index(day(r,cutoff))];b['put']+=r['amount'];b['source_ids'].append(r.get('source_id'))
    ids=sorted({r['source_id'] for r in rows+puts+eod+overdue if r.get('source_id') is not None}|set(cash.get('source_ids',[])))
    ids=sorted(set(ids)|{i for r in overdue for i in r.get('event_source_ids',[])})
    first=scenarios[0]
    total_dated=sum(r['amount'] for r in rows)
    concentration={str(h):sum(r['amount'] for r in rows if day(r,cutoff)<=h)/total_dated*100 if total_dated else None for h in HORIZONS}
    return {'status':'부분 분석' if partial['horizons'] else '미확인','settings':s,'cash_basis':'보고일 사용가능현금' if cash.get('available_cash') is not None else '보고일 현금성자산 상한 · 제한액 미확인',
            'cash_date':cash.get('date'),'opening_cash':opening,'concentration':concentration,'as_of':str(cutoff),'bins':bins if known else [],'partial':partial,'scenarios':scenarios,'overdue':overdue,'overdue_sensitivity':overdue_result,'source_ids':ids,
            'full_horizons':[{'days':h,'balance':None,'gap':None,'reason':'전체 채무의 분석일 기준 잔존 만기와 실제 현금 유입·유출 일정 미확인'} for h in HORIZONS],
            'summary':{'first_gap':first['first_gap'],'max_gap':first['max_gap'],'partial_gap_30':next((r['gap'] for r in partial['horizons'] if r['days']==30),None),'status':first['status'],'source_ids':ids},
            'assets':[{'label':'현금및현금성자산','amount':cash.get('cash'),'status':'공시 잔액','basis':'보고일 기준'},
                      {'label':'사용제한 현금','amount':cash.get('restricted_cash'),'status':'공시 확인' if cash.get('restricted_cash') is not None else '미확인','basis':'가용 현금에서 제외'},
                      {'label':'단기금융상품','amount':None,'status':'미확인','basis':'만기·중도해지·사용제한 조건 필요'},
                      {'label':'매출채권','amount':ar,'status':'공시 장부액' if ar is not None else '미확인','basis':'회수 예정일 미확인 · 연령/DSO는 회수일 아님'},
                      {'label':'재고자산','amount':cash.get('inventory'),'status':'공시 장부액' if cash.get('inventory') is not None else '미확인','basis':'판매 및 수금 일정 미확인'},
                      {'label':'미사용 약정한도','amount':cash.get('credit_line'),'status':'공시 한도' if cash.get('credit_line') is not None else '미확인','basis':'실제 인출 가능성 별도 확인, 기본 미포함'},
                      {'label':'TTM 순영업현금흐름','amount':cfo,'status':'과거 실적' if cfo is not None else '미확인','basis':'일할 추정에만 사용 · 개별 채권/재고 유입 중복 제외'},
                      {'label':'매입채무','amount':cash.get('payables'),'status':'공시 장부액' if cash.get('payables') is not None else '미확인','basis':'개별 지급일 미확인 · 순영업현금흐름에 별도 합산하지 않음'}],
            'limitations':['공시 확인 사채의 원금·공시된 실제 사건 금액만 분석. 전체 금융부채·영업 지급 일정이 부족하여 전체 부족액은 산출 불가.','현금은 최근 보고일 잔액을 분석일 기초현금으로 가정. 개별 지급·수금 및 보고일 이후 현금 변동 미반영.','TTM CFO는 일할 추정이며 회수 지연은 사용자 가정 채권액만 반영하는 대안 분석. CAPEX·추가 영업 지급 미확인.','조건부 조기상환 시 해당 날짜 이후 정상 원금을 후순위부터 차감하는 모델 가정. 미확인 계약은 발동 가정 제외.']}
