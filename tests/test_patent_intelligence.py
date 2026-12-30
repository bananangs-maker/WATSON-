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
    def test_official_legal_name_is_used_when_short_name_differs(self):
        # Legal spelling came from official company metadata in this fixture,
        # not from an issuer-specific mapping rule.
        c={**self.c,'name':'SK하이닉스'}
        row=p.parse(xml(item(applicant='에스케이하이닉스 주식회사'),1))[0][0]
        async def request(client,name,*args):
            return ([row],1) if name=='에스케이하이닉스 주식회사' else ([],0)
        profile={'status':'000','corp_code':c['corp_code'],'corp_name':'에스케이하이닉스 주식회사','corp_name_eng':'SK hynix Inc.','stock_name':'SK하이닉스'}
        with patch.dict(os.environ,{'DART_API_KEY':'fixture'}),patch('ci_studio.dart.DartClient.request',AsyncMock(return_value=profile)),patch.object(p,'request',AsyncMock(side_effect=request)):
            result=asyncio.run(p.collect(self.ctx,c))
            self.assertEqual(result['collected'],1)
            out=p.summarize(c,2021,2025,'2026-12-28',p.rule_list())
            self.assertEqual(out['known_count'],1)
            self.assertEqual(out['ipc_top'][0]['code'],'B01D')

    def test_legal_name_and_short_name_with_same_key_are_distinct_queries(self):
        c={**self.c,'name':'예시전자'}
        self.assertEqual(p.applicant_key('예시전자'),p.applicant_key('예시전자 주식회사'))
        profile={'status':'000','corp_code':c['corp_code'],'corp_name':'예시전자 주식회사','corp_name_eng':'Example Electronics Co., Ltd.','stock_name':'예시전자'}
        row=p.parse(xml(item(applicant='예시전자주식회사'),1))[0][0]
        calls=[]
        async def request(client,name,*args):
            calls.append(name)
            return ([row],1) if name=='예시전자주식회사' else ([],0)
        with patch.dict(os.environ,{'DART_API_KEY':'fixture'}),patch('ci_studio.dart.DartClient.request',AsyncMock(return_value=profile)),patch.object(p,'request',AsyncMock(side_effect=request)):
            result=asyncio.run(p.collect(self.ctx,c))
        self.assertEqual(result['collected'],1)
        self.assertIn('예시전자 주식회사',calls);self.assertIn('예시전자',calls);self.assertIn('예시전자주식회사',calls)
        self.assertEqual(p.summarize(c,2021,2025,'2026-12-28',p.rule_list())['known_count'],1)

    def test_round_robin_probes_names_before_large_query_pages(self):
        p.save_aliases('a',p.AliasesIn(aliases=['예시전상호']))
        r1=p.parse(xml(item('1020230000001'),1))[0][0]
        r2=p.parse(xml(item('1020230000002','예시전상호'),1))[0][0]
        calls=[]
        async def request(client,name,lo,hi,page):
            calls.append((name,page))
            return ([r2],1) if name=='예시전상호' else ([r1],10000)
        with patch.object(p,'MAX_CALLS',2),patch.object(p,'request',AsyncMock(side_effect=request)):
            out=asyncio.run(p.collect(self.ctx,self.c))
        self.assertEqual(calls,[('예시',1),('예시전상호',1)])
        self.assertEqual(out['collected'],2)
        self.assertFalse(self.summary()['complete'])

    def test_later_api_failure_keeps_successful_partial_results_and_retries_legacy_zero(self):
        p.save_aliases('a',p.AliasesIn(aliases=['예시전상호']))
        row=p.parse(xml(item(),1))[0][0]
        async def request(client,name,*args):
            if name=='예시':return [row],1
            raise p.PatentError('KIPRIS 자체 호출 상한에 도달했습니다.')
        with patch.object(p,'request',AsyncMock(side_effect=request)):
            result=asyncio.run(p.collect(self.ctx,self.c))
        self.assertEqual(result['collected'],1);self.assertTrue(result['errors'])
        self.assertEqual(self.summary()['known_count'],1);self.assertFalse(self.summary()['complete'])
        public_data.setting_set(p.snapshot_key('a',2021,2025),{'collected_at':db.now(),'names':p.applicant_names(self.c),'rows':[],'complete':True,'parser_version':2})
        self.assertIsNone(p.auto_reuse(self.ctx,self.c));self.assertIsNone(self.summary()['known_count'])

    def test_portfolio_uses_one_ipc_per_patent_mature_periods_and_exact_joint_applicants(self):
        rows=[]
        for y,code in [(2021,'B01D'),(2022,'B01D'),(2023,'H01L'),(2024,'H01L'),(2025,'C07C')]:
            for i in range(10):
                rows.append({'application_number':f'10{y}{i:07d}','filed':f'{y}-01-01','published':f'{y}-09-01','registered':f'{y}-12-01','title':'예시 기술','applicant':'예시|공동기관|공동기관','ipc':[code,'C01B']})
        out=p.portfolio_analysis(rows,['예시'],2021,2025,'2026-12-28',True)
        self.assertEqual(out['covered'],50)
        self.assertNotIn('C01B',out['ipc_counts'])
        self.assertEqual(out['coapplication_count'],50);self.assertEqual(out['collaborators'][0]['count'],50)
        self.assertEqual(out['registration_count'],50)
        self.assertEqual(out['trend']['previous_years'],[2021,2022]);self.assertEqual(out['trend']['recent_years'],[2023,2024])
        self.assertEqual({r['code']:r['share_change'] for r in out['trend']['changes']},{'B01D':-100.0,'H01L':100.0})
        partial=p.portfolio_analysis(rows,['예시'],2021,2025,'2026-12-28',False)
        self.assertIsNone(partial['trend']);self.assertTrue(all(r['share'] is None for r in partial['ipc_profiles']))
        self.assertIsNone(next(r for r in partial['ipc_profiles'] if r['code']=='H01L')['annual'][0])

    def test_nonmatching_search_and_incomplete_zero_are_not_patent_absence(self):
        row=p.parse(xml(item(applicant='다른회사'),1))[0][0]
        with patch.object(p,'request',AsyncMock(return_value=([row],1))):
            result=asyncio.run(p.collect(self.ctx,self.c))
        self.assertTrue(result['errors'])
        self.assertIsNone(self.summary()['known_count'])
        public_data.setting_set(p.snapshot_key('a',2021,2025),{'collected_at':db.now(),'names':p.applicant_names(self.c),'rows':[],'complete':False})
        self.assertIsNone(self.summary()['known_count'])
        self.assertTrue(all(r['known'] is None for r in self.summary()['annual']))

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

    def context(self,**changes):
        return {'company_id':'a','as_of':'2025-12-31','year':2025,'start_year':2021,'quarter':4,'period':'annual','scope':'CFS','demo':False,**changes}
    def test_auto_route_collects_once_reuses_zero_across_filters_and_manual_bypasses(self):
        req=AsyncMock(return_value=([],0))
        with patch.object(p,'request',req),TestClient(app) as client:
            r=client.post('/api/v2/prepare/patents',json=self.context())
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['status'],'running');self.assertGreater(req.await_count,0)
            first=req.await_count
            r=client.post('/api/v2/prepare/patents?refresh=true',json=self.context(scope='OFS',as_of='2025-06-30'))
            self.assertEqual(r.json()['status'],'completed');self.assertEqual(req.await_count,first)
            self.assertEqual(self.summary()['known_count'],0)
            self.assertFalse(p.snapshot('b',2021,2025))
            r=client.post('/api/v2/patents/collect',json=self.context())
            self.assertEqual(r.json()['status'],'running');self.assertGreater(req.await_count,first)
    def test_auto_cooldown_and_manual_retry(self):
        req=AsyncMock(side_effect=p.PatentError('응답 오류'))
        with patch.object(p,'request',req),TestClient(app) as client:
            self.assertEqual(client.post('/api/v2/prepare/patents',json=self.context()).json()['status'],'running')
            first=req.await_count
            self.assertEqual(client.post('/api/v2/prepare/patents',json=self.context()).json()['status'],'failed')
            self.assertEqual(req.await_count,first)
            self.assertIsNone(self.summary()['known_count'])
            client.post('/api/v2/patents/collect',json=self.context())
            self.assertGreater(req.await_count,first)
    def test_auto_freshness_aliases_and_missing_key(self):
        self.assertIsNone(p.auto_reuse(self.ctx,self.c))
        key=p.snapshot_key('a',2021,2025)
        value={'collected_at':db.now(),'names':p.applicant_names(self.c),'complete':False,'rows':[]}
        public_data.setting_set(key,value)
        self.assertEqual(p.auto_reuse(self.ctx,self.c)['status'],'partial')
        p.save_aliases('a',p.AliasesIn(aliases=['예시 전 상호']))
        self.assertIsNone(p.auto_reuse(self.ctx,self.c))
        public_data.setting_set(key,{**value,'names':p.applicant_names(self.c),'collected_at':'2000-01-01T00:00:00+00:00','complete':True})
        self.assertIsNone(p.auto_reuse(self.ctx,self.c))
        with patch.dict(os.environ,{'KIPRIS_API_KEY':''}):
            self.assertEqual(p.auto_reuse(self.ctx,self.c)['status'],'completed')
    def test_manual_and_auto_share_running_job(self):
        with db.connection() as conn:
            jid=conn.execute("INSERT INTO jobs(started_at,operation,status,detail) VALUES(?,?,?,?)",(db.now(),'patent:a:2021:2025','running','{}')).lastrowid
        with patch.object(p,'request',AsyncMock(side_effect=AssertionError('unexpected network'))),TestClient(app) as client:
            # TestClient startup may mark pre-existing jobs interrupted; register after start.
            with db.connection() as conn:conn.execute("UPDATE jobs SET status='running' WHERE id=?",(jid,))
            for url in ('/api/v2/prepare/patents','/api/v2/patents/collect'):
                r=client.post(url,json=self.context());self.assertEqual(r.json()['job_id'],jid)
    def test_auto_timeout_is_bounded_and_records_failure(self):
        async def slow(*args):await asyncio.sleep(1)
        with patch.object(p,'collect',slow),patch.object(p,'AUTO_TIMEOUT',0.01):
            r=asyncio.run(p.collect_auto(self.ctx,self.c))
        self.assertTrue(r['errors']);self.assertEqual(p.auto_reuse(self.ctx,self.c)['status'],'failed')
