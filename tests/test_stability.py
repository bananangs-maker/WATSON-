import asyncio,io,json,os,sqlite3,tempfile,unittest,zipfile
from unittest.mock import patch,AsyncMock
from fastapi.testclient import TestClient
from ci_studio import db
from ci_studio.app import app
from ci_studio.dart import DartClient,remember

class StabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false','DART_API_KEY':'test'})
        self.env.start()
        self.client=TestClient(app);self.client.__enter__()
    def tearDown(self):
        self.client.__exit__(None,None,None);self.env.stop();self.tmp.cleanup()

    def test_watched_restore_does_not_wait_for_active_writer(self):
        with db.connection() as conn:conn.execute("UPDATE companies SET watched=1 WHERE id='dongjin'")
        # SQLite WAL permits the already-selected company's lookup while a different writer is active.
        with db.connection() as writer:
            writer.execute('BEGIN IMMEDIATE')
            writer.execute("UPDATE companies SET industry='temporary' WHERE id='enchem'")
            with patch('ci_studio.app.store.company',wraps=__import__('ci_studio.store',fromlist=['company']).company) as get:
                result=self.client.post('/api/companies/dongjin/restore',json={})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['company']['watched'],1)
            self.assertEqual(get.call_count,1)
        self.assertEqual(self.client.get('/healthz').status_code,200)

    def test_busy_error_is_retryable_503_and_keeps_generation_header(self):
        with patch('ci_studio.app.store.company',side_effect=sqlite3.OperationalError('database is locked')):
            response=self.client.post('/api/companies/dongjin/restore',json={})
        self.assertEqual(response.status_code,503)
        self.assertEqual(response.json()['code'],'database_busy')
        self.assertEqual(response.headers['Retry-After'],'2')
        self.assertIn('X-ARGUS-Generation',response.headers)

    def test_interrupted_jobs_preserve_results_and_do_not_stay_running(self):
        with db.connection() as c:
            c.execute("INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)",(db.now(),'test','running',json.dumps({'results':[{'year':2025,'status':'collected'}]})))
        db.recover_interrupted_jobs()
        job=self.client.get('/api/jobs/1').json()
        self.assertEqual(job['status'],'interrupted')
        self.assertEqual(job['detail']['results'][0]['year'],2025)

    def test_catalog_batches_and_correct_identity(self):
        rows=''.join(f'<list><corp_code>{i:08d}</corp_code><corp_name>테스트{i}</corp_name><stock_code></stock_code></list>' for i in range(2000,2601))
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as z:z.writestr('CORPCODE.xml','<result>'+rows+'</result>')
        self.assertEqual(DartClient.store_companies(data.getvalue())['count'],601)
        self.assertEqual(self.client.get('/api/companies/search',params={'q':'00002599'}).json()['results'][0]['name'],'테스트2599')

    def test_catalog_single_flight(self):
        async def scenario():
            async def populate():
                await asyncio.sleep(.01)
                remember('dart_catalog_synced_at',db.now())
                return {'count':1}
            with patch('ci_studio.dart.CATALOG_GATE',asyncio.Lock()),patch.object(DartClient,'companies',side_effect=populate) as loader:
                results=await asyncio.gather(DartClient().ensure_catalog(),DartClient().ensure_catalog(refresh_stale=True))
                self.assertEqual(loader.await_count,1)
                self.assertTrue(any(r.get('reused') for r in results))
        asyncio.run(scenario())
