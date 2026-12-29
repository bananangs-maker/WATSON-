"""Regression guards for complete-window and deterministic document reuse."""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ci_studio import db, debt_intelligence as di
from ci_studio.app import get_job
from ci_studio.dart import DartClient, DartError
from test_debt_intelligence import INVENTORY, OLD, NEW


def filing(day,code='00000001',serial=1):
    return {'corp_code':code,'rcept_no':day+f'{serial:06d}','rcept_dt':day,'report_nm':'공시'}


class WindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_window_and_mutation_isolation(self):
        client=DartClient()
        data=[filing('20261231'),filing('20260630'),filing('20260101')]
        async def response(endpoint,params):
            rows=[dict(f) for f in data if f['corp_code']==params['corp_code'] and params['bgn_de']<=f['rcept_dt']<=params['end_de']]
            return {'status':'000','total_page':1,'total_count':len(rows),'list':rows}
        with patch.object(client,'request',side_effect=response) as request:
            async with client:
                broad=await client.disclosures('00000001','20260101','20261231')
                broad[1]['report_nm']='changed'
                narrow=await client.disclosures('00000001','20260630','20260630')
                self.assertEqual(narrow,[filing('20260630')])
                narrow[0]['report_nm']='changed again'
                self.assertEqual(await client.disclosures('00000001','20260630','20261231'),data[:2])
                self.assertEqual(await client.disclosures('00000001','20260101','20260101'),data[2:])
                self.assertEqual(request.await_count,1)
                await client.disclosures('00000002','20260630','20260630')
                await client.disclosures('00000001','20260630','20260630','A001')
                await client.disclosures('00000001','20251231','20260630')
                self.assertEqual(request.await_count,4)
                client.refresh=True
                await client.disclosures('00000001','20260630','20260630')
                client.refresh=False
                await client.disclosures('00000001','20260630','20260630')
                self.assertEqual(request.await_count,6)
            async with client:
                await client.disclosures('00000001','20260630','20260630')
                self.assertEqual(request.await_count,7)

    async def test_multi_page_and_incomplete_fetch(self):
        client=DartClient()
        rows=[filing('20261201',serial=n) for n in range(101)]
        first={'status':'000','total_page':2,'total_count':101,'list':rows[:100]}
        end={'status':'000','total_page':2,'total_count':101,'list':rows[100:]}
        async with client:
            with patch.object(client,'request',side_effect=[first,DartError('network'),first,end]) as req:
                with self.assertRaises(DartError):await client.disclosures('00000001','20260101','20261231')
                self.assertEqual(await client.disclosures('00000001','20260101','20261231'),rows)
                self.assertEqual(await client.disclosures('00000001','20261201','20261201'),rows)
                self.assertEqual(req.await_count,4)

    async def test_invalid_or_inconsistent_window_never_reused(self):
        for rows,count in [([filing('20260230')],1),([filing('20261201')],2),
                           ([filing('20261201','00000002')],1),([filing('20261201')]*2,2)]:
            client=DartClient()
            async with client:
                with patch.object(client,'request',AsyncMock(return_value={'status':'000','total_page':1,'total_count':count,'list':rows})) as req:
                    await client.disclosures('00000001','20260101','20261231')
                    await client.disclosures('00000001','20261201','20261201')
                    self.assertEqual(req.await_count,2)

    async def test_empty_complete_window(self):
        client=DartClient()
        async with client:
            with patch.object(client,'request',AsyncMock(return_value={'status':'013','list':[]})) as req:
                self.assertEqual(await client.disclosures('00000001','20260101','20261231'),[])
                self.assertEqual(await client.disclosures('00000001','20261201','20261201'),[])
                self.assertEqual(req.await_count,1)


class ParsedTests(unittest.TestCase):
    def setUp(self):
        with di._PARSED_LOCK:
            di._PARSED.clear();di._parsed_bytes=0

    def test_exact_content_and_contract_revision(self):
        name='주요사항보고서(전환사채권발행결정)'
        baseline=di.terms_from(OLD,'CB')
        corrected=di.terms_from(NEW,'CB')
        with patch.object(di,'terms_from',wraps=di.terms_from) as parser:
            # Use title as interpreted by the current official parser.
            a=di.parse_body(di.TERMS,name,OLD)
            self.assertEqual(a,baseline)
            a['contract_fields']['purpose']='poisoned'
            self.assertEqual(di.parse_body(di.TERMS,name,OLD),baseline)
            self.assertEqual(di.parse_body(di.TERMS,name,NEW),corrected)
            self.assertEqual(di.parse_body(di.TERMS,name,OLD),baseline)
            self.assertEqual(parser.call_count,2)

    def test_inventory_reuse_and_unknown_is_not_zero(self):
        with patch.object(di,'inventory_rows',wraps=di.inventory_rows) as parser:
            expected=di.inventory_rows(INVENTORY)
            a=di.parse_body(di.INVENTORY,'title1',INVENTORY)
            a[0]['balance']=0
            self.assertEqual(di.parse_body(di.INVENTORY,'title2',INVENTORY),expected)
            self.assertEqual(di.parse_body(di.INVENTORY,'title2',INVENTORY.replace('단위 : 원, 주','')),[])
            self.assertEqual(parser.call_count,3)

    def test_cache_is_bounded(self):
        with patch.object(di,'_PARSED_MAX_ENTRIES',2):
            for n in range(5):di.parse_body(di.INVENTORY,'x',f'<p>{n}</p>')
        self.assertEqual(len(di._PARSED),2)
        self.assertEqual(di._parsed_bytes,sum(map(len,di._PARSED.values())))


class DeferredTests(unittest.IsolatedAsyncioTestCase):
    async def test_completion_recovers_on_poll_and_preserves_identity(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{'CI_DATA_DIR':temp}):
            db.init()
            with db.connection() as conn:
                jid=conn.execute('INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)',
                    (db.now(),'fixture','running',json.dumps({'request_id':'req','results':[{'year':2025}]}))).lastrowid
            with patch.object(db,'finish_job',side_effect=sqlite3.OperationalError('database is locked')) as writer:
                self.assertFalse(await db.finish_job_reliably(jid,'partial',{'errors':['external gap']}))
                self.assertEqual(writer.call_count,3)
                self.assertEqual(get_job(jid)['status'],'running')
            recovered=get_job(jid)
            self.assertEqual(recovered['status'],'partial')
            self.assertEqual(recovered['detail'],{'request_id':'req','results':[{'year':2025}],'errors':['external gap']})
            self.assertTrue(recovered['finished_at'])
            self.assertIsNone(db.retry_pending_finish(jid))
            self.assertFalse(db.finish_job(jid,'failed',{}))
            self.assertEqual(get_job(jid),recovered)

    async def test_other_database_error_is_not_hidden(self):
        with patch.object(db,'finish_job',side_effect=sqlite3.OperationalError('disk I/O error')):
            with self.assertRaises(sqlite3.OperationalError):
                await db.finish_job_reliably(123,'completed',{})
