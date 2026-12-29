import json,os,tempfile,unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from ci_studio.app import app
from ci_studio.parsing import parse_notes
from ci_studio.filing_analysis import extract_note_tables,period_of
from ci_studio.db import connection

DOC='''<h2>연결재무제표 주석</h2><p>1. 비용의 성격별 분류</p><p>당기 (단위 : 천원)</p><table><thead><tr><th>구분</th><th>공시금액</th></tr></thead><tr><td>원재료</td><td>600</td></tr><tr><td>인건비</td><td>300</td></tr><tr><td>합계</td><td>900</td></tr></table><p>전기 (단위 : 천원)</p><table><thead><tr><th>구분</th><th>공시금액</th></tr></thead><tr><td>원재료</td><td>500</td></tr><tr><td>인건비</td><td>250</td></tr><tr><td>합계</td><td>750</td></tr></table>'''
def tables(content=DOC):
 ns=[n|{'document_id':99,'id':i,'receipt':'20260319000264'} for i,n in enumerate(parse_notes(content))]
 return extract_note_tables(ns,2025)
class NoteExtraction(unittest.TestCase):
 def test_separate_current_prior_tables_and_reconcile(self):
  ts,_=tables();self.assertEqual(len(ts),1);t=ts[0]
  self.assertEqual(t['rows'][0]['values'],[500000,600000]);self.assertTrue(t['sum_verified'])
  self.assertAlmostEqual(t['rows'][0]['shares'][1],600/900*100)
  self.assertIn('td[2]',t['rows'][0]['evidence'][0]['locator'])
 def test_missing_unit_or_period_never_assumed(self):
  self.assertEqual(tables(DOC.replace('(단위 : 천원)',''))[0],[])
  self.assertEqual(tables(DOC.replace('당기','해당').replace('전기','이전'))[0],[])
 def test_dash_is_unknown_not_zero(self):
  ts,_=tables(DOC.replace('<td>600</td>','<td>-</td>'))
  self.assertIsNone(next(r for r in ts[0]['rows'] if r['label']=='원재료')['values'][1]);self.assertFalse(ts[0]['sum_verified'])
 def test_merged_headers_expand_with_original_cell_paths(self):
  n=parse_notes('<h2>주석</h2><table><thead><tr><th rowspan="2">계정</th><th colspan="2">당기</th></tr><tr><th>원가</th><th>판매비</th></tr></thead><tr><td>인건비</td><td>20</td><td>10</td></tr></table>')[0]['tables'][0]
  self.assertEqual(n['expanded_rows'][1],['계정','원가','판매비'])
  self.assertEqual(n['cell_paths'][0][0],n['cell_paths'][1][0])
 def test_no_ambiguous_period(self):
  self.assertIsNone(period_of('당기 및 전기',2025));self.assertEqual(period_of('전기',2025),2024)
class AnalysisAPI(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_REQUIRE_AUTH':'false'})
  self.env.start();self.client=TestClient(app);self.client.__enter__()
 def tearDown(self):self.client.__exit__(None,None,None);self.env.stop();self.tmp.cleanup()
 def test_empty_company_has_gaps_not_invented_findings(self):
  r=self.client.get('/api/filing-analysis/jaewon?year=2025').json()
  self.assertEqual(r['findings'],[]);self.assertTrue(r['gaps']);self.assertEqual(r['statements'],[])
  self.assertEqual(r['performance']['status'],'unverified');self.assertEqual(r['performance']['bridges'],[])
 def test_bounds_and_scope(self):
  self.assertEqual(self.client.get('/api/filing-analysis/dongjin?quarter=5').status_code,422)
  self.assertEqual(self.client.get('/api/filing-analysis/dongjin?year=2025&start_year=2026').status_code,422)
 def test_source_excerpt_is_not_full_statement_or_notes(self):
  r=self.client.get('/api/filing-analysis/dongjin?year=2025').json()
  self.assertTrue(r['findings']);self.assertEqual(r['coverage']['notes'],0)
  self.assertEqual(r['performance']['version'],2)
  for b in r['performance']['bridges']:
   self.assertTrue(b['reconciles'])
   self.assertTrue(all(e in r['evidence'] for e in b['evidence_ids']))
  for f in r['findings']:
   self.assertTrue(f['evidence_ids'])
   for eid in f['evidence_ids']:self.assertIn(eid,r['evidence'])
  again=self.client.get('/api/filing-analysis/dongjin?year=2025').json()
  self.assertEqual(r['fingerprint'],again['fingerprint'])
 def test_revenue_growth_and_cash_decline_have_period_matched_evidence(self):
  with connection() as conn:
   doc=conn.execute("SELECT id FROM documents WHERE company_id='dongjin' AND demo=0").fetchone()[0]
   for year,amount in [(2024,100_000_000_000),(2025,-20_000_000_000)]:
    conn.execute("INSERT INTO facts(company_id,document_id,metric,fiscal_year,quarter,basis,scope,value,state,unit,locator) VALUES('dongjin',?,'cfo',?,4,'ytd','CFS',?,'확인','원','cash-flow test')",(doc,year,amount))
  out=self.client.get('/api/filing-analysis/dongjin?year=2025').json()
  finding=next(f for f in out['findings'] if f['title']=='매출과 영업현금흐름의 엇갈림')
  self.assertEqual(finding['tone'],'negative')
  self.assertIn('음수로 전환',finding['interpretation'])
  sources=[out['evidence'][ref] for ref in finding['evidence_ids']]
  self.assertEqual({(row['label'],row['year']) for row in sources},
                   {(label,year) for label in ('매출액','영업현금흐름') for year in (2024,2025)})
 def test_receipt_links_filing_year_to_fiscal_year(self):
  with connection() as conn:
   doc=conn.execute("INSERT INTO documents(company_id,provider,title,url,external_id,source_type,reference_date,published_at,collected_at,scope,unit,checksum,content,demo) VALUES('jaewon','OpenDART','test financial','','20260319000264','기업 공시','2025-12-31','2026-03-19T00:00:00Z','2026-03-19','CFS','원','test-fin',?,0)",(json.dumps({'list':[{'sj_div':'BS','account_nm':'자산총계','thstrm_amount':'123'}]}),)).lastrowid
   conn.execute("INSERT INTO facts(company_id,document_id,metric,fiscal_year,quarter,basis,scope,value,state,unit,locator) VALUES('jaewon',?,'revenue',2025,4,'ytd','CFS',123,'확인','원','list[0]')",(doc,))
  body={'document':{'company_id':'jaewon','provider':'OpenDART 원문','title':'test notes','url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260319000264','external_id':'20260319000264:test.xml','source_type':'기업 공시','reference_date':'2026-03-19','published_at':'2026-03-19','scope':'CFS','unit':'원','content':DOC},'parse_notes':True}
  self.assertEqual(self.client.post('/api/import',json=body).status_code,200)
  out=self.client.get('/api/filing-analysis/jaewon?year=2025&as_of=2026-12-15').json()
  self.assertEqual(out['note_tables'][0]['periods'],[2024,2025]);self.assertEqual(out['statements'][0]['account_nm'],'자산총계')
  self.assertEqual(self.client.get('/api/filing-analysis/jaewon?year=2026&as_of=2026-12-15').json()['coverage']['notes'],0)

class AnnualRiskCoverage(unittest.TestCase):
 def test_annual_ytd_equals_year_end_ttm_but_not_interim_ttm(self):
  from ci_studio.finance import Financials
  f=Financials([{'id':1,'metric':'cfo','fiscal_year':2025,'quarter':4,'basis':'ytd','value':-200,'document_id':1,'published_at':'2026-03-19'}])
  self.assertEqual(f.value('cfo',2025,4,'ttm'),-200)
  self.assertIsNone(f.value('cfo',2025,3,'ttm'))

class ProfitBridge(unittest.TestCase):
 def test_cost_effects_tie_to_reported_profit_in_both_periods(self):
  from ci_studio.filing_analysis import profit_bridge
  previous={'revenue':1000,'cogs':600,'sga':250,'operating_profit':150}
  current={'revenue':1200,'cogs':780,'sga':270,'operating_profit':150}
  out=profit_bridge(current,previous,lambda k,y:[f'{k}-{y}'],2025)
  self.assertEqual([e['amount'] for e in out['effects']],[200,-180,-20])
  self.assertEqual(sum(e['amount'] for e in out['effects']),out['change'])
  self.assertEqual(out['effects'][1]['evidence_ids'],['cogs-2024','cogs-2025'])

 def test_unreconciled_costs_fall_back_to_scale_and_margin(self):
  from ci_studio.filing_analysis import profit_bridge
  previous={'revenue':1000,'cogs':600,'sga':250,'operating_profit':150}
  current={'revenue':1200,'cogs':700,'sga':270,'operating_profit':120}
  out=profit_bridge(current,previous,lambda k,y:[],2025)
  self.assertEqual([e['amount'] for e in out['effects']],[30,-60])
  self.assertIn('reason',profit_bridge(current|{'revenue':None},previous,lambda k,y:[],2025))
