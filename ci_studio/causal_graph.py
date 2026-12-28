"""Evidence-bounded, exact-factor causal paths. No semantic keyword joins."""
import re
from collections import defaultdict
from itertools import islice

FACTORS = {
    '원재료 가격': ('원재료 가격','원재료비','원자재 가격'),
    '판매량': ('판매량','판매수량'), '판매단가': ('판매단가','판매가격'),
    '수요': ('수요',), '가동률': ('가동률',), '생산량': ('생산량','생산실적'),
    '매출액': ('매출액','매출'), '매출원가': ('매출원가',),
    '영업이익': ('영업이익','영업손익'), '고정비': ('고정비',),
    '인건비': ('인건비',), '물류비': ('물류비','운송비'),
    '재고자산': ('재고자산','재고'), '매출채권': ('매출채권',),
    '영업현금흐름': ('영업현금흐름','영업활동현금흐름'),
    '차입금': ('차입금',), '이자비용': ('이자비용',),
    '현금성자산': ('현금성자산','현금및현금성자산'),
    '연구개발비': ('연구개발비',), '설비투자': ('설비투자',),
    '환율': ('환율',),'수익성': ('수익성',)
}
# Do not equate price with expense, revenue with cash, or other distinct metrics.
FACTORS['원재료비']=('원재료비',)
FACTORS['원재료 가격']=('원재료 가격','원자재 가격')
DIRECTIONS={'증가':'↑','상승':'↑','확대':'↑','감소':'↓','하락':'↓','축소':'↓'}
ALIAS={re.sub(r'\s+','',a):k for k,vs in FACTORS.items() for a in vs}
PAT='|'.join(sorted((re.escape(a).replace(r'\ ',r'\s*') for v in FACTORS.values() for a in v),key=len,reverse=True))
DIR='|'.join(DIRECTIONS)
COMPONENT=rf'(?P<{{key}}>({PAT}))\s*(?:이|가|의|은|는)?\s*(?P<{{direction}}>{DIR})'
# Require an entire declarative sentence; modifiers and ambiguous conjunctions
# are deliberately not collapsed into generic factors.
CAUSE=re.compile(r'^(?:당사(?:의)?\s*|회사의\s*)?'+COMPONENT.format(key='a',direction='ad')+
    r'\s*(?:로\s*인해|으로\s*인해|로\s*인하여|으로\s*인하여|에\s*따라|의\s*영향으로|으로|로|했기\s*때문에|하였기\s*때문에)\s*'
    +COMPONENT.format(key='b',direction='bd')+r'\s*(?:하였습니다|하였음|하였다|했습니다|했다|하였으며|하였고|했습니다|되었습니다|되었다|했음|함|됨|하였습니다)\.?$')
PERIOD_PREFIX=re.compile(r'^(?P<year>20\d{2})년\s*(?P<part>연간|사업연도|[1-4]분기|반기)\s*[,·:]?\s*')
SCOPE_PREFIX=re.compile(r'^(?P<scope>연결|별도)\s*(?:재무제표\s*)?기준\s*[,·:]?\s*')
BAD=re.compile(r'예상|전망|경우|가능성|않|아니|목표|계획|추정|가정|일부|주요|전망|예정|상쇄|불구')
QUARTERS={'연간':4,'사업연도':4,'1분기':1,'2분기':2,'반기':2,'3분기':3,'4분기':4}

def parse(sentence, context, explicit=False):
    s=' '.join(sentence.split()).strip()
    if not 15<=len(s)<=250 or BAD.search(s):return None
    # Additional filings have no scope or fiscal period by default: both
    # must be explicitly identified in the same statement. 4Q != full year.
    p=PERIOD_PREFIX.match(s)
    if p:
        mode='annual' if p['part'] in ('연간','사업연도') else 'ytd' if p['part']=='반기' else 'quarter'
        if (int(p['year']),QUARTERS[p['part']],mode)!=context[:3]:return None
        s=s[p.end():]
    sc=SCOPE_PREFIX.match(s)
    if sc:
        if {'연결':'CFS','별도':'OFS'}[sc['scope']]!=context[3]:return None
        s=s[sc.end():]
    if explicit and not (p and sc):return None
    # A periodic report may discuss another period or subsidiary: the exact
    # grammar excludes such qualifiers. Quarterly reports can contain both
    # YTD and standalone data, so explicit period is required outside annual.
    if context[2]!='annual' and not p:return None
    m=CAUSE.fullmatch(s)
    if not m:return None
    a=(ALIAS[re.sub(r'\s+','',m['a'])],DIRECTIONS[m['ad']])
    b=(ALIAS[re.sub(r'\s+','',m['b'])],DIRECTIONS[m['bd']])
    if a[0]==b[0]:return None
    return a,b

def extract(notes,docs,context):
    edges=[];seen=set()
    for n in notes:
        d=docs.get(n['document_id'])
        if not d or not n.get('locator'):continue
        receipt=d.get('external_id','').split(':')[0]
        if not re.fullmatch(r'\d{14}',receipt):continue
        explicit=n.get('supplemental',False)
        # Only focal financial statements/notes may assert an implicit
        # accounting scope; general business sections can mix legal entities.
        if not explicit and (d.get('provider')=='DART 사업보고서' or n.get('scope')!=context[3]):explicit=True
        for line in islice(n['body'].splitlines(),500):
            for sentence in re.split(r'(?<=[다음됨임])\.\s+|。',line):
                pair=parse(sentence,context,explicit)
                if not pair:continue
                key=(receipt,pair)
                if key in seen:continue
                seen.add(key)
                edges.append({'a':pair[0],'b':pair[1],'receipt':receipt,'document_id':d['id'],
                    'locator':n['locator'],'statement':sentence.strip()})
                if len(edges)>=200:return edges
    return edges

def paths(edges):
    """Follow as many evidenced stages as available; stop at a missing,
    conflicting or cyclic edge. Same receipt copies are not multiple filings."""
    by_node=defaultdict(list);directions=defaultdict(set)
    for e in edges:
        by_node[e['a']].append(e)
        for node in (e['a'],e['b']):directions[node[0]].add(node[1])
    conflicts={k for k,v in directions.items() if len(v)>1}
    found=[];seen=set();budget=1500
    for edge in edges:
        if any(n[0] in conflicts for n in (edge['a'],edge['b'])):continue
        stack=[([edge],{edge['a'][0],edge['b'][0]})]
        while stack and len(found)<20 and budget>0:
            budget-=1
            chain,visited=stack.pop()
            nxt=[e for e in by_node[chain[-1]['b']] if e['b'][0] not in visited and e['b'][0] not in conflicts]
            if not nxt:
                if len(chain)<2 or len({e['receipt'] for e in chain})<2:continue
                key=tuple([chain[0]['a']]+[e['b'] for e in chain])
                if key not in seen:seen.add(key);found.append(chain)
            else:
                for e in nxt[:8]:stack.append((chain+[e],visited|{e['b'][0]}))
            if len(stack)>100:stack=stack[-100:]
    # Prefer the fuller path when the same shorter sequence is included.
    result=[]
    def sig(path):return tuple([path[0]['a']]+[e['b'] for e in path])
    for c in sorted(found,key=len,reverse=True):
        s=sig(c)
        if not any(any(sig(r)[i:i+len(s)]==s for i in range(len(r)+2-len(s))) for r in result):result.append(c)
    return result[:8],conflicts
