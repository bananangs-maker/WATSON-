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

from ci_studio.cohort_audit import audit, compare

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
