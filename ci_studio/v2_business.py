"""Interim segment/geography revenue only when reported totals reconcile.
Never assume the quarter or cumulative basis from a table heading alone.
"""
from . import store, filing_analysis, disclosure_detail
from .finance import div, shift
from .v2_analysis import period_end
from .note_analysis import UNITS
from datetime import date

def interim_breakdown(cid,as_of,year,quarter,period,scope,demo,start_year):
    docs=[d for d in store.documents(cid,as_of,True,demo) if d['scope']==scope and d['source_type'] in ('기업 공시','공공기관 공식 데이터')]
    facts=store.facts(cid,as_of,scope,True,demo,True)
    fin=store.financials(cid,as_of,scope,True,demo,True)
    evidence={};snapshots={}
    cutoff=date.fromisoformat(as_of)
    keys=('segment','product','geography')
    # Include previous annual and interim points needed for exact TTM arithmetic.
    for q in range(1,5):
        notes,_,reports,_=filing_analysis.load_evidence(facts,docs,range(start_year-1,year+1),q,scope)
        for y,ns in notes.items():
            if period_end(y,q)>cutoff or (y,q)>(year,quarter):continue
            candidates=disclosure_detail.business_candidates(ns,y)
            raw=fin.report(y,q,'ytd')
            if reports.get(y):
                candidates=disclosure_detail.add_report_breakdown(candidates,disclosure_detail.business_report_candidates(reports[y],y),y,raw['values'])
            for key in keys:
                chosen=disclosure_detail.select_breakdown(candidates,key,y,raw['values'])
                if not chosen or not chosen['reconciled'] or chosen['gross']:continue
                item={'basis':chosen['basis'],'rounding':UNITS.get(chosen['total'].get('original_unit'),1),'rows':{k:disclosure_detail.register(evidence,k+' 매출',c) for k,c in chosen['revenue'].items()},
                      'total':disclosure_detail.register(evidence,'매출 합계',chosen['total'])}
                snapshots[key,y,q]=item
    def arithmetic(parts,expected):
        if expected is None or any(s is None for s,_ in parts):return None
        base=parts[0][0]
        if any(s['basis']!=base['basis'] or s['rows'].keys()!=base['rows'].keys() for s,_ in parts):return None
        def combined(cells):
            return {'value':sum(c['value']*sign for c,sign in cells),'evidence_ids':list(dict.fromkeys(e for c,_ in cells for e in c['evidence_ids']))}
        rows={k:combined([(s['rows'][k],sign) for s,sign in parts]) for k in base['rows']}
        total=combined([(s['total'],sign) for s,sign in parts])
        if abs(total['value']-expected)>max(1,sum(s.get('rounding',1) for s,_ in parts)):return None
        return {'basis':base['basis'],'rows':rows,'total':total}
    groups=[]
    for key,label in zip(keys,('영업부문','제품·사업별 매출','지역별 매출')):
        series=[];previous=None
        for y in range(start_year,year+1):
            for q in range(1,5):
                if (y,q)>(year,quarter):break
                get=lambda yy,qq:snapshots.get((key,yy,qq))
                parts=[(get(y,q),1)]
                if period=='quarter' and q>1:parts.append((get(y,q-1),-1))
                if period=='ttm' and q<4:parts.extend([(get(y-1,4),1),(get(y-1,q),-1)])
                item=arithmetic(parts,fin.report(y,q,period)['values']['revenue'])
                label_period=f'{y}.{q*3:02d}'
                if not item:
                    series.append({'year':label_period,'rows':[],'basis':'','status':'합계·기간·분류 검증 미충족','total':None,'joined':False});previous=None;continue
                total=item['total']
                share_ok=total['value']>0 and all(c['value']>=0 for c in item['rows'].values())
                joined=previous is not None and previous['basis']==item['basis'] and previous['rows'].keys()==item['rows'].keys()
                series.append({'year':label_period,'basis':item['basis'],'total':total,'status':'재무 매출 합계 대조 · '+period,
                    'rows':[{'name':n,'revenue':c,'share':div(c['value'],total['value'],100) if share_ok else None,'profit':None,'margin':None} for n,c in item['rows'].items()],
                    'joined':joined})
                previous=item
        groups.append({'key':key,'label':label,'years':series,'bridges':[]})
    return {'business':groups,'evidence':evidence}
