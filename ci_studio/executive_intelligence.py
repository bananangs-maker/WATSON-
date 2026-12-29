"""Conservative, period-aligned executive intelligence from DART disclosures."""
import re
from collections import Counter, defaultdict
from datetime import date
from .ownership import expand

UNKNOWN = '미확인'
DEGREES = ('학사', '석사', '박사')
# Only explicitly stated credentials; attendance / completion is not a degree.
UNIVERSITY = re.compile(r'(?:[A-Za-z][A-Za-z .&-]{1,70} University|University of [A-Za-z .&-]{2,60}|MIT|KAIST|POSTECH|UNIST|GIST|DGIST|[가-힣]{2,16}(?:대학교|대학원|대학)|(?:서울|연세|고려|한양|성균관|서강|경희|부산|전남|경북|중앙|건국|동국|인하|아주|숭실|충남|충북|한국외국어|이화여|홍익|광운|단국|국민|전북|울산|영남|계명|명지|한림|동아)대)(?![가-힣])', re.I)
MAJOR = re.compile(r'([가-힣]{2,24}(?:공학|과학|학과|학부|학))(?:\s*(?:과|전공|학사|석사|박사|졸업|수료|$))')
EMPLOYER = re.compile(r'(?<![가-힣A-Za-z])(?:(?:\([전前]\)|[전前][)）:：]|[전前]\s+)\s*|(?:이전|전직)\s*[:：]\s*)([^\n;,/]{2,65})')
SPECIALTIES = (
    ('연구개발', r'연구|R&D|기술개발|CTO'), ('생산·품질', r'생산|공장|제조|품질|공정'),
    ('재무·회계', r'재무|회계|자금|CFO'), ('영업·마케팅', r'영업|마케팅|판매'),
    ('전략·기획', r'전략|기획|사업개발'), ('인사·지원', r'인사|총무|지원|HR'),
    ('법무·감사', r'법무|감사|준법'), ('구매·물류', r'구매|물류|SCM'),
    ('경영총괄', r'대표이사|경영총괄|CEO'))
def clean(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip()

def norm(value):
    return re.sub(r'\s+', '', clean(value)).casefold()

def unique(values):
    return list(dict.fromkeys(v for v in values if v is not None and v != ''))

def birth(value):
    m = re.fullmatch(r'(\d{4})\s*[.\-/년 ]\s*(\d{1,2})(?:\s*월)?[.]?', clean(value))
    if m and 1900 <= int(m[1]) <= 2100 and 1 <= int(m[2]) <= 12:
        return f'{int(m[1]):04d}-{int(m[2]):02d}'
    return None

def age_at(value, end):
    b = birth(value)
    if not b: return None
    y, m = map(int, b.split('-'))
    age = end.year-y-(end.month<m)
    return age if 18 <= age <= 110 else None

def tenure(value, end, dotted=False):
    t = clean(value)
    m = re.fullmatch(r'(\d+)\s*년(?:\s*(\d+)\s*(?:개월|월))?', t)
    if m:
        y, mo = int(m[1]), int(m[2] or 0)
        return round(y+mo/12, 2) if y <= 80 and mo < 12 else None
    m = re.fullmatch(r'(\d+)\s*개월', t)
    if m and int(m[1]) <= 960: return round(int(m[1])/12, 2)
    m = re.fullmatch(r'(\d{4})[.\-/년 ]\s*(\d{1,2})(?:[.\-/월 ]\s*\d{1,2})?\s*(?:월)?\s*[~～-]\s*(?:현재|재직중)?', t)
    if m and 1 <= int(m[2]) <= 12:
        months = (end.year-int(m[1]))*12+end.month-int(m[2])
        return round(months/12, 2) if 0 <= months <= 960 else None
    # Some reports use compact years.months with no units. Accept only
    # an established notation convention, not arbitrary decimal years.
    m=re.fullmatch(r'(\d{1,2})[.](\d{1,2})',t)
    if dotted and m and int(m[1])<=80 and int(m[2])<12:
        return round(int(m[1])+int(m[2])/12,2)
    return None

def university_name(s):
    s = clean(s)
    if s.endswith('대학원'): s = s[:-3]+'대학교'
    elif s.endswith('대'): s += '학교'
    return s

def qualifications(career):
    # Require explicit education context to avoid former employers that are universities.
    parts = re.split(r'[\n\r;|•ㆍ]+|\s+[·/]\s+|(?=\s(?:前|現|전직|현직)\s)', career)
    universities, majors, degrees, employers = [], [], [], []
    for part in parts:
        part = clean(part)
        if not part: continue
        edu = bool(re.search(r'학사|석사|박사|졸업|수료|전공|학위|학과|학부|대학교|대학원|University|KAIST|POSTECH|MIT|UNIST|GIST|DGIST|MBA', part, re.I))
        work = bool(re.search(r'교수|강사|총장|교직|연구원|근무|재직|임원|이사|대표|사장|부장|팀장', part))
        if edu and (not work or re.search(r'학사|석사|박사|졸업|수료|전공|학위', part)):
            universities.extend(university_name(m[0]) for m in UNIVERSITY.finditer(part))
            majors.extend(m[1].removesuffix('학과')+'학' if m[1].endswith('학과') else m[1] for m in MAJOR.finditer(part) if m[1] not in ('대학교','대학원','대학','학사','석사','박사'))
            if not re.search(r'수료|재학|중퇴|과정|예정|명예', part):
                degrees.extend(d for d in DEGREES if d in part)
            if not re.search(r'수료|재학|중퇴|과정|예정|명예', part):
                for d, pattern in [('석사',r'\b(?:MBA|M\.?S\.?|M\.?A\.?)\b'), ('박사',r'\bPh\.?D\.?\b'), ('학사',r'\bB\.?[AS]\.?\b')]:
                    if re.search(pattern,part,re.I): degrees.append(d)
        for m in EMPLOYER.finditer(part):
            # Require a role separator, explicit corporate suffix, or a known role after the name.
            s = clean(m[1])
            c = re.match(r'(.+?)\s+(?:대표이사|부대표|부사장|사장|전무|상무|이사|부장|팀장|본부장|연구원|근무|재직|고문|CFO|CEO|CTO|회장|부회장|실장|차장|과장)(?:\b|$)', s)
            if c: employers.append(c[1])
            else:
                c = re.match(r'((?:\(주\)|㈜|주식회사)\s*[^ ]+|[^ ]+\s*(?:\(주\)|㈜|주식회사|Inc\.|Ltd\.))',s)
                if c: employers.append(c[1])
        # A career list often uses corporate legal names without a 前 prefix.
        # Explicit current affiliations and unclear narrative lines are excluded.
        if not re.match(r'^(?:[현現][)）:：]|\([현現]\)|현재|현직)',part):
            corporate=re.match(r'^((?:\(주\)|㈜|주식회사)\s*[^ ]+|[^ ]+\s*(?:\(주\)|㈜|주식회사))\s*(.+)$',part)
            if corporate and re.search(r'대표|사장|상무|전무|이사|센터장|부문장|부장|본부장|팀장|담당|연구위원|경영|영업|PU장|BU장|실장|고문|상담역',corporate[2]):
                employers.append(corporate[1].replace('(주)','').replace('㈜','').replace('주식회사','').strip())
    return unique(universities), unique(majors), max(degrees, key=DEGREES.index) if degrees else None, unique(employers)

def origin(career):
    internal = bool(re.search(r'내부\s*(?:승진|발탁|육성)|사내\s*승진', career))
    external = bool(re.search(r'외부\s*(?:영입|발탁)|경력\s*영입', career))
    return '내부 승진' if internal and not external else '외부 영입' if external and not internal else UNKNOWN

FIELD_HEADERS = {
    'nm': ('성명','이름'), 'birth_ym': ('출생년월','출생연월','생년월일'),
    'ofcps': ('직위','직책'), 'chrg_job': ('담당업무','담당직무'),
    'main_career': ('주요경력','학력및경력','주요학력및경력','약력','경력'), 'education': ('학력','최종학력'),
    'hffc_pd': ('재직기간','근속기간'), 'rgist_exctv_at':('등기임원여부','등기여부'),
}
def original_rows(entry):
    candidates = []
    for block in entry.get('blocks',[]):
        if block.get('type') != 'table': continue
        grid = expand(block.get('rows',[]))
        for i, header in enumerate(grid[:5]):
            cols = {k: next((j for j,v in enumerate(header) if norm(v) in names),None) for k,names in FIELD_HEADERS.items()}
            if any(cols[k] is None for k in ('nm','main_career','ofcps')): continue
            rows = [{k:r[j] for k,j in cols.items() if j is not None} for r in grid[i+1:]]
            for r in rows:
                if r.get('education'):r['main_career']=r['education']+'\n'+r.get('main_career','')
            if rows: candidates.append(rows)
            break
    # Multiple tables may represent registered/nonregistered executives. Dedup later.
    return [r for rows in candidates for r in rows]

def point(entry):
    end = date.fromisoformat(entry['date'])
    groups = defaultdict(list)
    for row in entry.get('rows',[]):
        name=clean(row.get('nm'))
        if not name or norm(name) in ('합계','소계','계','성명','이름','-','해당없음','해당사항없음','총계'): continue
        groups[norm(name)].append(row)
    # In a homogeneous column, a .10 or .11 entry is evidence for a
    # years.months notation rather than one-decimal-place rounding.
    raw_tenures=[clean(r.get('hffc_pd')) for rs in groups.values() for r in rs if clean(r.get('hffc_pd')) not in ('','-','—')]
    dotted=bool(raw_tenures and all(re.fullmatch(r'\d{1,2}[.]\d{1,2}',v) and int(v.split('.')[1])<12 for v in raw_tenures)
                and any(v.endswith(('.10','.11')) for v in raw_tenures))
    decimal_years=bool(raw_tenures and all(re.fullmatch(r'\d{1,2}[.]\d',v) and float(v)<=80 for v in raw_tenures))
    people=[]
    for name, rows in groups.items():
        births=unique(birth(r.get('birth_ym')) for r in rows)
        # Do not merge different birth months; unidentifiable rows are included only
        # when the name resolves to a single explicitly identified person.
        buckets=defaultdict(list)
        for r in rows:
            b=birth(r.get('birth_ym'))
            if not b and len(births)==1:b=births[0]
            if not b and len(births)>1:continue
            buckets[b].append(r)
        for b, rs in buckets.items():
            career='\n'.join(unique(str(r.get('main_career') or '') for r in rs))
            universities, majors, degree, companies=qualifications(career)
            jobs=unique(clean(r.get('chrg_job')) for r in rs)
            positions=unique(clean(r.get('ofcps')) for r in rs)
            spec=[label for label,pattern in SPECIALTIES if re.search(pattern,' '.join(jobs+positions),re.I)]
            tenures=unique(tenure(r.get('hffc_pd'),end,dotted) if not decimal_years else float(clean(r.get('hffc_pd'))) if re.fullmatch(r'\d{1,2}[.]\d',clean(r.get('hffc_pd'))) else None for r in rs)
            tenures=[v for v in tenures if v is not None]
            people.append({'name':clean(rs[0].get('nm')),'birth':b,'position':', '.join(positions),'job':', '.join(jobs),
                'age':age_at(b,end),'tenure':tenures[0] if len(tenures)==1 else None,'universities':universities,
                'majors':majors,'degree':degree,'origin':origin(career),'prior_companies':companies,'specialties':spec,'career':career})
    n=len(people)
    if not n:return None
    def distribution(k):
        counts=Counter()
        for p in people:
            v=p[k]
            counts.update((v if isinstance(v,list) else [v]) or [UNKNOWN])
        return [{'label':label,'count':count,'percent':round(count/n*100,1)} for label,count in sorted(counts.items(),key=lambda x:(x[0]==UNKNOWN,-x[1],x[0]))]
    def coverage(k):
        return sum(p[k] is not None and p[k]!=UNKNOWN and p[k]!=[] for p in people)
    def avg(k):
        vals=[p[k] for p in people if p[k] is not None]
        return round(sum(vals)/len(vals),2) if vals else None
    for p in people:
        p['degree']=p['degree'] or UNKNOWN
    advanced=sum(p['degree'] in ('석사','박사') for p in people)
    external=sum(p['origin']=='외부 영입' for p in people)
    return {'date':entry['date'],'source_id':entry.get('source_id'),'source_ids':entry.get('source_ids',[entry.get('source_id')]),'url':entry.get('url'),
        'tenure_basis':'공시 소수 연수 표기(월 환산 미적용)' if decimal_years else '년·개월 표기' if dotted else '명시 기간',
        'total':n,'average_age':avg('age'),'average_tenure':avg('tenure'),
        'advanced_count':advanced,'advanced_share':round(advanced/n*100,1) if coverage('degree') else None,
        'external_count':external,'external_share':round(external/n*100,1) if coverage('origin') else None,
        'coverage':{k:coverage(k) for k in ('age','tenure','universities','majors','degree','origin','prior_companies','specialties')},
        'distributions':{k:distribution(k) for k in ('universities','majors','degree','origin','prior_companies','specialties')},'people':people}

def build(data, originals=(), period='annual'):
    entries={e['date']:e for e in data.get('executives',[]) if e.get('rows')}
    fallback=defaultdict(list)
    for e in originals:
        if e.get('section') in ('임원및직원등의현황','임원현황'):
            rows=original_rows(e)
            if rows:fallback[e['date']].append((e,rows))
    for day, candidates in fallback.items():
        if day in entries:continue
        # Prefer the explicit executive section rather than overlapping parent.
        chosen=next(((e,rows) for e,rows in candidates if e['section']=='임원현황'),candidates[0])
        entries[day]={**chosen[0],'rows':chosen[1]}
    points=[]
    for entry in sorted(entries.values(),key=lambda e:e['date']):
        p=point(entry)
        if p:points.append(p)
    for i,p in enumerate(points):
        p.update(new=None,departed=None,retained=None)
        if i==0:continue
        prev=points[i-1]
        a,b=date.fromisoformat(prev['date']),date.fromisoformat(p['date'])
        months=(b.year-a.year)*12+b.month-a.month
        # Compare only consecutive report snapshots with reliable identities.
        if months != (12 if period=='annual' else 3) or any(not x['birth'] for x in prev['people']+p['people']):continue
        old={(norm(x['name']),x['birth']) for x in prev['people']}
        now={(norm(x['name']),x['birth']) for x in p['people']}
        p.update(new=len(now-old),departed=len(old-now),retained=len(now&old))
    return {'periods':points,'method':'공시 기말 임원 명단 기준. 연령은 출생연월 기준 근사 만 나이. 재직기간은 공시에 명시된 기간 기준. 소수 연수 표기는 공시값 그대로(월 환산 미적용). 학위·영입 비율은 전체 임원 중 공시로 확인된 인원 비율(하한). 이전 근무처·대학·전공·전문성은 복수 집계; 미확인은 별도 표시. 명단 변화는 실제 취임·퇴임일과 다를 수 있음.'}
