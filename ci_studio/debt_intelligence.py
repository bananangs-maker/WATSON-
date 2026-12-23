"""Issuer-level debt schedules and credit warnings, using only published DART versions.

Balances are face amounts, not financial-statement carrying values. Optional
redemption is a scenario, never a certain cash flow. No future filing is used
in historical replays; missing terms or settlement confirmation stay unknown.
"""
import re
import logging
from collections import defaultdict
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from lxml import html
from . import db, store, credit_events
from .finance import div
from .models import BundleIn, timestamp
from .parsing import expand_table, safe_zip_entries
from .dart import DartClient, DartError, DartUnavailable

LOG=logging.getLogger('uvicorn.error')
INVENTORY='DART 미상환 사채 원문'
TERMS='DART 사채 조건 원문'
NOTICE='DART 사채 주요 공시 원문'
SECTIONS=('미상환전환사채발행현황','증권의발행을통한자금조달실적','증권의발행을통한자금조달에관한사항')
KINDS={'전환사채권발행결정':'CB','신주인수권부사채권발행결정':'BW','교환사채권발행결정':'EB'}
DATE=r'(20\d{2})\s*(?:[.\-/년]|\s)\s*(\d{1,2})\s*(?:[.\-/월]|\s)\s*(\d{1,2})\s*일?'
DATE_RE=re.compile(DATE)
ROUND=re.compile(r'(?:제\s*)?(\d{1,4})\s*(?:회(?:차)?|CB\b|BW\b|EB\b)')
MONEY=r'(\d[\d,]*(?:\.\d+)?)\s*(억\s*원|백만\s*원|천\s*원|원)'
UNIT={'원':1,'천원':1000,'백만원':1000000,'억원':100000000}

def compact(s):return re.sub(r'\s+','',str(s or ''))
def day(x):
    m=DATE_RE.search(str(x or ''))
    if m:
        try:return date(*map(int,m.groups())).isoformat()
        except ValueError:pass
    return None

def dates(x):return [d for m in DATE_RE.finditer(x) if (d:=day(m[0]))]
def intwon(s,unit=1):
    s=compact(s).replace(',','')
    if not re.fullmatch(r'\d+(?:\.\d+)?',s):return None
    v=Decimal(s)*unit
    return int(v) if v==v.to_integral_value() else None

def parse_money(s):
    m=re.fullmatch(MONEY,s.strip())
    return intwon(m[1],UNIT[compact(m[2])]) if m else None

def root_of(body):
    try:return html.fromstring(body or '<html/>',parser=html.HTMLParser(no_network=True))
    except (ValueError,html.etree.LxmlError):return html.fromstring('<html/>')
def text(el):return ' '.join(' '.join(el.itertext()).split())
def plain_title(title):
    title=re.sub(r'\[(?:기재정정|첨부정정|첨부추가)\]','',compact(title))
    title=re.sub(r'\(제?\d{1,4}회(?:차)?\)$','',title)
    return re.sub(r'^주요사항보고서\((.+)\)$',r'\1',title)

def inventory_rows(body):
    """Extract round, dates, and explicitly labelled remaining face amount.
    Require a distinct '미상환' group above the face-value subheader.
    """
    root=root_of(body); found=[]
    for table in root.xpath('//table[not(ancestor::table)]'):
        grid,paths=expand_table(table)
        if not grid:continue
        for h in range(min(5,len(grid)-1)):
            heads=[compact(x) for x in grid[h]]
            if not {'회차','발행일','만기일'}<=set(heads):continue
            amount=[i for i,x in enumerate(heads) if '미상환' in x and '사채' in x and '권면' in compact(grid[h+1][i])]
            initial=[i for i,x in enumerate(heads) if '권면' in x and '미상환' not in x]
            if len(amount)!=1 or len(initial)!=1:continue
            # Unit must belong to this table's immediate context.
            prior=table.xpath('preceding::*[self::p or self::span or self::div or self::table][contains(., "단위")][not(descendant::*[contains(., "단위")])][1]')
            near=text(prior[0]) if prior else ''
            unitmatch=re.search(r'단위\s*[:：]\s*(억원|백만원|천원|원)(?:\s*[,）)]|\s|$)',near)
            # DART frequently places unit text in a preceding table.
            if not unitmatch:
                prev=table.getprevious()
                for _ in range(4):
                    if prev is None:break
                    near=text(prev)
                    unitmatch=re.search(r'단위\s*[:：]\s*(억원|백만원|천원|원)(?:\s*[,）)]|\s|$)',near)
                    if unitmatch:break
                    prev=prev.getprevious()
            if not unitmatch:continue
            unit=UNIT[unitmatch[1]]
            ri,ii,mi=[heads.index(x) for x in ('회차','발행일','만기일')]
            for j,row in enumerate(grid[h+2:],h+2):
                kind=next((k for s,k in [('전환사채','CB'),('신주인수권부사채','BW'),('교환사채','EB')] if s in compact(row[0])),None)
                round_=ROUND.search(row[ri])
                if not round_ and re.fullmatch(r'\d{1,4}',compact(row[ri])):round_=re.match(r'(\d+)',compact(row[ri]))
                initial_amt=intwon(row[initial[0]],unit);balance=intwon(row[amount[0]],unit)
                issued,maturity=day(row[ii]),day(row[mi])
                if not kind or not round_ or not issued or not maturity or balance is None or initial_amt is None or balance>initial_amt or issued>=maturity:continue
                found.append({'round':int(round_[1]),'kind':kind,'issue_date':issued,'maturity':maturity,'face':initial_amt,'balance':balance,'locator':paths[j][amount[0]]})
            break
    groups=defaultdict(list)
    for x in found:groups[(x['kind'],x['round'],x['issue_date'])].append(x)
    return [v[0] for v in groups.values() if len({(x['maturity'],x['balance'],x['face']) for x in v})==1]

def mandatory(text_):
    """Explicit dated annual purchase/redemption commitments; no guesses from
    'annual' text, proposals, aggregate amount or court application alone.
    """
    result={}
    for m in re.finditer(r'((?:'+DATE+r'\s*[,，및과와]?\s*){1,8})\s*(?:에|까지)?\s*(?:각각\s*)?(?:금\s*)?'+MONEY,text_):
        datepart=m.group(1); ds=dates(datepart)
        # use match tail after named date sequence rather than captured nested groups
        tail=text_[m.end(1):m.end()]
        mm=re.search(MONEY,tail)
        if not ds or not mm or (len(ds)>1 and '각각' not in tail):continue
        amount=parse_money(mm[0])
        context=text_[max(0,m.start()-120):m.end()+180]
        if not amount or not re.search(r'매입.{0,30}소각|매입.{0,30}의무|상환.{0,20}의무',context) or not re.search(r'하여야|해야|의무|이행',context):continue
        if re.search(r'예정|제안|협의\s*중|인가\s*신청\s*예정',context) and not re.search(r'인가\s*(?:결정|확정)',context):continue
        for d in ds:
            result.setdefault(d,set()).add(amount)
    return [{'date':d,'amount':next(iter(a)),'basis':'매입·소각 약정'} for d,a in sorted(result.items()) if len(a)==1]

def terms_from(body,kind):
    root=root_of(body); tree=root.getroottree()
    # Identify the final actual issuance table rather than the correction
    # comparison table ("정정 전"/"정정 후").
    matches=[]
    for tr in root.xpath('//tr'):
        cells=[text(c) for c in tr.xpath('./td|./th|./te')]
        if not cells or not re.match(r'^(?:1\.?)?사채의종류',compact(cells[0])):continue
        for i,c in enumerate(cells[:-1]):
            if compact(c) in ('회차','회차(회)','회차(제)'):
                m=re.fullmatch(r'(?:제)?(\d{1,4})(?:회(?:차)?)?',compact(cells[i+1]))
                if m:matches.append((int(m[1]),tr))
    if not matches or len({x[0] for x in matches})!=1:return None
    round_,anchor=matches[-1]
    # Read only the actual issuance table and sections following it.
    table=anchor.xpath('ancestor::table[1]')[0]
    following=table.xpath('following::*[self::p or self::table or self::div][not(ancestor::table) and not(descendant::table)]')
    raw=text(table)+' '+ ' '.join(text(x) for x in following if not x.xpath('ancestor::p'))
    raw=raw[:250000]
    maturity=None
    for tr in table.xpath('.//tr'):
        c=[text(v) for v in tr.xpath('./td|./th|./te')]
        if c and re.match(r'^\d*\.?사채만기일$',compact(c[0])):maturity=next((day(v) for v in c[1:] if day(v)),None)
    # Explicit deletion overrides only when contained in the actual text.
    deleted=bool(re.search(r'조기\s*상환\s*청구권\s*(?:\(Put[-\s]*Option\))?\s*(?:에\s*관한\s*사항|의)?\s*[:：]?\s*(?:삭제|해당\s*사항\s*없)',raw,re.I))
    # A non-conditional first exercise date must be identified as the
    # redemption date, not the notice-request period or conversion window.
    first_put=None; repeat_months=None
    if not deleted:
        candidates=[]
        for m in re.finditer(r'(?:발행일로부터[^.。]{0,45}?(?:되는\s*날인|해당하는)\s*|조기\s*상환\s*(?:일|기일)\s*[:：]?\s*)('+DATE+r')',raw):
            d=day(m[1])
            if d:candidates.append(d)
        for m in re.finditer(r'발행일로부터\s*\d+\s*(?:개월|년)\s*\(('+DATE+r')\)[^.。]{0,100}?(?:조기상환기일|조기상환을\s*청구)',raw):
            if d:=day(m[1]):candidates.append(d)
        for tr in table.xpath('.//tr')+table.xpath('following::tr'):
            c=[text(v) for v in tr.xpath('./td|./th|./te')]
            if c and compact(c[0]) in ('조기상환일','조기상환기일','최초조기상환일'):
                candidates.extend(v for x in c[1:] if (v:=day(x)))
        # DART often states the date directly after '12개월이 되는' rather
        # than enclosing it in parentheses. Only match a holder's put clause.
        recurring=[]
        for m in re.finditer(r'발행일로부터\s*\d+\s*(?:개월|년)\s*(?:이|가)?\s*(?:되는\s*(?:날인\s*)?|경과하는\s*(?:날인\s*)?|\()('+DATE+r')\)?[^.。]{0,120}?(?:조기\s*상환\s*(?:기일|일|을\s*청구))',raw):
            d=day(m[1])
            if d:
                candidates.append(d)
                rep=re.search(r'(?:그\s*)?이후\s*(?:매\s*)?(\d{1,2})\s*개월에\s*해당',m[0])
                if rep and 1<=int(rep[1])<=12:recurring.append((d,int(rep[1])))
        # Another standard wording states the date in parentheses.
        for m in re.finditer(r'발행일로부터\s*\d+\s*(?:개월|년)\s*\(('+DATE+r')\)[^.。]{0,120}?(?:조기상환기일|조기상환을\s*청구)',raw):
            d=day(m[1]);rep=re.search(r'(?:그\s*)?이후\s*(?:매\s*)?(\d{1,2})\s*개월에\s*해당',m[0])
            if d and rep and 1<=int(rep[1])<=12:recurring.append((d,int(rep[1])))
        first_put=min(candidates,default=None)
        intervals={n for d,n in recurring if d==first_put}
        if len(intervals)==1:repeat_months=next(iter(intervals))
    obligations=mandatory(raw)
    return {'round':round_,'kind':kind,'maturity':maturity,'put_status':'삭제' if deleted else '확인' if first_put else '미확인',
            'first_put':first_put,'repeat_months':repeat_months,'obligations':obligations,'locator':tree.getpath(anchor),
            'terms_text':raw[:1500]}

def notice_info(title,body):
    t=plain_title(title)
    if t not in ('사채권자집회소집','사채권자집회결의','상장채권관련기타주요사항'):return None
    s=text(root_of(body))
    if not re.search(r'사채|채권',s):return None
    m=re.search(r'(\d{1,4})\s*(CB|BW|EB)\b',s,re.I)
    round_=int(m[1]) if m else None
    kind=m[2].upper() if m else None
    # A notice is not itself a legally effective change unless confirmed.
    changed=bool(re.search(r'조기\s*상환\s*청구권.{0,30}삭제|사채\s*조건\s*변경|매입.{0,12}소각',s))
    if not changed:return None
    breach=bool(re.search(r'매입\s*의무를\s*이행하지\s*못',s))
    label='채권 매입 의무 미이행' if breach else '사채권자집회 소집' if t=='사채권자집회소집' else '사채권자집회 결의' if t=='사채권자집회결의' else '사채 조건 변경 관련 공시'
    return {'round':round_,'kind':kind,'title':label,'breach':breach,'summary':s[:1000]}

def next_exercise(first,repeat,cutoff,maturity):
    if not first:return None
    d=date.fromisoformat(first)
    if d>=cutoff:return first if first<maturity else None
    if not repeat:return None
    elapsed=(cutoff.year-d.year)*12+cutoff.month-d.month
    n=max(1,elapsed//repeat)
    for i in range(n,n+3):
        months=d.year*12+d.month-1+i*repeat; y,m=divmod(months,12); m+=1
        candidate=date(y,m,min(d.day,monthrange(y,m)[1]))
        if candidate>=cutoff:
            return str(candidate) if str(candidate)<maturity else None
    return None

def source(doc):
    return {'source_id':doc['id'],'url':doc['url'],'receipt':doc['external_id'].split(':')[0],
            'published_on':doc['published_at'][:10],'reference_date':doc['reference_date']}

def stored(cid,cutoff):
    with db.connection() as conn:
        return db.rows(conn,"SELECT id,provider,title,url,external_id,reference_date,published_at,content FROM documents WHERE company_id=? AND scope='OFS' AND source_type='기업 공시' AND published_at<=? AND provider IN (?,?,?) ORDER BY published_at,id",
                       (cid,timestamp(str(cutoff)),INVENTORY,TERMS,NOTICE))

def cash_snapshot(cid,cutoff,demo=False,scope='OFS'):
    fin=store.financials(cid,str(cutoff),scope,True,demo,True)
    cash=[f for f in fin.index.values() if f['metric']=='cash' and f['basis']=='instant' and f['value'] is not None and f['reference_date']<=str(cutoff)]
    if not cash:return {}
    f=max(cash,key=lambda v:(v['fiscal_year'],v['quarter'],v['published_at']))
    y,q=f['fiscal_year'],f['quarter']
    v=fin.report(y,q,'ttm')['values']
    return {'date':str(date(y,q*3,[31,30,30,31][q-1])),'published_on':f['published_at'][:10],'cash':v['cash'],'available_cash':v['available_cash'],
            'current_ratio':v['current_ratio'],'working_capital':v['current_assets']-v['current_liabilities'] if v['current_assets'] is not None and v['current_liabilities'] is not None else None,
            'cfo':v['cfo'],'fcf':v['fcf'],'source_ids':list(fin.used),'scope':scope}

def build(cid,cutoff,demo=False,replay=True,prepared=None):
    cutoff=date.fromisoformat(str(cutoff))
    if prepared is None:
        prepared=[]
        for doc in stored(cid,cutoff) if not demo else []:
            body=doc.pop('content')
            if doc['provider']==INVENTORY:parsed=inventory_rows(body)
            elif doc['provider']==TERMS:
                k=KINDS.get(plain_title(doc['title']))
                parsed=terms_from(body,k) if k else None
            else:parsed=notice_info(doc['title'],body)
            prepared.append(doc|{'parsed':parsed})
    docs=[d for d in prepared if d['published_at']<=timestamp(str(cutoff))]
    # Latest periodic report only. If its inventory cannot be parsed, do not
    # quietly assume zero or revive a previously redeemed instrument.
    inventories=[d for d in docs if d['provider']==INVENTORY]
    inv=max(inventories,key=lambda d:(d['reference_date'],d['published_at'],d['id']),default=None)
    instruments=[x|source(inv) for x in inv['parsed']] if inv else []
    terms={}
    notices=[]
    for doc in docs:
        if doc['provider']==TERMS:
            kind=KINDS.get(plain_title(doc['title']))
            if kind and (term:=doc['parsed']):
                terms[(kind,term['round'])]=term|source(doc)
        if doc['provider']==NOTICE and (n:=doc['parsed']):
            notices.append(n|source(doc))
    # Use the confirmed current inventory as the issuer's balance. A missing
    # or older term filing must not invent a new bond balance.
    credit=credit_events.confirmed(store.records(cid,str(cutoff),True,demo))
    outcome=[r for r in credit if r['payload']['event_type'] in credit_events.OUTCOME_TYPES]
    eventlist=[r['payload']|{'source_id':r['document_id'],'published_on':r['payload'].get('published_on') or r['published_at'][:10]} for r in credit]
    accelerated={}
    for e in eventlist:
        if e['event_type'] not in ('default','acceleration'):continue
        details=e.get('debt_details',{})
        for inst in details.get('instruments',[]):
            kind='CB' if '전환사채' in inst.get('instrument','') else 'BW' if '신주인수권부사채' in inst.get('instrument','') else 'EB' if '교환사채' in inst.get('instrument','') else None
            if kind:accelerated[(kind,inst['round'])]={'source_id':e['source_id'],'amount':inst.get('unpaid_principal'),'date':e.get('occurred_at') or e['published_on']}
        if details.get('bond_round') and details.get('instrument')=='전환사채(CB)':
            accelerated[('CB',details['bond_round'])]={'source_id':e['source_id'],'amount':details.get('listed_balance'),'date':e.get('occurred_at') or e['published_on']}
    scheduled=[]; puts=[]; past=[]
    for x in instruments:
        term=terms.get((x['kind'],x['round']))
        x['terms']=term
        x['put_status']=term['put_status'] if term else '미확인'
        x['first_put']=term['first_put'] if term else None
        x['repeat_months']=(term or {}).get('repeat_months')
        x['next_put']=next_exercise(x['first_put'],x['repeat_months'],cutoff,x['maturity'])
        amount=x['balance']; base={'round':x['round'],'kind':x['kind']}
        if entry:=accelerated.get((x['kind'],x['round'])):
            x['credit_status']='기한이익 상실 또는 원리금 미지급 공시'
            x['credit_source_id']=entry['source_id'];x['next_put']=None
            past.append(base|entry|{'basis':'신용사건 공시','status':'기한이익 상실·미지급 확인'})
            continue
        for ob in (term or {}).get('obligations',[]):
            item=base|ob|{'source_id':term['source_id'],'published_on':term['published_on']}
            if ob['date']<str(cutoff):past.append(item|{'status':'이행 여부 별도 확인'});continue
            if ob['date']>x['maturity']:continue
            remaining=min(amount,ob['amount'])
            if remaining:
                scheduled.append(item|{'amount':remaining});amount-=remaining
        if amount and x['maturity']>=str(cutoff):
            scheduled.append(base|{'date':x['maturity'],'amount':amount,'basis':'잔존 원금 만기 (미래 약정 매입 차감)','source_id':x['source_id'],'published_on':x['published_on']})
        elif amount:past.append(base|{'date':x['maturity'],'amount':amount,'basis':'공시 만기 경과','source_id':x['source_id'],'status':'이행 여부 별도 확인'})
        # This is the full outstanding exposure as an alternative, not to be
        # added to mandatory principal or future scheduled repurchases.
        if x['first_put'] and x['put_status']=='확인' and x['maturity']>=str(cutoff):
            puts.append(base|{'date':x['next_put'] or x['first_put'],'first_date':x['first_put'],'amount':x['balance'],'source_id':term['source_id'],'status':'계약상 다음 청구 가능일 · 조건부' if x['next_put'] else '최초 청구일 경과 · 다음 일정 미확인','next_confirmed':bool(x['next_put'])})
    scheduled.sort(key=lambda v:v['date']); past.sort(key=lambda v:v['date'])
    own=cash_snapshot(cid,cutoff,demo)
    consolidated=cash_snapshot(cid,cutoff,demo,'CFS')
    cash=own.get('available_cash') if own.get('available_cash') is not None else own.get('cash')
    bands=[]
    for horizon in (30,90,180,365):
        end=str(cutoff+timedelta(days=horizon))
        rows=[v for v in scheduled if v['date']<=end]
        due=sum(v['amount'] for v in rows) if rows else None
        scenario=[v for v in puts if v['next_confirmed'] and str(cutoff)<=v['date']<=end]
        scenario_keys={(v['kind'],v['round']) for v in scenario}
        stress=(sum(v['amount'] for v in scenario)+sum(v['amount'] for v in rows if (v['kind'],v['round']) not in scenario_keys)) if scenario else due
        bands.append({'days':horizon,'due':due,'put_exposure':sum(v['amount'] for v in scenario) if scenario else None,
                      'stress_due':stress,'stress_gap':max(stress-cash,0) if stress is not None and cash is not None else None,
                      'coverage':div(cash,due,100),'cash_gap':max(due-cash,0) if due is not None and cash is not None else None,
                      'source_ids':sorted({v['source_id'] for v in rows})})
    signals=[]
    if outcome:signals.append({'level':'사건 확인','title':'채무불이행·회생절차 신청 공식 공시','code':'D00','source_ids':[outcome[-1]['document_id']]})
    if any(e['event_type'] in ('covenant_breach','acceleration') for e in eventlist):
        signals.append({'code':'D01','level':'심각','title':'채무약정 미이행·기한이익 상실','source_ids':[e['source_id'] for e in eventlist if e['event_type'] in ('covenant_breach','acceleration')]})
    for b in bands:
        if b['coverage'] is not None and b['coverage']<100:
            level='심각' if b['days']<=90 and b['coverage']<25 else '경계'
            signals.append({'code':'D02','level':level,'title':f"{b['days']}일 이내 공시 원금·매입액 대비 본사 현금 부족 ({b['coverage']:.2f}%)",'source_ids':b['source_ids']+own.get('source_ids',[])});break
    if own.get('current_ratio') is not None and own['current_ratio']<100:
        signals.append({'code':'D03','level':'심각' if own['current_ratio']<50 else '경계','title':f"별도 유동비율 {own['current_ratio']:.1f}%",'source_ids':own['source_ids']})
    if notices:signals.append({'code':'D04','level':'주의','title':'사채 조건 변경·채권자집회 공시','source_ids':[notices[-1]['source_id']]})
    if puts and cash is not None:
        at_risk=[x for x in puts if str(cutoff)<=x['date']<=str(cutoff+timedelta(days=365)) and x['amount']>cash]
        if at_risk:signals.append({'code':'D05','level':'경계','title':'12개월 내 조기상환청구 가능액이 본사 현금 초과','source_ids':[x['source_id'] for x in at_risk]+own['source_ids']})
    order={'사건 확인':4,'심각':3,'경계':2,'주의':1}
    result={'as_of':str(cutoff),'grade':max((s['level'] for s in signals),key=order.get,default='미판정' if not instruments or not own else '탐지 신호 없음'),
            'cash':own,'consolidated':consolidated,'inventory_source':source(inv) if inv else None,'instruments':instruments,
            'scheduled':scheduled,'past':past,'puts':puts,'bands':bands,'events':eventlist,'notices':notices,'signals':signals,
            'coverage':{'inventory':bool(instruments),'terms':sum(bool(x['terms']) for x in instruments),'put_known':sum(x['put_status']!='미확인' for x in instruments),'count':len(instruments)},
            'limitations':['회차별 공시 미상환 액면 원금 기준. 이자·상환할증·비공개 약정·일반 차입금은 별도 확인 필요.',
                           '공시일 기준 이전 자료만 사용. 보고일 이후의 현금 변동·사채 상환 및 전환은 별도 확인 필요. 풋옵션 반복 주기가 명시된 경우 계약상 다음 가능일을 산출(영업일 보정 제외).',
                           '선택 기준일 최근 공시 원금에서 미래 매입액을 동일 액면 감축으로 가정한 원금 일정. 매입단가 및 상환할증은 미반영. 스트레스는 동일 회차 원금 중복을 제외.',
                           '현금 부족액은 최근 공시 현금만 비교한 값이며 실제 미래 자금부족 또는 부도확률이 아님.', '회생 신청 이후 기존 일정은 변동될 수 있습니다. 회차가 확인된 기한이익 상실·미지급 사채는 미래 일정에서 제외합니다.']}
    if replay:
        ds={d['published_at'][:10] for d in docs}
        ds|={o['published_on'] for o in eventlist}
        # UTC day is the same for normal KST end-of-day publication timestamps.
        ds|={f['published_at'][:10] for f in store.facts(cid,str(cutoff),'OFS',True,demo,True) if f['metric']=='cash'}
        replayed=[]
        for d in sorted(ds)[-18:]:
            r=build(cid,d,demo,replay=False,prepared=prepared)
            if r['cash'] or r['signals']:
                replayed.append({'date':d,'grade':r['grade'],'cash':r['cash'].get('cash'),'due_90':r['bands'][1]['due'],'coverage_90':r['bands'][1]['coverage'],'signals':r['signals']})
        result['replay']=replayed
    return result

async def filing_body(client,receipt,headings=()):
    try:
        nodes=await client.viewer_nodes(receipt)
        choices=[params for heading,params in nodes if heading in headings]
        if len(choices)==1:return await client.public_viewer('/report/viewer.do',choices[0],8_000_000)
        if len(nodes)==1:return await client.public_viewer('/report/viewer.do',nodes[0][1],8_000_000)
    except (DartError,ValueError):pass
    archive=await client.request('document.xml',{'rcept_no':receipt},binary=True)
    if isinstance(archive,bytes):
        for n,b in safe_zip_entries(archive):
            if n.lower().endswith(('.xml','.html','.htm')):
                try:return b.decode('utf-8-sig')
                except UnicodeDecodeError:return b.decode('cp949',errors='replace')
    raise DartError('채무 관련 공시 원문 미확보')

async def collect(cid,cutoff):
    client=DartClient();c=store.company(cid);errors=[];count=0
    if not c.get('corp_code'):
        await client.ensure_catalog();c=store.company(cid)
    if not c.get('corp_code'):raise DartError('기업 고유번호 미확인')
    existing={(d['provider'],d['external_id']) for d in stored(cid,cutoff)}
    def save(provider,filing,body,reference):
        receipt=filing['rcept_no'];published=day(receipt[:4]+'-'+receipt[4:6]+'-'+receipt[6:8])
        store.save_bundle(BundleIn(document={'company_id':cid,'provider':provider,'title':filing['report_nm'],'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,'scope':'OFS','external_id':receipt,'published_at':published,'reference_date':reference,'source_type':'기업 공시','content':body}))
        existing.add((provider,receipt))
    end=cutoff.strftime('%Y%m%d')
    filings=await client.disclosures(c['corp_code'],(cutoff-timedelta(days=365)).strftime('%Y%m%d'),end)
    eligible=[f for f in filings if re.fullmatch(r'\d{14}',f.get('rcept_no','')) and f['rcept_no'][:8]<=end and '철' not in f.get('rm','')]
    periodic={}
    for f in eligible:
        m=re.search(r'(?:사업|반기|분기)보고서\s*\((20\d{2})\.(03|06|09|12)\)',f.get('report_nm',''))
        if m:
            y,month=map(int,m.groups());key=(y,month//3)
            if key not in periodic or periodic[key]['rcept_no']<f['rcept_no']:periodic[key]=f
    # Four latest public periods supply point-in-time financial history.
    for (y,q),f in sorted(periodic.items(),reverse=True)[:4]:
        receipt=f['rcept_no']; ref=f'{y}-{["03-31","06-30","09-30","12-31"][q-1]}'
        for scope in ('OFS','CFS'):
            try:
                current=store.financials(cid,str(cutoff),scope,True,False,True)
                if current.value('cash',y,q,'ytd') is None:
                    r=await client.sync(cid,y,q,scope,str(cutoff))
                    if r.get('status')=='collected':count+=1
                    else:errors.append(f'{ref} {scope} 현금 공시 {r.get("status")}')
            except (DartError,ValueError) as e:errors.append(f'{ref} {scope} 현금 수집 미확인')
        if (INVENTORY,receipt) not in existing:
            try:
                nodes=await client.viewer_nodes(receipt)
                headings=[h for h in SECTIONS if sum(t==h for t,p in nodes)==1]
                body=None
                for heading in headings:
                    body=await client.viewer_section(receipt,heading)
                    if inventory_rows(body):break
                if body is None:body=await filing_body(client,receipt)
                save(INVENTORY,f,body,ref);count+=1
                LOG.info('ARGUS debt inventory %s %s rounds=%s',cid,ref,len(inventory_rows(body)))
            except (DartError,ValueError):errors.append(ref+' 미상환 사채 원문 미확보')
    # A current bond may have been issued before this year's disclosure window.
    # Query around each original issue date, then also process the latest
    # amendments from the one-year window. No news or synthetic contract dates.
    docs=stored(cid,cutoff)
    inventory=[d for d in docs if d['provider']==INVENTORY]
    instruments=inventory_rows(max(inventory,key=lambda d:(d['reference_date'],d['published_at']))['content']) if inventory else []
    months=sorted({x['issue_date'][:7] for x in instruments if x['issue_date']<str(cutoff-timedelta(days=365))})
    for m in months[:12]:
        base=date.fromisoformat(m+'-01')
        try:
            prior=await client.disclosures(c['corp_code'],(base-timedelta(days=60)).strftime('%Y%m%d'),min(cutoff,base+timedelta(days=45)).strftime('%Y%m%d'))
            eligible.extend(f for f in prior if re.fullmatch(r'\d{14}',f.get('rcept_no','')) and f['rcept_no'][:8]<=end and '철' not in f.get('rm',''))
        except DartError:errors.append(m+' 발행 공시 검색 미확인')
    targets={f['rcept_no']:f for f in eligible if plain_title(f.get('report_nm','')) in set(KINDS)|{'사채권자집회소집','사채권자집회결의','상장채권관련기타주요사항'}}
    for receipt,f in sorted(targets.items(),reverse=True)[:80]:
        title=plain_title(f['report_nm']); provider=TERMS if title in KINDS else NOTICE
        if (provider,receipt) in existing:continue
        try:
            body=await filing_body(client,receipt,(title,))
            save(provider,f,body,day(receipt[:4]+'-'+receipt[4:6]+'-'+receipt[6:8]));count+=1
        except (DartError,ValueError):errors.append(receipt+' 사채 공시 원문 미확보')
    try:
        credit=await client.credit_disclosures(cid,'OFS',cutoff)
        count+=credit['added'];errors+=credit['gaps']
    except (DartError,ValueError):errors.append('신용사건 공시 수집 미확인')
    if len(targets)>80:errors.append('사채 공시 80건 제한 · 이전 접수번호 추가 확인 필요')
    final=build(cid,cutoff,replay=False)
    if not final['inventory_source']:errors.append('정기보고서 미상환 사채 원문 미확보')
    if final['coverage']['count']>final['coverage']['terms']:errors.append('일부 회차 조건 미확인')
    LOG.info('ARGUS debt collection %s sources=%s rounds=%s terms=%s errors=%s',cid,count,final['coverage']['count'],final['coverage']['terms'],len(errors))
    return {'collected':count or int(bool(existing)),'errors':errors}
