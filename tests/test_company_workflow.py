import io,json,os,tempfile,unittest,zipfile
from unittest.mock import AsyncMock,patch
import httpx
from fastapi.testclient import TestClient
from ci_studio.app import app
from ci_studio.dart import DartClient,DartError,remember
from ci_studio.db import connection,init


class CompanyWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'true','DART_API_KEY':'test-only-key'})
        self.env.start();self.client=TestClient(app);self.client.__enter__()
    def tearDown(self):
        self.client.__exit__(None,None,None);self.env.stop();self.tmp.cleanup()
    def catalog(self):
        with connection() as conn:
            for cid,name,corp,stock in [('lookup-a','검색검증기업','98765431','123456'),('lookup-b','검색검증기업 홀딩스','98765432',''),('lookup-c','기업_A','98765433','')]:
                conn.execute('INSERT INTO companies(id,name,corp_code,stock_code,watched) VALUES(?,?,?,?,0)',(cid,name,corp,stock))
        remember('dart_catalog_synced_at','2026-12-15T00:00:00Z')
    def test_first_search_loads_catalog_and_stock_code_search_is_not_fixed_list(self):
        async def populate():self.catalog();return {'count':3}
        with patch.object(DartClient,'companies',side_effect=populate) as sync:
            first=self.client.get('/api/companies/search',params={'q':'검색검증'}).json();self.assertEqual(first['status'],'indexing')
            result=self.client.get('/api/companies/search',params={'q':'검색검증'}).json()
            self.assertEqual([x['id'] for x in result['results']],['lookup-a','lookup-b'])
            second=self.client.get('/api/companies/search',params={'q':'123456'}).json()
            self.assertEqual(second['results'][0]['corp_code'],'98765431');self.assertEqual(sync.await_count,1)
        self.assertEqual(self.client.get('/api/companies').json(),[])
        self.client.post('/api/companies/lookup-a/watch',json={'watched':True})
        self.assertEqual(self.client.get('/api/companies').json()[0]['name'],'검색검증기업')
    def test_search_treats_wildcard_as_literal_and_does_not_return_fake_identity(self):
        self.catalog()
        self.assertEqual(self.client.get('/api/companies/search',params={'q':'기업_'}).json()['results'][0]['id'],'lookup-c')
        self.assertEqual(self.client.get('/api/companies/search',params={'q':'%'}).json()['results'],[])
        self.assertEqual(self.client.get('/api/companies/search',params={'q':'가상 소재'}).json()['results'],[])
    def test_restore_official_company_after_ephemeral_database_reset(self):
        cid='dart-01027828'
        # Reproduce the exact missing-identity response observed after deploy.
        params={'as_of':'2026-12-24','year':2025,'quarter':4,'period':'annual','scope':'OFS','start_year':2021,'demo':False}
        missing=self.client.get('/api/v2/financial/'+cid,params=params)
        self.assertEqual(missing.status_code,422)
        self.assertEqual(missing.json()['code'],'company_not_found')
        async def rebuild_catalog():
            with connection() as conn:
                conn.execute("INSERT INTO companies(id,name,corp_code,stock_code,watched) VALUES(?,?,?,?,0)",(cid,'퓨릿','01027828','445180'))
        with patch.object(DartClient,'ensure_catalog',side_effect=rebuild_catalog) as sync:
            recovered=self.client.post('/api/companies/'+cid+'/restore',json={})
            self.assertEqual(recovered.status_code,200)
            self.assertEqual(recovered.json()['company']['corp_code'],'01027828')
            self.assertEqual(recovered.json()['company']['watched'],1)
            self.assertEqual(recovered.json()['generation'],recovered.headers['X-ARGUS-Generation'])
            self.assertEqual(self.client.post('/api/companies/'+cid+'/restore',json={}).status_code,200)
            self.assertEqual(sync.await_count,1)
        self.assertEqual(self.client.get('/api/v2/financial/'+cid,params=params).status_code,200)
        self.assertEqual(self.client.get('/api/v2/business/'+cid,params=params).status_code,200)
        self.assertIn(cid,[c['id'] for c in self.client.get('/api/companies').json()])
    def test_restore_refuses_unverified_identity(self):
        with patch.object(DartClient,'ensure_catalog',new=AsyncMock()) as sync:
            invalid=self.client.post('/api/companies/custom-nonexistent/restore',json={})
            self.assertEqual(invalid.status_code,422);sync.assert_not_called()
            absent=self.client.post('/api/companies/dart-99999999/restore',json={})
            self.assertEqual(absent.status_code,422)
            with connection() as conn:
                self.assertIsNone(conn.execute("SELECT id FROM companies WHERE corp_code='99999999'").fetchone())
    def test_whitespace_does_not_trigger_catalog_download(self):
        with patch.object(DartClient,'companies') as sync:
            self.assertEqual(self.client.get('/api/companies/search',params={'q':'  '}).status_code,422);sync.assert_not_called()
    def test_same_name_legal_entities_remain_separate(self):
        self.catalog()
        with connection() as conn:conn.execute("INSERT INTO companies(id,name,corp_code,stock_code,watched) VALUES('lookup-d','검색검증기업','98765434','654321',0)")
        rows=self.client.get('/api/companies/search',params={'q':'검색검증기업'}).json()['results']
        self.assertEqual({r['corp_code'] for r in rows if r['name']=='검색검증기업'},{'98765431','98765434'})
    def test_catalog_name_matching_has_an_index_for_full_official_directory(self):
        with connection() as conn:
            plan=conn.execute("EXPLAIN QUERY PLAN SELECT id FROM companies WHERE corp_code=? OR (name=? AND demo=0 AND corp_code IS NULL)",('98765431','검색검증기업')).fetchall()
            self.assertTrue(any('USING INDEX' in row['detail'] for row in plan))
            self.assertFalse(any('SCAN companies' in row['detail'] for row in plan))
    def test_legacy_name_constraint_migration_preserves_company_and_relations(self):
        self.catalog()
        with connection() as conn:conn.execute('CREATE UNIQUE INDEX legacy_company_name ON companies(name)')
        init()
        with connection() as conn:
            self.assertEqual(conn.execute("SELECT corp_code FROM companies WHERE id='lookup-a'").fetchone()[0],'98765431')
            conn.execute("INSERT INTO companies(id,name,corp_code) VALUES('lookup-d','검색검증기업','98765434')")
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertTrue(any(row['table']=='companies' for row in conn.execute('PRAGMA foreign_key_list(documents)')))
    def test_key_registration_does_not_claim_success_and_excerpt_not_live(self):
        result=self.client.get('/api/data-status?company_id=dongjin').json()
        self.assertTrue(result['key_configured']);self.assertIsNone(result['verified_at'])
        self.assertEqual(result['selected']['mode'],'reference_only');self.assertEqual(result['selected']['live_facts'],0)
        self.assertEqual(result['selected']['other_facts'],39)
        self.assertEqual(self.client.get('/api/data-status?company_id=jaewon').json()['selected']['mode'],'empty')
    def test_collection_background_job_exposes_partial_note_failure(self):
        self.catalog()
        with patch.object(DartClient,'sync',new=AsyncMock(return_value={'status':'collected','facts':12,'receipt':'20260320000001'})),patch.object(DartClient,'document',new=AsyncMock(side_effect=DartError('원문 수집 실패'))):
            response=self.client.post('/api/dart/collect/start',json={'company_id':'lookup-a','start_year':2025,'end_year':2025})
        self.assertEqual(response.status_code,200)
        job=self.client.get('/api/jobs/'+str(response.json()['job_id'])).json()
        self.assertEqual(job['status'],'partial_or_pending')
        self.assertEqual(job['detail']['results'][0]['status'],'collected')
        self.assertIn('원문 수집 실패',job['detail']['results'][0]['notes_error'])
    def test_collection_fails_without_runtime_key_and_rejects_parallel_duplicate(self):
        self.catalog();body={'company_id':'lookup-a','start_year':2025,'end_year':2025}
        with patch.dict(os.environ,{'DART_API_KEY':'','OPENDART_API_KEY':''}):self.assertEqual(self.client.post('/api/dart/collect/start',json=body).status_code,409)
        with connection() as conn:conn.execute("INSERT INTO jobs(started_at,operation,status) VALUES('2026-12-15','OpenDART 기간 수집 lookup-a','running')")
        self.assertEqual(self.client.post('/api/dart/collect/start',json=body).status_code,409)
    def test_note_validation_failure_retains_all_years_and_redacts_raw_document_error(self):
        self.catalog()
        with patch.object(DartClient,'sync',new=AsyncMock(return_value={'status':'collected','facts':12,'receipt':'20260320000001'})),patch.object(DartClient,'document',new=AsyncMock(side_effect=ValueError('raw-document-fragment'))):
            response=self.client.post('/api/dart/collect/start',json={'company_id':'lookup-a','start_year':2024,'end_year':2025})
        job=self.client.get('/api/jobs/'+str(response.json()['job_id'])).json()
        self.assertEqual(job['status'],'partial_or_pending');self.assertEqual(len(job['detail']['results']),2)
        self.assertNotIn('raw-document-fragment',json.dumps(job))

    def test_year_specific_financial_failure_does_not_stop_later_years(self):
        self.catalog()
        response_data=[DartError('2021년 재무제표 형식 확인 필요'),{'status':'collected','facts':12}]
        with patch.object(DartClient,'sync',new=AsyncMock(side_effect=response_data)):
            response=self.client.post('/api/dart/collect/start',json={'company_id':'lookup-a','start_year':2021,'end_year':2022})
        job=self.client.get('/api/jobs/'+str(response.json()['job_id'])).json()
        self.assertEqual(job['status'],'partial_or_pending')
        self.assertEqual([(row['year'],row['status']) for row in job['detail']['results']],[(2021,'failed'),(2022,'collected')])


class CatalogTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_official_document_over_five_megabytes_preserves_source_and_extracts_notes(self):
        from ci_studio.seed import seed
        receipt='20260320000001'
        source='<html><h2>차입금</h2><table><tr><td>만기</td><td>100</td></tr></table><!--'+'a'*5_100_000+'--></html>'
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w') as z:z.writestr('report.xml',source)
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'CI_DATA_DIR':tmp,'CI_ENABLE_DEMO':'false'}):
            init();seed()
            with connection() as conn:conn.execute("UPDATE companies SET corp_code='00118804' WHERE id='dongjin'")
            with patch.object(DartClient,'disclosures',new=AsyncMock(return_value=[{'rcept_no':receipt,'report_nm':'검증 사업보고서'}])),patch.object(DartClient,'request',new=AsyncMock(return_value=archive.getvalue())):
                result=await DartClient().document('dongjin',receipt,'CFS')
            self.assertEqual(result['documents'][0]['notes'],1)
            with connection() as conn:
                raw=conn.execute("SELECT content FROM documents WHERE provider='OpenDART 원문'").fetchone()[0]
                self.assertEqual(len(raw),len(source))
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM notes').fetchone()[0],1)
    async def test_xml_auth_failure_is_actionable_and_redacts_provider_message(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'CI_DATA_DIR':tmp,'DART_API_KEY':'secret-test-key'}):
            init()
            async def handler(req):return httpx.Response(200,content=b'<result><status>010</status><message>secret-test-key</message></result>')
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                with self.assertRaises(DartError) as error:await DartClient(client).companies()
            self.assertIn('010',str(error.exception));self.assertNotIn('secret-test-key',str(error.exception))
    async def test_official_zip_is_parsed_with_leading_zero_stock_codes(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:archive.writestr('CORPCODE.xml','<result><list><corp_code>00123456</corp_code><corp_name>독립검색법인</corp_name><stock_code>001234</stock_code></list></result>')
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'CI_DATA_DIR':tmp,'DART_API_KEY':'test-only-key'}):
            init()
            async def handler(req):return httpx.Response(200,content=data.getvalue())
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:self.assertEqual((await DartClient(client).companies())['count'],1)
            with connection() as conn:
                row=conn.execute('SELECT * FROM companies').fetchone();self.assertEqual(row['stock_code'],'001234');self.assertEqual(row['watched'],0);self.assertEqual(row['industry'],'미확인')

if __name__=='__main__':unittest.main()
