import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ci_studio.dart import DartClient
from ci_studio.dart_viewer import audit_statements
from ci_studio.db import connection, init
from ci_studio.filing_analysis import build
from ci_studio.finance import Financials
from ci_studio.parsing import dart_facts, parse_notes
from ci_studio.seed import seed

RECEIPT = '20260414001886'
AUDIT = """
<html><body><p>(첨부)연결재무제표</p>
<table><tr><td>연 결 포 괄 손 익 계 산 서</td></tr>
<tr><td>제35(당)기 2025년 1월 1일부터 2025년 12월 31일까지</td></tr>
<tr><td>제34(전)기 2024년 1월 1일부터 2024년 12월 31일까지</td></tr>
<tr><td>(단위 : 천원)</td></tr></table>
<table><thead><tr><th>과목</th><th>주석</th><th colspan="2">제35(당)기</th><th colspan="2">제34(전)기</th></tr></thead>
<tr><td>I. 매출액</td><td>17</td><td></td><td>404,000</td><td></td><td>300,000</td></tr>
<tr><td>II. 매출원가</td><td>18</td><td>320,000</td><td></td><td>220,000</td><td></td></tr>
<tr><td>III. 영업이익</td><td></td><td></td><td>20,000</td><td></td><td>35,000</td></tr>
</table>
<p class="section-2">주석</p><p>1. 차입금</p>
<p>단위: 천원</p><table><thead><tr><th>항목</th><th>당기</th><th>전기</th></tr></thead>
<tr><td>단기차입금</td><td>15,000</td><td>10,000</td></tr></table>
</body></html>
"""
CASH_FLOW = """
<p>연 결 현 금 흐 름 표</p>
<table><tr><td>제35기 2025년 12월 31일</td><td>제34기 2024년 12월 31일</td><td>(단위: 천원)</td></tr></table>
<table><thead><tr><th>과목</th><th>당기</th><th>전기</th></tr></thead>
<tr><td>영업활동으로 인한 현금흐름</td><td>95,000</td><td>99,000</td></tr>
<tr><td>투자활동으로 인한 현금흐름</td><td>(115,000)</td><td>(101,000)</td></tr>
<tr><td>유형자산의 처분</td><td>5,000</td><td></td></tr>
<tr><td>유형자산의 취득</td><td>(120,000)</td><td>100,000</td></tr>
<tr><td>무형자산의 취득</td><td>-</td><td>(1,000)</td></tr>
<tr><td>유무형자산 취득대금의 선급</td><td>(500)</td><td>-</td></tr>
<tr><td>재무활동으로 인한 현금흐름</td><td>30,000</td><td>10,000</td></tr>
</table>
"""


class AuditFallback(unittest.IsolatedAsyncioTestCase):
    async def test_no_structured_financials_uses_matching_audit_with_original_evidence(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'CI_DATA_DIR': tmp, 'CI_ENABLE_DEMO': 'false'}):
            init()
            seed()
            with connection() as conn:
                conn.execute("UPDATE companies SET corp_code='12345678' WHERE id='jaewon'")
            filings = [
                {'rcept_no': '20260414001883', 'report_nm': '감사보고서 (2025.12)'},
                {'rcept_no': RECEIPT, 'report_nm': '연결감사보고서 (2025.12)'},
                {'rcept_no': '20260914001886', 'report_nm': '연결감사보고서 (2024.12)'},
            ]
            with patch.object(DartClient, 'request', new=AsyncMock(return_value={'status': '013', 'list': []})), \
                 patch.object(DartClient, 'disclosures', new=AsyncMock(return_value=filings)), \
                 patch.object(DartClient, 'viewer_section', new=AsyncMock(return_value=AUDIT)) as viewer:
                result = await DartClient().sync('jaewon', 2025, 4, 'CFS')
                viewer.assert_awaited_once_with(RECEIPT, '연결재무제표')
            self.assertEqual(result['basis'], 'audit')
            current = build('jaewon', '2026-12-17', 2025)
            self.assertEqual(current['financials']['values']['revenue'], 404_000_000)
            self.assertEqual(current['series'][-2]['values']['revenue'], 300_000_000)
            self.assertEqual(current['statements'][0]['receipt'], RECEIPT)
            self.assertIn('/td[4]', current['statements'][0]['locator'])
            self.assertEqual(current['coverage']['notes'], 1)
            self.assertEqual(build('jaewon', '2026-12-17', 2024)['coverage']['notes'], 0)
            self.assertIsNone(build('jaewon', '2026-12-17', 2025, scope='OFS')['financials']['values']['revenue'])

    def test_unknown_period_or_scope_does_not_create_financial_values(self):
        self.assertEqual(audit_statements(AUDIT, 2026, 'CFS'), ([], []))
        self.assertEqual(audit_statements(AUDIT, 2025, 'OFS'), ([], []))

    def test_older_audit_heading_and_period_unit_are_in_separate_elements(self):
        source = AUDIT.replace('<table><tr><td>연 결 포 괄 손 익 계 산 서</td></tr>',
                               '<p>연 결 포 괄 손 익 계 산 서</p><table>')
        rows, facts = audit_statements(source, 2025, 'CFS')
        self.assertEqual(len(rows), 3)
        revenue = next(fact for fact in facts if fact['metric'] == 'revenue' and fact['fiscal_year'] == 2025)
        self.assertEqual(revenue['value'], 404_000_000)
        self.assertTrue(revenue['locator'].endswith('/td[4]'))

    def test_html_doctype_with_system_in_business_text_is_accepted(self):
        source = '<!DOCTYPE HTML PUBLIC "public" "http://example.invalid/html.dtd"><h2>재무 위험</h2><p>System LSI</p>'
        self.assertEqual(len(parse_notes(source)), 1)
        with self.assertRaises(ValueError):
            parse_notes('<!DOCTYPE DOCUMENT SYSTEM "http://example.invalid/external.dtd"><h2>주석</h2>')

    def test_audit_capex_uses_signed_outflows_and_printed_nil_but_excludes_disposals_and_advances(self):
        source = AUDIT.replace('<p class="section-2">주석</p>', CASH_FLOW + '<p class="section-2">주석</p>')
        _, facts = audit_statements(source, 2025, 'CFS')
        by_key = {(fact['fiscal_year'], fact['metric']): fact for fact in facts}
        capex = by_key[2025, 'capex']
        self.assertEqual(capex['value'], 120_000_000)
        self.assertEqual(by_key[2024, 'capex']['value'], 101_000_000)
        self.assertEqual(by_key[2025, 'capex_advance']['value'], 500_000)
        self.assertEqual(by_key[2025, 'capex_intangible']['value'], 0)
        self.assertIn('공시 표시값 -', by_key[2025, 'capex_intangible']['method'])
        self.assertIn(' + ', capex['locator'])

    def test_structured_capex_requires_both_cash_acquisition_rows_in_same_period(self):
        ppe = {'account_id':'ifrs-full_PurchaseOfPropertyPlantAndEquipment','sj_div':'CF','thstrm_amount':'-120'}
        intangible = {'account_id':'ifrs-full_PurchaseOfIntangibleAssets','sj_div':'CF','thstrm_amount':'15'}
        facts, _ = dart_facts([ppe,intangible],2025,3,'CFS')
        total = next(fact for fact in facts if fact['metric']=='capex')
        self.assertEqual((total['value'],total['basis'],total['scope']),(135,'ytd','CFS'))
        for unknown in ([],[intangible|{'thstrm_amount':''}],[intangible|{'sj_div':'BS'}]):
            facts, _ = dart_facts([ppe]+unknown,2025,3,'CFS')
            self.assertEqual({fact['metric'] for fact in facts},{'capex_ppe'})

    def test_incomplete_comparatives_cannot_replace_a_complete_capex_breakdown(self):
        facts = [dict(id=i,document_id=doc,published_at=date,metric=metric,fiscal_year=2025,quarter=4,basis='ytd',value=value)
                 for i,(doc,date,metric,value) in enumerate([(1,'2026-04-01','capex_ppe',120),
                      (1,'2026-04-01','capex_intangible',15),(1,'2026-04-01','capex',135),
                      (2,'2027-04-01','capex_ppe',150)])]
        values = Financials(facts).report(2025,4,'annual')['values']
        self.assertEqual(values['capex_ppe']+values['capex_intangible'],values['capex'])
