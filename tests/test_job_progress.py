import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from ci_studio import db, job_progress
from ci_studio.app import get_job
from ci_studio.v2_routes import job_run


class JobProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_poll_reads_real_activity_without_persisting_it(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'CI_DATA_DIR': temp}):
            db.init()
            with db.connection() as conn:
                jid = conn.execute('INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)',
                    (db.now(), 'fixture', 'running', '{}')).lastrowid
            started, release = asyncio.Event(), asyncio.Event()

            async def work():
                await asyncio.to_thread(job_progress.step, 'financial', '보관 공시 확인 중', period='2025년')
                job_progress.step('market', '공식 시세 조회 중', period='2025-12-31')
                started.set()
                await release.wait()
                return {'collected': 1, 'errors': []}

            task = asyncio.create_task(job_run(jid, work))
            await asyncio.wait_for(started.wait(), 1)
            try:
                result = get_job(jid)
                self.assertEqual(result['status'], 'running')
                self.assertEqual(result['detail'], {})
                self.assertEqual([r['track'] for r in result['progress']], ['financial', 'market'])
                self.assertEqual(result['progress'][0]['period'], '2025년')
                with db.connection() as conn:
                    self.assertEqual(json.loads(conn.execute('SELECT detail FROM jobs WHERE id=?',(jid,)).fetchone()[0]), {})
            finally:
                release.set()
                await task
            self.assertEqual(get_job(jid)['status'], 'completed')
            self.assertNotIn('progress',get_job(jid))
            self.assertEqual(job_progress.snapshot(jid), [])

    async def test_parallel_jobs_and_late_worker_cannot_publish_to_other_job(self):
        proceed = asyncio.Event()
        async def late():
            await proceed.wait()
            job_progress.step('business', '늦은 이전 작업')
        with job_progress.track(120):
            job_progress.step('business','공시 확인')
            old_worker = asyncio.create_task(late())
            with job_progress.track(121):
                job_progress.step('debt','채무 확인')
                self.assertEqual(job_progress.snapshot(120)[0]['label'],'공시 확인')
                self.assertEqual(job_progress.snapshot(121)[0]['label'],'채무 확인')
            self.assertEqual(job_progress.snapshot(121), [])
        with job_progress.track(120):
            job_progress.step('business','새 작업')
            proceed.set()
            await old_worker
            self.assertEqual(job_progress.snapshot(120)[0]['label'],'새 작업')
        self.assertEqual(job_progress.snapshot(120), [])

    async def test_cancelled_job_releases_activity(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'CI_DATA_DIR': temp}):
            db.init()
            with db.connection() as conn:
                jid = conn.execute('INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)',
                    (db.now(), 'fixture', 'running', '{}')).lastrowid
            started=asyncio.Event()
            async def work():
                job_progress.step('business','공시 원문 확인 중')
                started.set()
                await asyncio.Event().wait()
            task=asyncio.create_task(job_run(jid,work))
            await asyncio.wait_for(started.wait(),1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(job_progress.snapshot(jid),[])
            self.assertEqual(get_job(jid)['status'],'interrupted')
            self.assertNotIn('progress',get_job(jid))
