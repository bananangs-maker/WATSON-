import os,tempfile,unittest
from unittest.mock import patch,AsyncMock
from datetime import date
import httpx
from ci_studio import db, industry_auto, external_data, report_blocks, v2_routes
from ci_studio.seed import seed

class Report(unittest.TestCase):
    def test_order_and_spans(self):
        result=report_blocks.blocks('<html><head><script>NOTCONTENT</script></head><body><p>공시 <b>내용</b></p><table><tr><th rowspan="2">항목</th><td>1</td></tr><tr><td>2</td></tr></table><p>다음 문장</p></body></html>')
        self.assertEqual([b['type'] for b in result],['paragraph','table','paragraph'])
        self.assertEqual(result[0]['text'],'공시 내용')
        self.assertEqual(result[1]['rows'][0][0]['rowSpan'],2)
        self.assertNotIn('NOTCONTENT',str(result))
    def test_mapping_explicit(self):
        self.assertEqual(industry_auto.classify(['엔켐']),[])
        r=industry_auto.classify(['전해액','NMP'])
        self.assertEqual([m['name'] for m in r],['전지','화학제품'])
        self.assertEqual(r[0]['relation'],'관련 전방산업')

class External(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_ENABLE_DEMO':'false','KOSIS_API_KEY':'test-key'})
        self.env.start();db.init();seed()
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    async def test_industry_verified_mapping(self):
        calls=[]
        def response(req):
            calls.append(req.url.path)
            if req.url.path.endswith('statisticsSearch.do'):
                return httpx.Response(200,json=[{'ORG_ID':'101','TBL_ID':'test','TBL_NM':'시도/산업별 광공업생산지수(2020=100)'}])
            if req.url.path.endswith('statisticsData.do'):
                self.assertEqual(req.url.params['method'],'getMeta')
                return httpx.Response(200,json=[{'OBJ_ID':'ITEM','ITM_ID':'T1','ITM_NM':'생산지수(계절조정)'},{'OBJ_ID':'A','ITM_ID':'00','ITM_NM':'전국'},{'OBJ_ID':'A','ITM_ID':'11','ITM_NM':'서울'},{'OBJ_ID':'B','ITM_ID':'28','ITM_NM':'일차전지 및 축전지 제조업'}])
            self.assertTrue(req.url.path.endswith('/Param/statisticsParameterData.do'))
            self.assertEqual(req.url.params['objL1'],'00')
            self.assertEqual(req.url.params['objL2'],'28')
            return httpx.Response(200,json=[{'PRD_DE':'202401','ITM_ID':'T1','ITM_NM':'생산지수(계절조정)','C1':'00','C1_NM':'전국','C2':'28','C2_NM':'일차전지 및 축전지 제조업','DT':'100'},{'PRD_DE':'202501','ITM_ID':'T1','ITM_NM':'생산지수(계절조정)','C1':'00','C1_NM':'전국','C2':'28','C2_NM':'일차전지 및 축전지 제조업','DT':'120'},{'PRD_DE':'202501','ITM_ID':'T1','ITM_NM':'생산지수(계절조정)','C1':'11','C1_NM':'서울','C2':'28','C2_NM':'일차전지 및 축전지 제조업','DT':'999'}])
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
            result=await industry_auto.collect(['전해액'],'202501','202512',c)
        self.assertEqual(len(result['data']),1)
        series=result['data'][0]['series']
        self.assertEqual(len(series),1);self.assertEqual(series[0]['rows'][0]['value'],120)
        self.assertAlmostEqual(series[0]['rows'][0]['yoy'],20)
        self.assertEqual(len(calls),3)
    async def test_staff_receipt_and_identity(self):
        c={'corp_code':'00123456'}
        ctx=v2_routes.Context(company_id='enchem',as_of=date(2026,12,23),year=2025,quarter=4,start_year=2025)
        data={'status':'000','list':[{'rcept_no':'20260331000001','corp_code':'00123456','sm':'100'},{'rcept_no':'20260331000001','corp_code':'00888888','sm':'999'},{'rcept_no':'20270101000001','corp_code':'00123456','sm':'999'}]}
        with patch.object(v2_routes.DartClient,'request',AsyncMock(return_value=data)):
            result=await v2_routes.collect_disclosures(ctx,c,'employees')
        self.assertEqual(result['collected'],1)
        outcome=v2_routes.disclosures('enchem',ctx.as_of,2025,4,'annual',2025,False)
        self.assertEqual(outcome['data']['employees'][0]['rows'][0]['sm'],'100')
        self.assertEqual(len(outcome['data']['employees'][0]['rows']),1)
