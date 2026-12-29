"""Bounded supplemental research: official DART public filings and KDI
published research abstracts. No general web scraping, no fabricated reports.
Supplemental sources are isolated from the financial fact pipeline."""
import asyncio, json, logging, re, time
from collections import Counter
from datetime import date
from urllib.parse import urlsplit
import httpx
from lxml import etree, html
from . import db, store, industry_auto
from .dart import DartClient, DartError, DartUnavailable, save_document, normalized_title, latest_filing
from .models import BundleIn
from .dart_viewer import statement_absent

DART_PROVIDER='DART 심층 추가 탐색'
KDI_PROVIDER='KDI 경제정보센터 연구자료 요약'
PROVIDERS=(DART_PROVIDER,KDI_PROVIDER)
RSS='https://eiec.kdi.re.kr/policy/rss.do?rss_type=domestic'
LIMIT=8
MANAGEMENT_PARSER_VERSION=2
TITLE_RULES=(
    ('신용평가·발행 관련 공시',r'신용평가|신용등급|채무증권|증권신고서.*사채|투자설명서.*사채|사채발행실적'),
    ('실적·IR 관련 공시',r'기업설명회|IR개최|영업\s*\(잠정\)\s*실적|영업실적|매출액또는손익구조|영업실적등에대한전망'),
    ('사업·투자 관련 공시',r'신규시설투자|시설투자|생산중단|생산재개|영업정지|영업양수|영업양도|단일판매.*공급계약|타법인주식및출자증권취득|주요경영사항'),
)
# Titles containing other offers/issuance are not automatically ratings.
def category(title):
    compact=re.sub(r'\s+','',title)
    return next((label for label,pat in TITLE_RULES if re.search(pat,compact,re.I)),None)

def select_filings(items,corp,start,end):
    valid={}
    for row in items:
        receipt=str(row.get('rcept_no',''))
        title=str(row.get('report_nm',''))
        if (row.get('corp_code')!=corp or not re.fullmatch(r'\d{14}',receipt)
                or not start<=receipt[:8]<=end or '철' in str(row.get('rm','')) or not category(title)):continue
        try:date.fromisoformat(f'{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}')
        except ValueError:continue
        valid[receipt]=row
    # If a title repeats (including corrections), no automatic causal use:
    # repeated titles often identify distinct events, not revision lineages.
    counts=Counter(normalized_title(r['report_nm']) for r in valid.values())
    groups={}
    for receipt,row in sorted(valid.items(),reverse=True):
        cat=category(row['report_nm'])
        ambiguous=counts[normalized_title(row['report_nm'])]>1 or bool(re.search(r'정정|첨부추가',row['report_nm']))
        groups.setdefault(cat,[]).append({'receipt':receipt,'title':row['report_nm'],'category':cat,'ambiguous':ambiguous})
    selected=[]
    # Round-robin so prolific IR notices cannot crowd out credit or investment.
    for i in range(LIMIT):
        for label,_ in TITLE_RULES:
            if i<len(groups.get(label,[])):selected.append(groups[label][i])
            if len(selected)>=LIMIT:return selected
    return selected

def visible_text(raw):
    root=html.fromstring(raw,parser=html.HTMLParser(no_network=True))
    for n in root.xpath('//script|//style|//iframe|//object|//noscript'):n.drop_tree()
    lines=[]
    # Preserve rows and paragraphs, never treat an arbitrary adjacent cell
    # as an explicit causal assertion.
    for node in root.xpath('//p[not(ancestor::table)]|//tr[not(ancestor::tr)]|//h1|//h2|//h3|//h4'):
        cells=node.xpath('./td|./th')
        val=' | '.join(' '.join(c.text_content().split()) for c in cells) if cells else ' '.join(node.text_content().split())
        if val:lines.append(val)
    return '\n'.join(lines)[:160000]

async def filing_sections(client,receipt,management=False):
    nodes=await client.viewer_nodes(receipt)
    if not nodes:raise DartError('원문 절 미식별')
    # Narrow meaningful full sections rather than download every financial
    # schedule. Short notices generally have a single viewer section.
    useful=re.compile(r'주요내용|신용평가|신용등급|투자위험|발행조건|자금의사용목적|모집또는매출|영업실적|손익구조|기업설명회|신규시설|생산중단|공급계약|주요경영')
    if management:
        # MD&A is the primary issuer explanation of profitability and cash
        # generation; choose unique leaf sections, not a huge parent report.
        headings=('재무상태및영업실적','유동성및자금조달과지출','부외거래')
        chosen=[(t,p) for heading in headings for t,p in nodes if re.sub(r'\s+','',t)==heading and sum(re.sub(r'\s+','',x)==heading for x,_ in nodes)==1]
        if not chosen:return []
    else:
        chosen=[(t,p) for t,p in nodes if useful.search(re.sub(r'\s+','',t))]
        if not chosen:chosen=nodes[:1]
    result=[]
    for title,params in chosen[:2]:
        raw=await client.public_viewer('/report/viewer.do',params,3_000_000)
        body=await asyncio.to_thread(visible_text,raw)
        if len(body)<30 or re.search(r'접근할 수 없|존재하지 않는 문서|잘못된 접근',body[:200]):continue
        result.append({'heading':title or '공시 본문','body':body})
    if not result:raise DartError('유효 원문 본문 미확보')
    if management:
        # A company with an explicitly inapplicable consolidated statement
        # can be attributed to OFS. Otherwise only a clear MD&A scope label
        # is sufficient. Never infer scope from the save destination.
        def explicit_scope(text):
            # Scope can occur in a statement title, a parenthetic label,
            # or a direct "연결 기준" attribution. Do not pick one if both
            # scopes are present in a single section.
            text=re.sub(r'\s+','',text)
            found=set(re.findall(r'(연결|별도)(?:재무제표|재무정보|기준|재무상태표|손익계산서)',text))
            found.update(re.findall(r'(?:재무상태표|손익계산서|재무제표)\(?([연별][결도])\)',text))
            return {'연결':'CFS','별도':'OFS'}.get(next(iter(found))) if len(found)==1 else ('mixed' if len(found)>1 else None)
        for section in result:section['actual_scope']=explicit_scope(section['body'])
        # A sole legal statement scope can be verified from the original
        # explicit absence notice, even when the section has no heading text.
        if any(not section.get('actual_scope') for section in result):
            node=[p for t,p in nodes if re.sub(r'\s+','',t)=='연결재무제표']
            if len(node)==1 and int(node[0].get('length','0'))<10000:
                try:
                    raw=await client.public_viewer('/report/viewer.do',node[0],100_000)
                    if statement_absent(raw):
                        for section in result:
                            if not section['actual_scope']:section['actual_scope']='OFS'
                except (DartError,ValueError,etree.LxmlError):pass
    return result

def stored_receipts(cid,scope):
    with db.connection() as c:
        ready=set()
        for r in c.execute('SELECT external_id,content FROM documents WHERE company_id=? AND scope=? AND provider=?',(cid,scope,DART_PROVIDER)):
            try:payload=json.loads(r[1])
            except (TypeError,ValueError):continue
            if not payload.get('management') or payload.get('management_parser_version')==MANAGEMENT_PARSER_VERSION:
                ready.add(r[0])
        return ready

def financial_receipt(docs,year,scope,as_of):
    """Latest known primary annual receipt, with an actual statement source.
    A later correction marker without values must block the old receipt."""
    valid=[d for d in docs if d.get('scope')==scope and d.get('source_type')=='기업 공시'
           and d.get('provider') in ('OpenDART','DART 정기보고서 재무제표','DART 공시 버전')
           and d.get('reference_date')==f'{year}-12-31' and d.get('published_at','')[:10]<=str(as_of)
           and re.fullmatch(r'\d{14}',d.get('external_id',''))]
    if not valid:return None
    latest=max(valid,key=lambda d:(d['published_at'],d['external_id']))['external_id']
    return latest if any(d['external_id']==latest and d['provider']!='DART 공시 버전' for d in valid) else None

async def collect_dart(ctx,c,client):
    # One listing window per focal fiscal year, capped at as-of / year+4 months.
    # For current-year monitoring allow intervening disclosures until as-of;
    # identify exact fiscal period separately in graph extraction.
    first=date(ctx.year,1,1)
    last=min(ctx.as_of,date(ctx.year+1,12,31),date.today())
    if last<first:return {'collected':0,'errors':[]}
    start,end=first.strftime('%Y%m%d'),last.strftime('%Y%m%d')
    deadline=time.monotonic()+62
    errors=[]
    listing_confirmed=False
    try:
        entries=await asyncio.wait_for(client.disclosures(c['corp_code'],start,end),timeout=20)
        listing_confirmed=True
    except (DartError,asyncio.TimeoutError,ValueError):
        # The already collected primary receipt is still usable for its own
        # MD&A, even when supplemental discovery is limited. Never label it
        # as a freshly verified full disclosure listing.
        entries=[];errors.append('추가 공시 목록 미확인 · 보관 재무공시의 원문 설명 우선 확인')
    selected=select_filings(entries,c['corp_code'],start,end)
    annual=latest_filing(entries,f'사업보고서({ctx.year}.12)',end) if ctx.period=='annual' else None
    if annual and annual.get('corp_code')==c['corp_code']:
        selected.insert(0,{'receipt':annual['rcept_no'],'title':annual['report_nm']+' · 경영진 진단 및 분석의견',
            'category':'경영진 실적·유동성 설명','ambiguous':False,'management':True})
    elif ctx.period=='annual' and not listing_confirmed:
        docs=await asyncio.to_thread(store.documents,ctx.company_id,str(ctx.as_of),True,False)
        receipt=financial_receipt(docs,ctx.year,ctx.scope,ctx.as_of)
        if receipt:
            selected.insert(0,{'receipt':receipt,'title':f'{ctx.year}년 경영진 실적·유동성 설명 (보관 재무공시)',
                'category':'경영진 실적·유동성 설명','ambiguous':True,'management':True})
    selected=selected[:LIMIT]
    # Do not discard a previously verified manifest merely because the
    # discovery endpoint was temporarily unavailable.
    if listing_confirmed:
        validated=[x['receipt'] for x in selected if not x['ambiguous']] if last==ctx.as_of else []
        with db.connection() as conn:
            conn.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)',(manifest_key(ctx.company_id,ctx.scope,ctx.year,ctx.as_of),time.time()+21600,json.dumps(validated)))
    done=await asyncio.to_thread(stored_receipts,ctx.company_id,ctx.scope)
    count=0
    for item in selected:
        receipt=item['receipt']
        if receipt in done:continue
        try:
            remaining=deadline-time.monotonic()
            if remaining<=1:errors.append('추가 탐색 시간 한도 · 나머지 자료 미확인');break
            sections=await asyncio.wait_for(filing_sections(client,receipt,item.get('management',False)),timeout=min(18,remaining))
            if not sections:continue
            day=f'{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}'
            bundle=BundleIn(document={'company_id':ctx.company_id,'provider':DART_PROVIDER,
                'title':item['title'][:300],'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,
                'external_id':receipt,'source_type':'기업 공시','reference_date':day,'published_at':day,
                'scope':ctx.scope,'content':json.dumps({'category':item['category'],'sections':sections,
                    'ambiguous':item['ambiguous'],'source_kind':'공시 원문 일부 절','management':bool(item.get('management')),'management_parser_version':MANAGEMENT_PARSER_VERSION},ensure_ascii=False)},parse_notes=False)
            await save_document(bundle);count+=1
        except (DartError,ValueError,asyncio.TimeoutError):errors.append(item['title']+' · 원문 미확보')
        if len(errors)>=3:break
    return {'collected':count,'errors':errors,'candidates':len(selected)}

def rss_items(raw):
    if len(raw)>1_500_000 or re.search(rb'<!DOCTYPE|<!ENTITY',raw,re.I):raise ValueError('RSS 형식 오류')
    root=etree.fromstring(raw,parser=etree.XMLParser(resolve_entities=False,no_network=True))
    if root.tag!='rss' or 'KDI' not in root.xpath('string(channel/title)'):raise ValueError('KDI RSS 응답 미확인')
    out=[]
    for item in root.xpath('channel/item')[:200]:
        title=' '.join(item.xpath('string(title)').split())
        description=' '.join(item.xpath('string(description)').split())
        url=item.xpath('string(link)').strip()
        parsed=urlsplit(url)
        day=item.xpath('string(pubDate)').strip()
        if (parsed.scheme!='https' or parsed.netloc!='eiec.kdi.re.kr' or parsed.path!='/policy/domesticView.do'
                or not re.fullmatch(r'ac=\d+',parsed.query) or not re.fullmatch(r'\d{8}',day) or not title or not description):continue
        try:published=date(int(day[:4]),int(day[4:6]),int(day[6:8])).isoformat()
        except ValueError:continue
        out.append({'title':title[:255],'description':description[:3000],'url':url,'id':parsed.query[3:],'published':published})
    return out

RSS_LOCK=asyncio.Lock()
async def kdi_feed():
    async with RSS_LOCK:
        key='deep:kdi-rss:v1'
        with db.connection() as c:
            cached=c.execute('SELECT content FROM cache WHERE key=? AND expires_at>?',(key,time.time())).fetchone()
        if cached:return json.loads(cached[0])
        async with httpx.AsyncClient(timeout=8,follow_redirects=False) as client:
            async with client.stream('GET',RSS) as r:
                r.raise_for_status();body=bytearray()
                async for chunk in r.aiter_bytes():
                    body.extend(chunk)
                    if len(body)>1_500_000:raise ValueError('RSS 크기 제한')
        items=rss_items(bytes(body))
        if not items:raise ValueError('KDI RSS 자료 미확인')
        with db.connection() as c:c.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)',(key,time.time()+21600,json.dumps(items,ensure_ascii=False)))
        return items

def match_research(items,labels,as_of,year):
    matches=industry_auto.classify(labels)
    rules=[(pat,name) for pat,name,_,_ in industry_auto.RULES if any(m['name']==name for m in matches)]
    result=[]
    for item in items:
        if not f'{year}-01-01'<=item['published']<=min(str(as_of),f'{year+1}-04-30'):continue
        tags=[name for pattern,name in rules if re.search(pattern,item['title'],re.I)]
        if tags:result.append(item|{'tags':tags})
    return result[:5]

async def collect_kdi(ctx,labels):
    if not industry_auto.classify(labels):return {'collected':0,'errors':[]}
    items=match_research(await asyncio.wait_for(kdi_feed(),timeout=12),labels,ctx.as_of,ctx.year)
    count=0
    for item in items:
        bundle=BundleIn(document={'company_id':ctx.company_id,'provider':KDI_PROVIDER,
            'title':item['title'],'url':item['url'],'external_id':'KDI:'+item['id'],
            'source_type':'공공기관 공식 데이터','reference_date':item['published'],'published_at':item['published'],
            'scope':ctx.scope,'content':json.dumps({'category':'산업 연구자료 · KDI 등록 요약','tags':item['tags'],
                'summary':item['description'],'source_kind':'연구자료 목록·요약 (보고서 전문 아님)'},ensure_ascii=False)},parse_notes=False)
        if not (await save_document(bundle))['deduplicated']:count+=1
    return {'collected':count,'errors':[]}

async def collect(ctx,labels):
    c=store.company(ctx.company_id)
    results=[]
    # Separate budgets; optional discovery cannot hold the main data lock.
    if c.get('corp_code'):
        try:
            async with DartClient() as cli:
                results.append(await collect_dart(ctx,c,cli))
        except (DartError,asyncio.TimeoutError,ValueError):results.append({'collected':0,'errors':['추가 DART 공시 탐색 미완료']})
    try:results.append(await collect_kdi(ctx,labels))
    except (httpx.HTTPError,ValueError,etree.XMLSyntaxError,asyncio.TimeoutError):
        results.append({'collected':0,'errors':['KDI 연구자료 요약 미확보']})
    return {'collected':sum(r['collected'] for r in results),'errors':[e for r in results for e in r['errors']]}

def explicit_loss_reason(body,year,scope):
    rows=[line.split(' | ') for line in body.splitlines()]
    field=lambda pattern:next((r[1] for r in rows if len(r)>1 and re.search(pattern,re.sub(r'\s+','',r[0]))),'')
    actual_scope=field(r'재무제표의종류')
    if actual_scope!=('연결' if scope=='CFS' else '별도'):return ''
    if field(r'시작일')!=f'{year}-01-01' or field(r'종료일')!=f'{year}-12-31':return ''
    reason=field(r'매출액또는손익구조변동주요원인')
    if 5<=len(reason)<=800:return reason
    return ''

def management_reasons(body):
    """Disclosed completed-event reasons in MD&A, including a directly
    antecedent-linked sentence. Hypotheses and outlook clauses stay out."""
    result=[]
    cause=re.compile(r'힘입어|바탕으로|통하여|(?:으로|로)\s*인해|기인|영향으로|때문에|에\s*따라|(?:증가|감소|상승|하락|축소|확대)로|주요(?:한)?\s*(?:원인|요인)|주요\s*변동\s*요인')
    effect=re.compile(r'매출|영업이익|영업손익|영업손실|당기순이익|당기순손실|당기순손익|금융원가|시장점유율|수익성|가동률|판매량|현금흐름|차입금|부채|자산|자본')
    change=re.compile(r'증가|감소|확대|축소|성장|악화|개선|상승|하락')
    past=re.compile(r'하였|했습|보였|거두었|달성하였|되었|나타났|축소되어|확대되어|반영된')
    bad=re.compile(r'예상|전망|계획|예정|목표|경우|가정|가능성|위험|예측|검토|수 있|않았|아니')
    for line in body.splitlines():
        if ' | ' in line:continue
        sentences=re.split(r'(?<=[다음됨임])\.\s*|。',line)
        prev=''
        for sentence in sentences:
            s=' '.join(sentence.split()).strip()
            comparable=bool(re.search(r'당기|전기|전년|20\d{2}년',s) and re.search(r'입니다|습니다|기록했',s))
            if not 20<=len(s)<=350 or bad.search(s) or not (past.search(s) or comparable):
                prev='';continue
            if change.search(s) and effect.search(s):
                if cause.search(s):result.append({'text':s.rstrip('.')+'.','chain':False})
                if re.match(r'그\s*결과|이로\s*인해|이에\s*따라',s) and prev and cause.search(prev) and change.search(prev):
                    result.append({'text':prev+'. '+s+'.','chain':True})
            prev=s
            if len(result)>=80:break
        if len(result)>=80:break
    # Start with earnings and cash generation rather than balance-sheet
    # prose that often precedes the actual income statement explanation.
    priority=lambda r: 3 if re.search(r'영업(?:이익|손익|손실)|당기순(?:이익|손실|손익)',r['text']) else 2 if re.search(r'매출|현금흐름|금융원가',r['text']) else 1
    return sorted(result,key=priority,reverse=True)[:8]

def manifest_key(cid,scope,year,as_of):
    return f'deep:verified:v1:{cid}:{scope}:{year}:{as_of}'

def manifest(cid,scope,year,as_of):
    with db.connection() as c:
        row=c.execute('SELECT content FROM cache WHERE key=?',(manifest_key(cid,scope,year,as_of),)).fetchone()
    return json.loads(row[0]) if row else []

def evidence(docs,year,as_of,verified=(),scope='CFS',period='annual'):
    """Load isolated metadata and original sections; never surface future or
    out-of-period material. All supplementary filings remain context-only
    unless scope/period appear explicitly and correction lineage is safe."""
    allowed=[d for d in docs if d['provider'] in PROVIDERS and f'{year}-01-01'<=d['published_at'][:10]<=min(str(as_of),f'{year+1}-12-31')]
    # Superseded extraction of the same immutable receipt is not a distinct
    # revision. Genuine correction receipts remain separate.
    allowed=list({(d['provider'],d['external_id'],d['scope']):d for d in sorted(allowed,key=lambda d:d['id'])}.values())
    notes=[];sources=[]
    primary=financial_receipt(docs,year,scope,as_of) if period=='annual' else None
    # Do not use a same-title filing as causal evidence if more than one
    # version was discovered, even on a subsequent refresh.
    names=Counter(normalized_title(d['title']) for d in allowed if d['provider']==DART_PROVIDER)
    with db.connection() as c:
        for d in reversed(allowed[-40:]):
            try:payload=json.loads(c.execute('SELECT content FROM documents WHERE id=?',(d['id'],)).fetchone()[0])
            except (ValueError,TypeError,IndexError):continue
            if not isinstance(payload,dict):continue
            category_=payload.get('category','추가 자료')
            item={'document_id':d['id'],'title':d['title'],'published_on':d['published_at'][:10],'url':d['url'],
                'category':category_,'source_kind':payload.get('source_kind',''),'summary':payload.get('summary','')[:350]}
            if d['provider']==DART_PROVIDER:
                ambiguous=d['external_id'] not in verified or names[normalized_title(d['title'])]>1
                item['source_kind']+=(' · 정정·현재 기준일 유효성 별도 확인 필요' if ambiguous else ' · 공시 법인 기준')
                # DART IR notices are not decks and issuer rating mentions
                # are not independently collected rating reports.
                if '기업설명회' in d['title'] or 'IR개최' in d['title']:item['source_kind']+=' · 개최 안내일 수 있음 (발표자료 전문 아님)'
                sections=payload.get('sections',[])
                if sections:item['summary']=sections[0].get('body','')[:350]
                same_primary=bool(primary and d['external_id']==primary and payload.get('management') and names[normalized_title(d['title'])]==1)
                if same_primary:
                    item['source_kind']+=' · 분석 재무제표와 동일 접수번호'
                if not ambiguous or same_primary:
                    for s in sections:
                        if period=='annual' and payload.get('management') and s.get('actual_scope')==scope:
                            for result in management_reasons(s['body']):
                                notes.append({'document_id':d['id'],'locator':s['heading']+' · 경영진 설명',
                                    'body':'','supplemental':True,'management_reason':result|{'receipt_only':ambiguous,'foreign_currency':'USD' if re.search(r'\bUSD\b|미화|달러',result['text'],re.I) else None}})
                        if not ambiguous and period=='annual' and '손익구조' in d['title']:
                            reason=explicit_loss_reason(s['body'],year,scope)
                            if reason:
                                notes.append({'document_id':d['id'],'locator':s['heading']+' · 매출액 또는 손익구조 변동 주요원인',
                                    'body':'','supplemental':True,'disclosed_reason':reason})
                        if not ambiguous:notes.append({'document_id':d['id'],'locator':s['heading']+' · 원문 문장',
                            'body':s['body'],'supplemental':True})
            sources.append(item)
    return notes,sources
