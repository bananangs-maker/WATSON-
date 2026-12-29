import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from ci_studio import benchmark, business_metrics
from ci_studio.app import app
from ci_studio.dart import DartClient
from ci_studio.models import BundleIn
from ci_studio.parsing import parse_notes
from ci_studio.store import save_bundle

RECEIPT='20260319000264'
SALES="""<h2>매출실적</h2><p>매출실적 (단위: 백만원)</p><table>
<thead><tr><th>구분</th><th>경로</th><th>제53기 (25.1.1~12.31)</th><th>(24.1.1~12.31)</th></tr></thead>
<tr><td>총합계</td><td>수출</td><td>85</td><td>65</td></tr>
<tr><td>총합계</td><td>내수</td><td>15</td><td>15</td></tr>
<tr><td>총합계</td><td>합계</td><td>100</td><td>80</td></tr></table>"""
ORDER="""<h2>수주상황</h2><p>수주상황 (단위: 백만 달러)</p>
<table><thead><tr><th>사업부</th><th>발주처</th><th>계약 체결일</th><th>계약 종료일</th><th>수주총액</th></tr></thead>
<tr><td>소재</td><td>A사</td><td>2025.07.26</td><td>2033.12.31</td><td>16,544</td></tr>
<tr><td>합계</td><td>합계</td><td>합계</td><td>합계</td><td>16,544</td></tr></table>"""
PRODUCTION="""<h2>생산실적 및 가동률</h2><p>(2) 당해 사업연도의 가동률</p>
<table><tr><td>사업부문</td><td>품목</td><td>생산능력</td><td>생산실적</td><td>가동률(%)</td></tr>
<tr><td>반도체 소재</td><td>HF(ton)</td><td>146,232</td><td>87,140</td><td>60%</td></tr></table>"""


def notes(s):
    return [n|{'document_id':1,'receipt':RECEIPT,'url':'https://dart.fss.or.kr/'} for n in parse_notes(s)]


class Metrics(unittest.TestCase):
    def test_exports_must_tie_to_selected_financial_scope_each_period(self):
        out=business_metrics.business_metrics({2025:notes(SALES)}, {},
                  {2024:{'revenue':80e6},2025:{'revenue':120e6}},lambda *_:[],{})
        self.assertEqual(out[0]['sales_mix']['share'],81.25)
        self.assertIsNone(out[1]['sales_mix'])

    def test_usd_contract_is_not_backlog_and_total_is_not_double_counted(self):
        out=business_metrics.business_metrics({2025:notes(ORDER)}, {},
                   {2025:{'revenue':None}},lambda *_:[],{})
        project=out[0]['projects']
        self.assertEqual([(p['metric'],p['unit'],p['value']) for p in project],[('contract','백만달러',16544)])
        self.assertEqual(project[0]['dates'][-1][1],'2033.12.31')

    def test_use_rounded_reported_utilization_and_compare_only_shared_basis(self):
        from ci_studio.disclosure_detail import operations
        out=operations({2025:notes(PRODUCTION)},{},{2025:{'revenue':None}},lambda *_:[],{})
        prod=out[0]['production']
        self.assertEqual(len(prod),3)
        self.assertEqual(next(p for p in prod if p['metric']=='가동률')['basis'],'생산량 ÷ 생산능력')
        a={'company_id':'a','operations':out}
        b={'company_id':'b','operations':out}
        self.assertEqual(len(benchmark.comparable_operations([a,b],2025)),1)
        changed=[row|{'basis':'가동시간 기준'} for row in prod]
        self.assertEqual(benchmark.comparable_operations([a,b|{'operations':[out[0]|{'production':changed}]}],2025),[])


    def test_explicit_rd_scope_prevents_a_coincidental_numeric_match(self):
        from ci_studio.disclosure_detail import operations
        source="""<h2>연구개발</h2><p>2025년(제6기) 연구개발비용 (단위 : 백만원)</p>
        <table><thead><tr><th>과목</th><th>제6기</th><th>제5기</th></tr></thead>
        <tr><td>연구개발비 계</td><td>50</td><td>40</td></tr>
        <tr><td>연구개발비 / 매출액 비율 [연구개발비용계÷당기매출액×100]</td><td>5.00%</td><td>4.00%</td></tr>
        </table><p>상기 연구개발비/매출액 비율은 별도재무제표상의 비율입니다.</p>"""
        annual={2024:{'revenue':1e9},2025:{'revenue':1e9}}
        linked=operations({2025:notes(source)},{},annual,lambda *_:[],{},'CFS')
        separate=operations({2025:notes(source)},{},annual,lambda *_:[],{},'OFS')
        self.assertEqual(linked[-1]['rd_ratio_scope'],'OFS')
        self.assertFalse(linked[-1]['rd_ratio_verified'])
        self.assertTrue(all(r['rd_ratio_verified'] for r in separate))


class BenchmarkAPI(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        env=patch.dict(os.environ,{'CI_DATA_DIR':temp.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false'})
        self.addCleanup(temp.cleanup)
        env.start()
        self.addCleanup(env.stop)
        self.client=TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)

    def add_facts(self,cid,receipt,year,amount,extra=None,scope='CFS'):
        day=receipt[:8]
        data={'company_id':cid,'provider':'OpenDART','title':'Annual test','external_id':receipt,
              'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,'scope':scope,
              'reference_date':f'{year}-12-31','source_type':'기업 공시',
              'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','content':'{"list":[]}'}
        inputs={'revenue':amount}|(extra or {})
        save_bundle(BundleIn(document=data,facts=[{'metric':key,'value':value,'locator':key,
                    'basis':'ytd','fiscal_year':year,'quarter':4,'scope':scope} for key,value in inputs.items()]))
        return data

    def test_comparison_lists_common_years_without_zero_filling(self):
        self.add_facts('dongjin','20260319000264',2025,100e6)
        self.add_facts('dongjin','20250319000732',2024,80e6)
        self.add_facts('soulbrain','20260316001567',2025,130e6)
        result=self.client.post('/api/benchmark',json={'company_ids':['dongjin','soulbrain'],'scope':'CFS',
             'as_of':'2026-12-18','start_year':2024,'end_year':2025})
        result.raise_for_status()
        revenue=result.json()['coverage']['revenue']
        self.assertEqual(revenue,[{'year':2024,'available':1,'common':False,'median':None},
                                  {'year':2025,'available':2,'common':True,'median':115e6}])
        points=result.json()['companies'][1]['series']
        self.assertNotIn('revenue',points[0]['metrics'])
        refs=points[1]['metrics']['revenue']['evidence_ids']
        self.assertEqual(result.json()['companies'][1]['evidence'][refs[0]]['receipt'],'20260316001567')

    def test_saved_period_reuses_receipt_without_api_call_and_checks_scope(self):
        data=self.add_facts('dongjin',RECEIPT,2025,100e6,{'operating_profit':10e6,'net_income':7e6,'cfo':20e6,'capex':5e6})
        save_bundle(BundleIn(document=data|{'provider':'DART 정기보고서 재무제표','content':'balance sheet'},
            facts=[{'metric':k,'value':v,'basis':'instant','fiscal_year':2025,'quarter':4,'scope':'CFS','state':'확인','locator':k} for k,v in {'assets':200e6,'liabilities':80e6,'equity':120e6}.items()]))
        self.assertIsNone(DartClient.saved_period('dongjin',2025,4,'CFS',True,False))
        save_bundle(BundleIn(document=data|{'provider':'OpenDART 원문','external_id':RECEIPT+':viewer-notes','content':SALES},
                             parse_notes=True))
        from ci_studio.db import connection
        with connection() as conn:
            conn.execute("UPDATE companies SET corp_code='00118804' WHERE id='dongjin'")
        with patch.object(DartClient,'disclosures',new=AsyncMock(side_effect=AssertionError('network called'))):
            self.assertTrue(asyncio.run(DartClient().document('dongjin',RECEIPT,'CFS',prefer_viewer=True))['documents'][0]['deduplicated'])
        with patch.object(DartClient,'sync',new=AsyncMock(side_effect=AssertionError('network called'))):
            result=self.client.post('/api/dart/collect',json={'company_id':'dongjin','start_year':2025,'end_year':2025,
                                      'scope':'CFS','only_missing':True}).json()
            self.assertEqual(result['results'][0]['status'],'reused')
        self.assertIsNone(DartClient.saved_period('dongjin',2025,4,'OFS',True,False))

    def test_collection_retries_missing_metrics_and_respects_cutoff_and_recheck(self):
        self.add_facts('dongjin',RECEIPT,2025,100e6)
        from ci_studio.db import connection
        with connection() as conn:
            conn.execute("UPDATE companies SET corp_code='00118804' WHERE id='dongjin'")
        body={'company_id':'dongjin','start_year':2025,'end_year':2025,
              'scope':'CFS','include_notes':False,'only_missing':True,'as_of':'2026-12-18'}
        with patch.object(DartClient,'sync',new=AsyncMock(return_value={'status':'collected','receipt':RECEIPT})) as collect:
            result=self.client.post('/api/dart/collect',json=body).json()
        collect.assert_awaited_once()
        self.assertEqual(result['status'],'partial_or_pending')
        self.assertNotEqual(result['results'][0]['coverage']['metrics']['capex'],'확인')
        self.add_facts('dongjin',RECEIPT,2025,100e6,{'operating_profit':10e6,'cfo':20e6,'capex':5e6})
        earlier='2025-12-31'
        with patch.object(DartClient,'sync',new=AsyncMock(return_value={'status':'after_cutoff','latest_receipt':RECEIPT})) as collect:
            result=self.client.post('/api/dart/collect',json=body|{'as_of':earlier}).json()
        self.assertEqual(collect.await_args.kwargs['as_of'],earlier)
        self.assertIsNone(result['results'][0]['coverage']['receipt'])
        corrected='20261210000088'
        with patch.object(DartClient,'sync',new=AsyncMock(return_value={'status':'revision_pending','receipt':corrected})) as collect:
            result=self.client.post('/api/dart/collect',json=body|{'recheck':True}).json()
        collect.assert_awaited_once()
        self.assertEqual(result['status'],'partial_or_pending')
        self.assertEqual(result['results'][0]['revision']['checked_receipt'],corrected)

    def test_cash_flow_falls_back_to_verified_same_receipt_cells(self):
        from ci_studio.db import connection
        with connection() as conn:
            conn.execute("UPDATE companies SET corp_code='00118804' WHERE id='dongjin'")
        amount={'rcept_no':RECEIPT,'thstrm_nm':'제 6 기','thstrm_amount':'100000000','sj_div':'IS',
                'account_id':'ifrs-full_Revenue','account_nm':'매출액','currency':'KRW'}
        source='''<html><body><table><tr><td>연결 현금흐름표</td></tr>
          <tr><td>제 6 기 2025.01.01 부터 2025.12.31 까지</td></tr>
          <tr><td>(단위 : 백만원)</td></tr></table>
          <table><tr><th>구분</th><th>제 6 기</th></tr>
          <tr><td>영업활동현금흐름</td><td>24</td></tr>
          <tr><td>투자활동현금흐름</td><td>(10)</td></tr>
          <tr><td>유형자산의 취득 (주13)</td><td>(8)</td></tr>
          <tr><td>무형자산의 취득 (주15)</td><td>(2)</td></tr></table></body></html>'''
        capture=AsyncMock(return_value=source)
        with patch.object(DartClient,'request',new=AsyncMock(return_value={'list':[amount]})), \
             patch.object(DartClient,'viewer_section',new=capture):
            response=self.client.post('/api/dart/collect',json={'company_id':'dongjin','start_year':2025,
                'end_year':2025,'as_of':'2026-12-18','include_notes':False})
        response.raise_for_status()
        self.assertEqual(sum(call.args==(RECEIPT,'연결현금흐름표') for call in capture.await_args_list),1)
        capture.assert_any_await(RECEIPT,'연결재무제표')
        coverage=response.json()['results'][0]['coverage']['metrics']
        self.assertEqual(coverage['capex'],'확인')
        self.assertEqual(coverage['cfo'],'확인')
        fin=self.client.get('/api/financials/dongjin',params={'year':2025,'as_of':'2026-12-18'}).json()
        self.assertEqual(fin['values']['fcf'],14e6)

    def test_new_revision_supersedes_saved_comparison_until_values_are_verified(self):
        from ci_studio.db import connection
        old='20260319000264'; new='20261217000005'
        self.add_facts('dongjin',old,2025,100e6,{'operating_profit':10e6,'cfo':20e6,'capex':5e6})
        with connection() as conn:
            conn.execute("UPDATE companies SET corp_code='00118804' WHERE id='dongjin'")
        response={'list':[{'rcept_no':old}]}
        filings=[{'rcept_no':new,'report_nm':'[기재정정] 사업보고서 (2025.12)'}]
        with patch.object(DartClient,'request',new=AsyncMock(return_value=response)), \
             patch.object(DartClient,'disclosures',new=AsyncMock(return_value=filings)), \
             patch.object(DartClient,'viewer_section',new=AsyncMock(return_value='<html><body>원문 미확인</body></html>')):
            result=self.client.post('/api/dart/collect',json={'company_id':'dongjin','start_year':2025,
                'end_year':2025,'as_of':'2026-12-18','recheck':True,'include_notes':False})
        result.raise_for_status()
        self.assertEqual(result.json()['results'][0]['status'],'revision_pending')
        request={'company_ids':['dongjin','soulbrain'],'start_year':2025,'end_year':2025,'scope':'CFS'}
        def series(as_of):
            comparison=self.client.post('/api/benchmark',json=request|{'as_of':as_of})
            comparison.raise_for_status()
            return comparison.json()['companies'][0]['series'][0]
        early=series('2026-12-16')
        self.assertIn('revenue',early['metrics'])
        pending=series('2026-12-18')
        self.assertEqual(pending['revision_pending']['receipt'],new)
        self.assertEqual(pending['metrics'],{})

    def test_report_comparison_uses_selected_scope_and_all_years(self):
        for cid,mult in [('dongjin',1),('soulbrain',2)]:
            for year in (2024,2025):
                self.add_facts(cid,f'{year+1}0319000264',year,100e8*mult,
                               {'cfo':20e8*mult,'capex':10e8*mult},'OFS')
        result=self.client.post('/api/reports',json={'company_id':'dongjin','peer_ids':['soulbrain'],'scope':'OFS',
            'start_year':2024,'end_year':2025,'as_of':'2026-12-18','sections':['comparison'],'benchmark_metric':'fcf'})
        result.raise_for_status()
        comparison=next(s for s in result.json()['sections'] if s['key']=='comparison')
        self.assertIn('별도재무제표',comparison['blocks'][0]['text'])
        chart=next(block for block in comparison['blocks'] if block['type']=='chart')
        self.assertEqual(chart['categories'],['2024','2025'])
        self.assertEqual([line['values'] for line in chart['series']],[[10.0,10.0],[20.0,20.0]])
        self.assertTrue(chart['evidence_cells'])

    def test_event_followup_needs_verified_outcome_and_uses_cutoff_facts(self):
        self.add_facts('dongjin','20240314001382',2023,80e6)
        self.add_facts('dongjin','20250319000732',2024,85e6)
        base={'company_id':'dongjin','as_of':'2024-07-01','followup_until':'2025-07-01'}
        response=self.client.post('/api/backtest/replay',json={'samples':[base]})
        response.raise_for_status()
        self.assertIn('미발생 검토',response.json()['details'][0]['excluded'])
        response=self.client.post('/api/backtest/replay',json={'samples':[base|{'confirmed_no_event':True}]})
        response.raise_for_status()
        detail=response.json()['details'][0]
        self.assertEqual(detail['year'],2023)
        self.assertEqual(detail['grade'],'평가 유보')
        self.assertIsNone(response.json()['false_positive_rate'])
