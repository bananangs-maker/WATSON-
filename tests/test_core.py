import base64,copy,io,json,os,tempfile,unittest,zipfile
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from ci_studio.finance import Financials,shift
from ci_studio.models import timestamp,StressIn
from ci_studio.parsing import dart_facts,parse_notes,safe_zip_entries
from ci_studio.note_analysis import analyse,risk_signals
from ci_studio.risk import evaluate,stress,backtest
from ci_studio.dart import DartClient,DartError
from ci_studio.db import connection,init
from ci_studio.app import app


def f(metric,value,year=2025,q=4,basis='ytd',doc=1,pub='2026-03-20T14:59:59+00:00'):
    return dict(id=doc,metric=metric,value=value,fiscal_year=year,quarter=q,basis=basis,scope='CFS',document_id=doc,published_at=pub,state='확인')


class FinanceTests(unittest.TestCase):
    def test_ytd_difference(self):
        x=Financials([f('cfo',10,q=1),f('cfo',35,q=2),f('cfo',60,q=3),f('cfo',100)])
        self.assertEqual([x.value('cfo',2025,q,'quarter') for q in range(1,5)],[10,25,25,40])
    def test_missing_preceding_quarter(self):self.assertIsNone(Financials([f('cfo',35,q=2)]).value('cfo',2025,2,'quarter'))
    def test_direct_quarter_is_not_ytd(self):
        x=Financials([f('revenue',12,q=2,basis='quarter')]);self.assertEqual(x.value('revenue',2025,2,'quarter'),12);self.assertIsNone(x.value('revenue',2025,2,'ytd'))
    def test_ttm(self):
        x=Financials([f('revenue',v,y,q,'quarter') for y,q,v in [(2024,4,10),(2025,1,20),(2025,2,30),(2025,3,40)]])
        self.assertEqual(x.value('revenue',2025,3,'ttm'),100)
    def test_ttm_missing(self):self.assertIsNone(Financials([f('cfo',10,q=3)]).value('cfo',2025,3,'ttm'))
    def test_instant_not_summed(self):self.assertEqual(Financials([f('cash',10,basis='instant')]).value('cash',2025,4,'ttm'),10)
    def test_annual_q3_deferred(self):self.assertIsNone(Financials([]).value('revenue',2025,3,'annual'))
    def test_null_is_not_zero(self):self.assertIsNone(Financials([]).report(2025,4,'annual')['values']['cfo'])
    def test_zero_preserved(self):self.assertEqual(Financials([f('cfo',0)]).report(2025,4,'annual')['values']['cfo'],0)
    def test_restricted_cash_required(self):self.assertIsNone(Financials([f('cash',100,basis='instant')]).report(2025,4,'annual')['values']['available_cash'])
    def test_negative_available_cash(self):
        r=Financials([f('cash',10,basis='instant'),f('restricted_cash',20,basis='instant')]).report(2025,4,'annual');self.assertIsNone(r['values']['available_cash']);self.assertTrue(r['checks'])
    def test_negative_equity(self):
        r=Financials([f('liabilities',20,basis='instant'),f('equity',-10,basis='instant')]).report(2025,4,'annual');self.assertIsNone(r['values']['debt_ratio'])
    def test_balance_check(self):self.assertTrue(Financials([f('assets',100,basis='instant'),f('liabilities',90,basis='instant'),f('equity',20,basis='instant')]).report(2025,4,'annual')['checks'])
    def test_continuing_margin(self):self.assertEqual(Financials([f('revenue',100),f('net_income',30),f('continuing_income',20)]).report(2025,4,'annual')['values']['net_margin'],20)
    def test_shift(self):self.assertEqual(shift(2025,1,-1),(2024,4))
    def test_latest_version(self):self.assertEqual(Financials([f('cash',10,basis='instant'),f('cash',20,basis='instant',doc=2,pub='2026-04-01')]).value('cash',2025,4,'annual'),20)


class ParsingTests(unittest.TestCase):
    def test_is_ytd_and_quarter_fields(self):
        fs,_=dart_facts([dict(account_id='ifrs-full_Revenue',sj_div='IS',thstrm_amount='30',thstrm_add_amount='80')],2025,3,'CFS');self.assertEqual({x['basis']:x['value'] for x in fs},{'quarter':30,'ytd':80})
    def test_cf_ytd(self):
        fs,_=dart_facts([dict(account_id='ifrs-full_CashFlowsFromUsedInOperatingActivities',sj_div='CF',thstrm_amount='80')],2025,3,'CFS');self.assertEqual(fs[0]['basis'],'ytd')
    def test_ambiguous_not_guessed(self):
        fs,review=dart_facts([dict(account_id='ifrs-full_Revenue',sj_div='IS',thstrm_amount=str(v)) for v in [10,20]],2025,4,'CFS');self.assertFalse(fs);self.assertTrue(review)
    def test_extension_not_guessed(self):self.assertFalse(dart_facts([dict(account_id='custom_Revenue',account_nm='매출액',sj_div='IS',thstrm_amount='10')],2025,4,'CFS')[0])
    def test_utf8_and_table(self):
        n=parse_notes('<h2>차입금 만기</h2><p>단위: 백만원</p><table><tr><td>합계</td><td>100</td></tr></table>')[0];self.assertEqual(n['title'],'차입금 만기');self.assertIn('백만원',n['body']);self.assertEqual(n['tables'][0]['rows'][0][1],'100')
    def test_merged(self):self.assertTrue(parse_notes('<h2>주석</h2><table><tr><td colspan="2">합계</td></tr></table>')[0]['tables'][0]['merged_cells'])
    def test_script_removed(self):self.assertNotIn('alert',parse_notes('<h2>주석</h2><p>문단<script>alert(1)</script></p>')[0]['body'])
    def test_xxe_rejected(self):
        with self.assertRaises(ValueError):parse_notes('<!DOCTYPE x SYSTEM "file:///etc/passwd"><h2>주석</h2>')
    def test_scopes(self):
        text='<p class="SECTION-2">3. 연결재무제표 주석</p><p class="TABLE-GROUP">1. 차입금</p><table><tr><td>100</td></tr></table><p class="SECTION-2">4. 재무제표</p><table><tr><td>999</td></tr></table><p class="SECTION-2">5. 재무제표 주석</p><p class="TABLE-GROUP">1. 차입금</p><table><tr><td>200</td></tr></table>'
        self.assertEqual([(n['scope'],t['rows'][0][0]) for n in parse_notes(text) for t in n['tables']],[('CFS','100'),('OFS','200')])
    def test_zip_limits(self):
        z=io.BytesIO()
        with zipfile.ZipFile(z,'w') as out:out.writestr('a',b'x'*100)
        with self.assertRaises(ValueError):safe_zip_entries(z.getvalue(),20)


class NoteTests(unittest.TestCase):
    def dataset(self):return dict(title='지역매출',topic='geography',unit='백만원',scope='CFS',definition='고객 소재지',periods=['2023','2024','2025'],rows=[dict(label='국내',values=[60,65,80]),dict(label='해외',values=[40,45,40]),dict(label='합계',values=[100,110,120],is_total=True)],document_id=1,note_id=1,table_locator='table/1')
    def test_share_pp(self):
        a=analyse(self.dataset());self.assertEqual(a['rows'][0]['shares'][0],60);self.assertAlmostEqual(a['rows'][0]['changes'][1]['share_pp'],65/110*100-60)
    def test_cagr(self):self.assertAlmostEqual(analyse(self.dataset())['rows'][0]['cagr'],((80/60)**.5-1)*100)
    def test_hhi(self):self.assertEqual(analyse(self.dataset())['concentration'][0]['hhi'],5200)
    def test_no_total_no_share(self):
        d=self.dataset();d['rows']=d['rows'][:2];self.assertIsNone(analyse(d)['rows'][0]['shares'][0])
    def test_missing_not_zero(self):
        d=self.dataset();d['rows'][0]['values'][0]=None;self.assertIsNone(analyse(d)['rows'][0]['shares'][0])
    def test_mismatch_no_hhi(self):
        d=self.dataset();d['rows'][-1]['values'][0]=110;a=analyse(d);self.assertIn('불일치',a['checks'][0]['status']);self.assertIsNone(a['concentration'][0]['hhi'])
    def test_classification_change(self):
        d=self.dataset();d.update(classification_changed=True,change_note='판매법인 기준');a=analyse(d);self.assertIsNone(a['rows'][0]['cagr']);self.assertIsNone(a['rows'][0]['changes'][1]['rate'])
    def test_mixed_periods(self):
        d=self.dataset();d['periods']=['2023','2024Q1','2025']
        with self.assertRaises(ValueError):analyse(d)
    def test_statement_match(self):self.assertEqual(analyse(self.dataset(),120_000_000)['reconciliation']['status'],'일치')
    def test_incompatible_peer(self):
        d=self.dataset();p=copy.deepcopy(d);p['definition']='판매법인 소재지';self.assertFalse(analyse(d,peer_datasets=[p])['peers'][0]['comparable'])
    def test_note_to_ews(self):
        d=self.dataset();d['topic']='receivable';d['rows'][0]['label']='연체';signals=risk_signals([d],Financials([]),2025,4);self.assertTrue(signals);self.assertTrue(any(x['code'].startswith('NOTE-') for x in evaluate(Financials([]),2025,4,signals)['signals']))


class RiskTests(unittest.TestCase):
    def test_no_data_deferred(self):
        r=evaluate(Financials([]),2025,4,[]);self.assertEqual(r['grade'],'평가 유보');self.assertIsNone(r['score'])
    def test_news_not_event(self):
        r=evaluate(Financials([]),2025,4,[dict(category='event',state='확인',source_type='언론 보도',payload=dict(event_type='default'))]);self.assertIsNone(r['event_state'])
    def test_event_separate(self):
        r=evaluate(Financials([]),2025,4,[dict(category='event',state='확인',source_type='기업 공시',payload=dict(event_type='default'))]);self.assertIsNotNone(r['event_state']);self.assertEqual(r['grade'],'평가 유보')
    def test_annual_not_four_quarters(self):self.assertFalse(next(x for x in evaluate(Financials([f('cfo',-100)]),2025,4,[])['rules'] if x['code']=='C01')['evaluable'])
    def test_unpublished_maturity_not_distributed(self):
        v=dict(available_cash=100,revenue=1000,cfo=100,capex=50,interest=10,receivables=100,inventory=100)
        r=stress(v,[dict(months=12,principal=60,cumulative=True)],StressIn().model_dump());self.assertIsNone(r['points'][0]['balance']);self.assertIsNone(r['points'][1]['balance']);self.assertEqual(r['points'][2]['balance'],90)
    def test_cb_not_double_counted(self):
        v=dict(available_cash=100,revenue=1000,cfo=100,capex=50,interest=10,receivables=100,inventory=100)
        r=stress(v,[dict(months=12,principal=60,cumulative=True,includes_cb_put=True)],StressIn(cb_put=40).model_dump());self.assertEqual(r['points'][2]['balance'],90)
    def test_post_event_backtest_rejected(self):
        with self.assertRaises(ValueError):backtest([dict(company_id='a',as_of='2025-02-01',event_date='2025-01-01',followup_until='2026-12-01',grade='경계')])
    def test_incomplete_followup_excluded(self):
        r=backtest([dict(company_id='a',as_of='2025-01-01',event_date=None,followup_until='2025-05-01',grade='경계')]);self.assertEqual(r['fp'],0);self.assertIn('excluded',r['details'][0])
    def test_backtest_metrics(self):
        r=backtest([dict(company_id='a',as_of='2025-01-01',event_date='2025-06-01',followup_until='2026-01-01',grade='경계'),dict(company_id='b',as_of='2025-01-01',event_date=None,followup_until='2026-01-01',grade='정상')]);self.assertEqual((r['tp'],r['tn'],r['recall'],r['false_positive_rate']),(1,1,1,0))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.env=patch.dict(os.environ,dict(CI_DATA_DIR=cls.tmp.name,CI_REQUIRE_AUTH='false',CI_ENABLE_DEMO='true'));cls.env.start();cls.c=TestClient(app);cls.c.__enter__()
    @classmethod
    def tearDownClass(cls):cls.c.__exit__(None,None,None);cls.env.stop();cls.tmp.cleanup()
    def test_real_not_synthetic(self):self.assertEqual(self.c.get('/api/financials/jaewon').json()['coverage'],0)
    def test_official_excerpt(self):self.assertEqual(self.c.get('/api/financials/dongjin').json()['values']['revenue'],1194144534567)
    def test_publication_cutoff(self):self.assertEqual(self.c.get('/api/financials/dongjin?as_of=2026-03-18').json()['coverage'],0)
    def test_demo_isolation(self):self.assertEqual(self.c.get('/api/financials/demo-alpha').status_code,422)
    def test_healthy_distressed_demo(self):
        self.assertEqual(self.c.get('/api/risk/demo-alpha?demo=true').json()['grade'],'정상');self.assertIn(self.c.get('/api/risk/demo-gamma?demo=true').json()['grade'],['경계','심각'])
    def test_missing_key(self):
        with patch.dict(os.environ,dict(DART_API_KEY='',OPENDART_API_KEY='')):self.assertEqual(self.c.post('/api/dart/companies',json={}).status_code,409)
    def new_report(self,**extra):return self.c.post('/api/reports',json=dict(company_id='demo-alpha',**extra)).json()
    def test_exports(self):
        r=self.new_report();rid=r['report_id']
        for kind in ['docx','xlsx','pptx','pdf']:
            with self.subTest(kind=kind):
                res=self.c.get(f'/api/reports/{rid}/export/{kind}');self.assertEqual(res.status_code,200)
                if kind=='docx':
                    self.assertTrue(Document(io.BytesIO(res.content)).tables)
                    with zipfile.ZipFile(io.BytesIO(res.content)) as z:self.assertIn('word/charts/chart1.xml',z.namelist());self.assertIn('word/embeddings/chart1.xlsx',z.namelist())
                elif kind=='xlsx':self.assertIn('출처',load_workbook(io.BytesIO(res.content)).sheetnames)
                elif kind=='pptx':self.assertGreater(len(Presentation(io.BytesIO(res.content)).slides),10)
                else:self.assertTrue(res.content.startswith(b'%PDF'))
    def test_edit_refresh_preserves(self):
        r=self.new_report();rid=r['report_id'];r['sections'][0]['blocks'][0]['text']='검토자가 수정한 문단'
        self.c.put(f'/api/reports/{rid}',json=dict(expected_version=1,sections=r['sections']))
        new=self.c.post(f'/api/reports/{rid}/refresh',json={}).json();self.assertEqual(new['sections'][0]['blocks'][0]['text'],'검토자가 수정한 문단');self.assertIn('refresh_proposal',new['sections'][0])
    def test_stale_edit_rejected(self):
        r=self.new_report();rid=r['report_id'];self.c.post(f'/api/reports/{rid}/refresh',json={});self.assertEqual(self.c.put(f'/api/reports/{rid}',json=dict(expected_version=1,sections=r['sections'])).status_code,422)
    def test_template_reuse(self):
        doc=Document();doc.add_paragraph('사내 보고 표준');doc.add_paragraph('{{company}}');doc.add_paragraph('{{financial}}');doc.add_paragraph('기존 양식 끝');out=io.BytesIO();doc.save(out)
        t=self.c.post('/api/templates',json=dict(name='검증양식',docx_base64=base64.b64encode(out.getvalue()).decode())).json();r=self.new_report(template_id=t['id'],sections=['financial'])
        data=self.c.get(f'/api/reports/{r["report_id"]}/export/docx').content;d=Document(io.BytesIO(data));text='\n'.join(p.text for p in d.paragraphs);self.assertIn('사내 보고 표준',text);self.assertIn('기존 양식 끝',text);self.assertNotIn('{{financial}}',text);self.assertIn('가상 소재 A',text)
    def test_note_insertion(self):
        r=self.new_report();ds=self.c.get('/api/notes/demo-alpha?demo=true').json()['datasets'][0];res=self.c.post(f'/api/reports/{r["report_id"]}/insert-note',json=dict(dataset_id=ds['id']));self.assertEqual(res.status_code,200);self.assertEqual(res.json()['version'],2)
    def test_monitor_no_duplicates(self):
        self.c.post('/api/risk/demo-gamma/monitor',json=dict(demo=True));self.assertIn('중복 알림 없음',self.c.post('/api/risk/demo-gamma/monitor',json=dict(demo=True)).json()['state'])
    def test_revision_cutoff(self):
        c=self.c.post('/api/companies',json=dict(name='시점검증')).json();cid=c['id'];d=dict(company_id=cid,provider='공시',title='원본',source_type='기업 공시',reference_date='2025-12-31',published_at='2026-03-20',scope='CFS');obs=dict(metric='revenue',fiscal_year=2025,quarter=4,basis='ytd',value=100,locator='표1')
        first=self.c.post('/api/import',json=dict(document=d,facts=[obs])).json();d.update(title='정정',published_at='2026-04-20',revision_of=first['document_id']);obs['value']=80;self.assertEqual(self.c.post('/api/import',json=dict(document=d,facts=[obs])).status_code,200)
        self.assertEqual(self.c.get(f'/api/financials/{cid}?as_of=2026-03-21').json()['values']['revenue'],100);self.assertEqual(self.c.get(f'/api/financials/{cid}?as_of=2026-04-21').json()['values']['revenue'],80)
    def test_auth_csrf(self):
        with patch.dict(os.environ,dict(CI_REQUIRE_AUTH='true',CI_APP_PASSWORD='test-only-password',CI_APP_SECRET='test-only-secret')):
            c=TestClient(app);self.assertEqual(c.get('/api/companies').status_code,401);self.assertEqual(c.get('/healthz').status_code,200);self.assertEqual(c.post('/api/auth/login',json=dict(password='bad')).status_code,401);self.assertEqual(c.post('/api/auth/login',json=dict(password='test-only-password')).status_code,200);self.assertEqual(c.get('/api/companies').status_code,200);self.assertEqual(c.post('/api/companies',json=dict(name='x'),headers=dict(Origin='https://foreign.example')).status_code,403)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_redacted_error(self):
        with tempfile.TemporaryDirectory() as p,patch.dict(os.environ,dict(CI_DATA_DIR=p,DART_API_KEY='private-test-key')):
            init()
            async def respond(req):return httpx.Response(200,json=dict(status='020',message='private-test-key'))
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                with self.assertRaises(DartError) as err:await DartClient(client).request('list.json')
            self.assertNotIn('private-test-key',str(err.exception))
    async def test_cache_no_secret(self):
        with tempfile.TemporaryDirectory() as p,patch.dict(os.environ,dict(CI_DATA_DIR=p,DART_API_KEY='private-test-key')):
            init();calls=[]
            async def respond(req):calls.append(req);return httpx.Response(200,json=dict(status='000',list=[]))
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                d=DartClient(client);await d.request('list.json');await d.request('list.json')
            self.assertEqual(len(calls),1)
            with connection() as db:self.assertNotIn('private-test-key',str([tuple(r) for r in db.execute('SELECT * FROM cache')]))
    async def test_endpoint_allowlist(self):
        with self.assertRaises(DartError):await DartClient().request('../secrets')


if __name__=='__main__':unittest.main(verbosity=2)

class AutomaticNoteTests(unittest.TestCase):
    def note(self,unit='단위: 백만원',headers=('2025','2024')):
        n=parse_notes(f'<h2>지역별 매출</h2><p>{unit}</p><table><tr><th>지역</th><th>{headers[0]}</th><th>{headers[1]}</th></tr><tr><td>국내</td><td>80</td><td>65</td></tr><tr><td>해외</td><td>40</td><td>45</td></tr><tr><td>합계</td><td>120</td><td>110</td></tr></table>')[0]
        n.update(id=1,document_id=1,tables_json=json.dumps(n['tables']));return n
    def test_unambiguous(self):
        from ci_studio.note_analysis import automatic_datasets
        r=automatic_datasets(self.note());self.assertEqual(len(r),1);self.assertEqual(r[0]['data']['periods'],['2024','2025']);self.assertTrue(r[0]['not_for_confirmed_ews'])
    def test_current_previous_not_guessed(self):
        from ci_studio.note_analysis import automatic_datasets
        self.assertEqual(automatic_datasets(self.note(headers=('당기','전기'))),[])
    def test_unit_not_guessed(self):
        from ci_studio.note_analysis import automatic_datasets
        self.assertEqual(automatic_datasets(self.note(unit='')),[])

class NoteMaturityTests(unittest.TestCase):
    def dataset(self):return dict(title='차입금 만기',topic='debt',unit='원',scope='CFS',definition='원금 누적',periods=['2025'],rows=[dict(label='12개월 이내',values=[100])],document_id=1,note_id=1,table_locator='table/1')
    def test_note_maturity_risk(self):
        fin=Financials([f('cash',10,basis='instant'),f('restricted_cash',0,basis='instant')]);signals=risk_signals([self.dataset()],fin,2025,4);self.assertTrue(signals);self.assertEqual(signals[0]['payload']['group'],'liquidity')
    def test_stale_note_not_scored(self):
        d=self.dataset();d['periods']=['2024'];fin=Financials([f('cash',10,basis='instant'),f('restricted_cash',0,basis='instant')]);self.assertEqual(risk_signals([d],fin,2025,4),[])
