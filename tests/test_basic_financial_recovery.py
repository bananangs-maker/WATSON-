"""Regression tests for independent basic statement collection and exact totals."""
import asyncio
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch
import httpx
from ci_studio import db, dart, parsing, store
from ci_studio.models import BundleIn

RECEIPT='20260312012345'

class BasicParsing(unittest.TestCase):
    def test_standard_and_custom_exact_totals(self):
        def row(name,value,sj='IS',account='entity_Custom',**kw):
            return dict(account_nm=name,account_id=account,sj_div=sj,thstrm_amount=str(value),currency='KRW',**kw)
        facts,_=parsing.dart_facts([
            row('영업수익',100),row('매출액',110,account='ifrs-full_Revenue'),
            row('영업이익(손실)',-15),row('매출원가',-90),
            row('당기순손실',20),row('재화의 판매로 인한 매출액',99),
            row('자산총계',250,'BS'),row('부채총계',150,'BS'),
            row('자본총계',100,'BS'),row('현금및현금성자산',77,'BS',fs_div='OFS'),
        ],2025,4,'CFS')
        f={r['metric']:r['value'] for r in facts}
        self.assertEqual(f,{'revenue':110,'operating_profit':-15,'cogs':90,'net_income':-20,'assets':250,'liabilities':150,'equity':100})
        self.assertFalse(any('_standard' in r for r in facts))

    def test_custom_alias_ambiguity_and_currency(self):
        rows=[dict(account_nm='영업수익',account_id='custom',sj_div='IS',thstrm_amount=v,currency='KRW') for v in ('10','20')]
        rows.append(dict(account_nm='영업이익',account_id='custom',sj_div='IS',thstrm_amount='4',currency='USD'))
        rows.append(dict(account_nm='매출원가',account_id='ifrs-full_CostOfSales',sj_div='IS',thstrm_amount='5',currency='KRW'))
        fs,rejected=parsing.dart_facts(rows,2025,4,'OFS')
        self.assertEqual({f['metric'] for f in fs},{'cogs'});self.assertEqual(rejected[0]['metric'],'revenue')

class CoreBudget(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'DART_API_KEY':'test-key','DART_DAILY_LIMIT':'3','DART_OPTIONAL_DAILY_LIMIT':'1'})
        self.env.start();db.init()
        self.gate=patch('ci_studio.dart.GATE',asyncio.Lock());self.gate.start()
        with db.connection() as c:
            c.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('a','검증','12345678','123456')")
    async def asyncTearDown(self):
        self.gate.stop();self.env.stop();self.tmp.cleanup()

    async def test_optional_budget_does_not_disable_financial_and_hard_limit(self):
        calls=[]
        async def reply(req):
            calls.append(req.url.path);return httpx.Response(200,json={'status':'000','list':[]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as transport:
            client=dart.DartClient(transport)
            await client.request('list.json',{'a':'1'})
            with self.assertRaisesRegex(dart.DartUnavailable,'추가 자료'):
                await client.request('list.json',{'a':'2'})
            await client.request('fnlttSinglAcntAll.json',{'a':'3'})
            token=dart.FINANCIAL_PRIORITY.set(True)
            try:await client.request('list.json',{'a':'4'})
            finally:dart.FINANCIAL_PRIORITY.reset(token)
            with self.assertRaisesRegex(dart.DartUnavailable,'전체 일일'):
                await client.request('fnlttSinglAcntAll.json',{'a':'5'})
        self.assertEqual(len(calls),3)

    async def test_partial_api_and_same_receipt_coverage(self):
        def bundle(provider,values,content):
            return BundleIn(document={'company_id':'a','provider':provider,'external_id':RECEIPT,'title':'표본','url':'https://dart.fss.or.kr/','source_type':'기업 공시','reference_date':'2025-12-31','published_at':'2026-03-12','scope':'CFS','content':content},
                facts=[{'metric':metric,'value':value,'fiscal_year':2025,'quarter':4,'basis':'ytd','scope':'CFS','state':'확인','locator':metric} for metric,value in values.items()])
        store.save_bundle(bundle('OpenDART',{'revenue':100,'operating_profit':20},'API'))
        store.save_bundle(bundle('DART 정기보고서 재무제표',{'cfo':25,'capex':10},'viewer'))
        result=dart.DartClient.period_coverage('a',2025,4,'CFS',False,False,'2026-12-30')
        self.assertEqual(result['core_status'],'partial');self.assertEqual(len(result['core_gaps']),4);self.assertEqual(result['optional_gaps'],[]);self.assertEqual(result['facts'],4)
        self.assertIsNone(dart.DartClient.period_coverage('a',2025,4,'OFS',False,False,'2026-12-30')['receipt'])

    async def test_foreign_api_fallback_uses_same_receipt_without_extra_list(self):
        client=dart.DartClient()
        client.request=AsyncMock(return_value={'list':[{'rcept_no':RECEIPT,'sj_div':'IS','account_id':'ifrs-full_Revenue','account_nm':'매출액','currency':'USD','thstrm_amount':'100'}]})
        client.periodic_filing=AsyncMock(side_effect=AssertionError('extra list request'))
        client.sync_periodic_viewer=AsyncMock(return_value={'status':'collected','receipt':RECEIPT})
        result=await client.sync('a',2025,4,'OFS','2026-12-30')
        self.assertEqual(result['status'],'collected')
        self.assertEqual(client.sync_periodic_viewer.await_args.args[4]['rcept_no'],RECEIPT)
        self.assertFalse(dart.FINANCIAL_PRIORITY.get())
