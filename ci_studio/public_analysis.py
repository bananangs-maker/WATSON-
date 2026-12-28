"""Read-only analyses of agency snapshots. Never contributes to DART facts."""
import math, re
from datetime import date
from . import public_data as p

SUMMARY_FIELDS={
    'revenue':'매출액 (원문 단위)','operating_profit':'영업이익 (원문 단위)',
    'net_income':'당기순이익 (원문 단위)','assets':'자산 (원문 단위)',
    'liabilities':'부채 (원문 단위)','equity':'자본 (원문 단위)'
}

def number(value,nonnegative=False):
    if isinstance(value,bool) or value is None:return None
    s=str(value).strip()
    if not re.fullmatch(r'[-+]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?',s):return None
    try:v=float(s.replace(',',''))
    except (ValueError,OverflowError):return None
    return v if math.isfinite(v) and (not nonnegative or v>=0) else None

def count(value):
    v=number(value,True)
    return int(v) if v is not None and v.is_integer() and v<=1e12 else None

def reference(value):
    if not isinstance(value,str):return None
    if re.fullmatch(r'\d{8}',value):value=value[:4]+'-'+value[4:6]+'-'+value[6:]
    try:return date.fromisoformat(value)
    except ValueError:return None

def scope_of(row):
    label=str(row.get('재무제표 구분',''))
    code=str(row.get('재무제표 구분코드','')).lower()
    both=('연결' in label or 'consolidatedmember' in code,'별도' in label or '개별' in label or 'separatemember' in code or 'individualmember' in code)
    return 'CFS' if both==(True,False) else 'OFS' if both==(False,True) else None

def percent(n,d):
    if n is None or d is None or d<=0:return None
    value=n/d*100
    return round(value,3) if math.isfinite(value) else None

def finance(cid,start,year,as_of):
    rows=[];coverage=[];groups={}
    for y in range(start,year+1):
        snap=p.snapshot(cid,2,y)
        coverage.append({'year':y,'status':snap.get('status'),'count':len(snap.get('rows',[])),
                         'last_error':snap.get('last_error'),'collected_at':snap.get('collected_at')})
        for r in snap.get('rows',[]):
            ref=reference(r.get('자료 기준일'));scope=scope_of(r)
            currency=str(r.get('통화','')).strip().upper()
            status=snap.get('status')
            rows.append({'year':y,'status':status,'row':r})
            # Compare only explicitly classified records on the same closing-date
            # basis; missing scope, currency, month or duplicate conflicting values
            # must not be presented as a full-year trend.
            if status not in ('matched','candidate') or not scope or not re.fullmatch(r'[A-Z]{3}',currency):continue
            if not ref or ref.year!=y or ref>as_of or (ref.month,ref.day)!=(12,31):continue
            v={k:number(r.get(label)) for k,label in SUMMARY_FIELDS.items()}
            if all(x is None for x in v.values()):continue
            v['operating_margin']=percent(v['operating_profit'],v['revenue'])
            v['debt_ratio']=percent(v['liabilities'],v['equity'])
            key=(scope,currency,status)
            groups.setdefault(key,{}).setdefault(y,[]).append(v)
    series=[]
    for (scope,currency,status),by_year in sorted(groups.items()):
        points=[]
        for y in range(start,year+1):
            candidates=by_year.get(y,[])
            v=candidates[0] if candidates and all(x==candidates[0] for x in candidates) else None
            points.append({'year':y,'values':v,'conflict':bool(candidates and v is None)})
        if any(p['values'] for p in points):
            series.append({'scope':scope,'currency':currency,'status':status,'points':points})
    return {'coverage':coverage,'rows':rows[:1000],'truncated':len(rows)>1000,'series':series,
            'reference':'현재 조회된 기관 자료 · 12월 31일 기준, 동일 재무제표 범위와 통화만 비교. 과거 공개시점 재현 아님.'}

def month_index(month):
    return int(month[:4])*12+int(month[5:])-1

def month_text(index):
    year,month=divmod(index,12)
    return f'{year:04d}-{month+1:02d}'

def employment(cid,year,as_of):
    nps=p.snapshot(cid,13,year);insurance=p.snapshot(cid,14,year)
    workplaces=[];seen=set();cutoff=as_of.strftime('%Y-%m')
    for r in nps.get('rows',[]):
        seq=r.get('사업장 식별번호')
        if not seq or seq in seen:continue
        seen.add(seq)
        history=nps.get('history',{}).get(seq,{})
        data={}
        for x in history.get('rows',[]):
            month=p.month_key(x.get('자료생성년월'))
            if month and month<=cutoff:
                data[month]={'members':count(x.get('가입자 수')),'acquired':count(x.get('신규 취득자 수')),
                             'lost':count(x.get('상실 가입자 수')),'notice':number(x.get('당월 고지금액'),True)}
        base_month=p.month_key(r.get('자료생성년월'))
        if base_month and base_month<=cutoff and base_month not in data:
            metrics={'members':count(r.get('가입자 수')),'acquired':count(r.get('신규 취득자 수')),
                     'lost':count(r.get('상실 가입자 수')),'notice':number(r.get('당월 고지금액'),True)}
            if any(v is not None for v in metrics.values()):data[base_month]=metrics
        points=[];latest=None;mom=None;yoy=None
        if data:
            last=max(data);end=month_index(last);start=max(month_index(min(data)),end-35)
            points=[{'month':month_text(i),**(data.get(month_text(i)) or {'members':None,'acquired':None,'lost':None,'notice':None})} for i in range(start,end+1)]
            latest=points[-1]
            for n,name in ((1,'mom'),(12,'yoy')):
                prev=data.get(month_text(end-n),{}).get('members')
                v=latest.get('members')
                delta=v-prev if v is not None and prev is not None else None
                if name=='mom':mom=delta
                else:yoy=delta
        workplaces.append({'seq':seq,'name':r.get('사업장명'),'address':r.get('도로명주소') or r.get('주소'),
                           'history':points,'latest':latest,'mom':mom,'yoy':yoy,'last_error':history.get('last_error'),
                           'collected_at':history.get('collected_at')})
    return {'workplaces':workplaces,'history_limited':bool(nps.get('history_limited')),
            'insurance':{'status':insurance.get('status'),'rows':insurance.get('rows',[]),'collected_at':insurance.get('collected_at')},
            'reference':'사업장별 국민연금 가입자 및 고지기준 취득·상실. 기업 전체 임직원 수 또는 실제 입·퇴사자 수와 다름.'}

def factories(cid,year):
    snap=p.snapshot(cid,12,year);by_id={};no_id=[]
    for r in snap.get('rows',[]):
        fid=str(r.get('공장관리번호') or '').strip()
        if not fid:no_id.append(r);continue
        by_id.setdefault(fid,[]).append(r)
    def distinct(records,key):return sorted({str(r[key]).strip() for r in records if r.get(key) and str(r[key]).strip()})
    plants=[];regions={};products=set();parks=set()
    for fid,rs in by_id.items():
        addresses=distinct(rs,'도로명주소');region=None
        if len(addresses)==1:region=addresses[0].split()[0]
        if region:regions[region]=regions.get(region,0)+1
        ps=distinct(rs,'주생산품');industrial=distinct(rs,'산업단지')
        products.update(ps);parks.update(industrial)
        plants.append({'id':fid,'addresses':addresses,'region':region,'parks':industrial,'products':ps,
                       'industries':distinct(rs,'업종'),'registered':distinct(rs,'최초 등록일'),'workers':distinct(rs,'등록 고용인원')})
    return {'status':snap.get('status'),'plants':plants,'unidentified_rows':len(no_id),'regions':regions,
            'products':sorted(products),'parks':sorted(parks),'collected_at':snap.get('collected_at'),
            'hint':p.factory_hint(cid),'truncated':bool(snap.get('truncated')),'reference':'공장관리번호로 중복 제거한 회사명 검색 후보. 기업 전체 공장 수, 생산량·생산능력 또는 현재 가동 여부 아님.'}

def analyze(cid,group,start,year,as_of):
    if group=='finance':return finance(cid,start,year,as_of)
    if group=='employment':return employment(cid,year,as_of)
    if group=='factories':return factories(cid,year)
    return {}


def preview(cid,group,start,year,as_of):
    data=analyze(cid,group,start,year,as_of)
    if group=='finance':return {'series':data['series']}
    if group=='employment':return {**data,'workplaces':[{**w,'history':[]} for w in data['workplaces'][:3]]}
    if group=='factories':return {**data,'plants':[{'id':r['id']} for r in data['plants']]}
    return {}
