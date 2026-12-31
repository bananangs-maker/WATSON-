"""Evidence-first synthesis of financial statements AND all available notes.

Numbers are calculated in Python, never supplied by a language model. A note's
fiscal period is linked through its receipt to financial facts, not filing date.
Ambiguous periods, currencies, classifications and duplicate values are withheld.
"""
import hashlib
import logging
import json
import math
import re
import time
import threading
from collections import defaultdict, OrderedDict
import zlib
from . import benchmark, business_metrics, db, disclosure_detail, filing_risk, store, supplemental
from .finance import Financials, LABELS, PERCENT
from .models import timestamp
from .parsing import number, parse_notes, period_of
from .note_analysis import TOPICS, UNITS, classify
from .dart_viewer import audit_statements

VERSION='filings-2.23-consistent-performance'
_RESULT_CACHE=OrderedDict()
_RESULT_CACHE_LOCK=threading.Lock()
_RESULT_CACHE_LIMIT=16*1024*1024
_RESULT_CACHE_BYTES=0
# Bounded striped locks prevent duplicate expensive parsing on simultaneous reads.
_BUILD_LOCKS=tuple(threading.Lock() for _ in range(64))


def compact(s):return re.sub(r'\s+','',str(s))


def rate(cur,old):
    return (cur-old)/abs(old)*100 if cur is not None and old not in (None,0) else None


def money(v):return '미확인' if v is None else f'{v/1e8:,.1f}억원'


SUMMARY_METRICS = {
    'revenue': ('revenue',),
    'operating_profit': ('operating_profit',),
    'operating_margin': ('operating_profit', 'revenue'),
    'cfo': ('cfo',),
    'current_ratio': ('current_assets', 'current_liabilities'),
}
INVESTMENT_METRICS = {
    'cfo': ('cfo',),
    'capex_ppe': ('capex_ppe',),
    'capex_intangible': ('capex_intangible',),
    'capex_advance': ('capex_advance',),
    'capex': ('capex', 'capex_ppe', 'capex_intangible'),
    'capex_ratio': ('capex', 'revenue'),
    'fcf': ('cfo', 'capex'),
}


def profit_bridge(current, previous, evidence_for, year):
    """Decompose changes on comparable periods using the reported sign convention."""
    revenue, prior_revenue = current['revenue'], previous['revenue']
    profit, prior_profit = current['operating_profit'], previous['operating_profit']
    if any(value is None for value in (revenue, prior_revenue, profit, prior_profit)):
        return {'reason': '당기와 전기의 매출액·영업이익이 모두 필요합니다.'}

    def item(label, amount, *metrics):
        refs = list(dict.fromkeys(ref for metric in metrics for y in (year - 1, year)
                                  for ref in evidence_for(metric, y)))
        return {'label': label, 'amount': amount, 'evidence_ids': refs}

    def reconciles(values):
        cost, expense = values['cogs'], values['sga']
        return (cost is not None and expense is not None and cost >= 0 and expense >= 0
                and math.isclose(values['revenue'] - cost - expense, values['operating_profit'],
                                 rel_tol=0, abs_tol=1))

    if reconciles(current) and reconciles(previous):
        method = '손익계산서 항목별 분해'
        description = '매출액－매출원가－판매관리비가 두 기간 모두 영업이익과 일치합니다.'
        effects = [item('매출 증감', revenue - prior_revenue, 'revenue'),
                   item('매출원가 증감 효과', previous['cogs'] - current['cogs'], 'cogs'),
                   item('판매관리비 증감 효과', previous['sga'] - current['sga'], 'sga')]
    elif revenue > 0 and prior_revenue > 0:
        prior_margin = prior_profit / prior_revenue
        scale = (revenue - prior_revenue) * prior_margin
        method = '매출과 이익률 효과 분해'
        description = '매출 효과는 전기 이익률을 적용했습니다. 이익률 효과는 당기 매출에 이익률 변화를 곱한 값입니다.'
        effects = [item('매출 규모 효과', scale, 'revenue', 'operating_profit'),
                   item('영업이익률 변화 효과', profit - prior_profit - scale, 'revenue', 'operating_profit')]
    else:
        return {'reason': '매출이 0 이하이거나 비용 계정의 합계가 영업이익과 일치하지 않습니다.'}

    return {'method': method, 'description': description, 'previous': prior_profit, 'current': profit,
            'change': profit - prior_profit, 'effects': effects,
            'total_evidence_ids': evidence_for('operating_profit', year - 1) + evidence_for('operating_profit', year)}


def clean_header(s):
    return re.sub(r'20\d{2}(?:년|[./-]\d{1,2}(?:[./-]\d{1,2})?)?|전전기|당기|전기|당분기|전분기|당반기|전반기|말|초','',compact(s))


def extract_note_tables(notes,year):
    """Match explicit comparative columns or same-shape 당기/전기 tables.

    Raw rows remain available in the evidence panel. No assumption that a dash
    is zero; no merging of accounts into financial facts without confirmation.
    """
    groups={};skipped=defaultdict(int);seen=set()
    for n in notes:
        title=re.sub(r'^\d+[.\s]*','',n['title']).replace('(연결)','').replace('(별도)','')
        for t in n.get('tables',[]):
            grid=t.get('expanded_rows') or t['rows']
            if not grid or t.get('layout'):continue
            context=t.get('context','')
            # Unit must be explicit and local; mixed currencies do not inherit KRW.
            units=re.findall(r'단위\s*[:：]\s*(백만원|천원|억원|원)',context+' '+str(grid[:2]))
            unit=units[-1] if units else None
            if not unit:skipped['단위 미식별']+=1;continue
            h=t.get('header_rows',0)
            if not h:
                for row in grid[:10]:
                    vals=[number(x) for x in row[1:]]
                    if any(v is not None and not (1900<=v<=2100 and v==int(v)) for v in vals):break
                    h+=1
            if h>=len(grid) or h==0:skipped['표 머리글 미식별']+=1;continue
            width=max(map(len,grid));headers=[]
            for col in range(width):
                headers.append(' / '.join(dict.fromkeys(row[col] for row in grid[:h] if col<len(row) and row[col])))
            label_rows=[compact(r[0]) for r in grid[h:] if r and r[0]]
            signature=hashlib.sha256(json.dumps([title,label_rows,[clean_header(x) for x in headers]],ensure_ascii=False).encode()).hexdigest()[:16]
            # The nearest local period marker wins only if it is unambiguous.
            context_period=None
            for line in reversed(context.splitlines()):
                candidate=period_of(line,year)
                if candidate is not None:context_period=candidate;break
            for ci in range(1,width):
                p=period_of(headers[ci],year) or context_period
                if p not in (year,year-1):skipped['기간 미식별 또는 범위 밖']+=1;continue
                header=clean_header(headers[ci])
                # Units embedded in column headers can override a generic context.
                if any(x in header for x in ('USD','JPY','EUR','CNY','SEK','TWD','%','이자율','만기일')):
                    skipped['혼합 통화·비금액 열']+=1;continue
                key=signature+':'+header
                # Current/prior headers differ in text only; remove that before pairing.
                shape=hashlib.sha256(json.dumps([title,label_rows,header],ensure_ascii=False).encode()).hexdigest()[:16]
                g=groups.setdefault(shape,{'id':shape,'title':n['title'],'topic':(classify(title) or ['other'])[0],
                    'column':header,'unit':'원','rows':{},'sources':set(),'checks':[], 'definition':context[:800]})
                g['sources'].add(n['document_id'])
                for ri,row in enumerate(grid[h:],h):
                    if not row or ci>=len(row) or not row[0]:continue
                    label=row[0]
                    if any(x in label for x in ('이자율','만기일','기초통화금액','[USD','[JPY','[EUR','[CNY','[SEK','[TWD')):continue
                    val=number(row[ci])
                    if val is None:continue
                    loc=(t.get('cell_paths') or [])
                    xpath=loc[ri][ci] if ri<len(loc) and ci<len(loc[ri]) else f'{t["locator"]}/row[{ri+1}]/cell[{ci+1}]'
                    fingerprint=(title,header,label,p,val*UNITS[unit])
                    if fingerprint in seen:continue
                    seen.add(fingerprint)
                    item=g['rows'].setdefault(compact(label),{'label':label,'observations':{}})
                    item['observations'].setdefault(p,[]).append({'value':val*UNITS[unit],'raw':row[ci],
                        'original_unit':unit,'document_id':n['document_id'],'note_id':n.get('id'),
                        'receipt':n.get('receipt',''),'note_title':n['title'],'table_locator':t['locator'],
                        'locator':xpath,'year':p,'period_basis':'공시 접수번호와 재무제표 회계연도 연결',
                        'url':n.get('url','')})
    tables=[]
    for g in groups.values():
        out=[]
        for r in g['rows'].values():
            values=[];evidence=[]
            for p in (year-1,year):
                obs=r['observations'].get(p,[]);unique={o['value'] for o in obs}
                values.append(next(iter(unique)) if len(unique)==1 else None)
                evidence.extend(obs)
                if len(unique)>1:g['checks'].append(r['label']+': 동일 항목 복수 수치. 비교 유보')
            old,cur=values
            out.append({'label':r['label'],'values':values,'change':cur-old if old is not None and cur is not None else None,
                        'rate':rate(cur,old),'evidence':evidence,'shares':[None,None]})
        if not any(r['values'][1] is not None for r in out):continue
        # Composition only for a single explicit total, with additive reconciliation.
        totals=[r for r in out if compact(r['label']) in ('합계','총계','계','매출원가및영업비용의합계')]
        g['sum_verified']=False
        if len(totals)==1:
            total=totals[0];detail=[r for r in out if r is not total]
            checks=[]
            for i in range(2):
                vals=[r['values'][i] for r in detail];tv=total['values'][i]
                valid=bool(vals) and all(v is not None for v in vals) and tv is not None and abs(sum(vals)-tv)<=max(len(vals)*1000,abs(tv)*1e-6)
                checks.append(valid)
                if valid and tv>0 and all(v>=0 for v in vals):
                    for r in detail:r['shares'][i]=r['values'][i]/tv*100
            g['sum_verified']=checks[1]
            g['checks'].append('당기 세부행 합계 일치' if checks[1] else '당기 합계 검증 불가 또는 계층형 중복. 구성비 산출 유보')
        for r in out:r['share_pp']=r['shares'][1]-r['shares'][0] if all(v is not None for v in r['shares']) else None
        g['rows']=out;g['source_ids']=sorted(g.pop('sources'));g['periods']=[year-1,year]
        g['status']='원문 수치 자동 추출 · '+('합계 확인' if g['sum_verified'] else '합계 미확정')
        tables.append(g)
    return tables,dict(skipped)


def load_evidence(facts,docs,years,quarter,scope):
    anchors={};latest={}
    byid={d['id']:d for d in docs}
    for f in facts:
        if f.get('id',0)<0:continue  # derived values cannot define a filing's own period
        d=byid.get(f['document_id'])
        if not d:continue
        receipt=d['external_id'].split(':')[0]
        if not re.fullmatch(r'\d{14}',receipt):continue
        # A comparative column in a newer audit is not a filing for that year.
        if d['provider'] in ('DART 감사보고서','DART 정기보고서 재무제표','OpenDART') and not d['reference_date'].startswith(str(f['fiscal_year'])+'-'):continue
        key=(f['fiscal_year'],f['quarter'])
        anchors[receipt]=key
        if key not in latest or (d['published_at'],d['id'])>(latest[key]['published_at'],latest[key]['id']):latest[key]=d
    for d in docs:
        if d['provider']!='DART 공시 버전':
            continue
        receipt=d['external_id']
        ref=d['reference_date']
        key=(int(ref[:4]),(int(ref[5:7])+2)//3)
        anchors[receipt]=key
        saved=latest.get(key)
        if not saved or (d['published_at'],receipt)>(saved['published_at'],saved['external_id']):
            latest[key]=d
    by_receipt=defaultdict(list)
    for d in docs:
        by_receipt[d['external_id'].split(':')[0]].append(d)
    notes_by_year={};statements_by_year={};business_by_year={}
    with db.connection() as conn:
        for year in years:
            chosen=latest.get((year,quarter))
            if not chosen:continue
            receipt=chosen['external_id'].split(':')[0]
            selected=by_receipt[receipt]
            if any(d['external_id'].endswith(':viewer-notes') for d in selected):
                selected=[d for d in selected if d['provider']!='OpenDART 원문' or d['external_id'].endswith(':viewer-notes')]
            business_docs=[d for d in selected if d['provider']=='DART 사업보고서']
            note_docs=[d for d in selected if d['provider']!='DART 사업보고서']
            notes_by_year[year],statements_by_year[year]=read_receipt(conn,note_docs,receipt,year,scope)
            if business_docs:
                business_by_year[year],_=read_receipt(conn,business_docs,receipt,year,scope)
    unknown=[d['id'] for d in docs if d['provider']=='OpenDART 원문' and d['external_id'].split(':')[0] not in anchors]
    return notes_by_year,statements_by_year,business_by_year,unknown


def read_receipt(conn, note_docs, receipt, year, scope):
    notes=[];statements=[]
    for d in note_docs:
        if d['provider'] in ('OpenDART','DART 감사보고서','DART 정기보고서 재무제표'):
            content=conn.execute('SELECT content FROM documents WHERE id=?',(d['id'],)).fetchone()[0]
        if d['provider']=='OpenDART':
            try:
                payload=json.loads(content)
                for i,row in enumerate(payload.get('list',[])):
                    if row.get('sj_div') not in ('BS','IS','CIS','CF','SCE'):continue
                    statements.append({k:row.get(k,'') for k in ('sj_div','sj_nm','account_id','account_nm','account_detail','currency','thstrm_nm','frmtrm_nm','bfefrmtrm_nm','thstrm_amount','frmtrm_amount','bfefrmtrm_amount','thstrm_add_amount','frmtrm_add_amount')}|{'document_id':d['id'],'locator':f'list[{i}]','receipt':receipt})
            except (ValueError,AttributeError):pass
            continue
        if d['provider'] in ('DART 감사보고서','DART 정기보고서 재무제표'):
            audit_rows,_=audit_statements(content,year,scope,int(d['reference_date'][5:7]))
            statements.extend(row|{'document_id':d['id'],'receipt':receipt} for row in audit_rows)
        saved=db.rows(conn,'SELECT * FROM notes WHERE document_id=? AND scope=? ORDER BY id',(d['id'],scope))
        for note in saved:note['tables']=json.loads(note.pop('tables_json'))
        if any('expanded_rows' not in table for note in saved for table in note['tables']):
            content=conn.execute('SELECT content FROM documents WHERE id=?',(d['id'],)).fetchone()[0]
            ids={note['locator']:note['id'] for note in saved}
            saved=[note|{'id':ids.get(note['locator'])} for note in parse_notes(content,scope) if note['scope']==scope]
        notes.extend(note|{'document_id':d['id'],'receipt':receipt,'url':d['url']} for note in saved)
    from .performance_advanced import total_equity_dimension
    direct={d['id'] for d in note_docs if d['provider']=='OpenDART'}
    if any(r.get('sj_div')=='SCE' and r['document_id'] in direct and total_equity_dimension(r.get('account_detail','')) for r in statements):
        statements=[r for r in statements if r.get('sj_div')!='SCE' or r['document_id'] in direct]
    return notes,statements


def revision_checks(facts, docs, start_year, end_year):
    """Show observable changes in published amounts with both versions retained."""
    document = {d['id']:d for d in docs}
    groups = defaultdict(list)
    keys = ('revenue','operating_profit','cfo','inventory','receivables','capex')
    for fact in facts:
        year = fact['fiscal_year']
        if fact['metric'] not in keys or fact['quarter']!=4 or not start_year<=year<=end_year:
            continue
        d = document.get(fact['document_id'])
        if not d or not re.fullmatch(r'\d{14}',d['external_id'].split(':')[0]) or fact['value'] is None:
            continue
        groups[year,fact['metric']].append(fact)
    changes = []
    for (year,metric), entries in sorted(groups.items(), reverse=True):
        dated = sorted(entries,key=lambda row:(row['published_at'],row['document_id'],row['id']))
        for earlier,later in zip(dated,dated[1:]):
            if earlier['value']==later['value']:
                continue
            current = document[later['document_id']]
            original = document[earlier['document_id']]
            if current['reference_date'][:4] != str(year):
                kind = '후속 공시 비교 열 변경'
            elif current['revision_of']==original['id'] or '정정' in current['title']:
                kind = '정정 공시'
            elif current['external_id']==original['external_id']:
                kind = '동일 접수번호 수집값 변경'
            else:
                kind = '후속 공시값 변경'
            changes.append({'year':year,'label':LABELS[metric],'kind':kind,
                            'before':{'value':earlier['value'],'document_id':original['id'],'locator':earlier['locator'],
                                      'receipt':original['external_id'].split(':')[0]},
                            'after':{'value':later['value'],'document_id':current['id'],'locator':later['locator'],
                                     'receipt':current['external_id'].split(':')[0]}})
    return changes


def build(cid,as_of,year,quarter=4,period='annual',scope='CFS',demo=False,start_year=None):
    c=store.company(cid)
    if bool(c['demo'])!=demo:raise ValueError('실제/가상 데이터 영역 불일치')
    if period=='annual':quarter=4
    start_year=start_year if start_year is not None else year-4
    if not 0<=year-start_year<=9:raise ValueError('분석 기간은 최대 10개년입니다.')
    docs=[d for d in store.documents(cid,as_of,True,demo) if d['scope']==scope and d['source_type'] in ('기업 공시','공공기관 공식 데이터')]
    verified=supplemental.manifest(cid,scope,year,as_of) if not demo else []
    fingerprint=hashlib.sha256(json.dumps([VERSION,cid,as_of,start_year,year,quarter,period,scope,verified,[(d['id'],d['checksum']) for d in docs]],sort_keys=True).encode()).hexdigest()
    cache_key='filing-analysis:'+fingerprint
    def lookup():
        global _RESULT_CACHE_BYTES
        with _RESULT_CACHE_LOCK:
            cached=_RESULT_CACHE.pop(cache_key,None)
            if not cached:return None
            if cached[0]<=time.monotonic():
                _RESULT_CACHE_BYTES-=len(cached[1]);return None
            _RESULT_CACHE[cache_key]=cached
        return json.loads(zlib.decompress(cached[1]))
    cached=lookup()
    if cached is not None:return cached
    with _BUILD_LOCKS[int(fingerprint[:8],16)%len(_BUILD_LOCKS)]:
        cached=lookup()
        if cached is not None:return cached
        return _build_uncached(cid,as_of,year,quarter,period,scope,demo,start_year,c,docs,verified,fingerprint,cache_key)


def _build_uncached(cid,as_of,year,quarter,period,scope,demo,start_year,c,docs,verified,fingerprint,cache_key):
    facts=store.facts(cid,as_of,scope,True,demo,True)
    facts=store.supplement_da(cid,as_of,scope,facts,demo,docs)
    years=range(start_year,year+1) if quarter==4 and period in ('annual','ttm','ytd') else (year,)
    notes_by_year,statements_by_year,business_by_year,unmatched=load_evidence(facts,docs,years,quarter,scope)
    notes=notes_by_year.get(year,[])
    statements=statements_by_year.get(year,[])
    receipts={d['id']:d['external_id'].split(':')[0] for d in docs if re.fullmatch(r'\d{14}',d['external_id'].split(':')[0])}
    fin=Financials(facts);current=fin.report(year,quarter,period);previous=fin.report(year-1,quarter,period)
    trace=Financials(facts)
    v=current['values'];old=previous['values'];evidence={};findings=[]
    def fact_evidence(metric,y):
        trace.used_facts.clear()
        if trace.value(metric,y,quarter,period) is None:return []
        ids=[]
        for f in trace.used_facts.values():
            eid='F'+str(f['id']);ids.append(eid)
            evidence[eid]={'id':eid,'kind':'financial','label':LABELS[metric],'value':f['value'],'unit':'원','year':f['fiscal_year'],'quarter':f['quarter'],
                'document_id':f['document_id'],'locator':f['locator'],'url':f['url'],'title':f['title'],'basis':f['basis'],
                'receipt':receipts.get(f['document_id'],''),'method':f.get('method','')}
        return ids
    scorecard=[]
    for metric,inputs in SUMMARY_METRICS.items():
        value,prior=v[metric],old[metric]
        delta=value-prior if value is not None and prior is not None else None
        scorecard.append({'metric':metric,'label':LABELS[metric],'value':value,'previous':prior,'change':delta,
            'rate':rate(value,prior) if prior is not None and prior>0 and value is not None and value>=0 else None,
            'unit':'%' if metric in PERCENT else '원','formula':current['formulas'].get(metric),
            'evidence_ids':list(dict.fromkeys(ref for key in inputs for y in (year-1,year) for ref in fact_evidence(key,y)))})
    bridge=profit_bridge(v,old,fact_evidence,year)
    def finding(title,fact,meaning,followup,metrics,tone='neutral',priority=50,topic='financial'):
        ids=list(dict.fromkeys(e for m in metrics for y in (year-1,year) for e in fact_evidence(m,y)))
        if not ids:return
        findings.append({'id':'insight-'+str(len(findings)+1),'title':title,'fact':fact,'interpretation':meaning,
            'follow_up':followup,'tone':tone,'priority':priority,'topic':topic,'evidence_ids':ids,
            'source_ids':sorted({evidence[e]['document_id'] for e in ids}),'classification':'산출 사실 / 조건부 해석'})
    rev,op,cf=v['revenue'],v['operating_profit'],v['cfo']
    if rev is not None and old['revenue'] is not None:
        gr=rate(rev,old['revenue']);og=rate(op,old['operating_profit'])
        detail=f'매출 {money(old["revenue"])} → {money(rev)}'+(f' ({gr:+.1f}%)' if gr is not None else '')
        if v['operating_margin'] is not None and old['operating_margin'] is not None:
            pp=v['operating_margin']-old['operating_margin']
            detail+=f', 영업이익률 {old["operating_margin"]:.1f}% → {v["operating_margin"]:.1f}% ({pp:+.1f}%p).'
            meaning='매출과 영업이익률이 함께 상승했습니다.' if (gr or 0)>0 and pp>0 else '매출이 늘었지만 매출 1원당 영업이익은 줄었습니다.' if (gr or 0)>0 and pp<0 else '매출과 영업이익률의 방향을 함께 확인해야 합니다.'
            finding('매출 성장과 수익성',detail,meaning,'비용 성격별 주석과 사업부문 손익에서 원가·제품 구성 변화를 확인하십시오.',['revenue','operating_profit'], 'negative' if pp<0 else 'positive' if pp>0 else 'neutral',90)
        else:finding('매출 변화',detail+'.','매출 변동 원인은 부문·지역·가격·물량 근거가 필요합니다.','영업이익과 부문별 수익을 추가 확인하십시오.',['revenue'],priority=70)
    if cf is not None and v['net_income'] is not None:
        ni=v['net_income'];gap=cf-ni
        finding('회계이익과 현금창출력',f'순이익 {money(ni)}, 영업현금흐름 {money(cf)}. 현금흐름과 순이익 차이 {money(gap)}.',
            '순이익이 발생했으나 영업에서 현금이 유출됐습니다.' if ni>0 and cf<0 else '영업현금흐름이 순이익보다 작습니다. 이익의 현금 전환이 제한적입니다.' if ni>0 and cf<ni else '영업현금흐름이 순이익 이상입니다. 비현금 비용과 운전자본 영향을 구분해야 합니다.',
            '현금흐름 관련 주석의 비현금 조정·매출채권·재고·매입채무 변동을 확인하십시오.',['cfo','net_income'],'negative' if cf<0 or (ni>0 and cf<ni*.7) else 'positive',95 if cf<0 else 78)
    prior_rev,prior_cf=old['revenue'],old['cfo']
    if rev is not None and prior_rev is not None and rev>prior_rev>0 and cf is not None and prior_cf is not None and cf<prior_cf:
        margin_change=(v['cfo_margin']-old['cfo_margin'])
        cash_state='영업현금흐름이 음수로 전환했습니다.' if prior_cf>=0>cf else '매출이 증가하는 동안 영업현금흐름은 감소했습니다.'
        finding('매출과 영업현금흐름의 엇갈림',
            f'매출 {money(prior_rev)} → {money(rev)} ({rate(rev,prior_rev):+.1f}%). '
            f'영업현금흐름 {money(prior_cf)} → {money(cf)} (증감 {money(cf-prior_cf)}). '
            f'영업현금흐름률 {old["cfo_margin"]:.1f}% → {v["cfo_margin"]:.1f}% ({margin_change:+.1f}%p).',
            cash_state,'영업현금흐름 조정 내역에서 채권 회수·재고·매입채무 변동과 일회성 지급을 확인하십시오.',
            ['revenue','cfo'],'negative',96 if cf<0 else 91)
    for m,label in [('inventory','재고자산'),('receivables','매출채권')]:
        gr=rate(v[m],old[m]);rg=rate(rev,old['revenue'])
        if gr is None or rg is None:continue
        excess=gr-rg
        if abs(excess)<10:continue
        finding(label+'과 매출의 증가 속도',f'{label} {money(old[m])} → {money(v[m])} ({gr:+.1f}%), 매출 증감률 {rg:+.1f}%. 증가율 차이 {excess:+.1f}%p.',
            ('매출보다 자금이 더 빠르게 묶이고 있습니다. ' if excess>0 else '매출 대비 자금 부담이 완화되는 방향입니다. ')+('선제 생산·수요 둔화·평가손실 가능성은 주석으로 구분해야 합니다.' if m=='inventory' else '회수 지연·매출 시점 변화·거래조건 변경은 구분해야 합니다.'),
            '재고 구성·평가충당금을 확인하십시오.' if m=='inventory' else '채권 연령·연체·손실충당금을 확인하십시오.',[m,'revenue'],'negative' if excess>0 else 'positive',85)
    if v['current_ratio'] is not None:
        cr=v['current_ratio'];pcr=old['current_ratio']
        finding('단기 유동성',f'유동자산 {money(v["current_assets"])}, 유동부채 {money(v["current_liabilities"])}, 유동비율 {cr:.1f}%'+(f' (전기 {pcr:.1f}%, {cr-pcr:+.1f}%p).' if pcr is not None else '.'),
            '장부상 유동자산이 유동부채보다 적습니다. 단기 지급능력 점검이 필요합니다.' if cr<100 else '장부상 유동자산이 유동부채를 상회합니다. 재고·채권의 현금화 가능성과 만기 집중은 별도 확인 대상입니다.',
            '차입금 만기·사용제한 현금·미사용 약정한도·지급보증을 대조하십시오.',['current_assets','current_liabilities'],'negative' if cr<100 else 'neutral',88 if cr<100 else 52)
    if v['equity'] is not None and v['equity']<=0:
        finding('자본 잠식 상태 확인 필요',f'자본총계 {money(v["equity"])}.','자본총계가 0 이하입니다. 재무구조와 계속기업 관련 공시를 우선 검토해야 합니다.','자본금 대비 잠식률, 감사의견 및 자금조달 계획을 확인하십시오.',['equity','liabilities'],'negative',100)
    if v['capex'] is not None and cf is not None:
        finding('투자와 내부 현금조달',f'영업현금흐름 {money(cf)}, CAPEX 현금지출 {money(v["capex"])}, FCF {money(v["fcf"])}.',
            '영업현금으로 설비·무형자산 취득액을 충당하지 못했습니다.' if v['fcf']<0 else '영업현금이 설비·무형자산 취득액을 상회합니다.',
            '유형자산·건설중인자산의 증감과 차입·증자·현금잔액 변동을 연결해 확인하십시오.',['cfo','capex','capex_ppe','capex_intangible'],'negative' if v['fcf']<0 else 'positive',80)
    tables,skipped=extract_note_tables(notes,year)
    # Explain material note movements; do not promote every keyword to a warning.
    note_changes=[];base=v['revenue'] or v['assets']
    for t in tables:
        for ri,r in enumerate(t['rows']):
            if r['values'][1] is None:continue
            eid=f'N{t["id"]}-{ri}';r['evidence_id']=eid
            evidence[eid]={'id':eid,'kind':'note','label':r['label'],'value':r['values'][1],'prior_value':r['values'][0],
                'year':year,'unit':'원','title':t['title'],'column':t['column'],'cells':r['evidence'],
                'document_id':r['evidence'][-1]['document_id'],'locator':r['evidence'][-1]['locator'],'url':r['evidence'][-1]['url']}
            if r['rate'] is None or r['change'] is None or abs(r['change'])<max(1e8,(base or 0)*.001):continue
            score=min(95,45+abs(r['rate'])*.12+abs(r['change'])/(base or max(abs(r['values'][1]),1))*200)
            loss=any(w in r['label'] for w in ('평가손실','손상차손','대손','연체','지급보증'))
            tone=('negative' if r['change']>0 else 'positive') if loss and all(v>=0 for v in r['values']) else 'neutral'
            note_changes.append((score,t,r,eid,tone))
    selected=[];topic_counts=defaultdict(int)
    for change in sorted(note_changes,key=lambda x:-x[0]):
        topic=change[1]['topic']
        if topic_counts[topic]>=3:continue
        selected.append(change);topic_counts[topic]+=1
        if len(selected)>=14:break
    for score,t,r,eid,tone in selected:
        label=r['label']+((' / '+t['column']) if t['column'] not in ('','공시금액','구분') else '')
        fact=f'{label}: {money(r["values"][0])} → {money(r["values"][1])} ({r["rate"]:+.1f}%, 증감 {money(r["change"])}).'
        if r['share_pp'] is not None:fact+=f' 구성비 {r["shares"][1]:.1f}% ({r["share_pp"]:+.1f}%p).'
        meaning={'cost':'원가·인건비 등 비용 구성의 변화입니다. 매출 증가율과 비교해 수익성에 미친 영향을 검토해야 합니다.',
            'ppe':'유형자산 구성의 변화입니다. 취득·대체·처분·감가상각·환산 차이를 구분해야 하며 잔액 증가만으로 생산능력 확대를 확정할 수 없습니다.',
            'debt':'차입·만기 구조와 관련한 변화입니다. 장부금액과 계약상 원리금 현금흐름을 구분해야 합니다.',
            'geography':'지역별 사업 노출의 변화입니다. 고객 소재지·판매법인 소재지 집계 기준이 확인되기 전에는 최종 수요 지역으로 해석할 수 없습니다.',
            'segment':'사업부문 구성의 변화입니다. 내부거래 제거 전후와 중단영업·부문 재분류 여부를 함께 확인해야 합니다.',
            'receivable':'채권과 회수위험 관련 변화입니다. 총액·순액·손실충당금 및 상환 여부를 구분해 확인해야 합니다.',
            'inventory':'재고 관련 변화입니다. 수량 증가·원가 상승·충당금 변동의 영향은 별도 검증이 필요합니다.'}.get(t['topic'],'해당 주석의 금액이 변했습니다. 공시의 집계 기준과 변동 사유를 확인해야 합니다.')
        findings.append({'id':'note-'+eid,'title':t['title']+' · '+r['label'],'fact':fact,'interpretation':meaning,
            'follow_up':'해당 표와 전후 설명에서 발생 원인·일회성 여부를 확인하십시오. '+('합계는 확인됐습니다.' if t['sum_verified'] else '계층형 합계 또는 전체 구성은 미확정입니다.'),
            'tone':tone,'priority':round(score,1),'topic':t['topic'],'evidence_ids':[eid],
            'source_ids':sorted({e['document_id'] for e in r['evidence']}),'classification':'원문 추출 / 증감 산출'})
    # Connect the income statement to explicit cost/segment notes, using the same
    # reported periods and source cells. Causes remain hypotheses, not facts.
    cost_rows=[(t,r) for t in tables if t['topic']=='cost' and t['sum_verified'] for r in t['rows'] if r['change'] is not None and r['label'] not in ('매출원가 및 영업비용의 합계',)]
    drivers=sorted(cost_rows,key=lambda x:abs(x[1]['change']),reverse=True)[:3]
    if drivers and rev is not None and op is not None:
        ids=[r['evidence_id'] for t,r in drivers];cost_total=next((r['values'][1] for t in tables if t['topic']=='cost' and t['sum_verified'] for r in t['rows'] if compact(r['label'])=='매출원가및영업비용의합계'),None)
        reconciled=cost_total is not None and abs(cost_total-(rev-op))<=max(10000,abs(rev)*1e-6)
        findings.insert(0,{'id':'cost-bridge','title':'손익과 비용 주석 연결','fact':'주요 비용 증감: '+', '.join(r['label']+' '+money(r['change']) for t,r in drivers)+'. '+('비용 주석 합계가 매출액−영업이익과 일치합니다.' if reconciled else '비용 합계와 손익 본문의 범위 대조가 추가로 필요합니다.'),
            'interpretation':'비용 증가·감소의 규모를 보여줍니다. 가격·물량·재고 변동 및 연결범위 변화가 섞일 수 있어 개별 비용을 이익 변동의 단독 원인으로 단정하지 않습니다.',
            'follow_up':'원재료 사용액·인건비·제품 및 재공품 변동을 매출 증감, 생산량 및 부문 손익과 함께 검토하십시오.',
            'tone':'neutral','priority':94,'topic':'cost','evidence_ids':ids+fact_evidence('revenue',year)+fact_evidence('operating_profit',year),
            'source_ids':sorted({evidence[e]['document_id'] for e in ids}|set(current['source_ids'])),'classification':'재무제표·주석 교차분석'})
    for t in tables:
        if t['topic']!='segment' or any(x in t['column'] for x in ('부문간','합계')):continue
        loss=next((r for r in t['rows'] if '영업이익' in r['label'] and all(v is not None for v in r['values']) and r['values'][1]<0),None)
        sales=next((r for r in t['rows'] if r['label']=='수익(매출액)'),None)
        if loss and sales:
            ids=[loss['evidence_id'],sales['evidence_id']]
            findings.append({'id':'segment-'+t['id'],'title':'사업부문 손실 · '+t['column'].split('/')[-1],
                'fact':t['column']+': 매출 '+money(sales['values'][1])+', 영업손익 '+money(loss['values'][0])+' → '+money(loss['values'][1])+'.',
                'interpretation':'전기 흑자에서 당기 적자로 전환했습니다.' if loss['values'][0]>0 else '해당 부문의 영업적자가 지속되고 있습니다.',
                'follow_up':'내부거래 제거·중단영업·부문 재분류와 구조조정 공시를 확인하십시오.',
                'tone':'negative','priority':96,'topic':'segment','evidence_ids':ids,
                'source_ids':sorted({evidence[e]['document_id'] for e in ids}),'classification':'부문 매출·손익 교차분석'})
    # Narrative disclosures: quoted evidence, not invented explanation or keyword risk.
    narrative=[];seen_text=set()
    for n in notes:
        for line in n['body'].splitlines():
            if not 30<=len(line)<=2000:continue
            if not re.search(r'물적분할|인적분할|사업양도|매각.{0,20}결의|계속기업.{0,60}중요한\s*불확실성|기한.{0,8}이익.{0,8}상실|채무불이행|약정.{0,8}위반',line):continue
            text=' '.join(line.split())
            if text in seen_text:continue
            seen_text.add(text)
            narrative.append({'title':n['title'],'excerpt':text,'document_id':n['document_id'],'locator':n['locator'],'receipt':n['receipt'],'url':n['url'],
                'status':'공시 문장 발췌 · 발생 여부·조건·부정문 확인 필요'})
    findings.sort(key=lambda f:-f['priority'])
    gaps=[]
    if any(re.search(r'재분류|부문.{0,20}변경|표시방법.{0,20}변경',n['body']) for n in notes):gaps.append('재분류·부문 또는 표시방법 변경 관련 문장이 있습니다. 전기 재작성 여부와 비교 범위를 원문에서 확인하십시오.')
    if not notes:gaps.append('선택 회계연도의 주석 원문을 확보하지 못했습니다. 재무·주석 수집 후 다시 분석하십시오.')
    if not statements:gaps.append('전체 재무제표 계정 원문이 없습니다. 현재 지표는 저장된 확인 수치만 사용합니다.')
    missing=[LABELS[m] for m in ('revenue','operating_profit','cfo','debt','debt_due_12m','restricted_cash','receivables') if v[m] is None]
    if missing:gaps.append('표준계정에서 확정하지 못한 항목: '+', '.join(missing)+'. 관련 주석으로 보완 검증이 필요합니다.')
    if v['capex'] is None:gaps.append('CAPEX는 동일 공시의 현금흐름표에서 유형·무형자산 취득 지출을 모두 확인해야 합니다.')
    if skipped:gaps.append('주석 자동 계산 제외: '+', '.join(f'{k} {v}개 열·표' for k,v in skipped.items())+'. 원문 표는 근거 화면에서 확인할 수 있습니다.')
    if unmatched:gaps.append(f'회계연도와 연결되지 않은 원문 {len(unmatched)}건은 연도별 비교에서 제외했습니다.')
    series=[fin.report(y,quarter,period)|{'label':str(y)} for y in range(start_year,year+1)]
    investment=[]
    for metric,inputs in INVESTMENT_METRICS.items():
        points=[]
        for row in series:
            y=row['year']
            value=row['values'][metric]
            refs=list(dict.fromkeys(ref for key in inputs for ref in fact_evidence(key,y))) if value is not None else []
            points.append({'year':y,'value':value,'evidence_ids':refs})
        if metric=='capex_advance' and all(point['value'] is None for point in points):continue
        investment.append({'metric':metric,'label':LABELS[metric],'unit':'%' if metric in PERCENT else '원',
                           'formula':current['formulas'].get(metric),'points':points})
    continuity=filing_risk.going_concern(notes,year,quarter,evidence)
    detail={'risk_observations':{'going_concern':continuity}}
    if quarter==4 and period in ('annual','ttm','ytd'):
        annual_values={row['year']:row['values'] for row in series}
        breakdowns={}
        for y in set(notes_by_year)|set(business_by_year):
            primary=disclosure_detail.business_candidates(notes_by_year.get(y,[]),y)
            secondary=disclosure_detail.business_report_candidates(business_by_year.get(y,[]),y)
            for yy in (y,y-1,y-2):
                if yy in annual_values:
                    primary=disclosure_detail.add_report_breakdown(primary,secondary,yy,annual_values[yy])
            breakdowns[y]=primary
        detail['business']=disclosure_detail.breakdown_series(breakdowns,annual_values,fact_evidence,evidence)
        detail['cash_details']=disclosure_detail.cash_details(notes_by_year,statements_by_year,annual_values,
                                                              {d['id']:d for d in docs},fact_evidence,evidence)
        detail['cash_labels']=disclosure_detail.CASH_LABELS
        detail['operations']=disclosure_detail.operations(business_by_year,statements_by_year,annual_values,fact_evidence,evidence,scope)
        detail['rd_labels']=disclosure_detail.RD_LABELS
        detail['business_metrics']=business_metrics.business_metrics(business_by_year,statements_by_year,annual_values,
                                                                    fact_evidence,evidence)
        detail['benchmark_series']=benchmark.financial_series(annual_values,detail, fact_evidence)
        for row in detail['benchmark_series']:
            ref=f"{row['year']}-12-31"
            candidates=[doc for doc in docs if doc['reference_date']==ref and
                        doc['provider'] in ('OpenDART','DART 감사보고서','DART 정기보고서 재무제표','DART 공시 버전')]
            filing=max(candidates,key=lambda doc:(doc['published_at'],doc['external_id'],
                                                  doc['provider']!='DART 공시 버전'),default=None)
            # Annual comparative columns may come from a subsequent year's
            # eligible filing. Its validated December fiscal year-end and the
            # fact's own year/annual quarter establish calendar comparability.
            row['calendar_verified']=bool(not (filing and filing['provider']=='DART 공시 버전') and
                row['metrics'].get('revenue') and all(
                    evidence[eid]['year']==row['year'] and evidence[eid]['quarter']==4 and
                    any(d['id']==evidence[eid]['document_id'] and d['reference_date'][5:]=='12-31' and
                        d['provider'] in ('OpenDART','DART 감사보고서','DART 정기보고서 재무제표') for d in docs)
                    for eid in row['metrics']['revenue']['evidence_ids']))
            if filing and filing['provider']=='DART 공시 버전':
                row.update(metrics={},revision_pending={'receipt':filing['external_id'],'url':filing['url']})
        detail['revision_checks']=revision_checks(facts,docs,start_year,year)
        detail['risk_observations'].update(filing_risk.observations(notes,year,v,old,fact_evidence,evidence))
    topic_coverage=[]
    for key,(label,words) in TOPICS.items():
        matched=[n for n in notes if key in classify(n['title']+' '+n['body'])]
        topic_coverage.append({'key':key,'label':label,'notes':len(matched),'tables':sum(t['topic']==key for t in tables),
            'status':'수치 추출' if any(t['topic']==key for t in tables) else '문장 확인 가능' if matched else '미확보'})
    for t in tables:
        for r in t['rows']:r.pop('evidence',None)
    result={'version':VERSION,'fingerprint':fingerprint,'company':c['name'],'company_id':cid,'year':year,'quarter':quarter,'period':period,
        'scorecard':scorecard,'profit_bridge':bridge,'investment':investment,**detail,
        'start_year':start_year,'scope':scope,'as_of':as_of,'generated_at':db.now(),'engine':'공식 수치·주석 근거 기반 자동분석',
        'financials':current,'series':series,'statements':statements,'findings':findings,'evidence':evidence,'note_tables':tables,
        'narratives':narrative[:20],'coverage':{'notes':len(notes),'tables':len(tables),'statements':len(statements),'topics':topic_coverage},
        'gaps':gaps,'checks':current['checks'],'source_ids':sorted({e['document_id'] for e in evidence.values()}),
        'limits':['분석 해석은 수치 관계에 대한 조건부 설명입니다. 원인·사업 전망을 확정하지 않습니다.',
                  '분기·누적·TTM 선택 시 재무제표는 해당 기준, 주석 비교는 동일 분기 공시의 당기·전기 표시 기준입니다.']}
    from . import deep_analysis, performance
    performance_failed=False
    try:
        result['performance']=performance.build(result,fin,notes_by_year,statements_by_year,business_by_year,docs,fact_evidence)
        result['source_ids']=sorted({e['document_id'] for e in evidence.values()})
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError) as exc:
        performance_failed=True
        logging.getLogger(__name__).warning('Performance analysis unavailable: %s',type(exc).__name__)
        result['performance']={'status':'unverified','gaps':['재무성과 검증 실패 · 기존 재무 데이터 유지']}
    try:
        extra_notes,extra_sources=supplemental.evidence(docs,year,as_of,verified,scope,period) if not demo else ([],[])
        result['deep_analysis']=deep_analysis.build(result,notes+business_by_year.get(year,[]),docs,extra_notes,extra_sources)
    except (ValueError,TypeError,KeyError,AttributeError,IndexError,ArithmeticError) as exc:
        logging.getLogger(__name__).warning('Deep filing analysis unavailable: %s',type(exc).__name__)
        result['deep_analysis']={'status':'unverified','message':'심층 원인 구조화 실패 · 기존 분석 유지','as_of':as_of,'scope':scope}
        return result
    # Disposable, bounded read cache: never checkpoint a generated report
    # into the persistent Turso snapshot on every cache miss.
    if not performance_failed:
        raw=zlib.compress(json.dumps(result,ensure_ascii=False).encode(),level=3)
        if len(raw)<=_RESULT_CACHE_LIMIT:
            global _RESULT_CACHE_BYTES
            with _RESULT_CACHE_LOCK:
                prior=_RESULT_CACHE.pop(cache_key,None)
                if prior:_RESULT_CACHE_BYTES-=len(prior[1])
                _RESULT_CACHE[cache_key]=(time.monotonic()+3600,raw)
                _RESULT_CACHE_BYTES+=len(raw)
                while len(_RESULT_CACHE)>20 or _RESULT_CACHE_BYTES>_RESULT_CACHE_LIMIT:
                    _,evicted=_RESULT_CACHE.popitem(last=False)
                    _RESULT_CACHE_BYTES-=len(evicted[1])
    return result
