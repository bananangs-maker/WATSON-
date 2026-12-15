"""Run in the active Render service shell, where its disk is mounted."""
import argparse,asyncio,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ci_studio.db import init
from ci_studio.dart import DartClient,DartError
async def main(a):
    init();client=DartClient()
    if a.identities:
        print(json.dumps(await client.companies(),ensure_ascii=False));return
    if not a.company:raise SystemExit('--company is required')
    for year in range(a.start,a.end+1):
        try:
            r=await client.sync(a.company,year,a.quarter,a.scope)
            if a.notes and r.get('receipt'):r['notes']=await client.document(a.company,r['receipt'],a.scope)
            print(json.dumps({'year':year,**r},ensure_ascii=False))
        except DartError as e:raise SystemExit(str(e))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--identities',action='store_true');p.add_argument('--company');p.add_argument('--start',type=int,default=2021);p.add_argument('--end',type=int,default=2025);p.add_argument('--quarter',type=int,choices=[1,2,3,4],default=4);p.add_argument('--scope',choices=['CFS','OFS'],default='CFS');p.add_argument('--notes',action='store_true');a=p.parse_args()
    if a.end<a.start or a.end-a.start>9:p.error('period must be 1-10 years')
    asyncio.run(main(a))
