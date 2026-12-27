"""Synthetic disclosure view benchmark (no external requests or production data).
Run from the project root: python -m scripts.benchmark_disclosure_views
The test database is isolated in a temporary directory. Results are local
processing + JSON encoding times, not real DART/Render response latency.
"""
import os,tempfile,time,json,statistics
from datetime import date
from ci_studio import db,v2_routes
from ci_studio.seed import seed
with tempfile.TemporaryDirectory() as tmp:
 os.environ['CI_DATA_DIR']=tmp;os.environ['CI_ENABLE_DEMO']='false';db.init();seed()
 records=[]
 for year in range(2016,2026):
  for version in range(1,3):
   day=f'{year+1}-03-{20+version:02}T00:00:00';receipt=day[:10].replace('-','')+'000001';end=f'{year}-12-31'
   for key,n in [('employees',20),('executives',120),('executive_pay',10),('unregistered_pay',2),('investments',50)]:
    rows=[{'nm':f'임원 {i}','ofcps':'이사','birth_ym':'1970년 05월','main_career':'한빛대학교 화학공학 석사; 前 가온화학 부장','hffc_pd':'3년','fo_bbm':f'부문 {i}','sm':'100','sexdstn':'남'} for i in range(n)]
    records.append(('OpenDART 정기보고서 주요정보',key,receipt+':v2:'+key,end,day,'OFS',json.dumps({'list':rows},ensure_ascii=False)))
   for key in ['임원현황','직원현황','임원의보수등','타법인출자현황']:
    raw='<table>'+'<tr>'+''.join('<td>공시 항목</td>' for _ in range(12))+'</tr>'+''.join('<tr>'+''.join('<td>사업 및 임직원 확인 내용</td>' for _ in range(12))+'</tr>' for _ in range(150))+'</table>'
    records.append(('DART 정기보고서 상세',key,receipt+':v2:'+key,end,day,'OFS',raw))
 with db.connection() as conn:
  conn.executemany("INSERT INTO documents(company_id,provider,title,url,external_id,source_type,reference_date,published_at,collected_at,scope,unit,checksum,content,demo) VALUES('enchem',?,?,'',?,'기업 공시',?,?,? ,?,'','fixture',?,0)",[(p,t,id,e,d,d,s,c) for p,t,id,e,d,s,c in records])
 def read(view):
  return v2_routes.disclosures('enchem',date(2026,12,28),2025,4,'annual',2016,False,False,view)
 for view in ('all','employees','executives','executive-pay','investments'):
  times=[]
  for _ in range(5):
   start=time.perf_counter();result=read(view);size=len(json.dumps(result,ensure_ascii=False).encode());times.append(time.perf_counter()-start)
  print(view,'median_ms',round(statistics.median(times)*1000,1),'payload_bytes',size)
