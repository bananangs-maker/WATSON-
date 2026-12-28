"""Public data is opt-in, identity-aware, and preserves existing DART facts."""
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

def envelope(rows,total=None):
    return json.dumps({'response':{'header':{'resultCode':'00'},'body':{'items':{'item':rows},'totalCount':len(rows) if total is None else total}}}).encode()

class PublicTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.dir.name,'ALL_PROXY':'','HTTP_PROXY':'','HTTPS_PROXY':'','all_proxy':'','http_proxy':'','https_proxy':'',**{f'DATA{i}_API_KEY':'secret-value' for i in range(1,15)}})
        self.env.start();db.init()
        self.ctx=SimpleNamespace(year=2025,as_of=date(2026,12,28))
        self.company={'id':'company','name':'예시','corp_code':'00000001'}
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
