"""Read-only fixed issuer cohort audit over a collected ARGOS SQLite snapshot.

Usage: python scripts/cohort_audit.py --db data/ci_studio.sqlite3 --as-of 2026-12-29
No credentials, web requests, mutations, or insertion of expectations into live data.
"""
import argparse,json,sqlite3,sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from ci_studio.finance import Financials,METRICS

def compare(actual,expected,tolerance):
    if actual is None:return 'missing'
    if isinstance(expected,(float,int)):
        return 'matched' if isinstance(actual,(float,int)) and abs(actual-expected)<=tolerance else 'incorrect'
    return 'matched' if actual==expected else 'incorrect'

def audit(conn,manifest,as_of):
    conn.row_factory=sqlite3.Row
    out=[]
    for issuer in manifest['issuers']:
        key='corp_code' if 'corp_code' in issuer else 'stock_code'
        companies=conn.execute(f'SELECT id FROM companies WHERE {key}=? AND demo=0',(issuer[key],)).fetchall()
        company_id=companies[0]['id'] if len(companies)==1 else None
        for check in issuer['checks']:
            item={'issuer':issuer['name'],**check,'actual':None,'status':'uncollected'}
            out.append(item)
            if check['published']>as_of:
                item['status']='after_cutoff';continue
            if not company_id:
                item['status']='identity_unresolved' if len(companies)>1 else 'uncollected'
                continue
            if check.get('kind')=='event':
                # Exchange and DART accession numbers may differ; use the known
                # DART accession, not text matching across unrelated events.
                rows=conn.execute("""SELECT r.payload,d.external_id,d.url,d.published_at FROM records r JOIN documents d ON r.document_id=d.id
                    WHERE r.company_id=? AND r.category='event' AND d.source_type='기업 공시' AND d.demo=0
                    AND substr(d.published_at,1,10)<=? AND d.external_id=? ORDER BY d.id DESC""",(company_id,as_of,check['receipt'])).fetchall()
                if rows:
                    source=rows[0];value=json.loads(source['payload'])
                    for component in check['metric'].split('.'):
                        value=value.get(component) if isinstance(value,dict) else None
                    item.update(actual=value,observed_receipt=source['external_id'],observed_url=source['url'],
                                status=compare(value,check['expected'],check.get('tolerance',0)))
            else:
                sql="""SELECT f.*,d.published_at,d.external_id,d.url,d.provider FROM facts f JOIN documents d ON f.document_id=d.id
                    WHERE f.company_id=? AND f.fiscal_year=? AND f.quarter=4 AND f.scope=? AND d.scope=f.scope
                    AND d.source_type='기업 공시' AND d.demo=0 AND f.currency='KRW' AND f.state IN ('확인','산출')
                    AND substr(d.published_at,1,10)<=?"""
                rows=[dict(r) for r in conn.execute(sql,(company_id,check['year'],check['scope'],as_of))]
                fin=Financials(rows)
                metric=check['metric'];basis='ytd' if METRICS[metric][1]=='flow' else 'instant'
                obs=fin.index.get((metric,check['year'],4,basis))
                if obs:
                    item.update(actual=obs['value'],observed_receipt=obs['external_id'],observed_url=obs['url'],locator=obs['locator'])
                if check.get('kind')=='absence':
                    # Missing data alone is not evidence of confirmed absence.
                    item['status']='no_contradiction' if not obs else 'incorrect_scope'
                elif obs:
                    item['status']=compare(obs['value'],check['expected'],check.get('tolerance',0))
                    if item['status']=='incorrect' and obs['published_at'][:10]>check['published']:
                        item['status']='revision_review'
                    if not obs['locator'] or not obs['url']:item['status']='provenance_missing'
                    if check.get('receipt') and obs['external_id'].split(':')[0]!=check['receipt']:
                        item['status']='revision_review'
                elif rows:item['status']='missing'
            if check.get('source_status')=='secondary_pending_original':
                item['comparison_status']=item['status'];item['status']='source_pending'
    counts=Counter(r['status'] for r in out)
    return {'as_of':as_of,'counts':dict(counts),'checks':out}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',type=Path,required=True)
    p.add_argument('--as-of',required=True,type=date.fromisoformat)
    p.add_argument('--manifest',type=Path,default=ROOT/'tests/cohort_expected.json')
    a=p.parse_args()
    with sqlite3.connect(a.db.resolve().as_uri()+'?mode=ro',uri=True) as c:
        c.execute('PRAGMA query_only=ON')
        result=audit(c,json.loads(a.manifest.read_text()),a.as_of.isoformat())
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if all(k in ('matched','no_contradiction','after_cutoff') for k in result['counts']) else 1

if __name__=='__main__':raise SystemExit(main())
