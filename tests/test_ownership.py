import os,tempfile,unittest,json
from datetime import date
from unittest.mock import patch,AsyncMock
from ci_studio import ownership,db,v2_routes,store
from ci_studio.report_blocks import blocks
from ci_studio.seed import seed
from ci_studio.models import BundleIn

DAY='2025-12-31'
RECEIPT='20260331000001'
def entry(rows=None,raw=None,section=None,receipt=RECEIPT,source_id=1,day=DAY):
    return {'date':day,'receipt':receipt,'source_id':source_id,'published_at':'2026-03-31T14:59:59+00:00','url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,'rows':rows or [],'blocks':blocks(raw) if raw else [],'section':section}
def hold(n,p,qty='100',stock='보통주'):
    return {'nm':n,'relate':'본인','stock_knd':stock,'trmend_posesn_stock_co':qty,'trmend_posesn_stock_qota_rt':p}
def inv(n,p,qty='10'):
    return {'inv_prm':n,'trmend_blce_qy':qty,'trmend_blce_qota_rt':p,'invstmnt_purps':'사업'}
class OwnershipTest(unittest.TestCase):
    def test_structured_excludes_totals_disposals_and_separates_share_classes(self):
        result=ownership.build({'name':'Root','id':'root'},{'data':{'major_holders':[entry([hold('A','44.12'),hold('A','8','100','우선주'),hold('합계','52.12'),hold('B','0','0')])],
            'investments':[entry([inv('A Corp','100'),inv('B Corp','0','0'),inv('합계','-'),inv('C Corp','-','20')])]},'originals':[]})['periods'][0]
        self.assertEqual(len(result['shareholders']),2)
        self.assertEqual({p['stock'] for p in result['shareholders']},{'보통주','우선주'})
        self.assertEqual({p['name'] for p in result['investments']},{'A Corp','C Corp'})
        self.assertIsNone(result['investments'][1]['ratio'])
    def test_merged_period_end_headers_use_current_not_beginning(self):
        raw="""<table><tr><th rowspan="3">성명</th><th rowspan="3">관계</th><th rowspan="3">주식의 종류</th><th colspan="4">소유주식수 및 지분율</th></tr><tr><th colspan="2">기초</th><th colspan="2">기말</th></tr><tr><th>주식수</th><th>지분율</th><th>주식수</th><th>지분율</th></tr><tr><td>A</td><td>본인</td><td>보통주</td><td>100</td><td>30</td><td>120</td><td>36.5%</td></tr></table>"""
        p=ownership.original_rows(entry(raw=raw,section=ownership.HOLDER_SECTIONS[0]),'holder')
        self.assertEqual(len(p),1);self.assertEqual(p[0]['ratio'],36.5);self.assertEqual(p[0]['quantity'],120)
    def test_raw_investment_period_end(self):
        raw="""<table><tr><td rowspan="2">법인명</td><td colspan="3">기초잔액</td><td colspan="3">기말잔액</td></tr><tr><td>수량</td><td>지분율</td><td>장부가액</td><td>수량</td><td>지분율</td><td>장부가액</td></tr><tr><td>자회사</td><td>10</td><td>30</td><td>100</td><td>20</td><td>60</td><td>200</td></tr></table>"""
        points=ownership.original_rows(entry(raw=raw,section=ownership.INVEST_SECTIONS[0]),'investment')
        self.assertEqual(points[0]['ratio'],60);self.assertEqual(points[0]['quantity'],20)
    def test_consolidation_without_owner_never_becomes_direct_edge(self):
        raw="""<table><tr><th>상호</th><th>설립일</th><th>지배관계근거</th><th>지분율</th></tr><tr><td>Direct</td><td>2020</td><td>지배</td><td>100</td></tr><tr><td>Unknown</td><td>2020</td><td>지배</td><td>55</td></tr></table>"""
        raw2="""<table><tr><th>종속기업명</th><th>보유회사</th><th>지분율</th></tr><tr><td>Indirect</td><td>Direct</td><td>80</td></tr><tr><td>Unresolved</td><td>Other</td><td>51</td></tr></table>"""
        # Complete original table includes explicit relationships and blank owners.
        raw3="""<table><tr><th>종속기업명</th><th>보유회사</th><th>지분율</th></tr><tr><td>Direct</td><td>Root</td><td>100</td></tr><tr><td>Unknown</td><td>-</td><td>55</td></tr><tr><td>Indirect</td><td>Direct</td><td>80</td></tr><tr><td>Unresolved</td><td>Other</td><td>51</td></tr></table>"""
        result=ownership.build({'name':'Root','id':'root'},{'data':{'investments':[entry([inv('Direct','100')])]},'originals':[entry(raw=raw3,section=ownership.SUB_SECTIONS[0],source_id=2)]})['periods'][0]
        self.assertEqual([p['name'] for p in result['investments']],['Direct'])
        self.assertEqual([p['name'] for p in result['indirect']],['Indirect'])
        self.assertEqual({p['name'] for p in result['unlinked']},{'Unknown','Unresolved'})
        self.assertEqual(result['investments'][0]['related_source_id'],2)
    def test_conflicting_duplicates_and_newer_unparseable_version(self):
        r=ownership.best_structured([entry([hold('A','9'),hold('A','10')])],[],'holder')
        self.assertEqual(len(r),1);self.assertIsNone(r[0]['ratio'])
        self.assertEqual(ownership.best_structured([entry([hold('A','9')])],[entry(raw='<p>no rows</p>',receipt='20260401000001')],'holder'),[])
class OwnershipCollection(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_ENABLE_DEMO':'false'});self.env.start();db.init();seed()
        with db.connection() as conn:conn.execute("UPDATE companies SET corp_code='00123456' WHERE id='enchem'")
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    async def test_collection_and_cutoff(self):
        ctx=v2_routes.Context(company_id='enchem',as_of=date(2026,12,23),year=2025,quarter=4,start_year=2025)
        def response(endpoint,args):
            rows=[hold('공시 대주주','35')] if endpoint=='hyslrSttus.json' else [inv('공시 자회사','75')]
            return {'status':'000','list':[dict(r,rcept_no=RECEIPT,corp_code='00123456',stlm_dt=DAY) for r in rows]}
        with patch.object(v2_routes.DartClient,'request',AsyncMock(side_effect=response)),patch.object(v2_routes.DartClient,'periodic_filing',AsyncMock(return_value={'rcept_no':RECEIPT})),patch.object(v2_routes.DartClient,'viewer_nodes',AsyncMock(return_value=[])):
            result=await v2_routes.prepare_data(ctx,'ownership')
        self.assertEqual(result['collected'],2);self.assertEqual(result['errors'],[])
        graph=v2_routes.ownership_graph('enchem',ctx.as_of,2025,4,'annual',2025,False)
        self.assertEqual(graph['periods'][0]['shareholders'][0]['ratio'],35)
        self.assertEqual(graph['periods'][0]['investments'][0]['ratio'],75)
        self.assertEqual(v2_routes.ownership_graph('enchem',date(2026,2,1),2025,4,'annual',2025,False)['periods'],[])
