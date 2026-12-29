"""Issuer-level debt schedules and credit warnings, using only published DART versions.

Balances are face amounts, not financial-statement carrying values. Optional
redemption is a scenario, never a certain cash flow. No future filing is used
in historical replays; missing terms or settlement confirmation stay unknown.
"""
import re
import asyncio
import logging
import hashlib
import json
import threading
from collections import defaultdict, OrderedDict
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from lxml import html
from . import db, store, credit_events, debt_stress, job_progress
from .finance import div
from .models import BundleIn, timestamp
from .parsing import expand_table, safe_zip_entries
from .dart import DartClient, DartError, DartUnavailable, save_document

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
    earlier=bool(re.search(r'매입\s*소각일\s*(?:하루|1일)\s*전까지\s*매입',text_))
    return [{'date':d,'amount':next(iter(a)),'basis':'매입·소각 약정',**({'payment_deadline':str(date.fromisoformat(d)-timedelta(days=1))} if earlier else {})} for d,a in sorted(result.items()) if len(a)==1]

def contract_fields(table,raw):
    """Only explicitly labelled values; raw text preserved for review."""
    fields={k:None for k in ('issue_amount','coupon_rate','maturity_rate','call_option','redemption_premium','security','covenant','purpose','facility_funds','operating_funds','issue_date')}
    for tr in table.xpath('.//tr'):
        c=[text(x) for x in tr.xpath('./td|./th|./te')]
        for i,label in enumerate(c[:-1]):
            label=compact(label)
            if '표면이자율' in label or '만기이자율' in label:
                val=c[i+1].strip().removesuffix('%').strip()
                if re.fullmatch(r'\d+(?:\.\d+)?',val):
                    fields['coupon_rate' if '표면' in label else 'maturity_rate']=float(val)
            if re.fullmatch(r'(?:\d+\.)?(?:사채의)?권면(?:\(전자등록\))?총액(?:\(원\))?',label):
                value=intwon(c[i+1])
                if value is not None:fields['issue_amount']=value
            if re.fullmatch(r'(?:\d+\.)?납입일',label):fields['issue_date']=day(c[i+1])
            for name,key in [('시설자금','facility_funds'),('운영자금','operating_funds')]:
                if label.startswith(name) and '(원)' in label:fields[key]=intwon(c[i+1])
    purpose=[]
    for tr in table.xpath('following::tr'):
        c=[text(x) for x in tr.xpath('./td|./th|./te')]
        if len(c)>=2 and any(re.search(r'자금\s*사용\s*목적|세부\s*사용\s*내역|사용\s*용도',x) for x in c[:-1]):
            purpose.append(c[-1][:350])
    if purpose:fields['purpose']=' / '.join(dict.fromkeys(purpose))[:500]
    elif fields['facility_funds'] is not None or fields['operating_funds'] is not None:
        fields['purpose']=' / '.join(f'{label} {fields[k]:,}원' for k,label in [('facility_funds','시설자금'),('operating_funds','운영자금')] if fields[k] is not None)
    # Prefer explicit amended clauses to a legacy empty summary-table cell.
    # The latter often remains '-' even after the substantive clause changes.
    for field,pattern in [('call_option',r'매도청구권|콜옵션|Call[- ]?Option'),('redemption_premium',r'상환할증금|조기상환수익률'),('security',r'담보제공|지급보증'),('covenant',r'재무약정|재무비율')]:
        m=re.search(pattern,raw,re.I)
        if m:fields[field]=raw[max(0,m.start()-25):m.end()+170].strip()
    security=re.search(r'\(\d+\)\s*담보\s*제공\s*(?:본건|본\s*사채|당사|발행회사)',raw)
    if security:
        end=re.search(r'\(\d+\)\s*(?:전환사채|기타|상환|매입)',raw[security.end():])
        stop=security.end()+end.start() if end else security.start()+1800
        fields['security']=raw[security.start():min(stop,security.start()+1800)].strip()
    premium=re.search(r'잔여\s*사채.{0,40}상환할증금.{0,15}증액',raw)
    if premium:fields['redemption_premium']=raw[premium.start():premium.end()+700].strip()
    return fields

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
             'terms_text':raw[:1500], 'court_amendment':bool(re.search(r'사채권자\s*집회.{0,30}법원\s*인가.{0,20}정정',text(root)[:30000])), 'eod_clauses':debt_stress.clause_candidates(raw),
            'contract_fields':contract_fields(table,raw)}

def notice_info(title,body):
    t=plain_title(title)
    if t not in ('사채권자집회소집','사채권자집회결의','상장채권관련기타주요사항'):return None
    root=root_of(body);s=text(root)
    if not re.search(r'사채|채권',s):return None
    rows={}
    for row in root.xpath('//tr'):
        cells=[text(c) for c in row.xpath('./td|./th|./te')]
        if len(cells)>=2:
            rows[re.sub(r'^\d+\.|\s','',cells[0])]=(cells[1],root.getroottree().getpath(row))
    # Use only the body of this notice, not its links to related notices.
    main=' '.join(v[0] for k,v in rows.items() if k in ('주요내용','결의사항','기타투자판단에참고할사항'))
    main=main or s
    bond=rows.get('상장채권명',(s,''))[0]
    m=re.search(r'(\d{1,4})\s*(CB|BW|EB)\b',bond,re.I)
    round_=int(m[1]) if m else None;kind=m[2].upper() if m else None
    changed=bool(re.search(r'조기\s*상환\s*청구권.{0,40}삭제|사채\s*(?:일부\s*)?조건\s*변경|매입.{0,15}소각',main))
    if not changed:return None
    breach=bool(re.search(r'매입\s*의무를\s*이행하지\s*못',main))
    pending=bool(re.search(r'인가.{0,40}확정.{0,30}(?:예정|후\s*발생)|인가.{0,20}신청.{0,10}예정',main))
    final=bool(re.search(r'인가.{0,180}확정.{0,50}(?:효력|발생)|확정되어.{0,30}효력',main) and not pending)
    approval=bool(re.search(r'인가(?:하였|했|\s*결정)|법원.{0,20}인가',main))
    status='finalized' if final else 'pending' if pending or approval or t=='사채권자집회결의' else 'meeting' if t=='사채권자집회소집' else 'unknown'
    if breach:status='breach'
    label='채권 매입 의무 미이행' if breach else '사채권자집회 소집' if t=='사채권자집회소집' else '사채권자집회 결의' if t=='사채권자집회결의' else '사채 조건 변경 효력 확정' if final else '사채 조건 변경 관련 공시'
    occurred=next((day(rows[k][0]) for k in ('결정(확인)일자','확인일자','집회일자') if k in rows and day(rows[k][0])),None)
    return {'round':round_,'kind':kind,'title':label,'breach':breach,'summary':main[:1000],
            'status':status,'occurred_at':occurred,'locator':rows.get('주요내용',rows.get('결의사항',('', '공시 주요내용')))[1],
            'obligations':mandatory(main),'put_deleted':bool(re.search(r'조기\s*상환\s*청구권.{0,40}삭제',main))}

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
            'published_on':doc['published_at'][:10],'reference_date':doc['reference_date'],'title':doc['title']}

def stored(cid,cutoff,*,include_content=True,provider=None):
    # Stream original filings, rather than materializing all large bodies
    # at once. Metadata-only collection checks never need to read raw text.
    fields='id,provider,title,url,external_id,reference_date,published_at'
    if include_content:fields+=',content'
    sql=f"SELECT {fields} FROM documents WHERE company_id=? AND scope='OFS' AND source_type='기업 공시' AND published_at<=? AND provider IN (?,?,?)"
    args=[cid,timestamp(str(cutoff)),INVENTORY,TERMS,NOTICE]
    if provider is not None:
        sql+=' AND provider=?';args.append(provider)
    with db.connection() as conn:
        for row in conn.execute(sql+' ORDER BY published_at,id',args):
            yield dict(row)

# Cache only deterministic parsed text, never raw filings or a risk verdict.
# Content changes (including corrections) necessarily have a different key.
# Serialized results are immutable and each consumer gets an independent copy.
_PARSED_LOCK=threading.Lock()
_PARSED=OrderedDict()
_PARSED_MAX_BYTES=8_000_000
_PARSED_MAX_ENTRIES=96
_parsed_bytes=0

def parse_body(provider,title,body):
    global _parsed_bytes
    # Inventory extraction does not depend on the title.
    parser_title='' if provider==INVENTORY else plain_title(title) if provider==TERMS else title
    key=(provider,parser_title,hashlib.sha256(body.encode('utf-8')).digest())
    with _PARSED_LOCK:
        cached=_PARSED.get(key)
        if cached is not None:_PARSED.move_to_end(key)
    if cached is not None:return json.loads(cached)
    if provider==INVENTORY:parsed=inventory_rows(body)
    elif provider==TERMS:
        kind=KINDS.get(parser_title)
        parsed=terms_from(body,kind) if kind else None
    else:parsed=notice_info(title,body)
    try:encoded=json.dumps(parsed,ensure_ascii=False,allow_nan=False).encode('utf-8')
    except (TypeError,ValueError):return parsed
    if len(encoded)<=min(_PARSED_MAX_BYTES,1_000_000):
        with _PARSED_LOCK:
            old=_PARSED.pop(key,None)
            if old is not None:_parsed_bytes-=len(old)
            _PARSED[key]=encoded;_parsed_bytes+=len(encoded)
            while len(_PARSED)>_PARSED_MAX_ENTRIES or _parsed_bytes>_PARSED_MAX_BYTES:
                _,evicted=_PARSED.popitem(last=False);_parsed_bytes-=len(evicted)
    return parsed

def cash_snapshot(cid,cutoff,demo=False,scope='OFS'):
    fin=store.financials(cid,str(cutoff),scope,True,demo,True)
    cash=[f for f in fin.index.values() if f['metric']=='cash' and f['basis']=='instant' and f['value'] is not None and f['reference_date']<=str(cutoff)]
    if not cash:return {}
    f=max(cash,key=lambda v:(v['fiscal_year'],v['quarter'],v['published_at']))
    y,q=f['fiscal_year'],f['quarter']
    v=fin.report(y,q,'ttm')['values']
    return {'date':str(date(y,q*3,[31,30,30,31][q-1])),'published_on':f['published_at'][:10],'cash':v['cash'],'available_cash':v['available_cash'],
            'current_ratio':v['current_ratio'],'working_capital':v['current_assets']-v['current_liabilities'] if v['current_assets'] is not None and v['current_liabilities'] is not None else None,
            'cfo':v['cfo'],'restricted_cash':v['restricted_cash'],'receivables':v['receivables'],'inventory':v['inventory'],'payables':v['payables'],'quick_ratio':v['quick_ratio'],'dso':v['dso'],'dio':v['dio'],'dpo':v['dpo'],'fcf':v['fcf'],'equity':v['equity'],'credit_line':v['credit_line'],'debt_due_12m':v['debt_due_12m'],'short_debt':v['short_debt'],'current_long_debt':v['current_long_debt'],'source_ids':list(fin.used),'scope':scope}

def build(cid,cutoff,demo=False,replay=True,prepared=None,settings=None,include_notes=True):
    cutoff=date.fromisoformat(str(cutoff))
    if prepared is None:
        prepared=[]
        for doc in stored(cid,cutoff) if not demo else []:
            body=doc.pop('content')
            parsed=parse_body(doc['provider'],doc['title'],body)
            prepared.append(doc|{'parsed':parsed})
    docs=[d for d in prepared if d['published_at']<=timestamp(str(cutoff))]
    # Latest periodic report only. If its inventory cannot be parsed, do not
    # quietly assume zero or revive a previously redeemed instrument.
    inventories=[d for d in docs if d['provider']==INVENTORY and d['reference_date']<=str(cutoff)]
    inv=max(inventories,key=lambda d:(d['reference_date'],d['published_at'],d['id']),default=None)
    instruments=[x|source(inv) for x in (inv['parsed'] or [])] if inv else []
    terms={};histories=defaultdict(list);pending={};notices=[]
    ordered=sorted(docs,key=lambda d:(d['published_at'],d['id']))
    # Same-day approval notices must be considered before a corrected issuance
    # document; publication ordering within a day is not reliably available.
    for doc in ordered:
        if doc['provider']==NOTICE and (n:=doc['parsed']):
            notices.append(n|source(doc))
    for doc in ordered:
        if doc['provider']!=TERMS:continue
        kind=KINDS.get(plain_title(doc['title']))
        if not kind or not (term:=doc['parsed']):continue
        k=(kind,term['round'])
        previous=terms.get(k)
        # A correction cannot be made effective solely by a pending meeting
        # or court approval. Match the exact instrument and preceding notice.
        prior=[n for n in notices if (n['kind'],n['round'])==k and n['published_on']<=doc['published_at'][:10] and n['status'] in ('pending','finalized')]
        last=max(prior,key=lambda n:(n['published_on'],n['source_id']),default=None)
        changed=bool(previous and (previous.get('put_status')!=term.get('put_status') or previous.get('obligations')!=term.get('obligations') or previous.get('contract_fields')!=term.get('contract_fields')))
        awaiting=bool((last and last['status']=='pending' or term.get('court_amendment') and not (last and last['status']=='finalized')) and changed)
        if not previous and (last and last['status']=='pending' or term.get('court_amendment') and not (last and last['status']=='finalized')) and term.get('put_status')=='삭제':awaiting=True
        version=term|source(doc)|{'pending_effect':awaiting}
        histories[k].append(source(doc)|{f:version.get(f) for f in ('locator','put_status','first_put','obligations','contract_fields','pending_effect')})
        if awaiting:
            pending[k]=version
        else:
            terms[k]=version
            pending.pop(k,None)
    # Apply amendments only after an explicitly final notice for the same round.
    for k,v in pending.items():
        finals=[n for n in notices if (n['kind'],n['round'])==k and n['status']=='finalized' and n['published_on']>=v['published_on']]
        if finals:
            n=min(finals,key=lambda n:(n['published_on'],n['source_id']))
            terms[k]=v|{'pending_effect':False,'effective_on':n.get('occurred_at') or n['published_on'],'effective_source_id':n['source_id']}
    for k,term in terms.items():
        term['history']=histories[k]
        # Later actual breach confirms the annual obligation when the amended
        # issuance extraction lacked the schedule: no obligation on mere proposal.
        for n in notices:
            if (n['kind'],n['round'])!=k or n['status'] not in ('finalized','breach'):continue
            if n['published_on']<term['published_on']:continue
            if n['obligations'] and not term.get('obligations'):
                term['obligations']=[ob|{'source_id':n['source_id'],'published_on':n['published_on']} for ob in n['obligations']]
    # A bare finalized notice confirms deletion, but cannot invent the
    # missing amendment amounts. Invalidate any stale put option separately.
    for n in notices:
        k=(n['kind'],n['round'])
        if k not in terms or n['status']!='finalized' or not n.get('put_deleted'):continue
        current=terms[k]
        if n['published_on']>=current['published_on']:
            current.update(put_status='삭제',first_put=None,repeat_months=None,effective_source_id=n['source_id'],effective_on=n.get('occurred_at') or n['published_on'])
    # Use the confirmed current inventory as the issuer's balance. A missing
    # or older term filing must not invent a new bond balance.
    credit=credit_events.confirmed([r for r in store.records(cid,str(cutoff),True,demo) if r['published_at']<=timestamp(str(cutoff))])
    outcome=[r for r in credit if r['payload']['event_type'] in credit_events.OUTCOME_TYPES]
    eventlist=[r['payload']|{'source_id':r['document_id'],'published_on':r['payload'].get('published_on') or r['published_at'][:10]} for r in credit]
    accelerated={}
    # Default (actual unpaid principal+interest) supersedes acceleration's listed balance,
    # regardless of order of filings. Keep the latest event of each type.
    for e in sorted(eventlist,key=lambda e:(e['event_type']=='default',e['published_on'],e['source_id'])):
        if e['event_type'] not in ('default','acceleration'):continue
        details=e.get('debt_details',{})
        items=[]
        for inst in details.get('instruments',[]):
            kind='CB' if '전환사채' in inst.get('instrument','') else 'BW' if '신주인수권부사채' in inst.get('instrument','') else 'EB' if '교환사채' in inst.get('instrument','') else None
            if kind:items.append((kind,inst['round'],inst.get('unpaid_principal'),inst.get('unpaid_total')))
        if details.get('bond_round'):
            kind={'전환사채(CB)':'CB','신주인수권부사채(BW)':'BW','교환사채(EB)':'EB'}.get(details.get('instrument'))
            if kind:items.append((kind,details['bond_round'],details.get('listed_balance'),None))
        for kind,round_,principal,total in items:
            if principal is None and total is None:continue
            accelerated[(kind,round_)]={'kind':kind,'round':round_,'source_id':e['source_id'],
                'amount':principal,'principal':principal,'total':total if total is not None else principal,
                'event_type':e['event_type'],'date':e.get('occurred_at') or e['published_on'],
                'published_on':e['published_on'],'basis':'공시 미지급 원리금' if e['event_type']=='default' else '공시 기한이익 상실 원금',
                'status':'사건 확인 · 이후 상환 여부 미확인'}
    immediate=[v|{'amount':v['total']} for v in accelerated.values() if v['date']<=str(cutoff)]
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
            past.append(base|entry|{'basis':'신용사건 공시','status':'기한이익 상실·미지급 확인 · 잔존 여부 미확인'})
            continue
        for ob in (term or {}).get('obligations',[]):
            item=base|ob|{'source_id':ob.get('source_id',term['source_id']),'published_on':ob.get('published_on',term['published_on'])}
            breach=next((n for n in reversed(notices) if n['breach'] and (n['kind'],n['round'])==(x['kind'],x['round']) and n['occurred_at'] and ob['date']<=n['occurred_at'] and ob['date'][:4]==n['occurred_at'][:4] and any(a['date']==ob['date'] and a['amount']==ob['amount'] for a in n['obligations'])),None)
            if ob['date']<str(cutoff):
                if breach and amount:
                    unpaid=min(amount,ob['amount'])
                    immediate.append(item|{'amount':unpaid,'total':unpaid,'principal':unpaid,'source_id':breach['source_id'],'published_on':breach['published_on'],'event_type':'covenant_breach','basis':'매입·소각 의무 미이행 공시','status':'후속 이행 미확인'})
                    amount-=unpaid
                    past.append(item|{'source_id':breach['source_id'],'status':'공시 미이행 확인 · 후속 이행 미확인'})
                else:past.append(item|{'status':'이행 여부 별도 확인'})
                continue
            if ob['date']>x['maturity']:continue
            remaining=min(amount,ob['amount'])
            if remaining:
                scheduled.append(item|{'amount':remaining,'date':max(str(cutoff),ob.get('payment_deadline',ob['date']))});amount-=remaining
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
    bands,clauses,cross_edges=debt_stress.stress(instruments,scheduled,puts,immediate,own,cutoff,bool(instruments),past=past)
    for clause in clauses:
        condition=clause['condition']
        matching=[e for e in eventlist if e['event_type']==condition and condition in ('rehabilitation','bankruptcy')]
        if matching:
            clause['status']='관련 발생 사건 공시 확인 · 계약 발동 검토 필요'
            clause['event_source_ids']=[e['source_id'] for e in matching]
    for b in bands:
        b['source_ids']=sorted(set(b['source_ids']+own.get('source_ids',[])+([inv['id']] if inv else [])))
    schedule_groups={}
    for freq in ('month','quarter','year'):
        grouped=defaultdict(lambda:{'scheduled':0,'put':0,'immediate':0,'source_ids':set()})
        for label,items in (('scheduled',scheduled),('put',[x for x in puts if x['next_confirmed']]),('immediate',immediate)):
            for item in items:
                d=date.fromisoformat(item['date'])
                period=d.strftime('%Y-%m') if freq=='month' else f'{d.year} Q{(d.month-1)//3+1}' if freq=='quarter' else str(d.year)
                g=grouped[period];g[label]+=item['amount'];g['source_ids'].add(item['source_id'])
        schedule_groups[freq]=[{'period':period,**{k:sorted(v) if k=='source_ids' else v for k,v in g.items()}} for period,g in sorted(grouped.items())]
    signals=[]
    if outcome:signals.append({'level':'사건 확인','title':'채무불이행·회생절차·파산 신청 공식 공시','code':'D00','source_ids':[outcome[-1]['document_id']]})
    if any(e['event_type'] in ('covenant_breach','acceleration') for e in eventlist):
        signals.append({'code':'D01','level':'심각','title':'채무약정 미이행·기한이익 상실','source_ids':[e['source_id'] for e in eventlist if e['event_type'] in ('covenant_breach','acceleration')]})
    for b in bands:
        if b['coverage'] is not None and b['coverage']<debt_stress.THRESHOLDS['coverage_warning_pct']:
            level='심각' if b['days']<=debt_stress.THRESHOLDS['near_term_days'] and b['coverage']<debt_stress.THRESHOLDS['coverage_critical_pct'] else '경계'
            signals.append({'code':'D02','level':level,'title':f"{b['days']}일 이내 공시 원금·매입액 대비 본사 현금 부족 ({b['coverage']:.2f}%)",'source_ids':b['source_ids']+own.get('source_ids',[])});break
    if own.get('current_ratio') is not None and own['current_ratio']<100:
        signals.append({'code':'D03','level':'심각' if own['current_ratio']<50 else '경계','title':f"별도 유동비율 {own['current_ratio']:.1f}%",'source_ids':own['source_ids']})
    if notices:signals.append({'code':'D04','level':'주의','title':'사채 조건 변경·채권자집회 공시','source_ids':[notices[-1]['source_id']]})
    if puts and cash is not None:
        at_risk=[x for x in puts if str(cutoff)<=x['date']<=str(cutoff+timedelta(days=365)) and x['amount']>cash]
        if at_risk:signals.append({'code':'D05','level':'경계','title':'12개월 내 조기상환청구 가능액이 본사 현금 초과','source_ids':[x['source_id'] for x in at_risk]+own['source_ids']})
    # Conditional concentration is an early-warning indicator, not a confirmed default.
    if bands and cash is not None:
        sensitivity=bands[0]['scenarios'][-1]
        if sensitivity['gap'] is not None and sensitivity['gap']>0:
            signals.append({'code':'DS06','level':'주의','title':f"최대 단일 사채 즉시상환 가정 시 현금 부족 {sensitivity['gap']/100_000_000:,.2f}억원 (발동 가능성 미판정)",'source_ids':sensitivity['source_ids']+own.get('source_ids',[])})
        for h in bands:
            scenario=h['scenarios'][1]
            if scenario['gap'] is not None and scenario['gap']>0:
                signals.append({'code':'DS07','level':'경계','title':f"{h['days']}일 풋옵션 전액 행사 가정 시 현금 부족 {scenario['gap']/100_000_000:,.2f}억원",'source_ids':scenario['source_ids']+own.get('source_ids',[])})
                break
    if bands:
        for i,code in ((2,'DS08'),(3,'DS09'),(4,'DS10')):
            sc=bands[0]['scenarios'][i]
            if sc['gap'] is not None and sc['gap']>0:
                signals.append({'code':code,'level':'경계','title':f"{sc['name']} 시 현금 부족 {sc['gap']/100_000_000:,.2f}억원 (조건부)",'source_ids':sc['source_ids']+own.get('source_ids',[])})
    order={'사건 확인':4,'심각':3,'경계':2,'주의':1}
    result={'as_of':str(cutoff),'grade':max((s['level'] for s in signals),key=order.get,default='미판정' if not instruments or not own else '탐지 신호 없음'),
            'cash':own,'consolidated':consolidated,'inventory_source':source(inv) if inv else None,'instruments':instruments,
            'scheduled':scheduled,'schedule_groups':schedule_groups,'past':past,'puts':puts,'immediate':immediate,'contract_clauses':clauses,'cross_edges':cross_edges,'bands':bands,'events':eventlist,'notices':notices,'signals':signals,
            'coverage':{'inventory':bool(instruments),'terms':sum(bool(x['terms']) for x in instruments),'put_known':sum(x['put_status']!='미확인' for x in instruments),'count':len(instruments)},
            'limitations':['회차별 공시 미상환 액면 원금 기준. 이자·상환할증·비공개 약정·일반 차입금은 별도 확인 필요.',
                           '공시일 기준 이전 자료만 사용. 보고일 이후의 현금 변동·사채 상환 및 전환은 별도 확인 필요. 풋옵션 반복 주기가 명시된 경우 계약상 다음 가능일을 산출(영업일 보정 제외).',
                           '선택 기준일 최근 공시 원금에서 미래 매입액을 동일 액면 감축으로 가정한 원금 일정. 매입단가 및 상환할증은 미반영. 스트레스는 동일 회차 원금 중복을 제외.',
                           '현금 부족액은 확인된 사채 일정·신용사건 공시액과 최근 별도 현금만 비교한 값. 일반 차입금·현금흐름·미사용 한도 미포함이며 전체 부족액 또는 부도확률이 아님.',
                           '사용제한액 미확인 시 현금성자산 전체를 상한으로 사용하므로 산출 부족액은 현금 기준 하한. 0원은 확인분에 한정되며 상환능력 확정이 아님.',
                           '기한이익 상실·실제 미지급 공시액은 즉시 상환 부담으로 별도 계산하며, 이후 상환·회생계획 확정 여부 확인 필요. 조건 후보나 교차 연결은 검토 근거이며 연쇄 금액을 임의 산정하지 않음.',
                           '영업현금흐름 민감도는 최신 공시 TTM × 일수/365 단순 가정. 영업현금흐름이나 신규 조달을 실제 확보된 재원으로 간주하지 않음.', '회생 신청 이후 기존 일정은 변동될 수 있습니다. 회차가 확인된 기한이익 상실·미지급 사채는 미래 일정에서 제외합니다.']}
    from . import liquidity
    dynamic=liquidity.project(result,cutoff,settings)
    dynamic['contractual']=liquidity.note_view(cid,cutoff,own,result['inventory_source'],demo) if include_notes else {}
    # Additional warning reveals estimated timing that static coverage cannot see.
    # It never asserts a default and never upgrades from missing data alone.
    base=dynamic['scenarios'][0]
    if base['first_gap'] and base['max_gap'] and own.get('cfo') is not None and not any(s['code']=='D02' for s in signals):
        signals.append({'code':'DL01','level':'경계' if base['first_gap']<=str(cutoff+timedelta(days=90)) else '주의',
                        'title':f"부분 추정 현금흐름에서 {base['first_gap']}부터 부족 가능 · 최대 {base['max_gap']/100_000_000:,.2f}억원",
                        'source_ids':dynamic['source_ids']})
    result['grade']=max((s['level'] for s in signals),key=order.get,default=result['grade'])
    result['dynamic']=dynamic
    if replay:
        from . import deep_analysis
        try:
            result['deep_analysis']=deep_analysis.debt(result,store.documents(cid,str(cutoff),True,demo))
        except (ValueError,TypeError,KeyError,AttributeError,IndexError,ArithmeticError) as exc:
            LOG.warning('Deep debt analysis unavailable: %s',type(exc).__name__)
            result['deep_analysis']={'status':'unverified','message':'심층 사건 구조화 실패 · 기존 채무 분석 유지','as_of':str(cutoff),'scope':'OFS'}
        ds={d['published_at'][:10] for d in docs}
        ds|={o['published_on'] for o in eventlist}
        # UTC day is the same for normal KST end-of-day publication timestamps.
        ds|={f['published_at'][:10] for f in store.facts(cid,str(cutoff),'OFS',True,demo,True) if f['metric']=='cash'}
        replayed=[]
        anchors=set()
        for y in range(max(2000,cutoff.year-1),cutoff.year+1):
            anchors.update(str(date(y,m,last)) for m,last in ((3,31),(6,30),(9,30),(12,31)) if date(y,m,last)<=cutoff)
        for e in eventlist:
            if e['event_type'] in credit_events.OUTCOME_TYPES and e.get('occurred_at'):
                anchors.add(str(date.fromisoformat(e['occurred_at'])-timedelta(days=1)))
        for d in sorted(set(sorted(ds)[-18:])|anchors):
            r=build(cid,d,demo,replay=False,prepared=prepared,include_notes=False)
            if r['cash'] or r['signals'] or d in anchors:
                replayed.append({'date':d,'grade':r['grade'],'cash':r['cash'].get('cash'),'due_90':r['bands'][1]['due'],'coverage_90':r['bands'][1]['coverage'],'gap_30':r['bands'][0]['cash_gap'],'stress_gap_30':r['bands'][0]['scenarios'][-1]['gap'],'signals':r['signals'],'dynamic':r['dynamic']['summary']})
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
    async with DartClient() as client:
        return await _collect(cid,cutoff,client)

async def _collect(cid,cutoff,client):
    job_progress.step('debt','기업 및 보관 사채 공시 확인 중')
    c=store.company(cid);errors=[];count=0
    if not c.get('corp_code'):
        await client.ensure_catalog();c=store.company(cid)
    if not c.get('corp_code'):raise DartError('기업 고유번호 미확인')
    existing={(d['provider'],d['external_id']) for d in stored(cid,cutoff,include_content=False)}
    async def save(provider,filing,body,reference):
        receipt=filing['rcept_no'];published=day(receipt[:4]+'-'+receipt[4:6]+'-'+receipt[6:8])
        await save_document(BundleIn(document={'company_id':cid,'provider':provider,'title':filing['report_nm'],'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,'scope':'OFS','external_id':receipt,'published_at':published,'reference_date':reference,'source_type':'기업 공시','content':body}))
        existing.add((provider,receipt))
    end=cutoff.strftime('%Y%m%d')
    job_progress.step('debt','채무 관련 공시 목록 조회 중')
    filings=await client.disclosures(c['corp_code'],(cutoff-timedelta(days=550)).strftime('%Y%m%d'),end)
    eligible=[f for f in filings if re.fullmatch(r'\d{14}',f.get('rcept_no','')) and f['rcept_no'][:8]<=end and '철' not in f.get('rm','')]
    periodic={}
    for f in eligible:
        m=re.search(r'(?:사업|반기|분기)보고서\s*\((20\d{2})\.(03|06|09|12)\)',f.get('report_nm',''))
        if m:
            y,month=map(int,m.groups());key=(y,month//3)
            if key not in periodic or periodic[key]['rcept_no']<f['rcept_no']:periodic[key]=f
    # Four latest public periods supply point-in-time financial history.
    for (y,q),f in sorted(periodic.items(),reverse=True)[:5]:
        job_progress.step('debt','현금·유동성 주석 및 미상환 사채 확인 중',period=f'{y}년 Q{q}')
        receipt=f['rcept_no']; ref=f'{y}-{["03-31","06-30","09-30","12-31"][q-1]}'
        for scope in ('OFS','CFS'):
            try:
                current=await asyncio.to_thread(store.financials,cid,str(cutoff),scope,True,False,True)
                if current.value('cash',y,q,'ytd') is None:
                    r=await client.sync(cid,y,q,scope,str(cutoff))
                    if r.get('status')=='collected':count+=1
                    else:errors.append(f'{ref} {scope} 현금 공시 {r.get("status")}')
            except (DartError,ValueError) as e:errors.append(f'{ref} {scope} 현금 수집 미확인')
        try:
            notes=await client.document(cid,receipt,'OFS',prefer_viewer=True)
            if notes.get('status')!='extracted':errors.append(ref+' 유동성 주석 미확인')
        except (DartError,ValueError):errors.append(ref+' 유동성 주석 미확보')
        if (INVENTORY,receipt) not in existing:
            try:
                nodes=await client.viewer_nodes(receipt)
                headings=[h for h in SECTIONS if sum(t==h for t,p in nodes)==1]
                body=None;rounds=[]
                for heading in headings:
                    body=await client.viewer_section(receipt,heading)
                    rounds=await asyncio.to_thread(parse_body,INVENTORY,'',body)
                    if rounds:break
                if body is None:
                    body=await filing_body(client,receipt)
                    rounds=await asyncio.to_thread(parse_body,INVENTORY,'',body)
                await save(INVENTORY,f,body,ref);count+=1
                LOG.info('ARGUS debt inventory %s %s rounds=%s',cid,ref,len(rounds))
            except (DartError,ValueError):errors.append(ref+' 미상환 사채 원문 미확보')
    for f in eligible:
        m=re.search(r'(?:사업|반기|분기)보고서\s*\((20\d{2})\.(03|06|09|12)\)',f.get('report_nm',''))
        if not m or (INVENTORY,f['rcept_no']) in existing:continue
        y,mo=map(int,m.groups());ref=f'{y}-{["03-31","06-30","09-30","12-31"][mo//3-1]}'
        try:
            body=None;rounds=[]
            for heading in SECTIONS:
                try:
                    body=await client.viewer_section(f['rcept_no'],heading)
                    rounds=await asyncio.to_thread(parse_body,INVENTORY,'',body)
                    if rounds:break
                except (DartError,ValueError):continue
            if body is not None and rounds:
                await save(INVENTORY,f,body,ref);count+=1
        except (DartError,ValueError):errors.append(ref+' 과거 공시 버전 미확보')
    # A current bond may have been issued before this year's disclosure window.
    # Query around each original issue date, then also process the latest
    # amendments from the one-year window. No news or synthetic contract dates.
    job_progress.step('debt','사채 발행 이력 및 계약 원문 탐색 중')
    instruments=await asyncio.to_thread(lambda:[x for d in stored(cid,cutoff,provider=INVENTORY) for x in parse_body(INVENTORY,d['title'],d['content'])])
    months=sorted({x['issue_date'][:7] for x in instruments if x['issue_date']<str(cutoff-timedelta(days=365))})
    for m in months[:12]:
        base=date.fromisoformat(m+'-01')
        try:
            prior=await client.disclosures(c['corp_code'],(base-timedelta(days=60)).strftime('%Y%m%d'),min(cutoff,base+timedelta(days=45)).strftime('%Y%m%d'))
            eligible.extend(f for f in prior if re.fullmatch(r'\d{14}',f.get('rcept_no','')) and f['rcept_no'][:8]<=end and '철' not in f.get('rm',''))
        except DartError:errors.append(m+' 발행 공시 검색 미확인')
    targets={f['rcept_no']:f for f in eligible if plain_title(f.get('report_nm','')) in set(KINDS)|{'사채권자집회소집','사채권자집회결의','상장채권관련기타주요사항'}}
    for receipt,f in sorted(targets.items(),reverse=True)[:80]:
        job_progress.step('debt','발행·정정·사채권자집회 공시 확인 중')
        title=plain_title(f['report_nm']); provider=TERMS if title in KINDS else NOTICE
        if (provider,receipt) in existing:continue
        try:
            body=await filing_body(client,receipt,(title,))
            await save(provider,f,body,day(receipt[:4]+'-'+receipt[4:6]+'-'+receipt[6:8]));count+=1
        except (DartError,ValueError):errors.append(receipt+' 사채 공시 원문 미확보')
    try:
        job_progress.step('debt','채무불이행·신용사건 공시 확인 중')
        credit=await client.credit_disclosures(cid,'OFS',cutoff)
        count+=credit['added'];errors+=credit['gaps']
    except (DartError,ValueError):errors.append('신용사건 공시 수집 미확인')
    if len(targets)>80:errors.append('사채 공시 80건 제한 · 이전 접수번호 추가 확인 필요')
    job_progress.step('debt','채무 계약과 상환 근거 대조 중')
    final=await asyncio.to_thread(build,cid,cutoff,replay=False)
    if not final['inventory_source']:errors.append('정기보고서 미상환 사채 원문 미확보')
    if final['coverage']['count']>final['coverage']['terms']:errors.append('일부 회차 조건 미확인')
    LOG.info('ARGUS debt collection %s sources=%s rounds=%s terms=%s errors=%s',cid,count,final['coverage']['count'],final['coverage']['terms'],len(errors))
    return {'collected':count or int(bool(existing)),'errors':errors}

