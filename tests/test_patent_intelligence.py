import asyncio, os, tempfile, unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
from ci_studio import db, patent_intelligence as p, public_data
from ci_studio.app import app

def item(n='1020230000001', applicant='주식회사 예시', title='폐용제 회수 및 정제',filed='20230101',published='20240901',registered='20250101',status='등록'):
    return f'<item><applicationNumber>{n}</applicationNumber><applicantName>{applicant}</applicantName><inventionTitle>{title}</inventionTitle><applicationDate>{filed}</applicationDate><openDate>{published}</openDate><registerDate>{registered}</registerDate><registerStatus>{status}</registerStatus><astrtCont>고순도 용제 회수</astrtCont><ipcNumber>B01D 3/00|C07C 7/00</ipcNumber></item>'
def xml(items,total):
    return f'<response><header><successYN>Y</successYN><resultCode>00</resultCode></header><body><items>{items}</items></body><count><totalCount>{total}</totalCount></count></response>'.encode()

class PatentTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.dir.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false','KIPRIS_API_KEY':'secret-value','ALL_PROXY':'','HTTP_PROXY':'','HTTPS_PROXY':'','all_proxy':'','http_proxy':'','https_proxy':''})
        self.env.start();db.init()
        self.c={'id':'a','name':'예시','corp_code':'00000001'}
        self.ctx=SimpleNamespace(year=2025,start_year=2021,as_of=date(2026,12,28))
        with db.connection() as conn:
            conn.execute("INSERT INTO companies(id,name,corp_code,demo) VALUES('a','예시','00000001',0)")
            conn.execute("INSERT INTO companies(id,name,corp_code,demo) VALUES('b','다른 회사','00000002',0)")
    def tearDown(self):
        self.env.stop();self.dir.cleanup()
    def summary(self,asof='2026-12-28'):
        return p.summarize(self.c,2021,2025,asof,p.rule_list(),include_rows=True)
    def test_parse_official_fields_and_auth_error(self):
        rows,total=p.parse(xml(item(),1))
        self.assertEqual(total,1); self.assertEqual(rows[0]['filed'],'2023-01-01')
        self.assertEqual(rows[0]['ipc'],['B01D 3/00','C07C 7/00'])
        self.assertEqual(p.parse(xml('',0)),([],0))
        with self.assertRaises(p.PatentError):p.parse(b'<response><header><successYN>N</successYN><resultCode>10</resultCode><resultMsg>secret-value</resultMsg></header></response>')
        with self.assertRaises(p.PatentError):p.parse(b'<!DOCTYPE response [<!ENTITY x SYSTEM "file:///etc/passwd">]><response>&x;</response>')
        with self.assertRaises(p.PatentError):p.parse(xml('<item><wrong>ABC</wrong></item>',1))
    def test_exact_applicant_deduplicate_cutoff_and_multilabel(self):
        rows,_=p.parse(xml(item()+item('1020230000002','예시화학')+item('1020240000003','예시','전해액','20240101','20270101'),3))
        # Same query returns 3 results but only 2 exact-name matches, one publicly visible by cutoff.
        with patch.object(p,'request',AsyncMock(return_value=(rows,3))):
            r=asyncio.run(p.collect(self.ctx,self.c))
        self.assertEqual(r['collected'],2)
        out=self.summary()
        self.assertEqual(out['known_count'],1)
        self.assertEqual(out['categories']['용제 재생·회수'],1)
        self.assertEqual(out['categories']['정제·분리'],1)
        self.assertEqual(out['related_count'],1)
        self.assertEqual(self.summary('2024-01-01')['known_count'],0)
        self.assertEqual(self.summary('2024-12-31')['annual'][2]['registered'],0)
        with db.connection() as conn:self.assertEqual(conn.execute('select count(*) from facts').fetchone()[0],0)
    def test_partial_is_not_complete_and_failure_preserves_old_data(self):
        row=p.parse(xml(item(),1))[0][0]
        with patch.object(p,'request',AsyncMock(return_value=([row],1))):
            asyncio.run(p.collect(self.ctx,self.c))
        old=self.summary();self.assertTrue(old['complete'])
        with patch.object(p,'request',AsyncMock(side_effect=p.PatentError('응답 지연'))):
            result=asyncio.run(p.collect(self.ctx,self.c))
        self.assertTrue(result['errors']);self.assertEqual(self.summary()['known_count'],old['known_count'])
        self.assertEqual(self.summary()['last_error'],'응답 지연')
        with patch.object(p,'request',AsyncMock(return_value=([row],150))):
            r=asyncio.run(p.collect(self.ctx,self.c))
        self.assertTrue(r['errors']); self.assertTrue(self.summary()['complete'])
    def test_uncollected_is_null_alias_change_requires_refresh(self):
        self.assertIsNone(self.summary()['known_count'])
        row=p.parse(xml(item(),1))[0][0]
        with patch.object(p,'request',AsyncMock(return_value=([row],1))):asyncio.run(p.collect(self.ctx,self.c))
        p.save_aliases('a',p.AliasesIn(aliases=['예시 전 상호']))
        result=self.summary();self.assertTrue(result['aliases_changed']);self.assertFalse(result['complete'])
    def test_rules_change_reclassifies_existing_data_without_network(self):
        row=p.parse(xml(item(),1))[0][0]
        with patch.object(p,'request',AsyncMock(return_value=([row],1))):asyncio.run(p.collect(self.ctx,self.c))
        p.save_rules(p.RulesIn(rules=[{'name':'사용자 기술','keywords':['폐용제']}]))
        self.assertEqual(self.summary()['categories']['사용자 기술'],1)
        with self.assertRaises(ValueError):p.save_rules(p.RulesIn(rules=[{'name':'X','keywords':['x']}]))
    def test_read_endpoint_and_peers_do_not_call_kipris(self):
        with patch.object(p,'request',AsyncMock(side_effect=AssertionError('unexpected network'))):
            with TestClient(app) as client:
                r=client.get('/api/v2/patents/a',params={'as_of':'2025-12-31','year':2025,'start_year':2021,'peer_ids':'b'})
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(r.json()['peers'][0]['name'],'다른 회사')
                self.assertIsNone(r.json()['company']['known_count'])
                self.assertNotIn('secret-value',r.text)
                self.assertEqual(client.get('/api/v2/patents/config').status_code,200)
