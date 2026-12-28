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
from ci_studio import db,public_data as p,public_analysis as a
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
            if kwargs.get('operation'):
                return [{'crno':'1234567890123','bizYear':str(params['bizYear']),'acitNm':'당기 계정','crtmAcitAmt':'100','curCd':'KRW'}],True
            years=[params['bizYear']] if 'bizYear' in params else range(2021,2026)
            return [{'crno':'1234567890123','bizYear':str(y),'enpSaleAmt':'100','basDt':f'{y}1231','curCd':'KRW','fnclDcdNm':'별도요약재무제표'} for y in years],True
        mock=AsyncMock(side_effect=pages)
        with patch.object(p,'identity',AsyncMock(return_value=({'crno':'1234567890123'},'예시'))),patch.object(p,'pages',mock),TestClient(app) as client:
            for year in (2025,2024,2025):
                r=client.post('/api/v2/prepare/public-finance',json=self.context(year=year));self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(mock.await_count,5)
            self.assertEqual(p.snapshot('company',2,2024)['reference'],'2024 사업연도 · 기관 원문 재무제표 구분')
            with db.connection() as conn:self.assertEqual(conn.execute("SELECT count(*) FROM facts WHERE company_id='company'").fetchone()[0],0)

    def test_finance_range_identity_candidate_and_statement_isolation(self):
        c={**self.company,'corp_code':None}
        ctx=SimpleNamespace(company_id='company',start_year=2023,year=2025,as_of=date(2025,12,31))
        async def pages(n,params,*args,**kwargs):
            if n==1:return [{'corpNm':'예시','crno':'1234567890123','bzno':'1234567890'}],True
            self.assertEqual(params['crno'],'1234567890123')
            if kwargs.get('operation')=='getBs_V2':
                return [{'crno':params['crno'],'bizYear':2025,'acitNm':'자산총계','crtmAcitAmt':'250','fnclDcdNm':'별도','curCd':'KRW'}],True
            if kwargs.get('operation')=='getIncoStat_V2':raise p.PublicError('detail timeout')
            self.assertNotIn('bizYear',params)
            return [{'crno':params['crno'],'bizYear':y,'enpSaleAmt':100+y,'basDt':f'{y}1231','curCd':'KRW','fnclDcdNm':'별도요약재무제표'} for y in range(2023,2026)],True
        with patch.object(p,'identity',AsyncMock(return_value=({},''))),patch.object(p,'pages',AsyncMock(side_effect=pages)):
            result=asyncio.run(p.collect(ctx,c,'finance'))
        self.assertEqual(result['collected'],4)
        self.assertEqual(p.snapshot('company',2,2023)['status'],'candidate')
        snap=p.snapshot('company',2,2025)
        self.assertEqual(snap['statements']['balance']['rows'][0]['계정과목'],'자산총계')
        self.assertEqual(snap['statements']['income']['last_error'],'detail timeout')
        analysis=a.finance('company',2023,2025,date(2025,12,31))
        self.assertEqual(analysis['series'][0]['status'],'candidate')
        self.assertEqual(len(analysis['series'][0]['points']),3)
        with db.connection() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM facts').fetchone()[0],0)
    def test_financial_analysis_rejects_conflicts_future_unknown_scope_and_mixed_currency(self):
        rows=[{'자료 기준일':'20251231','재무제표 구분':'별도','통화':'KRW','매출액 (원문 단위)':'100','영업이익 (원문 단위)':'20'},
              {'자료 기준일':'20251231','재무제표 구분':'별도','통화':'KRW','매출액 (원문 단위)':'200'},
              {'자료 기준일':'20251231','재무제표 구분':'연결','통화':'USD','매출액 (원문 단위)':'50'},
              {'자료 기준일':'20250930','재무제표 구분':'연결','통화':'KRW','매출액 (원문 단위)':'500'},
              {'자료 기준일':'20251231','통화':'KRW','매출액 (원문 단위)':'999'}]
        p.setting_set(p.snapshot_key('company',2,2025),{'status':'matched','rows':rows})
        r=a.finance('company',2025,2025,date(2025,12,31))
        self.assertEqual([(x['scope'],x['currency']) for x in r['series']],[('CFS','USD')])
        self.assertEqual(len(a.finance('company',2025,2025,date(2025,6,30))['series']),0)
    def test_month_history_keeps_workplaces_separate_and_null_gap(self):
        base=[{'wkplNm':'예시','bzowrRgstNo':'123456','seq':'1','dataCrtYm':'202511','wkplRoadNmDtlAddr':'서울 A'},
              {'wkplNm':'예시','bzowrRgstNo':'123456','seq':'2','dataCrtYm':'202511','wkplRoadNmDtlAddr':'부산 B'}]
        async def pages(n,params,*args,**kwargs):
            if n==13 and kwargs.get('operation'):
                seq=params['seq']
                return [{'seq':seq,'dataCrtYm':'202509','jnngpCnt':'10','nwAcqzrCnt':'1','lssJnngpCnt':'0'},
                        {'seq':seq,'dataCrtYm':'202511','jnngpCnt':'13','nwAcqzrCnt':'3','lssJnngpCnt':'1'},
                        {'seq':'999','dataCrtYm':'202510','jnngpCnt':'999'}],True
            if n==13:return base,True
            return [],True
        with patch.object(p,'identity',AsyncMock(return_value=({'crno':'1234567890123','biz':'1234567890'},'예시'))),patch.object(p,'pages',AsyncMock(side_effect=pages)),patch.object(p,'request',AsyncMock(return_value=([],0))):
            asyncio.run(p.collect(self.ctx,self.company,'employment'))
        result=a.employment('company',2025,date(2025,12,31))
        self.assertEqual(len(result['workplaces']),2)
        for work in result['workplaces']:
            self.assertEqual(work['latest']['members'],13)
            self.assertEqual([x['members'] for x in work['history']],[10,None,13])
            self.assertIsNone(work['mom'])
            self.assertIsNone(work['yoy'])
        self.assertNotIn('999',json.dumps(result,ensure_ascii=False))
    def test_factory_distinct_ids_and_unknown_rows_not_counted(self):
        p.setting_set(p.snapshot_key('company',12,2025),{'status':'candidate','rows':[
           {'공장관리번호':'1','도로명주소':'전남 여수시','주생산품':'용제'},
           {'공장관리번호':'1','도로명주소':'전남 여수시','주생산품':'첨가제'},
           {'공장관리번호':'2','도로명주소':'충남 아산시'},
           {'회사명':'예시'}]})
        r=a.factories('company',2025)
        self.assertEqual(len(r['plants']),2);self.assertEqual(r['unidentified_rows'],1)
        self.assertEqual(r['regions'],{'전남':1,'충남':1})
        self.assertEqual(r['products'],['용제','첨가제'] if '용제'<'첨가제' else ['첨가제','용제'])
    def test_public_analysis_and_preview_reads_never_call_network(self):
        with patch.object(p,'request',AsyncMock(side_effect=AssertionError('unexpected network'))),TestClient(app) as client:
            for group in ('finance','employment','factories'):
                for path in ('/api/v2/public-data/company/','/api/v2/public-insight/company/'):
                    r=client.get(path+group,params={'year':2025,'start_year':2021,'as_of':'2025-12-31'})
                    self.assertEqual(r.status_code,200,r.text);self.assertIn('analysis',r.json())

    def test_factory_hint_uses_fixed_operation_filters_name_and_preserves_prior_rows(self):
        prior={'공장관리번호':'123456789012346','도로명주소':'전남 여수시','주생산품':'용제'}
        p.setting_set(p.snapshot_key('company',12,2025),{'status':'candidate','rows':[prior],'collected_at':db.now(),'schema':p.FACTORY_SCHEMA})
        with TestClient(app) as client:
            r=client.put('/api/v2/public-factory-hint/company',json={'park':'여수국가산업단지','factory_id':''})
            self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(p.auto_plan(self.ctx,self.company,'factories')[0],{12})
        async def pages(n,params,*args,**kwargs):
            if not kwargs.get('operation'):raise p.PublicError('공장관리번호 필요')
            self.assertEqual(kwargs['operation'],'getFctryListInIrsttService_v2')
            self.assertEqual(params['irsttNm'],'여수국가산업단지')
            return [{'cmpnyNm':'예시','fctryManageNo':'123456789012345','rnAdres':'전남 여수시','mainProductCn':'첨가제'},
                    {'cmpnyNm':'다른 기업','fctryManageNo':'999999999999999'}],True
        with patch.object(p,'identity',AsyncMock(return_value=({},''))),patch.object(p,'pages',AsyncMock(side_effect=pages)):
            asyncio.run(p.collect(self.ctx,self.company,'factories'))
        self.assertEqual(len(a.factories('company',2025)['plants']),2)
        self.assertEqual(p.auto_plan(self.ctx,self.company,'factories')[0],set())
        self.assertEqual(p.factory_hint('company')['park'],'여수국가산업단지')
    def test_nps_conflicting_month_and_invalid_counts(self):
        self.assertEqual(p.nps_month_rows([{'seq':'1','dataCrtYm':'202501','jnngpCnt':'10'},{'seq':'1','dataCrtYm':'202501','jnngpCnt':'11'}],'1'),[])
        self.assertIsNone(a.count('-1'));self.assertIsNone(a.count('1.5'));self.assertEqual(a.count('1,000'),1000)
