"""Conservative, point-in-time causal analysis over verified filing artifacts.

Text is attributed to its issuer, never treated as independently verified
economic causality. Arithmetic decomposition is distinct from causal proof.
Missing evidence is a first-class result, not a generated explanation.
"""
import re
from collections import defaultdict
import math
from . import causal_graph

DOMAINS={
 'financial':('재무·손익','매출·이익·현금흐름 변동','판매량·단가·제품 구성·환율 및 비용 세부 내역'),
 'business':('사업구조','사업부문·제품·지역별 변화','제품별 판매량·단가, 고객·공급처, 신규·철수 사업 관련 공시'),
 'risk':('재무위험','유동성 및 자금조달 변화','자금 사용 목적, 재무약정, 차입 및 담보·보증 계약, 감사보고서'),
 'production':('생산·투자','생산능력·가동률·설비투자 변화','설비별 가동률 산식, 투자 목적·재원과 생산계획'),
 'research':('연구개발·기술','연구비와 기술사업화 변화','연구개발 과제·사업화 실적, 특허 공개 원문 및 제품 연계'),
 'governance':('경영진·지배구조','임원 및 주주 구성 변화','임원 선임·해임, 최대주주 변경, 계열 거래 관련 공시'),
 'industry':('산업·경쟁환경','산업 변화의 기업별 전달 경로','공개일이 확인되는 산업 통계, 시장 수요·원재료·경쟁사 자료'),
}
TOPICS={
 'financial':r'매출(?:액)?|영업이익|영업손익|영업손실|당기순이익|당기순손실|당기순손익|금융비용|금융원가|원가|수익성|현금흐름|판매량|판매단가',
 'business':r'매출|사업부문|고객|공급업체|사업\s*(?:철수|진출|중단)|제품',
 'risk':r'차입금|유동성|자금조달|현금흐름|채무|계속기업|운전자본',
 'production':r'생산능력|생산실적|가동률|설비투자|증설|생산시설|생산량',
 'research':r'연구개발|기술개발|특허|사업화|연구비',
 'governance':r'경영진|임원|대표이사|최대주주|지배구조|계열사',
 'industry':r'원재료|전방산업|수요|공급과잉|경쟁|시장|규제|환율',
}
REASON=re.compile(r'때문에|기인(?:하|되)|(?:으로|로)\s*인해|(?:에|의)\s*따(?:라|른)|영향으로|원인(?:은|으로)|요인(?:은|으로)|결과로')
CHANGE=re.compile(r'증가|감소|개선|악화|상승|하락|확대|축소|중단|전환|적자|흑자|변동|변경|저하|상실|부족|둔화|회복|철수|진출')
# Exclude forward-looking and hypothetical clauses, denials and generic risks.
UNSAFE=re.compile(r'예상|전망|가능성|우려|예정|계획|목표|경우|가정|수 있|수있|위험이 있|않았|않습|아니|미확인|불확실|검토 중|정정\s*전|아닙|없을|인하여도|목적으?로')
FACT='확인된 사실 및 원인'
INFER='합리적 추론'
UNKNOWN='미확인 사항'

def money(n):
    return f'{n/100_000_000:,.2f}억원'

def refs(ids,evidence,docs):
    out=[];seen=set()
    for key in ids or []:
        e=evidence.get(key,{})
        for cell in (e.get('cells') or [e]):
            d=docs.get(cell.get('document_id') or e.get('document_id'))
            if not d:continue
            locator=cell.get('locator') or e.get('locator')
            if not locator:continue
            k=(d['id'],locator)
            if k in seen:continue
            seen.add(k)
            out.append({'document_id':d['id'],'title':d['title'],'published_on':d['published_at'][:10],
                        'reference_date':d.get('reference_date'),'locator':locator,'url':d.get('url')})
    return out[:12]

def claim(text,classification,refs=()):
    refs=list(refs)
    if classification!=UNKNOWN and not refs:return None
    return {'text':text,'classification':classification,'sources':refs}

def case(domain,title):
    return {'domain':domain,'title':title,'phenomenon':[],'direct_causes':[],'root_causes':[],
            'relationships':[],'structural':[],'impacts':[],'prospects':[],'gaps':[]}

def add(c,stage,text,kind,sources=()):
    v=claim(text,kind,sources)
    if v and v not in c[stage]:c[stage].append(v)

def finish(c):
    if not c['phenomenon']:add(c,'phenomenon','선택 기간에 해당하는 검증된 현상·비교 자료를 아직 확보하지 못했습니다.',UNKNOWN)
    if not c['direct_causes']:add(c,'direct_causes','현상을 계산할 수 있더라도 공시가 설명하는 직접 원인은 아직 검증하지 못했습니다.',UNKNOWN)
    if not c['root_causes']:add(c,'root_causes','선행 사건과 직접 원인의 연결을 뒷받침하는 독립적인 근거가 부족합니다.',UNKNOWN)
    if not c['structural']:add(c,'structural','일시적·구조적 변화 판정은 미확인입니다. 지속성 및 반복 원인의 추가 검증이 필요합니다.',UNKNOWN)
    if not c['prospects']:add(c,'prospects','개선·악화 조건을 검증할 미래 계약·수요·사업계획 자료가 부족합니다. 확률은 산출하지 않습니다.',UNKNOWN)
    return c

def reasons(notes,docs):
    """Only complete bounded sentences with explicit causal language, target
    and change. Preserve section location and exact reporting attribution.
    No causal link is inferred from separate keywords or adjacent sentences.
    """
    out=defaultdict(list);seen=set()
    for n in notes:
        doc=docs.get(n['document_id'])
        if not doc:continue
        for line in n['body'].splitlines():
            for s in re.split(r'(?<=[다음됨임])\.[ \t]+|[。\n]',line):
                s=' '.join(s.split())
                if not 25<=len(s)<=450 or s in seen or re.search(r'\|\s*|\t',s) or UNSAFE.search(s):continue
                if not REASON.search(s) or not CHANGE.search(s):continue
                # Reject fragments without a declarative ending or a comparison verb.
                if not re.search(r'(?:하였|했|되었|됐|하였으며|하였고|있었|나타났|하였다|입니다|입니|합니다|하였습니다|되었다|하였다|됨|함|증가하|감소하|증가했|감소했|증가했|감소했)',s):continue
                src=refs(['n'],{'n':n},docs)
                if not src:continue
                seen.add(s)
                for domain,p in TOPICS.items():
                    if re.search(p,s) and len(out[domain])<4:
                        out[domain].append((s,src))
    return out

def build(data,notes,docs,extra_notes=(),extra_sources=()):
    evidence=data['evidence'];docmap={d['id']:d for d in docs if d['published_at'][:10]<=data['as_of'][:10] and d.get('scope',data['scope'])==data['scope']}
    get=lambda ids:refs(ids,evidence,docmap)
    cases={key:case(key,meta[1]) for key,meta in DOMAINS.items()}
    for f in data['findings']:
        domain=('risk' if f['title'] in ('단기 유동성','자본 잠식 상태 확인 필요') else
                'production' if f['title']=='투자와 내부 현금조달' else 'financial')
        if len(cases[domain]['phenomenon'])>=5:continue
        add(cases[domain],'phenomenon',f['title']+' — '+f['fact'],FACT,get(f['evidence_ids']))
    f=cases['financial'];bridge=data['profit_bridge']
    if bridge.get('effects') and math.isclose(sum(x['amount'] for x in bridge['effects']),bridge['change'],abs_tol=1,rel_tol=0):
        for effect in sorted(bridge['effects'],key=lambda e:-abs(e['amount'])):
            if effect['amount']:
                add(f,'direct_causes',f"{effect['label']} {money(effect['amount'])} (영업이익 증감의 회계적 기여분; 경제적 원인과 구분)",FACT,get(effect['evidence_ids']))
    # Join reconciled business rows only on the existing validated comparable
    # definition; no adding overlapping product/segment or regional totals.
    for g in data.get('business',[]):
        b=next((x for x in g.get('bridges',[]) if x['year']==data['year']),None)
        if not b or not b['effects'] or abs(sum(x['value'] for x in b['effects'])-b['change'])>1:continue
        c=cases['business']
        for effect in b['effects'][:3]:
            src=get(effect['evidence_ids']+b['evidence_ids'])
            if effect['value']:
                txt=f"{g['label']} · {effect['name']} 매출 증감 {money(effect['value'])}. 분류별 산술 기여분이며 가격·수량 효과는 미확인."
                add(c,'phenomenon',txt,FACT,src);add(f,'impacts',txt,FACT,src)
    current=next((x for x in data.get('operations',[]) if x['year']==data['year']),{})
    previous=next((x for x in data.get('operations',[]) if x['year']==data['year']-1),{})
    for key,label in [('rd_total','연구개발비 총계')]:
        a=current.get('rd',{}).get(key);b=previous.get('rd',{}).get(key)
        if a and b and current.get('rd_ratio_scope')==previous.get('rd_ratio_scope'):
            add(cases['research'],'phenomenon',f"{label} {money(b['value'])} → {money(a['value'])} (증감 {money(a['value']-b['value'])}).",FACT,get(a['evidence_ids']+b['evidence_ids']))
    def identity(x):
        return tuple(x.get(k) for k in ('branch','site','product','item','item_kind','metric','basis','unit'))
    a=defaultdict(list);b=defaultdict(list)
    for p in current.get('production',[]):a[identity(p)].append(p)
    for p in previous.get('production',[]):b[identity(p)].append(p)
    for k,v in a.items():
        if len(v)!=1 or len(b[k])!=1 or not k[-1] or not k[-2] or '미확인' in str(k[-2]):continue
        x,y=v[0],b[k][0]
        if x.get('value') is None or y.get('value') is None or x['value']==y['value']:continue
        label=' · '.join(str(z) for z in k[:4] if z)
        add(cases['production'],'phenomenon',f"{label} {x.get('metric','생산 지표')} {y['value']:,.2f} → {x['value']:,.2f}{k[-1]} (동일 표시 기준).",FACT,get(x['evidence_ids']+y['evidence_ids']))
        if len(cases['production']['phenomenon'])>=6:break
    # Explicit cash movements are distinct from balance changes.
    cf=next((x['metrics'] for x in data.get('cash_details',[]) if x['year']==data['year']),{})
    for k,label in [('wc_total','운전자본 변동'),('wc_receivables','매출채권 현금효과'),('wc_inventory','재고 현금효과'),('wc_payables','매입채무 현금효과')]:
        if k in cf:
            x=cf[k]
            add(f,'impacts',f"현금흐름 주석 {label} {money(x['value'])}.",FACT,get(x['evidence_ids']))
    # The cash conversion and borrowing facts use the same selected financial
    # range. Cash-flow gaps do not establish managerial intent.
    score={x['metric']:x for x in data.get('scorecard',[])}
    series=data.get('series',[])
    for key,domain in [('operating_profit','financial'),('cfo','risk')]:
        rows=[(p['year'],p['values'].get(key)) for p in series[-3:]]
        if len(rows)==3 and all(v is not None for _,v in rows) and rows[0][0]+2==rows[-1][0] and all(v<0 for _,v in rows):
            # Take evidence from each period using investment or verified
            # scorecard only if every point carries attributable source cells.
            points=next((x['points'] for x in data.get('investment',[]) if x['metric']==key),[])
            wanted=[p for p in points if p['year'] in {y for y,_ in rows}]
            if len(wanted)==3 and all(p.get('evidence_ids') for p in wanted):
                src=get([i for p in wanted for i in p['evidence_ids']])
                add(cases[domain],'structural',f"{key=='cfo' and '영업현금흐름' or '영업이익'} 3개 연속 비교기간 음수. 반복된 상태는 확인되나 구조적 원인 여부는 별도 검증이 필요합니다.",FACT,src)
    for domain,items in reasons(notes,docmap).items():
        c=cases[domain]
        for wording,src in items:
            # An issuer's stated cause is evidence of the explanation, not proof
            # of the physical mechanism or of any unrelated metric's cause.
            add(c,'direct_causes','공시 설명: '+wording,FACT,src)
            # A second explicit causal connector with a demonstrative
            # antecedent can establish a disclosed chain, not a verified
            # general causal model. The full statement is retained.
            if re.search(r'이로\s*인해|이에\s*따라|그\s*결과',wording) and len(list(REASON.finditer(wording)))>=2:
                add(c,'relationships','공시가 연결한 선행 요인과 후속 변화: '+wording,FACT,src)
                add(c,'root_causes','공시가 명시한 상위 배경: '+wording+' (추가 독립 검증 필요)',FACT,src)
            if domain=='industry' and re.search(TOPICS['financial'],wording):
                add(c,'relationships','산업 요인과 기업 실적의 공시상 연결: '+wording,FACT,src)
    for n in extra_notes:
        if n.get('management_reason'):
            m=n['management_reason'];src=refs(['n'],{'n':n},docmap)
            for domain,pattern in TOPICS.items():
                if re.search(pattern,m['text']):
                    add(cases[domain],'direct_causes','경영진이 밝힌 원인: '+m['text']+(' (원문 USD 기준 · 원화 증감과 환율 영향 구분)' if m.get('foreign_currency')=='USD' else '')+(' (재무제표와 동일 접수번호 · 전체 정정 목록 재확인 전)' if m.get('receipt_only') else ''),FACT,src)
                    if m['chain'] and not m.get('receipt_only'):
                        add(cases[domain],'relationships','경영진이 설명한 선행 요인과 결과: '+m['text'],FACT,src)
                        add(cases[domain],'root_causes','경영진이 제시한 상위 배경: '+m['text']+' (독립 검증 필요)',FACT,src)
        if not n.get('disclosed_reason'):continue
        text=n['disclosed_reason'];src=refs(['n'],{'n':n},docmap)
        add(cases['financial'],'direct_causes','기업이 공시한 매출·손익구조 변동 주요원인: '+text+' (개별 요인의 기여도 및 독립 검증은 미확인)',FACT,src)
        if re.search(TOPICS['industry'],text):
            add(cases['industry'],'relationships','기업이 공시한 산업·시장 요인과 손익구조 변동의 연결: '+text,FACT,src)
    # Cross-document reasoning is a separate inference layer. The explicit
    # causal sentences and a shared signed metric are necessary, not proof of
    # a single physical cause. No arbitrary numerical attribution.
    mode=data.get('period','annual')
    context=(data['year'],data['quarter'],mode,data['scope'])
    edges=causal_graph.extract([*notes,*extra_notes],docmap,context) if mode in ('annual','quarter','ytd') else []
    chains,conflicts=causal_graph.paths(edges)
    graph=[]
    for path in chains:
        nodes=[path[0]['a']]+[e['b'] for e in path]
        labels=[name+' '+direction for name,direction in nodes]
        src=refs(range(len(path)),{i:e for i,e in enumerate(path)},docmap)
        if len({s['document_id'] for s in src})<2:continue
        graph.append({'nodes':labels,'steps':[{'text':e['statement'],'sources':refs(['e'],{'e':e},docmap)} for e in path]})
        txt=' → '.join(labels)+' (서로 다른 공시의 명시적 설명을 연결한 가설; 중간 요인의 동일성·인과 강도는 추가 검증 필요)'
        for domain,pattern in TOPICS.items():
            if re.search(pattern,' '.join(labels)):
                add(cases[domain],'relationships',txt,INFER,src)
                add(cases[domain],'root_causes','상위 원인 후보: '+labels[0]+' · '+txt,INFER,src)
    for factor in sorted(conflicts):
        rel=[e for e in edges if factor in (e['a'][0],e['b'][0])]
        src=refs(range(len(rel)),{i:e for i,e in enumerate(rel)},docmap)
        for domain,pattern in TOPICS.items():
            if re.search(pattern,factor):
                add(cases[domain],'gaps',factor+'의 변화 방향이 자료별로 상충하여 인과 경로 확정을 보류합니다.',INFER,src)
    for key,c in cases.items():
        add(c,'gaps','추가 확인 대상: '+DOMAINS[key][2],UNKNOWN)
        finish(c)
    return {'version':2,'as_of':data['as_of'],'scope':data['scope'],'year':data['year'],'quarter':data['quarter'],
            'cases':cases,'causal_paths':graph,'supplemental_sources':list(extra_sources),'discovery_needed':any(any(x['classification']==UNKNOWN for x in c['root_causes']) for c in cases.values()),'method':'공시 인용·검증된 산식·추론을 분리합니다. 직접 설명의 귀속은 공시 작성자이며, 독립 입증은 별도 검증 대상입니다.'}

def debt(data,docs):
    byid={d['id']:d for d in docs if d['published_at'][:10]<=data['as_of'][:10]}
    def r(ids,locator='공시 원문'):
        return refs(ids,{i:{'document_id':i,'locator':locator} for i in ids},byid)
    c=case('risk','채무 위험의 발생 경위')
    timeline=[];events=[e for e in data.get('events',[]) if e['published_on']<=data['as_of'][:10] and e['source_id'] in byid]
    for x in data.get('instruments',[]):
        t=x.get('terms') or {}
        for h in t.get('history',[]):
            fields=h.get('contract_fields') or {}
            when=h['published_on'];src=r([h['source_id']],h.get('locator') or '발행조건')
            parts=[f"{x['kind']} {x['round']}회 · 풋옵션 {h.get('put_status','미확인')}"]
            if fields.get('purpose'):parts.append('발행 목적 '+fields['purpose'])
            if fields.get('issue_amount') is not None:parts.append('발행액 '+money(fields['issue_amount']))
            if fields.get('coupon_rate') is not None and fields.get('maturity_rate') is not None:parts.append(f"표면·만기 이율 {fields['coupon_rate']}% / {fields['maturity_rate']}%")
            if h.get('obligations'):parts.append('명시 매입·소각 일정 '+', '.join(f"{a['date']} {money(a['amount'])}" for a in h['obligations'][:5]))
            if h.get('pending_effect'):parts.append('효력 확정 대기')
            timeline.append({'published_on':when,'occurred_at':None,'text':' · '.join(parts),'sources':src})
    for n in data.get('notices',[]):
        if n['published_on']>data['as_of'][:10]:continue
        ns=r([n['source_id']],n.get('locator') or '주요내용')
        if n.get('status')=='finalized':
            add(c,'phenomenon',f"{n.get('kind') or '사채'} {n.get('round') or '회차 미확인'} · 계약 변경 효력 확정",FACT,ns)
        if n.get('breach'):
            add(c,'phenomenon',n['title']+' · '+n.get('summary','')[:350],FACT,ns)
        timeline.append({'published_on':n['published_on'],'occurred_at':n.get('occurred_at'),'text':n['title']+' · '+n.get('summary','')[:350],'sources':r([n['source_id']],n.get('locator') or '주요내용')})
    for e in events:
        src=r([e['source_id']],e.get('locator') or '공시 원문')
        d=e.get('debt_details',{})
        label=e['title'];amount=d.get('unpaid_total') or d.get('listed_balance')
        if amount is not None:label+=' · '+money(amount)
        add(c,'phenomenon',label,FACT,src)
        if d.get('cause'):add(c,'direct_causes',e['title']+' — 공시 사유: '+d['cause'],FACT,src)
        if d.get('trigger_clause'):add(c,'direct_causes',e['title']+' — 계약 조건: '+d['trigger_clause'],FACT,src)
        timeline.append({'published_on':e['published_on'],'occurred_at':e.get('occurred_at'),'text':label+' · '+(d.get('cause') or e.get('evidence') or '')[:350],'sources':src})
    # A specific trigger is confirmed only if the actual event disclosure
    # identifies it and a matching preceding public event exists. No link
    # from a missed purchase to a rehabilitation application by chronology.
    for e in events:
        d=e.get('debt_details',{});reason=d.get('cause','')
        if e['event_type']=='acceleration' and re.search(r'회생.{0,25}(?:신청|개시)',reason):
            predecessors=[p for p in events if p['event_type']=='rehabilitation' and p.get('occurred_at') and e.get('occurred_at') and p['occurred_at']<=e['occurred_at'] and p['published_on']<=e['published_on']]
            if len(predecessors)==1:
                add(c,'relationships','회생절차 신청 → 기한이익 상실: 상실 공시에서 신청을 발생 사유로 명시했습니다.',FACT,r([predecessors[0]['source_id'],e['source_id']]))
        if e['event_type']=='default' and re.search(r'기한.{0,8}이익.{0,8}상실',reason):
            names={(i.get('round'),i.get('instrument')) for i in d.get('instruments',[])}
            preceding=[p for p in events if p['event_type']=='acceleration' and p['published_on']<=e['published_on'] and (p.get('debt_details',{}).get('bond_round'),p.get('debt_details',{}).get('instrument')) in names and p.get('occurred_at') and e.get('occurred_at') and p['occurred_at']<=e['occurred_at']]
            if len(preceding)==1:
                add(c,'relationships','기한이익 상실 → 원리금 미지급: 같은 회차의 미지급 공시에서 상실을 사유로 명시했습니다.',FACT,r([preceding[0]['source_id'],e['source_id']]))
    for item in data.get('scheduled',[]):
        if item.get('basis')=='매입·소각 약정':
            add(c,'impacts',f"{item['kind']} {item['round']}회 · {item['date']} 매입·소각 약정액 {money(item['amount'])} (만기상환 외 추가 일정).",FACT,r([item['source_id']]))
            if len(c['impacts'])>=5:break
    own=data.get('cash',{});bands=data.get('bands',[])
    if bands and bands[0].get('cash_gap',0) is not None and bands[0]['cash_gap']>0:
        b=bands[0];src=r(b['source_ids'])
        add(c,'impacts',f"30일 공시 확인분 {money(b['due'])}, 최근 별도 현금 기준 미충당액 {money(b['cash_gap'])}. 이후 현금·확정 조달 반영 전 비교입니다.",FACT,src)
        if src and len({s['document_id'] for s in src})>1:
            add(c,'root_causes','공시상 확정 지급 부담과 최근 본사 현금의 불균형은 유동성 압박을 설명하는 근거입니다. 차입 증가 및 현금 고갈의 원인까지 입증된 것은 아닙니다.',INFER,src)
            add(c,'prospects','실제 확보 가능한 자금과 지급 일정 변경·상환 확인이 있어야 부족액의 해소 여부를 재판정할 수 있습니다.',INFER,src)
    add(c,'gaps','회생 신청의 근본 원인, 실제 지급 재원, 계약별 예외·치유기간 및 후속 회수율은 별도 원문 확인이 필요합니다.',UNKNOWN)
    finish(c)
    return {'version':1,'as_of':data['as_of'],'scope':'OFS','cases':{'risk':c},
            'timeline':sorted([x for x in timeline if x['sources']],key=lambda x:(x['occurred_at'] or x['published_on'],x['published_on'])),
            'method':'사건 공개일과 발생일을 구분하고 동일 채권의 공시상 명시적 연결만 확인합니다.'}

def governance(intelligence,docs,as_of):
    dmap={d['id']:d for d in docs}
    c=case('governance','경영진 구성 변화')
    ps=(intelligence or {}).get('periods',[])
    if ps:
        p=ps[-1]
        ids=p.get('source_ids') or [p.get('source_id')]
        src=refs(ids,{i:{'document_id':i,'locator':'임원 현황'} for i in ids},dmap)
        add(c,'phenomenon',f"{p['date']} 공시 임원 {p['total']}명. 공시 확인 외부 영입 {p['external_count']}명.",FACT,src)
        if p.get('new') is not None and len(ps)>1:
            old=ps[-2];both=ids+(old.get('source_ids') or [old.get('source_id')])
            add(c,'phenomenon',f"직전 공시 명단 대비 신규 {p['new']}명, 이탈 {p['departed']}명, 유지 {p['retained']}명 (명단 변화 기준).",FACT,refs(both,{i:{'document_id':i,'locator':'임원 현황'} for i in both},dmap))
        add(c,'gaps','명단 변동은 실제 취임·퇴임 날짜 또는 교체 사유가 아닙니다. 선임 안건·주요 경력·지배구조 변경 공시를 확인해야 합니다.',UNKNOWN)
    return {'as_of':as_of,'scope':'OFS','cases':{'governance':finish(c)},'method':'공시 법인 임원 명단 비교. 경영 의도 및 역량은 추정하지 않습니다.'}
