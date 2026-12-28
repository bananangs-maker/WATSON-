"""Annual research headcount: reported counts first, non-recursive estimates second.

Only stored official filings and explicitly registered evidence are used. Unstated scope or dates remain unstated;
an estimate never becomes a benchmark for another estimate.
"""
import json
import math
import re
from collections import defaultdict
from datetime import date
from statistics import median
from lxml import etree

from . import db, store
from .models import timestamp
from .parsing import number, parse_notes, period_of
from .note_analysis import UNITS
from .disclosure_detail import account, clean, table_columns, filing_terms, RD_ACCOUNTS, note_cell

SECTION='주요계약및연구개발활동'
MAX_PEERS=4
HEAD=re.compile(r'^(?:연구개발인력|연구인력|연구개발인원|연구인원|연구원)(?:현황|수|총원|합계|구성|\(명\))?$')
TOTAL=re.compile(r'^(?:합계|총계|총원|계|전체|합계\(명\))$')
STAFF_CONTEXT=re.compile(r'연구(?:개발)?(?:인력|인원|원)(?:현황|구성|수|총원|합계)|연구개발조직및인력')
COST_PER_HEAD={'연구인력1인당인건비','연구개발인력1인당인건비','연구원1인당인건비','1인당연구개발인건비'}
SOURCE_TYPES=('기업 공시','공공기관 공식 데이터','기업 공식 발표')


def last_year(year,quarter,period,as_of):
    return min(year-(period!='annual' and quarter<4),as_of.year-1)


def scope_of(text):
    s=clean(text)
    if s in ('연결','연결전체','CFS'):return 'CFS'
    if s in ('별도','개별','별도전체','개별전체','OFS'):return 'OFS'
    consolidated=bool(re.search(r'연결(?:재무제표|기준|실체|회사|대상종속기업포함)|당사및종속(?:회사|기업)',s))
    separate=bool(re.search(r'별도(?:재무제표|기준)|개별(?:재무제표|기준)|당사(?:의|는|가)?(?:총)?(?:연구개발인력|연구인력|연구개발비용|연구개발비|연구원)|당사기준|법인전체',s))
    return 'CFS' if consolidated and not separate else 'OFS' if separate and not consolidated else None


def count_value(value):
    raw=str(value).strip().removesuffix('명').strip()
    if not re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d{1,10})(?:\.0+)?',raw):return None
    digits=raw.replace(',','').split('.')[0]
    return int(digits) if len(digits)<=10 else None


def point(value,doc,scope=None,as_of=None,locator='',label=''):
    return {'value':value,'document_id':doc['id'],'scope':scope,'as_of':as_of,
            'locator':locator,'label':label,'receipt':doc.get('external_id','').split(':')[0],
            'published_at':doc['published_at'][:10]}


def pick(items,scope,*,prefer_dated=False):
    """Prefer matching scope; refuse conflicting values within the chosen group."""
    if not items:return None,False
    matches=[x for x in items if x['scope']==scope]
    unknown=[x for x in items if x['scope'] is None]
    chosen=matches or unknown or items
    if prefer_dated and any(x['as_of'] for x in chosen):
        chosen=[x for x in chosen if x['as_of']]
    if len({(x['value'],x['scope'],x['as_of']) for x in chosen})!=1:
        return None,True
    return chosen[0],False


def year_end_confirmed(text,year):
    s=clean(text)
    return bool(re.search(rf'{year}(?:년|[./-])12(?:월|[./-])(?:31(?:일)?|말)|{year}년말|당기말|기말기준',s))


def wrong_date(text,year):
    # Explicitly stated different observation dates must never be treated
    # as year-end headcounts for this fiscal year.
    dates=re.findall(r'(20\d{2})(?:년|[./-])(\d{1,2})(?:월|[./-])(\d{1,2})',clean(text))
    return bool(dates) and any((int(y),int(m),int(d))!=(year,12,31) for y,m,d in dates)


def table_headcounts(note,doc,year):
    for table in note['tables']:
        grid=table.get('expanded_rows') or table.get('rows',[])
        if not grid or table.get('layout'):continue
        h=table.get('header_rows') or next((i for i,r in enumerate(grid) if any(count_value(x) is not None for x in r[1:])),0)
        if not 0<h<len(grid):continue
        context=note['title']+' '+table.get('context','')
        header_text=' '.join(' '.join(r) for r in grid[:h])
        if re.search(r'채용계획|채용예정|인력계획|증원계획|목표인원|예상인원|예정인원|평균인원',clean(context+' '+header_text)):continue
        dedicated=bool(STAFF_CONTEXT.search(clean(context)))
        scope=scope_of(context+' '+header_text)
        unit=bool(re.search(r'단위[:：]명|인원(?:수)?\(명\)|인력(?:수)?\(명\)',clean(context+' '+header_text)))
        cols=[]
        for col in range(1,max(map(len,grid[:h]))):
            labels=list(dict.fromkeys(account(r[col]) for r in grid[:h] if col<len(r) and r[col]))
            years=[p for x in labels if (p:=period_of(x,year)) is not None]
            if years and any(p!=year for p in years):continue
            label=''.join(labels)
            is_count=bool(re.search(r'^(?:인원|인력|연구인력|연구개발인력|연구원)(?:수|\(명\))?$|^(?:합계|총계|총원|계)(?:\(명\))?$',label))
            if years or is_count or (unit and len(grid[0])==2):
                cols.append((col,bool(years),is_count))
        # A clearly identified current-period column wins; do not choose
        # between degree, gender, or organization columns by position.
        dated=[x for x in cols if x[1]]
        if dated:cols=dated
        if len(cols)!=1:continue
        col,year_column,is_count=cols[0]
        for i,r in enumerate(grid[h:],h):
            if col>=len(r) or not r:continue
            label=account(r[0])
            if not (HEAD.fullmatch(label) or dedicated and TOTAL.fullmatch(label)):continue
            if not (unit or is_count or str(r[col]).strip().endswith('명') or label.endswith('(명)')):continue
            value=count_value(r[col])
            if value is None:continue
            at=f'{year}-12-31' if not wrong_date(context+' '+header_text,year) and year_end_confirmed(context+' '+header_text,year) else None
            annual_observation=year_column and not wrong_date(context+' '+header_text,year) and not re.search(r'평균|누적',clean(header_text))
            paths=table.get('cell_paths') or []
            locator=paths[i][col] if i<len(paths) and col<len(paths[i]) else table.get('locator','')
            yield point(value,doc,scope,at,locator,'연구인력 공시 표')|{'annual_observation_year':year if annual_observation else None}


def narrative_headcounts(note,doc,year):
    for line in note['body'].splitlines():
        for sentence in re.split(r'(?<=[다요])\.\s*|[;\n]',line):
            if re.search(r'예정|계획|채용|증원|목표|확보할|이상|이하|약\s*\d|평균|프로젝트|과제별',sentence):continue
            match=re.search(r'연구(?:개발)?(?:\s*인력|\s*인원|원)\s*(?:수\s*)?(?:은|는|이|가|:|：)?\s*(?:\(.*?\)\s*)?(?:총\s*)?([\d,]+)\s*명(?!\s*(?:중|이상|이하))',sentence)
            if not match:continue
            # Require an actual aggregate statement, not a mention of one lab's staffing.
            if not re.search(r'당사|회사|연결|전체|총\s*[\d,]+\s*명',sentence):continue
            if re.search(r'연구소별|센터별|연구팀|부문별|중\s*\d|박사|석사',sentence):continue
            v=count_value(match[1])
            if v is None:continue
            at=f'{year}-12-31' if year_end_confirmed(sentence,year) and not wrong_date(sentence,year) else None
            yield point(v,doc,scope_of(sentence+' '+note['title']),at,note.get('locator',''),'연구인력 공시 문장')


def section_inputs(notes,doc,year,selected_scope,statements=()):
    counts=[];amounts=defaultdict(list)
    terms=filing_terms(notes,statements,year)
    for note in notes:
        counts.extend(table_headcounts(note,doc,year));counts.extend(narrative_headcounts(note,doc,year))
        for t,grid,h,col,y,headers,unit in table_columns(note,year,terms):
            if y!=year or not unit:continue
            ctx=note['title']+' '+t.get('context','')
            if '연구개발' not in clean(ctx):continue
            # Monetary scope belongs to this exact table, not the scope under
            # which the shared business-report section happened to be saved.
            declared=scope_of(ctx+' '+' '.join(' '.join(r) for r in grid[:h]))
            explicit_total=any(account(cell) in ('연구개발비총계','연구개발비용총계','연구개발비합계','연구개발비용합계') for row in grid[h:] for cell in row[:2])
            for i in range(h,len(grid)):
                if col>=len(grid[i]):continue
                labels=[account(x) for x in grid[i][:col] if x.strip() and number(x.strip().rstrip('%')) is None]
                if not labels:continue
                label=labels[-1]
                key=RD_ACCOUNTS.get(label)
                if label in ('연구개발비합계','연구개발비용합계') or (not explicit_total and label in ('연구개발비계','연구개발비용계')):key='rd_total'
                if label in ('연구개발인건비','연구인력인건비','연구원인건비'):key='rd_personnel'
                if label in COST_PER_HEAD:key='labor_per_head'
                if re.match(r'^연구개발비(?:용)?/?매출액(?:비율|대비)',label) and '%' in str(grid[i][col]):key='rd_ratio'
                if key not in ('rd_total','rd_personnel','labor_per_head','rd_ratio'):continue
                if '평균' in ''.join(headers) or '%' in ''.join(headers):continue
                cell=note_cell(note,t,grid,i,col,year,'%' if key=='rd_ratio' else unit)
                if cell and cell['value']>=0:
                    amounts[key].append(point(cell['value'],doc,declared,f'{year}-12-31',cell['locator'],label)|{'table_locator':t.get('locator',''),'raw':cell['raw']})
    result={'year':year,'counts':counts,'source_id':doc['id'],'receipt':doc['external_id'].split(':')[0]}
    for k in ('rd_total','rd_personnel','labor_per_head','rd_ratio'):
        selected,conflict=pick(amounts[k],selected_scope)
        result[k]=selected
        if conflict:result[k+'_conflict']=True
    return result


def verify_cost_scope(conn,cid,info,doc,as_of):
    # The report's explicit total/ratio must be from the same table.
    # Infer only when exactly one same-receipt official annual revenue
    # reconciles with the published ratio. Never use a later revision.
    total,ratio=info.get('rd_total'),info.get('rd_ratio')
    if not total or not ratio or total['scope'] or total['value']<=0 or ratio['value']<=0 or not total['table_locator'] or total['table_locator']!=ratio['table_locator']:return
    receipt=doc['external_id'].split(':')[0]
    rows=db.rows(conn,"""SELECT f.value,f.scope,d.id FROM facts f JOIN documents d ON d.id=f.document_id
        WHERE d.company_id=? AND d.external_id=? AND d.published_at<=? AND d.source_type='기업 공시'
        AND f.metric='revenue' AND f.fiscal_year=? AND f.quarter=4 AND f.basis='ytd'
        AND f.state IN ('확인','산출') AND f.currency='KRW' AND f.value>0""",
        (cid,receipt,timestamp(str(as_of)),info['year']))
    precision=len(str(ratio['raw']).strip('% ').split('.')[-1]) if '.' in str(ratio['raw']) else 0
    matches=defaultdict(set)
    revenues=defaultdict(set)
    for r in rows:revenues[r['scope']].add(r['value'])
    # An unstated scope cannot be inferred from one available financial scope.
    if ratio['scope'] is None and set(revenues)!={'CFS','OFS'}:return
    if any(len(v)!=1 for v in revenues.values()):return
    for r in rows:
        if math.isclose(total['value']/r['value']*100,ratio['value'],rel_tol=0,abs_tol=.5*10**(-precision)+.0001):
            matches[r['scope']].add(r['id'])
    if len(matches)!=1:return
    matched,ids=next(iter(matches.items()))
    if ratio['scope'] not in (None,matched):return
    for key in ('rd_total','rd_personnel','labor_per_head'):
        p=info.get(key)
        if p and p['scope'] is None and p['table_locator']==total['table_locator']:
            p['scope']=matched;p['scope_source_ids']=sorted(ids)


def read_notes(conn,doc):
    rows=db.rows(conn,'SELECT title,body,tables_json,locator,scope FROM notes WHERE document_id=? ORDER BY id',(doc['id'],))
    notes=[]
    for row in rows:
        row['tables']=json.loads(row.pop('tables_json'))
        notes.append(row)
    if not notes or any('expanded_rows' not in t for n in notes for t in n['tables']):
        raw=conn.execute('SELECT content FROM documents WHERE id=?',(doc['id'],)).fetchone()[0]
        notes=parse_notes(raw,doc['scope'])
    return [n|{'document_id':doc['id'],'receipt':doc['external_id'].split(':')[0],'url':doc['url']} for n in notes]


def latest_sections(conn,cid,first,last,as_of,scope,demo):
    rows=db.rows(conn,"""SELECT id,external_id,reference_date,published_at,url,scope
        FROM documents WHERE company_id=? AND provider='DART 사업보고서' AND source_type='기업 공시'
        AND demo=? AND published_at<=? AND reference_date BETWEEN ? AND ?
        AND external_id LIKE ? ORDER BY published_at,id""",
        (cid,int(demo),timestamp(str(as_of)),f'{first}-12-31',f'{last}-12-31','%:business:'+SECTION))
    latest={}
    for doc in rows:
        ref=doc['reference_date']
        if not ref.endswith('-12-31'):continue
        y=int(ref[:4]);old=latest.get(y)
        # Newer publicly available receipt always wins; prefer selected scope
        # only between duplicate copies of the same receipt.
        rank=lambda d:(d['published_at'],d['external_id'].split(':')[0],d['scope']==scope,d['id'])
        if not old or rank(doc)>rank(old):latest[y]=doc
    return latest


def employee_info(conn,cid,first,last,as_of,demo):
    """The staff API supplies counts, not a consistently declared currency unit.
    Use only explicit legal-entity totals / research job family counts here.
    """
    docs=db.rows(conn,"""SELECT id,external_id,reference_date,published_at,scope FROM documents
        WHERE company_id=? AND provider='OpenDART 정기보고서 주요정보' AND source_type='기업 공시'
        AND demo=? AND scope='OFS' AND published_at<=? AND reference_date BETWEEN ? AND ?
        AND external_id LIKE '%:v2:employees' ORDER BY published_at,id""",
        (cid,int(demo),timestamp(str(as_of)),f'{first}-12-31',f'{last}-12-31'))
    latest={int(d['reference_date'][:4]):d for d in docs if d['reference_date'].endswith('-12-31')}
    def aggregate(rows):
        bysex=defaultdict(list)
        for row in rows:
            bysex[clean(str(row.get('sexdstn') or '')).removesuffix('성')].append(count_value(row.get('sm')))
        if len(bysex)==1 and next(iter(bysex)) in ('합계','계','전체'):
            vs=next(iter(bysex.values()));return vs[0] if len(vs)==1 else None
        if set(bysex)=={'남','여'} and all(len(v)==1 and v[0] is not None for v in bysex.values()):
            return sum(v[0] for v in bysex.values())
        return None
    output={}
    for y,d in latest.items():
        payload=json.loads(conn.execute('SELECT content FROM documents WHERE id=?',(d['id'],)).fetchone()[0])
        rows=[r for r in payload.get('list',[]) if not r.get('stlm_dt') or str(r['stlm_dt']).replace('.','-')==d['reference_date']]
        groups=defaultdict(list)
        for r in rows:groups[clean(str(r.get('fo_bbm') or ''))].append(r)
        total_rows=[r for k,rr in groups.items() if TOTAL.fullmatch(k) for r in rr]
        total=aggregate(total_rows)
        # Exact research job-family rows, no sum of fuzzy lab/product/technical titles.
        # If other research-labeled rows also exist, coverage is ambiguous.
        research_keys=[k for k in groups if re.search(r'연구|R&D',k,re.I)]
        rd=None
        if len(research_keys)==1 and (research_keys[0]=='연구개발' or HEAD.fullmatch(research_keys[0])):
            rd=aggregate(groups[research_keys[0]])
        research=point(rd,d,'OFS',d['reference_date'],label='직원 현황 연구개발 직군') if rd is not None and (total is None or rd<=total) else None
        output[y]={'employee_total':point(total,d,'OFS',d['reference_date'],label='직원 현황 전체 인원') if total is not None else None,
                   'research':research}
    return output


def salary_from_notes(notes,doc,year):
    candidates=[]
    for note in notes:
        for t in note['tables']:
            grid=t.get('expanded_rows') or t.get('rows',[])
            if not grid or t.get('layout'):continue
            h=t.get('header_rows') or next((i for i,r in enumerate(grid) if any(number(v) is not None for v in r[1:])),0)
            if not 0<h<len(grid):continue
            context=note['title']+' '+t.get('context','')
            headers=[''.join(dict.fromkeys(clean(r[i]) for r in grid[:h] if i<len(r))) for i in range(max(map(len,grid[:h])))]
            if not re.search(r'직원(?:의)?현황|직원',clean(context)) or scope_of(context)=='CFS':continue
            if wrong_date(context,year):continue
            # Original DART tables explicitly state a KRW unit (often
            # "(단위 : 명, 백만원)"). The API alone does not establish it.
            money=re.findall(r'단위[:：](?:명[,·/，]?)?(백만원|천원|억원|원)(?![가-힣])',clean(context+' '+' '.join(headers)))
            if len(set(money))!=1:continue
            unit=money[0]
            cols=[i for i,x in enumerate(headers) if re.search(r'1인(?:당)?평균급여(?:액)?',x)]
            if len(cols)!=1:continue
            col=cols[0]
            for i,row in enumerate(grid[h:],h):
                if col>=len(row) or not TOTAL.fullmatch(account(row[0])):continue
                if any(clean(x).removesuffix('성') in ('남','여') for x in row[:min(3,col)]):continue
                v=number(row[col])
                if v is None or not math.isfinite(v) or v<=0:continue
                paths=t.get('cell_paths') or []
                locator=paths[i][col] if i<len(paths) and col<len(paths[i]) else t.get('locator','')
                candidates.append(point(v*UNITS[unit],doc,'OFS',f'{year}-12-31',locator,'직원 공시 1인 평균 급여'))
    return pick(candidates,'OFS')[0]


def saved_salaries(conn,cid,first,last,as_of,demo,needed_years):
    if not needed_years:return {}
    docs=db.rows(conn,"""SELECT id,external_id,reference_date,published_at,url,scope FROM documents
        WHERE company_id=? AND demo=? AND scope='OFS' AND source_type='기업 공시' AND provider='DART 정기보고서 상세'
        AND reference_date BETWEEN ? AND ? AND published_at<=?
        AND (external_id LIKE '%:business:직원현황' OR external_id LIKE '%:business:임원및직원등의현황')
        ORDER BY published_at,id""",(cid,int(demo),f'{first}-12-31',f'{last}-12-31',timestamp(str(as_of))))
    latest={}
    for d in docs:
        if not d['reference_date'].endswith('-12-31'):continue
        y=int(d['reference_date'][:4]);old=latest.get(y)
        if y not in needed_years:continue
        rank=lambda x:(x['published_at'],x['external_id'].split(':')[0],x['external_id'].endswith(':직원현황'),x['id'])
        if not old or rank(d)>rank(old):latest[y]=d
    result={}
    for y,d in latest.items():
        try:
            salary=salary_from_notes(read_notes(conn,d),d,y)
            if salary:result[y]=salary
        except (ValueError,TypeError,AttributeError,KeyError,IndexError,etree.LxmlError):
            pass
    return result


def manual_counts(conn,cid,first,last,as_of,demo):
    # Preserve annual snapshots even if the same record key was reused.
    rows=db.rows(conn,"""SELECT r.payload,r.state,d.id,d.external_id,d.scope,d.published_at,d.reference_date,d.source_type
        FROM records r JOIN documents d ON d.id=r.document_id WHERE d.company_id=? AND d.demo=?
        AND d.published_at<=? AND d.reference_date BETWEEN ? AND ? AND r.category='workforce'
        ORDER BY d.published_at,d.id,r.id""",
        (cid,int(demo),timestamp(str(as_of)),f'{first}-01-01',f'{last}-12-31'))
    latest={}
    for row in rows:
        p=json.loads(row['payload']);at=str(p.get('as_of',''))
        if row['state']!='확인' or row['source_type'] not in SOURCE_TYPES or not re.fullmatch(r'\d{4}-12-31',at):continue
        y=int(at[:4])
        if not first<=y<=last or clean(str(p.get('role',''))) not in ('연구개발','연구개발인력','연구인력','연구원'):continue
        val=count_value(p.get('count'))
        if val is None:continue
        population=str(p.get('population') or '')
        if re.search(r'사업장|연구소|센터|본사만|팀|부문|일부',population):continue
        population_scope=scope_of(population)
        if population_scope not in (None,row['scope']):continue
        latest[y,population_scope]=point(val,row,population_scope,at,label='등록된 공식 연구인력 공시')
    result=defaultdict(list)
    for (y,_),entry in latest.items():result[y].append(entry)
    return result


def saved_inputs(cid,first,last,as_of,scope,demo,*,include_salary=True):
    if first>last:return {}
    results={}
    with db.connection() as conn:
        conn.execute('BEGIN')
        sections=latest_sections(conn,cid,first,last,as_of,scope,demo)
        employees=employee_info(conn,cid,first,last,as_of,demo)
        manual=manual_counts(conn,cid,first,last,as_of,demo)
        from . import research_import
        registered=research_import.observations(conn,cid,first,last,as_of,demo)
        for y in range(first,last+1):
            doc=sections.get(y)
            info={'year':y,'counts':[],'source_id':None,'receipt':None,'rd_total':None,'rd_personnel':None,'labor_per_head':None}
            if doc:
                try:
                    notes=read_notes(conn,doc)
                    # The same receipt's structured financial statement can
                    # resolve fiscal term labels (제N기), without new API calls.
                    statement=conn.execute("""SELECT content FROM documents WHERE company_id=? AND provider='OpenDART'
                        AND external_id=? AND published_at<=? ORDER BY (scope=?) DESC,id DESC LIMIT 1""",
                        (cid,doc['external_id'].split(':')[0],timestamp(str(as_of)),scope)).fetchone()
                    entries=json.loads(statement[0]).get('list',[]) if statement else []
                    info=section_inputs(notes,doc,y,scope,entries)
                    verify_cost_scope(conn,cid,info,doc,as_of)
                except (ValueError,TypeError,KeyError,IndexError,AttributeError,etree.LxmlError):
                    info['parse_error']=True
            if y in manual:info['counts'].extend(manual[y])
            employee=employees.get(y,{})
            if employee.get('research'):info['counts'].append(employee['research'])
            info['employee_total']=employee.get('employee_total')
            info['salary']=None
            counts=info.pop('counts');actual,conflict=pick(counts,scope,prefer_dated=True)
            info['registered']=registered.get(y,[])
            extra=research_import.company_points(info['registered'])
            # Existing DART and official evidence take priority. Only explicit
            # legal-entity research headcounts can fill a missing figure.
            # Institute-level data are never used to estimate company headcount.
            if not actual and not conflict and extra:
                actual,conflict=pick(extra,scope,prefer_dated=True)
                counts=extra
            info['actual']=actual;info['conflict']=conflict;info['count_sources']=sources(*counts)
            results[y]=info
        if include_salary:
            # Only parse original employee salary tables where all higher
            # priority same-company methods lack a usable estimate.
            needed={y for y,info in results.items() if not info['actual'] and not info['conflict']
                    and any(info.get(k) and info[k]['scope']=='OFS' and info[k]['value']>0 for k in ('rd_total','rd_personnel'))
                    and calculate(info,results,[],'OFS')['value'] is None}
            for y,salary in saved_salaries(conn,cid,first,last,as_of,demo,needed).items():results[y]['salary']=salary
    return results


def comparable(info,key,scope):
    a=info.get('actual');cost=info.get(key)
    # Never train on estimates, unconfirmed dates, zero workers, or mixed scopes.
    if not a or a.get('user_registered') or not cost or a['scope']!=scope or cost['scope']!=scope or not (a['as_of']==cost['as_of'] or a.get('annual_observation_year')==info['year']) or a['value']<=0 or cost['value']<=0:return None
    return {'rate':cost['value']/a['value'],'year':info['year'],'headcount':a['value'],'cost':cost['value'],
            'source_ids':sources(a,cost)}


def sources(*points):
    return sorted({i for p in points if p for i in (p['document_id'],*p.get('scope_source_ids',[]))})


def estimated(info,scope,key,samples,method,confidence,*,rate_override=None):
    cost=info.get(key)
    rates=[x['rate'] for x in samples]
    if not cost or cost['scope']!=scope or cost['value']<=0 or not rates:return None
    rate=median(rates) if rate_override is None else rate_override
    value=cost['value']/rate
    if not math.isfinite(value) or value<=0:return None
    # Never imply statistical confidence intervals. The observed min/max
    # denominator gives a defensible scenario range, if at least two samples.
    lo=hi=None
    if len(rates)>1 and min(rates)!=max(rates):
        lowest=cost['value']/max(rates);highest=cost['value']/min(rates)
        if not math.isfinite(lowest) or not math.isfinite(highest):return None
        def bound(v,fn):
            nearest=round(v)
            return nearest if math.isclose(v,nearest,rel_tol=0,abs_tol=1e-8) else fn(v)
        lo=bound(lowest,math.floor);hi=bound(highest,math.ceil)
    head=math.floor(value+.5)
    if head<1:return None
    total=info.get('employee_total')
    capped=False
    if total and total['scope']==scope and total['as_of']==cost['as_of']:
        if head>total['value'] or lo is not None and lo>total['value']:return None
        if hi is not None and hi>total['value']:hi=total['value'];capped=True
    return {'value':head,'status':'추정','scope':scope,'as_of':cost['as_of'],'method':method,'confidence':confidence,
            'lower':lo,'upper':hi,'range_capped':capped,'benchmark_rate':rate,'samples':samples,'cost_key':key,
            'source_ids':sorted(set(sources(cost))|{s for p in samples for s in p['source_ids']})}


def calculate(info,history,peers,scope):
    direct=info.get('actual')
    if direct:
        return {'value':direct['value'],'status':'등록' if direct.get('user_registered') else '공시','scope':direct['scope'],'as_of':direct['as_of'],
                'method':direct['label'],'confidence':'사용자 확인' if direct.get('user_registered') else '공시값','lower':None,'upper':None,'samples':[],
                'source_ids':sources(direct),'actual':direct}
    missing={'value':None,'status':'미확인','scope':scope,'as_of':None,'lower':None,'upper':None,
             'method':'비교 가능한 공시 인력·동일 범위 연구개발비 근거 부족','confidence':'미확인','samples':[],'source_ids':[]}
    if info.get('conflict'):return missing|{'method':'연구인력 공시값 상충 · 원문 확인 필요','source_ids':info.get('count_sources',[])}
    rate=info.get('labor_per_head')
    if rate and rate['scope']==scope and rate['value']>0:
        e=estimated(info,scope,'rd_personnel',[{'rate':rate['value'],'year':info['year'],'source_ids':sources(rate),'name':'당해연도 공시','headcount':None,'cost':None}],
                    '공시 연구개발 인건비 ÷ 공시 인당 연구개발 인건비','높음')
        if e:return e
    # Historical rates must precede the estimate year. Same-company
    # benchmark first; no estimated headcount or future-period input.
    for key,label in (('rd_personnel','연구개발 인건비'),('rd_total','총 연구개발비')):
        own=[]
        for y in range(info['year']-3,info['year']):
            sample=comparable(history.get(y,{}),key,scope)
            if sample:own.append(sample|{'name':'해당 기업 과거 공시'})
        e=estimated(info,scope,key,own,label+' ÷ 과거 공시 인당 '+label,'중간' if len(own)>1 else '낮음')
        if e:return e
    for key,label in (('rd_personnel','연구개발 인건비'),('rd_total','총 연구개발비')):
        samples=[]
        for name,series in peers:
            sample=comparable(series.get(info['year'],{}),key,scope)
            if sample:samples.append(sample|{'name':name})
        # At least two independent peer companies; the user chooses the peers.
        if len(samples)<2:continue
        e=estimated(info,scope,key,samples,label+' ÷ 선택 비교기업 인당 '+label+' 중앙값','낮음')
        if e:return e
    salary=info.get('salary')
    if salary and scope=='OFS' and salary['value']>0:
        sample={'rate':salary['value'],'year':info['year'],'source_ids':sources(salary),'name':'당해연도 전사 평균 급여','headcount':None,'cost':None}
        e=estimated(info,scope,'rd_personnel',[sample],'연구개발 인건비 ÷ 전사 1인 평균 급여(대용치)','낮음')
        if e:
            return e|{'status':'시나리오','caution':'연구직 실제 인건비와 전사 급여는 다르며, 복리후생·퇴직급여 등이 포함될 수 있습니다.'}
        # Only derive a labor share from two user-selected same-year peers
        # having both explicitly scoped, same-table R&D cost components.
        ratios=[]
        for name,series in peers:
            data=series.get(info['year'],{});total=data.get('rd_total');labor=data.get('rd_personnel')
            if total and labor and total['scope']==labor['scope']==scope and total['value']>0 and 0<labor['value']<=total['value'] and total.get('table_locator') and total.get('table_locator')==labor.get('table_locator'):
                share=labor['value']/total['value']
                ratios.append({'rate':salary['value']/share,'share':share,'year':info['year'],'source_ids':sources(total,labor,salary),'name':name,'headcount':None,'cost':total['value']})
        if len(ratios)>=2:
            e=estimated(info,scope,'rd_total',ratios,'총 연구개발비 × 비교기업 인건비 비중 중앙값 ÷ 전사 1인 평균 급여','낮음',rate_override=salary['value']/median([r['share'] for r in ratios]))
            if e:return e|{'status':'시나리오','caution':'선택 비교기업의 인건비 비중과 전사 평균 급여를 대용한 가정치로 실제 인원과 차이가 클 수 있습니다.'}
    return missing


def build(cid,as_of,year,quarter,period,scope,start_year,demo=False,peer_ids=()):
    c=store.company(cid)
    if bool(c['demo'])!=demo:raise ValueError('실제/가상 데이터 영역 불일치')
    if not 0<=year-start_year<=9:raise ValueError('분석 범위는 최대 10년입니다.')
    last=last_year(year,quarter,period,as_of)
    ids=list(dict.fromkeys(x for x in peer_ids if x and x!=cid))
    if len(ids)>MAX_PEERS:raise ValueError('연구인력 비교기업은 최대 4개입니다.')
    history=saved_inputs(cid,max(2015,start_year-3),last,as_of,scope,demo)
    peers=[];peer_info=[]
    for pid in ids:
        try:peer=store.company(pid)
        except store.CompanyNotFound:
            peer_info.append({'id':pid,'name':'보관 비교기업 미확인','matched_years':0});continue
        if bool(peer['demo'])!=demo:raise ValueError('실제/가상 데이터 영역 불일치')
        series=saved_inputs(pid,start_year,last,as_of,scope,demo,include_salary=False)
        peers.append((peer['name'],series))
        peer_info.append({'id':pid,'name':peer['name'],'matched_years':sum(any(comparable(p,key,s) for key in ('rd_total','rd_personnel') for s in ('CFS','OFS')) for p in series.values())})
    points=[]
    for y in range(start_year,last+1):
        info=history[y];result=calculate(info,history,peers,scope)
        # When the report explicitly publishes only the other scope, show
        # an independently matched estimate under that actual scope rather
        # than pretending it belongs to the chosen financial view.
        other='OFS' if scope=='CFS' else 'CFS'
        costs=[info.get(k) for k in ('rd_total','rd_personnel')]
        if result['value'] is None and not info.get('conflict') and any(p and p['scope']==other for p in costs) and not any(p and p['scope']==scope for p in costs):
            alternative=calculate(info,history,peers,other)
            if alternative['value'] is not None:result=alternative
        employee=info.get('employee_total');total=info.get('rd_total');personnel=info.get('rd_personnel')
        same_year_scope=lambda p:p and result['scope'] and p['scope']==result['scope'] and result['as_of'] and p['as_of']==result['as_of']
        proportion=100*result['value']/employee['value'] if result['value'] is not None and same_year_scope(employee) and employee['value']>0 and result['value']<=employee['value'] else None
        per_person=total['value']/result['value'] if result['status']=='공시' and result['value']>0 and same_year_scope(total) else None
        points.append(result|{'year':y,'rd_total':total,'rd_personnel':personnel,'employee_total':employee,
                             'share':proportion,'rd_per_person':per_person,'salary':info.get('salary'),'source_id':info.get('source_id'),
                             'published_at':(result.get('actual') or info.get(result.get('cost_key','')) or total or personnel or {}).get('published_at'),
                             'parse_error':bool(info.get('parse_error')),'registered':info.get('registered',[]),
                             'source_ids':sorted(set(result['source_ids'])|set(sources(total,personnel,employee,info.get("salary")))|({info['source_id']} if info.get('source_id') else set()))})
    return {'company_id':cid,'scope':scope,'period':'annual','points':points,'peers':peer_info,
            'note':'연간 기준 · 직접 수집 공시, 사용자 등록 자료, 추정은 분리 표시. 연구소 단위 자료는 전사 인력이나 추정 기준으로 사용하지 않습니다.'}
