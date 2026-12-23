"""Resolve declared business products to official KOSIS industrial indicators.
No synthetic estimates, unknown industry codes, or company-name guessing."""
import re, logging
from . import external_data

# Narrow industrial mappings, with related downstream industries explicitly labelled.
RULES=[
    (r'전해액|전해질|이차전지|2차전지|배터리|리튬이온|축전지', '전지', r'^(?:일차전지및축전지|전지|축전지|이차전지|리튬이온전지)(?:제조업)?$', '관련 전방산업'),
    (r'NMP|유기용제|용제|화학제품|화학소재|정밀화학', '화학제품', r'^(?:화학물질및화학제품(?:제조업)?(?:;?의약품제외)?|기초화학물질(?:제조업)?)$', '관련 산업'),
    (r'반도체|웨이퍼|포토레지스트', '반도체', r'^반도체(?:제조업)?$', '관련 산업'),
    (r'디스플레이|OLED|LCD', '디스플레이', r'^(?:디스플레이|전자부품)(?:제조업)?$', '관련 산업'),
    (r'자동차|차량부품', '자동차', r'^자동차및트레일러(?:제조업)?$', '관련 산업'),
    (r'철강|제철|강판', '철강', r'^(?:1차철강|제1차금속)(?:제조업)?$', '관련 산업'),
    (r'석유정제|정유|석유제품', '석유정제', r'^(?:코크스,?연탄및석유정제품|석유정제품)(?:제조업)?$', '관련 산업'),
    (r'건설|시멘트', '시멘트', r'^시멘트(?:제조업)?$', '관련 산업'),
    (r'의약품|제약', '의약품', r'^(?:의료용물질및의약품|의약품)(?:제조업)?$', '관련 산업'),
    (r'식품|음식료', '식품', r'^식료품(?:제조업)?$', '관련 산업'),
]
def norm(value):
    return re.sub(r'[\s·()／/]', '', str(value or ''))
def industry_name(value):
    return re.sub(r'^\d+[.:-]?', '', norm(value))
def classify(labels):
    matches=[]
    for pattern,name,sector,relation in RULES:
        evidence=[x for x in labels if re.search(pattern,x,re.I)]
        if evidence: matches.append({'name':name,'pattern':sector,'relation':relation,'business':evidence[:5]})
    return matches[:4]
def metadata_selections(meta,match):
    groups={}
    for r in meta:
        obj=str(r.get('OBJ_ID') or '')
        code=str(r.get('ITM_ID') or '')
        name=str(r.get('ITM_NM') or '')
        if obj and code and name:groups.setdefault(obj,[]).append((code,name))
    items=[];item_group=None
    for key,entries in groups.items():
        chosen=[]
        for metric in ('생산','출하','재고'):
            options=[(code,name) for code,name in entries if metric+'지수' in norm(name) and not any(t in name for t in ('내수','수출','전년','전월','비율'))]
            if options:
                chosen.append(next(((c,n) for c,n in options if '계절조정' in n),next(((c,n) for c,n in options if '원지수' in n),options[0])))
        if len(chosen)>len(items):items=chosen;item_group=key
    if not items:return None
    dimensions=[(k,entries) for k,entries in groups.items() if k!=item_group]
    if len(dimensions) not in (1,2):return None
    objects=[];sector=None;national=False
    for _,entries in dimensions:
        candidates=[(code,name) for code,name in entries if re.fullmatch(match['pattern'],industry_name(name))]
        if candidates:
            # First exact narrow name; national manufacturing aggregate is never used as a substitute.
            code,sector=next(((c,n) for c,n in candidates if industry_name(n)==match['name']),candidates[0])
            objects.append(code)
        else:
            total=next(((c,n) for c,n in entries if norm(n) in ('전국','전국계')),None)
            if not total:return None
            objects.append(total[0]);national=True
    if sector is None or (len(dimensions)==2 and not national):return None
    return '+'.join(c for c,_ in items),objects,sector

async def collect(labels,start,end,client=None):
    matches=classify(labels)
    errors=[];data=[]
    if not matches:return {'data':[],'matches':[],'errors':['공시 사업부문에서 대응 산업 미확인']}
    """Use search and metadata instead of assuming permanent table or item codes."""
    tables=await external_data.kosis_search('광공업생산지수',client)
    candidates=[t for t in tables if str(t.get('org'))=='101' and '시도/산업별광공업생산지수' in norm(t.get('title')).replace('시도산업별','시도/산업별')]
    if not candidates:
        candidates=[t for t in tables if str(t.get('org'))=='101' and '산업별' in str(t.get('title')) and '광공업생산지수' in norm(t.get('title'))]
    candidates.sort(key=lambda t:'2020' not in str(t.get('title')))
    if not candidates:return {'data':[],'matches':matches,'errors':['공식 광공업 통계표 미확인']}
    table=candidates[0]
    meta=await external_data.get('KOSIS','statisticsData.do',{'method':'getMeta','type':'ITM','orgId':table['org'],'tblId':table['table']},ttl=86400,client=client)
    log=logging.getLogger('uvicorn.error')
    log.info('ARGUS industry table %s meta rows=%s categories=%s',table['table'],len(meta),len({r.get('OBJ_ID') for r in meta}))
    start_prior=str(max(2015,int(start[:4])-1))+start[4:]
    for match in matches:
        selection=metadata_selections(meta,match)
        if not selection:
            errors.append(match['name']+' 공식 분류 미확인');continue
        item,objects,sector=selection
        for order in (objects,list(reversed(objects))) if len(objects)>1 else (objects,):
            try:
                series=await external_data.kosis_series(table['org'],table['table'],item,order,start_prior,end,client)
            except external_data.SourceError as e:
                if order==objects and len(objects)>1:continue
                errors.append(match['name']+' '+str(e));break
            verified=[]
            for entry in series['series']:
                if not any(industry_name(n)==industry_name(sector) for n in entry['objects']):continue
                if len(objects)>1 and not any(norm(n) in ('전국','전국계') for n in entry['objects']):continue
                if not any(k in norm(entry.get('item_name')) for k in ('생산지수','출하지수','재고지수')):continue
                entry['rows']=[r for r in entry['rows'] if start<=r['month']<=end]
                if any(r['value'] is not None for r in entry['rows']):verified.append(entry)
            if verified:
                series['series']=verified;series['match']={**match,'sector':sector};series['title']=table['title'];data.append(series)
                log.info('ARGUS industry %s sector=%s series=%s',table['table'],sector,len(verified));break
        else:errors.append(match['name']+' 통계값 미확인')
    return {'data':data,'matches':matches,'errors':errors}
