import unittest

from ci_studio.disclosure_detail import (
    breakdown_series, business_candidates, cash_note_cells, cash_statement_cells, operations, select_breakdown,
)
from ci_studio.parsing import parse_notes


def notes(content, document=1):
    return [note | {'document_id': document, 'receipt': '20260310002820', 'url': 'https://dart.fss.or.kr/'}
            for note in parse_notes(content)]


class BusinessBreakdownTests(unittest.TestCase):
    def test_intersegment_elimination_and_partial_operating_profit(self):
        source = """<h2>영업부문</h2><p>당기 (단위 : 백만원)</p><table>
        <thead><tr><th></th><th colspan="2">영업부문</th><th>내부거래 조정 등</th><th>기업 전체 총계 합계</th></tr>
        <tr><th></th><th>소재</th><th>임대</th><th>부문 합계</th><th>기업 전체 총계 합계</th></tr></thead>
        <tr><td>매출액</td><td>100</td><td>10</td><td>(5)</td><td>105</td></tr>
        <tr><td>영업이익</td><td>12</td><td>2</td><td>0</td><td>22</td></tr></table>"""
        totals = {2025: {'revenue': 105e6, 'operating_profit': 22e6}}
        evidence = {}
        options = business_candidates(notes(source), 2025)
        result = breakdown_series({2025: options}, totals, lambda *_: [], evidence)[0]['years'][0]
        self.assertIn('합계와 연결 영업이익에 차이', result['status'])
        self.assertIsNone(result['rows'][0]['share'])
        self.assertEqual(result['rows'][0]['profit']['value'], 12e6)
        self.assertEqual(result['rows'][-1]['revenue']['value'], -5e6)
        self.assertEqual(evidence[result['rows'][0]['profit']['evidence_ids'][0]]['raw'], '12')
        self.assertFalse(select_breakdown(options, 'segment', 2025, totals[2025] | {'revenue': 115e6})['reconciled'])

    def test_crossed_segment_region_and_country_tables(self):
        source = """<h2>영업부문별 정보</h2><p>당기 (단위: 천원)</p>
        <table><thead><tr><th></th><th colspan="5">지역</th><th>지역합계</th></tr>
        <tr><th></th><th colspan="3">국내지역</th><th colspan="2">해외지역</th><th>지역합계</th></tr>
        <tr><th></th><th colspan="2">부문</th><th>부문합계</th><th>부문</th><th>부문합계</th><th>지역합계</th></tr>
        <tr><th></th><th>전자재료</th><th>기타</th><th>부문합계</th><th>전자재료</th><th>부문합계</th><th>합계</th></tr></thead>
        <tr><td>고객과의 계약에서 생기는 수익</td><td>80</td><td>0</td><td>80</td><td>20</td><td>20</td><td>100</td></tr></table>
        <p>당기 (단위: 천원)</p><table><thead><tr><th></th><th colspan="3">지역</th><th>지역합계</th></tr>
        <tr><th></th><th>본사소재지국가</th><th colspan="2">외국</th><th>지역합계</th></tr>
        <tr><th></th><th></th><th>중국</th><th>미국</th><th></th></tr></thead>
        <tr><td>고객과의 계약에서 생기는 수익</td><td>80</td><td>12</td><td>8</td><td>100</td></tr></table>"""
        candidates = business_candidates(notes(source), 2025)
        totals = {'revenue': 100000, 'operating_profit': None}
        segment = select_breakdown(candidates, 'segment', 2025, totals)
        geography = select_breakdown(candidates, 'geography', 2025, totals)
        self.assertTrue(segment['reconciled'])
        self.assertTrue(geography['reconciled'])
        self.assertEqual({k: v['value'] for k, v in segment['revenue'].items()},
                         {'국내지역 · 전자재료': 80000, '국내지역 · 기타': 0, '해외지역 · 전자재료': 20000})
        self.assertEqual({k: v['value'] for k, v in geography['revenue'].items()},
                         {'본사소재지국가': 80000, '중국': 12000, '미국': 8000})

    def test_crossed_interim_uses_cumulative_only(self):
        source = """<h2>영업부문별 정보</h2><p>당분기 (단위: 천원)</p>
        <table><thead><tr><th></th><th colspan="8">지역</th><th colspan="2">지역합계</th></tr>
        <tr><th></th><th colspan="4">국내지역</th><th colspan="4">해외지역</th><th colspan="2">지역합계</th></tr>
        <tr><th></th><th colspan="2">부문</th><th colspan="2">부문합계</th><th colspan="2">부문</th><th colspan="2">부문합계</th><th colspan="2">지역합계</th></tr>
        <tr><th></th><th colspan="2">전자재료</th><th colspan="2">부문합계</th><th colspan="2">전자재료</th><th colspan="2">부문합계</th><th colspan="2">합계</th></tr>
        <tr><th></th>""" + '<th>3개월</th><th>누적</th>' * 5 + """</tr></thead>
        <tr><td>고객과의 계약에서 생기는 수익</td><td>30</td><td>80</td><td>30</td><td>80</td><td>10</td><td>20</td><td>10</td><td>20</td><td>40</td><td>100</td></tr></table>"""
        candidates = business_candidates(notes(source), 2026)
        totals = {'revenue': 100000, 'operating_profit': None}
        segment = select_breakdown(candidates, 'segment', 2026, totals)
        self.assertTrue(segment['reconciled'])
        self.assertEqual(segment['revenue']['국내지역 · 전자재료']['value'], 80000)
        self.assertEqual(segment['revenue']['해외지역 · 전자재료']['value'], 20000)
        self.assertEqual(segment['total']['value'], 100000)

    def test_recast_previous_period_with_new_geography_basis(self):
        def source(basis, current, previous):
            return f"""<h2>지역별 매출</h2><p>{basis} 기준으로 분류합니다. (단위 : 백만원)</p>
            <table><thead><tr><th>지역</th><th>당기 외부매출</th><th>전기 외부매출</th></tr></thead>
            <tr><td>국내</td><td>{current}</td><td>{previous}</td></tr>
            <tr><td>해외</td><td>{120-current}</td><td>{100-previous}</td></tr>
            <tr><td>합계</td><td>120</td><td>100</td></tr></table>"""
        older = source('고객 소재지', 75, 70).replace('<td>45</td>', '<td>25</td>').replace('<td>120</td>', '<td>100</td>')
        history = {2024: business_candidates(notes(older), 2024),
                   2025: business_candidates(notes(source('각 법인의 소재지', 80, 60), 2), 2025)}
        values = {2024: {'revenue': 100e6, 'operating_profit': None},
                  2025: {'revenue': 120e6, 'operating_profit': None}}
        evidence = {}
        region = breakdown_series(history, values, lambda *_: [], evidence)[2]
        self.assertIn('이후 공시의 비교표 적용', region['years'][0]['status'])
        self.assertEqual(region['years'][0]['basis'], '법인 소재지')
        self.assertEqual(region['bridges'][0]['effects'][0]['value'], 20e6)
        self.assertEqual(evidence[region['bridges'][0]['effects'][0]['evidence_ids'][0]]['document_id'], 2)


class CashDisclosureTests(unittest.TestCase):
    def test_working_capital_preserves_reported_cash_sign_and_activity(self):
        headings = ['Ⅰ. 영업활동으로 인한 현금흐름', '(3) 영업활동으로 인한 자산ㆍ부채의 변동', '재고자산의 증감',
                    'Ⅱ. 투자활동으로 인한 현금흐름', '재고자산의 증감']
        statements = [{'account_nm': name, 'thstrm_amount': value, 'sj_div': 'CF', 'currency': 'KRW',
                       'locator': 'list[0]', 'document_id': 1, 'receipt': '20260310002820'}
                      for name, value in zip(headings, ('800', '(100)', '(150)', '50', '400'))]
        cells = cash_statement_cells(statements, 2025, {1: {'url': 'https://dart.fss.or.kr/'}})
        self.assertEqual(cells['wc_inventory'][0]['value'], -150)
        self.assertEqual(len(cells['wc_inventory']), 1)

    def test_cip_flow_requires_signed_rollforward_and_explicit_period(self):
        content = """<h2>유형자산</h2><p>(단위: 천원)</p>
        <table><thead><tr><th>당기</th><th>기초</th><th>취득(*1)</th><th>대체증감</th><th>기말</th></tr></thead>
        <tr><td>건설중인자산</td><td>100</td><td>30</td><td>(90)</td><td>40</td></tr></table>"""
        cells = cash_note_cells(notes(content), 2025, 2025)
        self.assertEqual(cells['cip_transfers'][0]['value'], -90000)
        self.assertNotIn('cip_transfers', cash_note_cells(notes(content.replace('<td>40', '<td>48')), 2025, 2025))


class OperationsTests(unittest.TestCase):
    def test_rd_ratio_uses_reported_gross_cost_and_keeps_unreported_capitalization_empty(self):
        content = """<h2>연구개발</h2><p>2025년(제57기) 당사 연구개발비용 (단위 : 백만원, %)</p>
        <table><thead><tr><th>과목</th><th>과목</th><th>제57기</th><th>제56기</th></tr></thead>
        <tr><td colspan="2">연구개발비용 총계</td><td>75</td><td>65</td></tr>
        <tr><td>회계 처리</td><td>연구개발비(비용)</td><td>70</td><td>60</td></tr>
        <tr><td colspan="2">연구개발비/매출액 비율 [연구개발비용 총계÷당기매출액×100]</td>
        <td>15.0%</td><td>13.0%</td></tr></table>"""
        values = {2025: {'revenue': 500e6}, 2024: {'revenue': 800e6}}
        current, prior = operations({2025: notes(content)}, {}, values, lambda *_: [], {})
        self.assertTrue(current['rd_ratio_verified'])
        self.assertFalse(prior['rd_ratio_verified'])
        self.assertEqual(current['rd']['rd_expense']['value'], 70e6)
        self.assertNotIn('rd_capitalized', current['rd'])
