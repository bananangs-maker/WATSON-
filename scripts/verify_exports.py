"""Create a disposable report for OOXML / PDF rendering QA."""
import os,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ci_studio.db import init
from ci_studio.seed import seed
from ci_studio.reports import create_report
from ci_studio.exports import export_report
os.environ['CI_DATA_DIR']=tempfile.mkdtemp(prefix='ci-exports-')
init();seed()
report=create_report({'company_id':'demo-alpha','start_year':2021,'end_year':2025,'as_of':'2026-12-14','scope':'CFS','exclude_news':True,'peer_ids':['demo-beta','demo-gamma']},1)
output=Path(sys.argv[1] if len(sys.argv)>1 else './qa');output.mkdir(parents=True,exist_ok=True)
for kind in ['docx','xlsx','pptx','pdf']:
 p=output/f'CI_Studio_QA.{kind}';p.write_bytes(export_report(report,kind));print(p)
