"""Regression fixtures reflect actual DART table layouts, with synthetic figures."""
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch

from ci_studio.dart import DartClient
from ci_studio.dart_viewer import audit_statements
from ci_studio.db import init, connection
from ci_studio.disclosure_detail import business_report_candidates, select_breakdown
from ci_studio.parsing import parse_notes
from ci_studio.v2_analysis import build

MARCH = """<html><body>
<p>연 결 손 익 계 산 서</p>
<table><tr><td>제 36(당) 기 2025년 4월 1일부터 2026년 3월 31일까지
제 35(전) 기 2024년 4월 1일부터 2025년 3월 31일까지 (단위 : 원)</td></tr></table>
<table><tr><th>과목</th><th>제 36(당) 기</th><th>제 35(전) 기</th></tr>
<tr><td>I.매출액(주7)</td><td>400000</td><td>350000</td></tr>
<tr><td>II.매출원가(주7,23)</td><td>(300000)</td><td>(250000)</td></tr>
<tr><td>III.영업이익(주7)</td><td>100000</td><td>100000</td></tr></table>
</body></html>"""

NUMBERED = """<html><body><p>4-2. 포괄손익계산서</p>
<table><tr><td>포괄손익계산서 제 16 기 2025.01.01 부터 2025.12.31 까지
제 15 기 2024.01.01 부터 2024.12.31 까지
제 14 기 2023.01.01 부터 2023.12.31 까지 (단위 : 원)</td></tr></table>
<table><tr><th></th><th>제 16 기</th><th>제 15 기</th><th>제 14 기</th></tr>
<tr><td>수익(매출액)</td><td>400000</td><td>350000</td><td>300000</td></tr>
<tr><td>영업이익</td><td>100000</td><td>90000</td><td>80000</td></tr></table></body></html>"""

PRODUCT = """<h2>주요 제품 및 서비스</h2><p>(단위: 백만원)</p>
<table><tr><th rowspan="2">품목</th><th colspan="2">2025년</th><th colspan="2">2024년</th></tr>
<tr><th>매출액</th><th>비중</th><th>매출액</th><th>비중</th></tr>
<tr><td>제품 A</td><td>300</td><td>75%</td><td>200</td><td>66.7%</td></tr>
<tr><td>제품 B</td><td>100</td><td>25%</td><td>100</td><td>33.3%</td></tr>
<tr><td>합계</td><td>400</td><td>100%</td><td>300</td><td>100%</td></tr>
</table>"""


class CollectionRecovery(unittest.IsolatedAsyncioTestCase):
    def test_real_layout_variants(self):
        _,facts=audit_statements(MARCH,2026,'CFS',3)
        keyed={(f['fiscal_year'],f['metric']):f['value'] for f in facts}
        self.assertEqual(keyed[2026,'revenue'],400000)
        self.assertEqual(keyed[2026,'cogs'],300000)
        self.assertEqual(keyed[2025,'revenue'],350000)
        self.assertEqual(audit_statements(MARCH,2026,'CFS',12),([],[]))
        self.assertEqual(audit_statements(MARCH,2026,'OFS',3),([],[]))
        _,facts=audit_statements(NUMBERED,2025,'OFS')
        self.assertEqual(next(f['value'] for f in facts if f['fiscal_year']==2025 and f['metric']=='revenue'),400000)

    def test_multilevel_explicit_periods(self):
        notes=[n|{'document_id':1,'receipt':'20260312000650','url':'https://dart.fss.or.kr/'} for n in parse_notes(PRODUCT)]
        candidates=business_report_candidates(notes,2025)
        for y,revenue in ((2025,400e6),(2024,300e6)):
            selected=select_breakdown(candidates,'product',y,{'revenue':revenue,'operating_profit':None})
            self.assertTrue(selected['reconciled'])
            self.assertEqual(len(selected['revenue']),2)
        self.assertFalse(select_breakdown(candidates,'product',2025,{'revenue':900e6,'operating_profit':None})['reconciled'])

    async def test_unlisted_fiscal_end_and_no_false_quarter(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'CI_DATA_DIR':tmp}):
            init()
            with connection() as conn:
                conn.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('audit','테스트','12345678','')")
            client=DartClient()
            client.request=AsyncMock(return_value={'status':'013','list':[]})
            client.disclosures=AsyncMock(return_value=[{'report_nm':'연결감사보고서 (2026.03)','rcept_no':'20260710000292'}])
            client.viewer_section=AsyncMock(return_value=MARCH)
            result=await client.sync('audit',2026,4,'CFS','2026-12-24')
            self.assertEqual(result['fiscal_end'],'2026-03-31')
            row=build('audit','2026-12-24',2026,4,'annual','CFS',False,2026)['rows'][0]
            self.assertEqual(row['date'],'2026-03-31')
            self.assertEqual(row['values']['revenue'],400000)
            quarters=build('audit','2026-12-24',2026,4,'quarter','CFS',False,2026)['rows']
            self.assertTrue(all(r['values']['revenue'] is None for r in quarters))
            self.assertIsNone(build('audit','2026-06-30',2026,4,'annual','CFS',False,2026)['rows'][0]['values']['revenue'])

    async def test_listed_no_consolidated_not_mislabeled(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'CI_DATA_DIR':tmp}):
            init()
            with connection() as conn:
                conn.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('listed','테스트','12345678','123456')")
            client=DartClient()
            client.request=AsyncMock(return_value={'status':'013','list':[]})
            client.periodic_filing=AsyncMock(return_value={'rcept_no':'20260312000650','report_nm':'사업보고서 (2025.12)'})
            async def section(receipt,title):
                return '<p>당사는 보고서 작성기준일 현재 해당사항 없습니다.</p>' if title=='연결재무제표' else NUMBERED
            client.viewer_section=section
            result=await client.sync('listed',2025,4,'CFS','2026-12-24')
            self.assertEqual((result['status'],result['available_scope']),('scope_mismatch','OFS'))
            saved=client.period_coverage('listed',2025,4,'CFS',False,False,'2026-12-24')
            self.assertEqual(saved['scope_status'],'scope_mismatch')
            calls=client.request.await_count
            repeat=await client.sync('listed',2025,4,'CFS','2026-12-24')
            self.assertEqual(repeat['status'],'scope_mismatch')
            self.assertEqual(client.request.await_count,calls)
            self.assertIsNone(build('listed','2026-12-24',2025,4,'annual','CFS',False,2025)['rows'][0]['values']['revenue'])
            self.assertEqual((await client.sync('listed',2025,4,'OFS','2026-12-24'))['status'],'collected')
            self.assertEqual(build('listed','2026-12-24',2025,4,'annual','OFS',False,2025)['rows'][0]['values']['revenue'],400000)
