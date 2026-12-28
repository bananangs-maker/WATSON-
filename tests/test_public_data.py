"""Public data is identity-aware, and preserves existing DART facts."""
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock,patch
from datetime import date
from types import SimpleNamespace
import httpx
from ci_studio import db,public_data as p
from fastapi.testclient import TestClient
from ci_studio.app import app

def envelope(rows,total=None):
    return json.dumps({'response':{'header':{'resultCode':'00'},'body':{'items':{'item':rows},'totalCount':len(rows) if total is None else total}}}).encode()

class PublicTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.dir.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false','ALL_PROXY':'','HTTP_PROXY':'','HTTPS_PROXY':'','all_proxy':'','http_proxy':'','https_proxy':'',**{f'DATA{i}_API_KEY':'secret-value' for i in range(1,15)}})
        self.env.start();db.init()
        self.ctx=SimpleNamespace(company_id='company',year=2025,as_of=date(2026,12,28))
        self.company={'id':'company','name':'예시','corp_code':'00000001'}
        with db.connection() as conn:conn.execute("INSERT INTO companies(id,name,corp_code,demo) VALUES('company','예시','00000001',0)")
    def tearDown(self):
        self.env.stop();self.dir.cleanup()
    def test_config_only_and_correct_registry(self):
        self.assertEqual(len(p.statuses()),14)
        self.assertNotIn('secret-value',json.dumps(p.statuses()))
        self.assertTrue(all(r['configured'] for r in p.statuses()))
    def test_xml_json_and_error(self):
        self.assertEqual(p.parse(envelope([{'crno':'123'}]),1),([{'crno':'123'}],1))
        xml=b'<response><header><resultCode>00</resultCode></header><body><totalCount>1</totalCount><appnGroupAffi><jurirno>123</jurirno></appnGroupAffi></body></response>'
        self.assertEqual(p.parse(xml,6),([{'jurirno':'123'}],1))
        with self.assertRaises(p.PublicError):p.parse(b'<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>',1)
        with self.assertRaises(p.PublicError):p.parse(b'<!DOCTYPE response [<!ENTITY a SYSTEM "file:///etc/passwd">]><response>&a;</response>',1)
    def test_request_fixed_host_no_sensitive_errors(self):
        async def run():
            async def handler(req):
                self.assertEqual(req.url.host,'apis.data.go.kr')
                self.assertEqual(req.url.params['ServiceKey'],'secret-value')
                return httpx.Response(403,text='secret-value')
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                with self.assertRaises(p.PublicError) as cm:await p.request(1,{},c)
                self.assertNotIn('secret-value',str(cm.exception))
        asyncio.run(run())
    def test_finance_only_exact_and_preserves_on_error(self):
        cr='1234567890123'
        with patch.object(p,'identity',AsyncMock(return_value=({'crno':cr,'biz':'1234567890'},'예시'))),patch.object(p,'pages',AsyncMock(return_value=([{'crno':cr,'bizYear':'2025','enpSaleAmt':'12'},{'crno':'9999999999999','bizYear':'2025','enpSaleAmt':'999'}],True))):
            r=asyncio.run(p.collect(self.ctx,self.company,'finance'))
        self.assertEqual(r['collected'],1)
        row=p.snapshot('company',2,2025)
        self.assertEqual(row['rows'][0]['매출액 (원문 단위)'],'12')
        with patch.object(p,'identity',AsyncMock(return_value=({'crno':cr},'예시'))),patch.object(p,'pages',AsyncMock(side_effect=p.PublicError('timeout'))):
            r=asyncio.run(p.collect(self.ctx,self.company,'finance'))
        latest=p.snapshot('company',2,2025)
        self.assertEqual(latest['rows'],row['rows']);self.assertEqual(latest['last_error'],'timeout')
        with db.connection() as c:self.assertEqual(c.execute('select count(*) from facts').fetchone()[0],0)
    def test_name_only_candidates_and_paging_limit(self):
        with patch.object(p,'identity',AsyncMock(return_value=({},''))),patch.object(p,'pages',AsyncMock(return_value=([{'cmpnyNm':'(주)예시','fctryManageNo':'123'},{'cmpnyNm':'예시테크','fctryManageNo':'456'}],True))):
            asyncio.run(p.collect(self.ctx,self.company,'factories'))
        snap=p.snapshot('company',12,2025);self.assertEqual(snap['status'],'candidate');self.assertEqual(len(snap['rows']),1)
        with patch.object(p,'identity',AsyncMock(return_value=({},''))),patch.object(p,'pages',AsyncMock(return_value=([{'cmpnyNm':'예시'}],False))):
            asyncio.run(p.collect(self.ctx,self.company,'factories'))
        self.assertEqual(p.snapshot('company',12,2025)['rows'],snap['rows'])
    def test_ui_read_does_not_call_external(self):
        with patch.object(p,'request',AsyncMock(side_effect=AssertionError('unexpected request'))):
            self.assertEqual(len(p.read('company','employment',2025)),2)

    def context(self,**changes):
        return {'company_id':'company','as_of':'2025-12-31','year':2025,'start_year':2021,'quarter':4,'period':'annual','scope':'CFS','demo':False,**changes}
    def test_auto_groups_only_due_configured_sources(self):
        due,errors=p.auto_plan(self.ctx,self.company,'employment');self.assertEqual(due,{13,14});self.assertEqual(errors,[])
        p.setting_set(p.snapshot_key('company',13,2025),{'status':'candidate','collected_at':db.now(),'rows':[{'가입자 수':'17'}]})
        with patch.dict(os.environ,{'DATA14_API_KEY':''}):
            self.assertEqual(p.auto_plan(self.ctx,self.company,'employment'),(set(),[]))
        pages=AsyncMock(return_value=([{'saeopjaDrno':'1234567890','sangsiInwonCnt':'23'}],True))
        with patch.object(p,'identity',AsyncMock(return_value=({'biz':'1234567890'},'예시'))),patch.object(p,'pages',pages):
            result=asyncio.run(p.collect_auto(self.ctx,self.company,'employment'))
        self.assertEqual(result['collected'],1);self.assertEqual(pages.await_count,1);self.assertEqual(pages.call_args.args[0],14)
        self.assertEqual(p.snapshot('company',13,2025)['rows'][0]['가입자 수'],'17')
        self.assertEqual(p.snapshot('company',14,2025)['rows'][0]['상시인원'],'23')
        self.assertEqual(p.auto_plan(self.ctx,self.company,'employment'),(set(),[]))
    def test_auto_routes_reuse_latest_across_financial_filters(self):
        pages=AsyncMock(return_value=([],True));request=AsyncMock(return_value=([],0))
        with patch.object(p,'identity',AsyncMock(return_value=({'crno':'1234567890123','biz':'1234567890'},'예시'))),patch.object(p,'pages',pages),patch.object(p,'request',request),TestClient(app) as client:
            for group in ('profile','factories','employment'):
                r=client.post('/api/v2/prepare/public-'+group,json=self.context());self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['status'],'running')
                calls=pages.await_count+request.await_count
                r=client.post('/api/v2/prepare/public-'+group+'?refresh=true',json=self.context(year=2024,scope='OFS'))
                self.assertEqual(r.json()['status'],'completed');self.assertEqual(calls,pages.await_count+request.await_count)
                r=client.post('/api/v2/public-data/collect/'+group,json=self.context())
                self.assertEqual(r.json()['status'],'running');self.assertGreater(pages.await_count+request.await_count,calls)
            self.assertEqual(client.post('/api/v2/prepare/public-groups',json=self.context()).status_code,422)
    def test_auto_failure_cooldown_and_shared_latest_operation(self):
        with patch.object(p,'identity',AsyncMock(return_value=({},''))),patch.object(p,'pages',AsyncMock(side_effect=p.PublicError('timeout'))):
            r=asyncio.run(p.collect_auto(self.ctx,self.company,'factories'));self.assertTrue(r['errors'])
        self.assertEqual(p.auto_plan(self.ctx,self.company,'factories')[0],set())
        with TestClient(app) as client:
            self.assertEqual(client.post('/api/v2/prepare/public-factories',json=self.context()).json()['status'],'failed')
            with db.connection() as conn:jid=conn.execute("INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)",(db.now(),p.operation_key(self.ctx,'factories'),'running','{}')).lastrowid
            for path in ('/api/v2/prepare/public-factories','/api/v2/public-data/collect/factories'):
                r=client.post(path,json=self.context(year=2024));self.assertEqual(r.json()['job_id'],jid)
    def test_auto_timeout_records_failure(self):
        async def slow(*args,**kwargs):await asyncio.sleep(1)
        with patch.object(p,'collect',slow),patch.object(p,'AUTO_TIMEOUT',0.01):
            result=asyncio.run(p.collect_auto(self.ctx,self.company,'factories'))
        self.assertTrue(result['errors']);self.assertEqual(p.auto_plan(self.ctx,self.company,'factories')[0],set())

    def test_finance_auto_respects_year_and_does_not_modify_dart_facts(self):
        async def pages(n,params,*args,**kwargs):
            self.assertEqual(n,2)
            return [{'crno':'1234567890123','bizYear':str(params['bizYear']),'enpSaleAmt':'100'}],True
        mock=AsyncMock(side_effect=pages)
        with patch.object(p,'identity',AsyncMock(return_value=({'crno':'1234567890123'},'예시'))),patch.object(p,'pages',mock),TestClient(app) as client:
            for year in (2025,2024,2025):
                r=client.post('/api/v2/prepare/public-finance',json=self.context(year=year));self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(mock.await_count,2)
            self.assertEqual(p.snapshot('company',2,2024)['reference'],'2024 사업연도 · 기관 원문 재무제표 구분')
            with db.connection() as conn:self.assertEqual(conn.execute("SELECT count(*) FROM facts WHERE company_id='company'").fetchone()[0],0)
