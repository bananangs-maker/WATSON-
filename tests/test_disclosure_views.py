"""View projection and collection fan-out regression tests."""
import os,tempfile,unittest,json
from datetime import date
from unittest.mock import patch,AsyncMock
from ci_studio import db,store,v2_routes
from ci_studio.models import BundleIn
from ci_studio.seed import seed

class DisclosureViews(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_ENABLE_DEMO':'false'})
        self.env.start();db.init();seed()
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    def add(self,kind,day,rows,detail=False,period='2025-12-31'):
        receipt=day.replace('-','')+'000001'
        return store.save_bundle(BundleIn(document={'company_id':'enchem','provider':'DART 정기보고서 상세' if detail else 'OpenDART 정기보고서 주요정보',
            'title':kind,'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,'external_id':receipt+':v2:'+kind,
            'source_type':'기업 공시','reference_date':period,'published_at':day,'scope':'OFS',
            'content':rows if detail else json.dumps({'list':rows},ensure_ascii=False)},parse_notes=False))
    def read(self,view='all'):
        return v2_routes.disclosures('enchem',date(2026,12,23),2025,4,'annual',2025,False,False,view)
    def test_projected_views_match_full_data_and_skip_unrelated_parsing(self):
        self.add('employees','2026-03-10',[{'sm':'7'}])
        self.add('employees','2026-03-11',[{'sm':'9'}])
        self.add('executives','2026-03-11',[{'nm':'김다람','ofcps':'대표','main_career':'석사'}])
        self.add('임원현황','2026-03-11','<p>Original career</p>',True)
        self.add('타법인출자현황','2026-03-11','<p>Original investment</p>',True)
        full=self.read()
        with patch.object(v2_routes,'blocks',wraps=v2_routes.blocks) as parser:
            employee=self.read('employees')
            self.assertEqual(parser.call_count,0)
            executive=self.read('executives')
            self.assertEqual(parser.call_count,0)
            self.assertEqual(executive['executive_intelligence'],full['executive_intelligence'])
            self.assertEqual(employee['data']['employees'],full['data']['employees'])
            self.assertEqual(employee['data']['employees'][0]['rows'][0]['sm'],'9')
            self.assertEqual(employee['data']['executives'],[])
            self.assertIsNone(employee['executive_intelligence'])
            originals=self.read('staff-originals')
            self.assertEqual(parser.call_count,1)
            self.assertEqual([x['section'] for x in originals['originals']],['임원현황'])
    async def test_employee_collection_only_calls_employee_api(self):
        context=v2_routes.Context(company_id='enchem',as_of=date(2026,12,23),year=2025,quarter=4,start_year=2025)
        payload={'status':'000','list':[{'rcept_no':'20260331000001','corp_code':'00123456','sm':'100'}]}
        with patch.object(v2_routes.DartClient,'request',AsyncMock(return_value=payload)) as request:
            result=await v2_routes.collect_disclosures(context,{'corp_code':'00123456'},'staff-employees')
        self.assertEqual(result['collected'],1)
        self.assertEqual(request.await_count,1)
        self.assertEqual(request.call_args.args[0],'empSttus.json')
    def test_original_reader_only_materializes_selected_period(self):
        self.add('임원현황','2025-03-11','<p>Earlier original</p>',True,period='2024-12-31')
        self.add('임원현황','2026-03-11','<p>Latest original</p>',True)
        args=('enchem',date(2026,12,23),2025,4,'annual',2024,False,False,'staff-originals')
        with patch.object(v2_routes,'blocks',wraps=v2_routes.blocks) as parser:
            latest=v2_routes.disclosures(*args)
            self.assertEqual(parser.call_count,1)
            self.assertEqual(len(latest['originals']),2)
            self.assertIsNone(latest['originals'][0]['blocks'])
            self.assertIn('Latest original',str(latest['originals'][1]['blocks']))
            earlier=v2_routes.disclosures(*args,original_date=date(2024,12,31))
            self.assertEqual(parser.call_count,2)
            self.assertIn('Earlier original',str(earlier['originals'][0]['blocks']))
            self.assertIsNone(earlier['originals'][1]['blocks'])
    def test_business_projection_preserves_referenced_evidence_and_skips_production(self):
        fixture={'business':[{'years':[{'rows':[{'revenue':{'evidence_ids':['b']}}]}]}],
            'operations':[{'rd':{'x':{'evidence_ids':['r']}}}],'evidence':{'b':{'document_id':1},'r':{'document_id':2},'other':{'document_id':3}},
            'note_tables':[{'unused':True}]}
        args=('enchem',date(2026,12,23),2025,4,'annual','CFS',2025,False)
        with patch.object(v2_routes.filing_analysis,'build',return_value=fixture) as filing,patch.object(v2_routes.production,'series',return_value={'points':[{'year':2025}], 'basis':'test','evidence':{}}) as production:
            result=v2_routes.business(*args,view='overview')
            production.assert_not_called()
            self.assertEqual(result['business'],fixture['business'])
            self.assertEqual(set(result['evidence']),{'b','r'})
            self.assertNotIn('note_tables',result)
            filing.reset_mock()
            prod=v2_routes.business(*args,view='production')
            filing.assert_not_called()
            self.assertEqual(prod['production_series'],[{'year':2025}])
