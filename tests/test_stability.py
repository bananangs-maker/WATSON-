import asyncio,io,json,os,sqlite3,tempfile,unittest,zipfile,threading
from unittest.mock import patch,AsyncMock
from fastapi.testclient import TestClient
from fastapi import BackgroundTasks,HTTPException
from ci_studio import db
from ci_studio.app import app, CollectRequest, start_collect, collect_range, collect_job
from ci_studio.v2_routes import job_run, PREPARE_LANES
from ci_studio import dart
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

    def test_manual_request_id_reconnects_running_and_terminal_job(self):
        payload=CollectRequest(company_id='dongjin',start_year=2024,end_year=2025,scope='OFS',as_of='2026-12-28',request_id='request-12345678')
        first_tasks,second_tasks=BackgroundTasks(),BackgroundTasks()
        first=start_collect(payload,first_tasks)
        again=start_collect(payload,second_tasks)
        self.assertEqual(first,again)
        self.assertEqual(len(first_tasks.tasks),1)
        self.assertEqual(len(second_tasks.tasks),0)
        for changed in (payload.model_copy(update={'scope':'CFS'}),payload.model_copy(update={'request_id':'another-12345678'})):
            with self.assertRaises(HTTPException) as exc:start_collect(changed,BackgroundTasks())
            self.assertEqual(exc.exception.status_code,409)
        db.update_job_detail(first['job_id'],{'current_year':2025,'results':[{'year':2024,'status':'collected'}]})
        db.finish_job(first['job_id'],'completed',{'results':[{'year':2025,'status':'collected'}]})
        terminal=start_collect(payload,BackgroundTasks())
        self.assertEqual(terminal['job_id'],first['job_id'])
        self.assertEqual(terminal['status'],'completed')
        record=self.client.get('/api/jobs/'+str(first['job_id'])).json()
        self.assertEqual(record['detail']['request_id'],payload.request_id)
        self.assertEqual(record['detail']['results'][0]['year'],2025)
        self.assertFalse(db.finish_job(first['job_id'],'failed',{'reason':'late'}))
        self.assertEqual(self.client.get('/api/jobs/'+str(first['job_id'])).json()['status'],'completed')

    def test_idempotency_through_http_response_loss(self):
        body={'company_id':'dongjin','start_year':2024,'end_year':2024,'scope':'CFS','as_of':'2026-12-28','request_id':'simulated-response-loss'}
        result={'status':'completed','results':[{'year':2024,'status':'reused'}]}
        with patch('ci_studio.app.collect_range',AsyncMock(return_value=result)) as collect:
            a=self.client.post('/api/dart/collect/start',json=body).json()
            b=self.client.post('/api/dart/collect/start',json=body).json()
        self.assertEqual(a['job_id'],b['job_id'])
        self.assertEqual(b['status'],'completed')
        self.assertEqual(collect.await_count,1)


class CancellationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name})
        self.env.start();db.init()

    async def asyncTearDown(self):
        self.env.stop();self.tmp.cleanup()

    def insert_job(self):
        with db.connection() as conn:
            return conn.execute("INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)",
                 (db.now(),'test','running',json.dumps({'request_id':'safe-request','results':[{'year':2024}]}))).lastrowid

    def read_job(self,jid):
        with db.connection() as conn:return dict(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())

    async def test_transient_finalization_lock_retries_and_preserves_progress(self):
        jid=self.insert_job();original=db.finish_job
        with patch.object(db,'finish_job',side_effect=[sqlite3.OperationalError('database is locked'),True]) as writer:
            self.assertTrue(await db.finish_job_reliably(jid,'completed',{}))
            self.assertEqual(writer.call_count,2)
        await db.finish_job_reliably(jid,'interrupted',{'reason':'cancelled'})
        row=self.read_job(jid);self.assertEqual(row['status'],'interrupted')
        self.assertEqual(json.loads(row['detail'])['results'],[{'year':2024}])

    async def test_cancelled_auto_and_manual_jobs_are_terminal(self):
        started=asyncio.Event()
        async def work(*args):started.set();await asyncio.Event().wait()
        jid=self.insert_job()
        task=asyncio.create_task(job_run(jid,work));await started.wait();task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertEqual(self.read_job(jid)['status'],'interrupted')
        started.clear();jid=self.insert_job()
        with patch('ci_studio.app.collect_range',side_effect=work):
            task=asyncio.create_task(collect_job(jid,object()));await started.wait();task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        row=self.read_job(jid);self.assertEqual(row['status'],'interrupted')
        self.assertEqual(json.loads(row['detail'])['results'],[{'year':2024}])

    async def test_manual_and_automatic_collection_share_company_lane(self):
        payload=CollectRequest(company_id='a',start_year=2025,end_year=2025)
        called=asyncio.Event()
        async def collect(*args):called.set();return {'status':'completed','results':[]}
        with patch('ci_studio.app._collect_range',side_effect=collect):
            async with PREPARE_LANES.hold('a'):
                task=asyncio.create_task(collect_range(payload))
                await asyncio.sleep(.03)
                self.assertFalse(called.is_set())
                async with PREPARE_LANES.hold('b'):pass
            self.assertEqual((await asyncio.wait_for(task,1))['status'],'completed')
            self.assertTrue(called.is_set())

    async def test_cancelled_save_holds_gate_until_real_write_settles(self):
        entered=threading.Event();release=threading.Event();second=threading.Event()
        def write(bundle):
            if bundle=='first':
                entered.set()
                if not release.wait(3):raise RuntimeError('test deadline')
            else:second.set()
            return {'document_id':1}
        with patch.object(dart,'save_bundle',side_effect=write),patch.object(dart,'DOCUMENT_GATE',asyncio.Lock()):
            one=asyncio.create_task(dart.save_document('first'))
            self.assertTrue(await asyncio.to_thread(entered.wait,1))
            one.cancel();two=asyncio.create_task(dart.save_document('second'))
            try:
                await asyncio.sleep(.03)
                self.assertFalse(second.is_set());self.assertFalse(one.done())
            finally:release.set()
            with self.assertRaises(asyncio.CancelledError):await one
            await asyncio.wait_for(two,1)
            self.assertTrue(second.is_set())
