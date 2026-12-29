"""Concurrent source retrieval and indexed lookup regressions."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from ci_studio import db, external_data as ext


class ExternalConcurrency(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'KRX_API_KEY':'fixture','CI_EXTERNAL_DAILY_LIMIT':'100'})
        self.env.start();db.init()

    async def asyncTearDown(self):
        self.env.stop();self.tmp.cleanup()

    async def test_same_request_shares_successful_cache_only(self):
        seen=[]
        async def response(r):
            seen.append(dict(r.url.params));await asyncio.sleep(.035)
            return httpx.Response(200,json={'OutBlock_1':[{'BAS_DD':r.url.params['basDd']}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            first=await asyncio.gather(*[ext.get('KRX',ext.MARKETS['KOSPI'],{'basDd':'20251230'},client=client) for _ in range(8)])
            self.assertEqual(len(seen),1)
            self.assertTrue(all(x==first[0] for x in first))
            first[0]['OutBlock_1'][0]['BAS_DD']='changed'
            self.assertEqual(first[1]['OutBlock_1'][0]['BAS_DD'],'20251230')
            await ext.get('KRX',ext.MARKETS['KOSPI'],{'basDd':'20251229'},client=client)
            await ext.get('KRX',ext.MARKETS['KOSDAQ'],{'basDd':'20251230'},client=client)
            self.assertEqual(len(seen),3)
        self.assertEqual(db.setting('v2_usage_KRX_'+str(date.today())),3)
        self.assertFalse(ext._REQUESTS);self.assertFalse(ext._GATES)

    async def test_failed_leader_is_not_cached_and_waiter_retries(self):
        calls=0;started=asyncio.Event()
        async def response(r):
            nonlocal calls
            calls+=1;started.set();await asyncio.sleep(.02)
            if calls==1:return httpx.Response(503)
            return httpx.Response(200,json={'OutBlock_1':[]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            leader=asyncio.create_task(ext.get('KRX',ext.MARKETS['KOSPI'],{'basDd':'20251230'},client=client))
            await started.wait()
            follower=asyncio.create_task(ext.get('KRX',ext.MARKETS['KOSPI'],{'basDd':'20251230'},client=client))
            with self.assertRaises(ext.SourceError):await leader
            self.assertEqual(await follower,{'OutBlock_1':[]})
            self.assertEqual(calls,2)

    async def test_independent_requests_respect_global_bound_and_quota(self):
        active=peak=0
        async def response(r):
            nonlocal active,peak
            active+=1;peak=max(peak,active);await asyncio.sleep(.025);active-=1
            return httpx.Response(200,json={'OutBlock_1':[]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            with patch.dict(os.environ,{'CI_EXTERNAL_DAILY_LIMIT':'5'}):
                results=await asyncio.gather(*[ext.get('KRX',ext.MARKETS['KOSPI'],{'basDd':f'202512{i:02}'},client=client) for i in range(1,9)],return_exceptions=True)
        self.assertLessEqual(peak,3);self.assertGreaterEqual(peak,2)
        self.assertEqual(sum(isinstance(x,ext.SourceError) and x.code=='limit' for x in results),3)
        self.assertEqual(db.setting('v2_usage_KRX_'+str(date.today())),5)
        self.assertFalse(ext._REQUESTS);self.assertFalse(ext._GATES)

    async def test_waiting_request_cancel_keeps_leader(self):
        started=asyncio.Event();release=asyncio.Event();calls=0
        async def response(r):
            nonlocal calls
            calls+=1;started.set();await release.wait()
            return httpx.Response(200,json={'OutBlock_1':[]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            async def run():return await ext.get('KRX',ext.MARKETS['KOSPI'],{'basDd':'20251230'},client=client)
            leader=asyncio.create_task(run());await started.wait()
            waiter=asyncio.create_task(run());await asyncio.sleep(.01)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):await waiter
            release.set();self.assertEqual(await leader,{'OutBlock_1':[]})
            self.assertEqual(calls,1)
        self.assertFalse(ext._REQUESTS);self.assertFalse(ext._GATES)


class IndexedLookup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name})
        self.env.start();db.init()

    def tearDown(self):
        self.env.stop();self.tmp.cleanup()

    def test_indexes_are_backward_compatible_and_used(self):
        # Re-running initialization must be safe for existing stores.
        db.init()
        with db.connection() as conn:
            cases=[
                ("SELECT * FROM notes WHERE document_id=? AND scope=? ORDER BY id",(1,'CFS'),'note_document_scope'),
                ("SELECT id,status FROM jobs WHERE operation=? ORDER BY id DESC LIMIT 1",('fixture',),'job_operation_latest'),
                ("SELECT * FROM note_datasets WHERE document_id=?",(1,),'note_dataset_document'),
                ("SELECT key FROM cache WHERE expires_at<?",(time.time(),),'cache_expiry')]
            for sql,args,index in cases:
                plan=conn.execute('EXPLAIN QUERY PLAN '+sql,args)
                self.assertTrue(any(index in row[3] for row in plan),index)

    def test_period_error_updates_merge_instead_of_replacing_other_periods(self):
        days=['2024-12-31','2025-12-31','2026-09-30']
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda d:ext.remember_market_error('a',d,'temporary'),days))
        self.assertEqual(db.setting('v2_market_errors:a'),dict.fromkeys(days,'temporary'))
        ext.remember_market_quote('a',days[1],{'date':'2025-12-30','market_cap':10})
        ext.remember_market_error('a',days[1],'stale failure')
        self.assertEqual(db.setting('v2_market_errors:a'),{days[0]:'temporary',days[2]:'temporary'})
