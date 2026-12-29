import unittest, tempfile, os
import httpx
from unittest.mock import patch, AsyncMock
from datetime import date
from fastapi.testclient import TestClient
from ci_studio import disclosure_detail, v2_analysis, v2_routes, db, external_data
from ci_studio.parsing import parse_notes
from ci_studio.app import app

def notes(content):
    return [n|{'document_id':1,'receipt':'20260331000000','url':'https://dart.fss.or.kr/'} for n in parse_notes(content)]

class ReportSales(unittest.TestCase):
    def test_explicit_product_table_requires_reconciliation(self):
        html='<h2>주요 제품 및 서비스</h2><p>(단위 : 백만원, %)</p><table><thead><tr><th>사업부문</th><th>매출액</th><th>비율</th></tr></thead><tr><td>A</td><td>97</td><td>97</td></tr><tr><td>B</td><td>3</td><td>3</td></tr><tr><td>합계</td><td>100</td><td>100</td></tr></table>'
        candidates=disclosure_detail.business_report_candidates(notes(html),2025)
        totals={'revenue':100e6,'operating_profit':None}
        verified=disclosure_detail.add_report_breakdown({},candidates,2025,totals)
        chosen=disclosure_detail.select_breakdown(verified,'product',2025,totals)
        self.assertTrue(chosen['reconciled'])
        self.assertEqual(chosen['revenue']['A']['value'],97e6)
        self.assertFalse(disclosure_detail.add_report_breakdown({},candidates,2025,totals|{'revenue':150e6}))
    def test_merged_export_total_block_does_not_double_count(self):
        html='<h2>매출 및 수주상황</h2><p>(단위 : 백만원)</p><table><thead><tr><th>사업부문</th><th>매출유형</th><th colspan="2">품목</th><th>제14기</th><th>제13기</th></tr></thead><tr><td>A</td><td>제품</td><td colspan="2">내수</td><td>20</td><td>10</td></tr><tr><td rowspan="4" colspan="2">합 계</td><td colspan="2">내수</td><td>20</td><td>10</td></tr><tr><td rowspan="2">수출</td><td>A</td><td>70</td><td>70</td></tr><tr><td>B</td><td>10</td><td>10</td></tr><tr><td colspan="2">계</td><td>100</td><td>90</td></tr></table>'
        c=disclosure_detail.business_report_candidates(notes(html),2025)
        result=disclosure_detail.select_breakdown(c,'geography',2025,{'revenue':100e6,'operating_profit':None})
        self.assertTrue(result['reconciled'])
        self.assertEqual(result['revenue']['수출']['value'],80e6)
        self.assertEqual(len(result['revenue']['수출']['components']),2)
        self.assertEqual(result['revenue']['내수']['value'],20e6)
    def test_valuation_ttm_denominators_used_even_on_quarter_view(self):
        data={'period':'quarter','rows':[{'date':'2025-09-30','year':2025,'quarter':3,'values':{'parent_equity':50,'net_debt':20},
              'valuation_inputs':{'parent_income':-5,'revenue':100,'cfo':25,'ebitda':10}}]}
        result=v2_analysis.merge_market(data,{'2025-09-30':{'market_cap':200,'close':1}})['rows'][0]['values']
        self.assertIsNone(result['per'])
        self.assertEqual(result['pbr'],4)
        self.assertEqual(result['psr'],2)
        self.assertEqual(result['pcr'],8)
        self.assertEqual(result['ev_ebitda'],22)

class AutoPreparation(unittest.TestCase):
    def test_latest_first_and_future_not_requested(self):
        context=v2_routes.Context(company_id='enchem',as_of=date(2026,8,1),year=2026,quarter=3,period='ttm',start_year=2025)
        periods=v2_routes.prepare_periods(context,'business')
        self.assertEqual(periods[0],(2026,2))
        self.assertIn((2024,4),periods)
        self.assertNotIn((2026,3),periods)
    def test_prepare_is_idempotent_and_never_collects_demo(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'CI_DATA_DIR':folder,'CI_REQUIRE_AUTH':'false'}),TestClient(app) as client,patch.object(v2_routes,'prepare_data',new_callable=AsyncMock) as prepare:
            prepare.return_value={'collected':1,'errors':[]}
            payload={'company_id':'enchem','as_of':'2026-12-23','year':2025,'quarter':4,'scope':'CFS','period':'annual','start_year':2021,'demo':False}
            one=client.post('/api/v2/prepare/market',json=payload)
            self.assertEqual(one.status_code,200,one.text)
            two=client.post('/api/v2/prepare/market',json=payload)
            self.assertEqual(two.json()['job_id'],one.json()['job_id'])
            self.assertEqual(prepare.await_count,1)
            self.assertEqual(client.post('/api/v2/prepare/market',json=payload|{'demo':True}).status_code,422)


class MarketCollection(unittest.IsolatedAsyncioTestCase):
    async def test_period_error_does_not_discard_older_quotes(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'CI_DATA_DIR':folder}):
            db.init()
            ctx=v2_routes.Context(company_id='enchem',as_of=date(2026,12,23),year=2025,quarter=4,period='annual',start_year=2024)
            quote={'market':'KOSDAQ','date':'2024-12-30','market_cap':100,'close':10}
            # Real transport is not needed here; avoid local proxy settings.
            pool=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(500)))
            with patch.object(v2_routes.httpx,'AsyncClient',return_value=pool),patch.object(external_data,'quote_at',new_callable=AsyncMock,side_effect=[external_data.SourceError('일시적 요청 오류','request'),quote]) as read:
                result=await v2_routes.collect_market(ctx,{'stock_code':'348370'})
            self.assertEqual(result['collected'],1)
            self.assertEqual([x.kwargs['client'] for x in read.await_args_list],[pool,pool])
            self.assertTrue(pool.is_closed)
            self.assertEqual(db.setting('v2_quotes:enchem')['2024-12-31'],quote)
            self.assertIn('일시적 요청 오류',db.setting('v2_market_errors:enchem')['2025-12-31'])
