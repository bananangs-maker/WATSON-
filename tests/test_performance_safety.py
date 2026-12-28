"""Equivalence and resource safety for conservative performance changes."""
import asyncio
import json
import os
import tempfile
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from datetime import date
from unittest.mock import patch, AsyncMock

import httpx
from lxml import html

from ci_studio import db, store, debt_intelligence, production, filing_analysis, dart
from ci_studio.v2_routes import PreparationLanes
from ci_studio.dart import DartClient, DartError
from ci_studio.models import BundleIn
from ci_studio.parsing import expand_table


class SavedReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name})
        self.env.start();db.init()
        with db.connection() as conn:
            conn.executemany('INSERT INTO companies(id,name,demo) VALUES(?,?,?)',[('a','A',0),('b','B',0),('d','D',1)])

    def tearDown(self):
        self.env.stop();self.tmp.cleanup()

    def save(self,receipt,day,*,scope='CFS',source='기업 공시',company='a',demo=False,
             provider='OpenDART',ref='2025-12-31',state='확인',value=1,content='body',revision_of=None):
        return store.save_bundle(BundleIn(document={
            'company_id':company,'provider':provider,'title':receipt,'external_id':receipt,
            'source_type':source,'reference_date':ref,'published_at':day,'scope':scope,
            'content':content,'revision_of':revision_of},
            facts=[{'metric':'revenue','fiscal_year':2025,'quarter':4,'basis':'ytd','scope':scope,
                    'value':value if state!='미확인' else None,'state':state,'method':'test','locator':'cell'}],
            records=[{'category':'profile','record_key':'subject','payload':{'value':value}}],
            parse_notes=False),demo=demo)['document_id']

    def test_join_filters_and_revision_match(self):
        first=self.save('first','2026-03-01',value=1)
        latest=self.save('revision','2026-04-01',value=2,revision_of=first)
        self.save('future','2026-06-01',value=3)
        self.save('news','2026-04-03',source='언론 보도',value=4)
        self.save('user','2026-04-04',source='사용자 입력',value=5)
        self.save('guess','2026-04-05',state='추정',value=6)
        self.save('ofs','2026-04-06',scope='OFS',value=7)
        self.save('other','2026-04-06',company='b',value=8)
        self.save('demo','2026-04-06',company='d',demo=True,value=9)
        self.assertEqual([x['value'] for x in store.facts('a','2026-03-20',strict=True)],[1])
        self.assertEqual([x['value'] for x in store.facts('a','2026-04-10',strict=True)],[1,2])
        self.assertEqual([x['value'] for x in store.facts('a','2026-04-10',exclude_news=False)],[1,2,4,5,6])
        self.assertEqual([x['value'] for x in store.facts('a','2026-04-10',scope='OFS',strict=True)],[7])
        self.assertEqual(store.facts('d','2026-04-10'),[])
        self.assertEqual(store.facts('d','2026-04-10',demo=True)[0]['value'],9)
        self.assertEqual(store.records('a','2026-04-01',scope='CFS')[0]['document_id'],latest)
        self.assertEqual(store.records('a','2026-04-10',scope='OFS')[0]['payload']['value'],7)

    def test_production_reads_only_selected_revision(self):
        first=self.save('111:business:'+production.SECTION,'2026-03-01',provider='DART 사업보고서',content='old')
        latest=self.save('222:business:'+production.SECTION,'2026-04-01',provider='DART 사업보고서',content='current')
        self.save('333:business:'+production.SECTION,'2026-05-01',provider='DART 사업보고서',content='future')
        self.save('444:business:'+production.SECTION,'2025-01-01',provider='DART 사업보고서',ref='2024-12-31',content='outside')
        self.save('555:business:'+production.SECTION,'2026-03-20',provider='DART 사업보고서',scope='OFS',content='other scope')
        with patch.object(production,'read_source',return_value=[]) as reader:
            before=production.series('a',date(2026,3,15),2025,4,'annual','CFS',2025)
            after=production.series('a',date(2026,4,15),2025,4,'annual','CFS',2025)
        self.assertEqual([call.args[0]['id'] for call in reader.call_args_list],[first,latest])
        self.assertEqual([call.args[0]['content'] for call in reader.call_args_list],['old','current'])
        self.assertTrue(before['points'][0]['collected']);self.assertTrue(after['points'][0]['collected'])

    def test_debt_metadata_only_and_provider_filter(self):
        inv=self.save('inv','2026-03-01',provider=debt_intelligence.INVENTORY,scope='OFS',content='inventory')
        term=self.save('term','2026-04-01',provider=debt_intelligence.TERMS,scope='OFS',content='terms')
        self.save('future','2026-06-01',provider=debt_intelligence.NOTICE,scope='OFS',content='future')
        meta=list(debt_intelligence.stored('a',date(2026,4,15),include_content=False))
        self.assertEqual([x['id'] for x in meta],[inv,term])
        self.assertTrue(all('content' not in x for x in meta))
        rows=list(debt_intelligence.stored('a',date(2026,4,15),provider=debt_intelligence.INVENTORY))
        self.assertEqual([(x['id'],x['content']) for x in rows],[(inv,'inventory')])

    def test_expanded_table_guard_preserves_normal_spans(self):
        table=html.fromstring('<table><tr><td rowspan="2">A</td><td colspan="2">B</td></tr><tr><td>C</td><td>D</td></tr></table>')
        self.assertEqual(expand_table(table)[0],[['A','B','B'],['A','C','D']])
        oversized=html.fromstring('<table><tr>'+('<td rowspan="100" colspan="100">X</td>'*1000)+'</tr></table>')
        self.assertEqual(expand_table(oversized),([],[]))

    def test_parallel_analysis_reads_single_flight_and_scope_cutoff(self):
        self.save('r1','2026-03-01',value=100)
        self.save('r2','2026-04-01',value=200)
        self.save('ofs','2026-03-01',scope='OFS',value=50)
        original=filing_analysis._build_uncached
        first=threading.Barrier(2)
        calls=[]
        def delayed(*args):
            calls.append(args[-1])
            time.sleep(.04)
            return original(*args)
        def read():
            first.wait(timeout=3)
            return filing_analysis.build('a','2026-03-15',2025,start_year=2025)
        with patch.object(filing_analysis,'_build_uncached',side_effect=delayed):
            with ThreadPoolExecutor(max_workers=2) as pool:
                a,b=[f.result(timeout=10) for f in [pool.submit(read),pool.submit(read)]]
            self.assertEqual(a,b);self.assertEqual(len(calls),1)
            revision=filing_analysis.build('a','2026-04-15',2025,start_year=2025)
            separate=filing_analysis.build('a','2026-03-15',2025,scope='OFS',start_year=2025)
            self.assertEqual(len(calls),3)
            self.assertNotEqual(a['fingerprint'],revision['fingerprint'])
            self.assertNotEqual(a['fingerprint'],separate['fingerprint'])
            self.assertEqual([x['financials']['values']['revenue'] for x in (a,revision,separate)],[100,200,50])



class ConnectionScopeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'DART_API_KEY':'test-key','DART_DAILY_LIMIT':'100'})
        self.env.start();db.init()
        self.gate=patch('ci_studio.dart.GATE',asyncio.Lock());self.gate.start()

    async def asyncTearDown(self):
        self.gate.stop();self.env.stop();self.tmp.cleanup()

    async def test_lazy_two_separate_pools_cache_and_close(self):
        instances=[];requests=[]
        async def response(req):
            requests.append(req)
            if req.url.host=='opendart.fss.or.kr':return httpx.Response(200,json={'status':'000','list':[]})
            return httpx.Response(200,content=b'<html>viewer</html>')
        def make(timeout):
            client=httpx.AsyncClient(transport=httpx.MockTransport(response))
            instances.append(client)
            return client
        with patch.object(DartClient,'_transport',side_effect=make):
            async with DartClient() as client:
                self.assertEqual(len(instances),0)
                await client.request('list.json',{'page_no':'1'})
                await client.request('list.json',{'page_no':'1'})
                await client.request('list.json',{'page_no':'2'})
                await client.public_viewer('/dsaf001/main.do',{'rcpNo':'1'},100)
                await client.public_viewer('/report/viewer.do',{'rcpNo':'1'},100)
                self.assertEqual(len(instances),2)
                self.assertFalse(any(x.is_closed for x in instances))
            self.assertTrue(all(x.is_closed for x in instances))
            async with DartClient() as cached:
                await cached.request('list.json',{'page_no':'1'})
            self.assertEqual(len(instances),2)
        self.assertEqual(len(requests),4)
        self.assertTrue(all('crtfc_key' not in r.url.params for r in requests if r.url.host=='dart.fss.or.kr'))
        with db.connection() as conn:self.assertEqual(conn.execute('SELECT SUM(calls) FROM usage').fetchone()[0],2)

    async def test_viewer_limit_error_closes_owned_client(self):
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=b'123456')))
        with patch.object(DartClient,'_transport',return_value=client):
            with self.assertRaises(DartError):
                async with DartClient() as dart:
                    await dart.public_viewer('/dsaf001/main.do',{},5)
        self.assertTrue(client.is_closed)

    async def test_cancel_and_borrowed_client(self):
        started=asyncio.Event()
        async def response(req):
            started.set()
            await asyncio.sleep(60)
        owned=httpx.AsyncClient(transport=httpx.MockTransport(response))
        with patch.object(DartClient,'_transport',return_value=owned):
            async def load():
                async with DartClient() as dart:await dart.request('list.json')
            task=asyncio.create_task(load())
            await started.wait();task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        self.assertTrue(owned.is_closed)
        self.assertFalse(asyncio.get_running_loop().is_closed())
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={'status':'000','list':[]}))) as borrowed:
            async with DartClient(borrowed) as dart:await dart.request('list.json')
            self.assertFalse(borrowed.is_closed)

    async def test_cache_hit_bypasses_busy_gate_and_refresh_does_not(self):
        requests=[]
        async def response(req):
            requests.append(req)
            return httpx.Response(200,json={'status':'000','list':[{'page':'1'}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as transport:
            client=DartClient(transport)
            expected=await client.request('list.json',{'page_no':'1'})
            async with dart.GATE:
                cached=await asyncio.wait_for(client.request('list.json',{'page_no':'1'}),timeout=1)
                self.assertEqual(expected,cached)
                self.assertEqual(len(requests),1)
                client.refresh=True
                refresh=asyncio.create_task(client.request('list.json',{'page_no':'1'}))
                await asyncio.sleep(.03)
                self.assertFalse(refresh.done())
            await refresh
        self.assertEqual(len(requests),2)

    async def test_concurrent_same_cache_miss_requests_once(self):
        requests=[]
        async def response(req):
            requests.append(req)
            await asyncio.sleep(.03)
            return httpx.Response(200,json={'status':'000','list':[{'item':'a'}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as transport:
            a,b=await asyncio.gather(*(DartClient(transport).request('list.json') for _ in range(2)))
        self.assertEqual(a,b);self.assertEqual(len(requests),1)

    async def test_bounded_viewer_downloads_keep_receipts_and_gaps(self):
        with db.connection() as conn:
            conn.execute("INSERT INTO companies(id,name,demo) VALUES('a','A',0)")
        headings=('하나','둘','셋','넷','미확인')
        receipt='20260320000001'
        active=peak=0
        calls=[]
        async def response(req):
            nonlocal active,peak
            calls.append(req)
            active+=1;peak=max(peak,active)
            try:
                await asyncio.sleep(.04)
                name=req.url.params['heading']
                if name=='셋':return httpx.Response(503)
                return httpx.Response(200,content=('<html><body>'+name+'</body></html>').encode())
            finally:active-=1
        def make(timeout):
            return httpx.AsyncClient(transport=httpx.MockTransport(response))
        with patch.object(DartClient,'_transport',side_effect=make),patch.object(dart,'VIEWER_GATE',asyncio.Semaphore(2)):
            async with DartClient() as client:
                client.viewer_index[receipt]=[(h,{'heading':h}) for h in headings[:-1]]
                first=await client.business_sections('a',2025,receipt,'OFS',4,headings,True)
                self.assertEqual(first['gaps'],['셋 원문 수집 실패','미확인 원문 절 미식별'])
                self.assertEqual(peak,2)
                self.assertEqual(len(calls),4)
                second=await client.business_sections('a',2025,receipt,'OFS',4,('하나','둘','넷'),True)
                self.assertEqual(second['gaps'],[])
                self.assertEqual(set(first['document_ids']),set(second['document_ids']))
                self.assertEqual(len(calls),4)
        with db.connection() as conn:
            docs=conn.execute("SELECT * FROM documents ORDER BY id").fetchall()
        self.assertEqual([d['external_id'] for d in docs],[receipt+':business:'+h for h in ('하나','둘','넷')])
        self.assertTrue(all(d['scope']=='OFS' and d['published_at'].startswith('2026-03-20') and d['reference_date']=='2025-12-31' for d in docs))
        self.assertTrue(all('crtfc_key' not in r.url.params for r in calls))

    async def test_company_lanes_bound_and_release_cancelled_waiters(self):
        lanes=PreparationLanes()
        release=asyncio.Event();started=asyncio.Queue()
        async def collect(cid,label):
            async with lanes.hold(cid):
                await started.put(label)
                await release.wait()
        first=asyncio.create_task(collect('a','a1'))
        self.assertEqual(await asyncio.wait_for(started.get(),1),'a1')
        duplicate=asyncio.create_task(collect('a','a2'))
        second=asyncio.create_task(collect('b','b1'))
        self.assertEqual(await asyncio.wait_for(started.get(),1),'b1')
        third=asyncio.create_task(collect('c','c1'))
        await asyncio.sleep(.03)
        self.assertTrue(started.empty())
        duplicate.cancel()
        with self.assertRaises(asyncio.CancelledError):await duplicate
        self.assertEqual(lanes.entries['a'][1],1)
        release.set()
        await asyncio.gather(first,second,third)
        self.assertEqual(await asyncio.wait_for(started.get(),1),'c1')
        self.assertEqual(lanes.entries,{})



if __name__=='__main__':unittest.main()
