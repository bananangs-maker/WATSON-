import os,tempfile,unittest,json
from datetime import date
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from ci_studio.app import app
from ci_studio import db, v2_analysis, external_data

class V2API(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_REQUIRE_AUTH':'false'})
  self.env.start();self.client=TestClient(app);self.client.__enter__()
 def tearDown(self):
  self.client.__exit__(None,None,None);self.env.stop();self.tmp.cleanup()
 def get(self,**kwargs):
  p=dict(as_of='2026-12-23',year=2025,quarter=4,period='annual',scope='CFS',start_year=2021)
  p.update(kwargs)
  return self.client.get('/api/v2/financial/dongjin',params=p)
 def test_annual_and_quarter_grid(self):
  r=self.get();self.assertEqual(r.status_code,200,r.text);self.assertEqual(len(r.json()['rows']),5)
  q=self.get(period='quarter',quarter=3);self.assertEqual(q.status_code,200,q.text);self.assertEqual(len(q.json()['rows']),19)
 def test_future_and_mismatch(self):
  r=self.get(year=2026,start_year=2026).json()['rows'][0]
  self.assertEqual(r['period_status'],'기준일 이후')
  self.assertTrue(all(v is None for v in r['values'].values()))
  self.assertEqual(self.get(demo=True).status_code,422)
  self.assertEqual(self.get(start_year=2015).status_code,422)
 def test_market_no_fabrication_and_dates(self):
  r=self.get().json()
  self.assertTrue(all(row['market'] is None for row in r['rows']))
  with db.connection() as c:c.execute('INSERT INTO settings VALUES(?,?)',('v2_quotes:dongjin',json.dumps({'2025-12-31':{'date':'2025-12-30','close':1000,'market_cap':1000000}})))
  out=self.get().json()
  self.assertEqual(out['rows'][-1]['values']['close'],1000)
  self.assertEqual(out['metrics']['close']['unit'],'원/주')
 def test_business_and_disclosure_endpoints(self):
  p={'as_of':'2026-12-23','year':2025,'quarter':4,'start_year':2021}
  for route in ['business','disclosures','narrative']:
   r=self.client.get('/api/v2/'+route+'/dongjin',params=p);self.assertEqual(r.status_code,200,r.text[:300])
 def test_configured_is_not_verified(self):
  with patch.dict(os.environ,{'KRX_API_KEY':'secret'}):
   r=self.client.get('/api/v2/integrations').json()
   k=next(x for x in r if x['provider']=='KRX');self.assertTrue(k['configured']);self.assertIsNone(k['verified_at']);self.assertNotIn('secret',str(r))

class Adapter(unittest.IsolatedAsyncioTestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.p=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'KRX_API_KEY':'test-secret','KOSIS_API_KEY':'test-secret','ECOS_API_KEY':'test-secret'});self.p.start();db.init()
 def tearDown(self):self.p.stop();self.tmp.cleanup()
 async def test_krx_header_and_6_digit_code(self):
  def response(req):
   self.assertEqual(req.url.host,'data-dbg.krx.co.kr');self.assertEqual(req.headers['AUTH_KEY'],'test-secret');self.assertNotIn('test-secret',str(req.url))
   return httpx.Response(200,json={'OutBlock_1':[{'BAS_DD':'20251230','ISU_CD':'005930','TDD_CLSPRC':'55,000','MKTCAP':'1000000'}]})
  async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
   r=await external_data.quote_at('005930',date(2025,12,30),'KOSPI',c);self.assertEqual(r['close'],55000);self.assertEqual(r['code'],'005930')
 async def test_error_redaction(self):
  async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(403,text='test-secret'))) as c:
   with self.assertRaises(external_data.SourceError) as caught:await external_data.krx_daily(date(2025,12,30),'KOSPI',c)
   self.assertNotIn('test-secret',str(caught.exception));self.assertIsNone(db.setting('v2_verified_KRX'))
 async def test_krx_one_market_denied_other_holiday_then_trade(self):
  def response(req):
   if req.url.path.endswith('stk_bydd_trd'):return httpx.Response(403,text='test-secret')
   if req.url.params['basDd']=='20251231':return httpx.Response(200,json={'OutBlock_1':[]})
   return httpx.Response(200,json={'OutBlock_1':[{'BAS_DD':20251230,'ISU_CD':'A348370','TDD_CLSPRC':'15000','LIST_SHRS':'20000'}]})
  async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
   r=await external_data.quote_at('348370',date(2025,12,31),client=c)
   self.assertEqual(r['market'],'KOSDAQ');self.assertEqual(r['date'],'2025-12-30')
   self.assertEqual(r['market_cap'],300000000);self.assertEqual(r['market_cap_basis'],'KRX 종가 × 상장주식수')
  async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(403,text='test-secret'))) as c:
   # A different day bypasses cached successful data.
   with self.assertRaises(external_data.SourceError) as caught:
    await external_data.quote_at('348370',date(2025,12,29),client=c)
   self.assertEqual(caught.exception.code,'permission')
   self.assertIn('ksq_bydd_trd',str(caught.exception));self.assertIn('stk_bydd_trd',str(caught.exception));self.assertNotIn('test-secret',str(caught.exception))
 async def test_krx_market_denied_other_prior_day(self):
  def response(req):
   if req.url.path.endswith('ksq_bydd_trd'):return httpx.Response(403,text='test-secret')
   if req.url.params['basDd'] in ('20251231','20251230'):return httpx.Response(200,json={'OutBlock_1':[]})
   return httpx.Response(200,json={'OutBlock_1':[{'BAS_DD':'2025-12-29','ISU_CD':5930,'TDD_CLSPRC':'55000','MKTCAP':'50000000'}]})
  async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
   r=await external_data.quote_at('005930',date(2025,12,31),client=c)
   self.assertEqual(r['date'],'2025-12-29');self.assertEqual(r['market'],'KOSPI')
 async def test_fsc_market_uses_exact_identity_latest_prior_date_and_source(self):
  def response(req):
   self.assertEqual(req.url.host,'apis.data.go.kr')
   self.assertEqual(req.url.params['serviceKey'],'a+b=c/')
   self.assertEqual(req.url.params['srtnCd'],'348370')
   rows=[
    {'basDt':'20260102','srtnCd':'348370','mrktCtg':'KOSDAQ','clpr':'999','mrktTotAmt':'999'},
    {'basDt':'20251230','srtnCd':'111111','mrktCtg':'KOSDAQ','clpr':'999','mrktTotAmt':'999'},
    {'basDt':'20251229','srtnCd':'348370','mrktCtg':'KOSDAQ','clpr':'14000','mrktTotAmt':'280000000'},
    {'basDt':'20251230','srtnCd':'A348370','mrktCtg':'KOSDAQ','clpr':'15,000','lstgStCnt':'20000'}]
   return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},'body':{'totalCount':4,'items':{'item':rows}}}})
  with patch.dict(os.environ,{'FSC_API_KEY':'a%2Bb%3Dc%2F'}):
   async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
    r=await external_data.quote_at('348370',date(2025,12,31),client=c)
    self.assertEqual(r['provider'],'FSC');self.assertEqual(r['date'],'2025-12-30');self.assertEqual(r['market_cap'],300000000)
    self.assertEqual(r['market_cap_basis'],'금융위원회 종가 × 상장주식수')
    self.assertIsNotNone(db.setting('v2_verified_FSC'));self.assertIsNone(db.setting('v2_verified_KRX'))
 async def test_fsc_operational_version_fallback_and_no_secret_in_errors(self):
  calls=[]
  def response(req):
   calls.append(req.url.path)
   if '/GetStockSecuritiesInfoService_V3/' in req.url.path:return httpx.Response(404,text='private-key')
   self.assertEqual(req.url.params['likeSrtnCd'],'005930')
   return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},'body':{'totalCount':1,'items':[{'basDt':'20251230','srtnCd':'005930','mrktCtg':'KOSPI','clpr':'55000','mrktTotAmt':'1000000'}]}}})
  with patch.dict(os.environ,{'FSC_API_KEY':'private-key'}):
   async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
    q=await external_data.quote_at('005930',date(2025,12,31),client=c)
    self.assertEqual(q['market_cap'],1000000);self.assertEqual(len(calls),3)
    self.assertIn('V2',db.setting('v2_fsc_path'))
   async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,text='<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>30</returnReasonCode><returnAuthMsg>private-key</returnAuthMsg></cmmMsgHeader></OpenAPI_ServiceResponse>'))) as c:
    with self.assertRaises(external_data.SourceError) as caught:await external_data.fsc_quote_at('005930',date(2025,12,29),client=c)
    self.assertEqual(caught.exception.code,'permission');self.assertNotIn('private-key',str(caught.exception))
 async def test_fsc_no_data_never_fabricates_or_uses_krx(self):
  def response(req):
   self.assertEqual(req.url.host,'apis.data.go.kr')
   return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},'body':{'totalCount':0,'items':''}}})
  with patch.dict(os.environ,{'FSC_API_KEY':'private-key'}):
   async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
    self.assertIsNone(await external_data.quote_at('348370',date(2020,12,31),client=c))
 async def test_kosis_yoy(self):
  test=[{'PRD_DE':'202401','ITM_ID':'a','ITM_NM':'지수','DT':'100'},{'PRD_DE':'202501','ITM_ID':'a','ITM_NM':'지수','DT':'120'}]
  async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=test))) as c:
   a=await external_data.kosis_series('1','T','a',[],'202401','202501',c)
   self.assertAlmostEqual(a['series'][0]['rows'][-1]['yoy'],20)
 async def test_ecos_data(self):
  async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'StatisticSearch':{'row':[{'TIME':'202501','DATA_VALUE':'3.5','UNIT_NAME':'%','ITEM_NAME1':'금리'}]}}))) as c:
   a=await external_data.ecos_series('T','a','M','202501','202501',c)
   self.assertEqual(a['rows'][0]['value'],3.5)

class InterimBreakdown(unittest.TestCase):
 def test_quarter_and_ttm_require_same_classes_and_total(self):
  from ci_studio import v2_business
  from unittest.mock import Mock
  def evidence(y,q,name,value):
   return dict(document_id=y*10+q,locator=name,year=y,value=value,original_unit='원')
  def load(facts,docs,years,q,scope):
   return ({y:[(y,q)] for y in years},{},{},[])
  def candidates(notes,y):
   return notes[0]
  def selected(observation,key,y,totals):
   yy,q=observation
   if key!='segment':return None
   rev=q*100
   return {'reconciled':True,'gross':False,'basis':'공시 영업부문','revenue':{'A':evidence(y,q,'A',rev*.6),'B':evidence(y,q,'B',rev*.4)},'total':evidence(y,q,'total',rev)}
  fin=Mock()
  fin.report.side_effect=lambda y,q,period:{'values':{'revenue':q*100 if period=='ytd' else 100 if period=='quarter' else 400}}
  with patch.object(v2_business.store,'documents',return_value=[]),patch.object(v2_business.store,'facts',return_value=[]),patch.object(v2_business.store,'financials',return_value=fin),patch.object(v2_business.filing_analysis,'load_evidence',side_effect=load),patch.object(v2_business.disclosure_detail,'business_candidates',side_effect=candidates),patch.object(v2_business.disclosure_detail,'select_breakdown',side_effect=selected):
   result=v2_business.interim_breakdown('c','2026-12-23',2025,3,'quarter','CFS',False,2025)
   self.assertEqual([r['total']['value'] for r in result['business'][0]['years']],[100,100,100])
   self.assertEqual(result['business'][0]['years'][1]['rows'][0]['share'],60)
   result=v2_business.interim_breakdown('c','2026-12-23',2025,3,'ttm','CFS',False,2025)
   self.assertEqual([r['total']['value'] for r in result['business'][0]['years']],[400,400,400])
