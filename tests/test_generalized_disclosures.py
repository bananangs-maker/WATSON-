"""Source-derived regression fixtures; issuers/numbers are test inputs only.

2025 public report shapes: Kolon TissueGene (2026-03-18), Purit
(2026-03-12), SK hynix (2026-03-17). Minimal reconstructed tables,
not live end-to-end tests.
"""
import unittest
from ci_studio import disclosure_detail as d, dart_viewer as v, job_progress
from ci_studio.parsing import parse_notes, dart_facts

def notes(h):
    return [n|{'document_id':1,'receipt':'20260318001341','url':'https://dart.fss.or.kr/'} for n in parse_notes(h)]

RD='<h2>연구개발활동</h2><p>(단위: 백만원)</p><table><thead><tr><th colspan="2">구분</th><th>2025년 (제27기)</th><th>2024년 (제26기)</th><th>2023년 (제25기)</th></tr></thead><tbody><tr><td colspan="2">자산 처리</td><td>115,446</td><td>93,048</td><td>56,704</td></tr><tr><td rowspan="2">비용 처리</td><td>제조원가</td><td>-</td><td>-</td><td>-</td></tr><tr><td>판관비</td><td>8,549</td><td>5,612</td><td>5,635</td></tr><tr><td colspan="2">연구개발비용 계</td><td>123,995</td><td>98,660</td><td>62,339</td></tr><tr><td colspan="2">국가보조금</td><td>-</td><td>-</td><td>-</td></tr><tr><td colspan="2">합 계 (매출액 대비 비율)</td><td>123,995 (2,404%)</td><td>98,660 (1,945%)</td><td>62,339 (1,682%)</td></tr></tbody></table>'
MARKET='<h2>매출 및 수주상황</h2><p>(단위: 백만원)</p><table><thead><tr><th>사업부문</th><th>매출유형</th><th>품목</th><th></th><th>2025년 (제27기)</th></tr></thead><tbody><tr><td rowspan="3">바이오사업</td><td rowspan="3">기술수출</td><td rowspan="3">TG-C</td><td>본국내</td><td>-</td></tr><tr><td>수출</td><td>-</td></tr><tr><td>합계</td><td>-</td></tr><tr><td rowspan="3">복합유통사업</td><td rowspan="3">상품 판매</td><td rowspan="3">건강기능 식품 등</td><td>본국내</td><td>5,159</td></tr><tr><td>수출</td><td>-</td></tr><tr><td>합계</td><td>5,159</td></tr><tr><td rowspan="3" colspan="3">합계</td><td>본국내</td><td>5,159</td></tr><tr><td>수출</td><td>-</td></tr><tr><td>합계</td><td>5,159</td></tr></tbody></table><p>주1) 바이오사업의 본국내는 미국을 뜻하며, 복합유통사업부문의 본국내는 한국을 뜻합니다.</p>'

class GeneralizedDisclosureTests(unittest.TestCase):
    def test_tissuegene_and_purit_absence_variants(self):
        for phrase in ['해당사항이 없습니다','당사는 보고서 작성기준일 현재 해당사항 없습니다.','해당 사항 없음','작성 대상이 아닙니다']:
            self.assertTrue(v.statement_absent('<p>'+phrase+'</p>'))
        self.assertFalse(v.statement_absent('<p>해당사항이 없습니다</p><table><tr><th>계정</th><th>당기</th></tr><tr><td>매출</td><td>12</td></tr></table>'))
        self.assertFalse(v.statement_absent('<p>오류: 페이지 접근 실패</p>'))
        self.assertTrue(v.statement_has_amounts('<table><tr><td>계정</td><td>당기</td></tr><tr><td>매출</td><td>12</td></tr></table>'))

    def test_actual_rd_shape_with_compound_cell_three_periods(self):
        vals={2025:{'revenue':5158704828},2024:{'revenue':5073436820},2023:{'revenue':3706058990}}
        result=d.operations({2025:notes(RD)},{},vals,lambda *_:[],{},'OFS')
        self.assertTrue(all(r['rd_ratio_verified'] for r in result))
        self.assertEqual([result[0]['rd'][k]['value'] for k in ('rd_total','rd_ratio','rd_capitalized','rd_expense')],[123995e6,2404,115446e6,8549e6])
        self.assertFalse(d.operations({2025:notes(RD.replace('2,404%','2,000%'))},{},vals,lambda *_:[],{},'OFS')[0]['rd_ratio_verified'])
        # USD-only data must not be relabeled as KRW.
        self.assertEqual(d.operations({2025:notes(RD.replace('백만원','USD 1,000'))},{},vals,lambda *_:[],{},'OFS')[0]['rd'],{})

    def test_home_market_note_reconciles_explicit_country_and_zero_segment(self):
        total={'revenue':5158704828,'operating_profit':None}
        candidates=d.business_report_candidates(notes(MARKET),2025)
        geo=d.select_breakdown(candidates,'geography',2025,total)
        self.assertTrue(geo['reconciled'])
        self.assertEqual(geo['revenue']['한국']['value'],5159e6)
        self.assertEqual(geo['revenue']['미국']['value'],0)
        seg=d.select_breakdown(candidates,'segment',2025,total)
        self.assertEqual(seg['revenue']['바이오사업']['value'],0)
        self.assertIsNone(d.select_breakdown(d.business_report_candidates(notes(MARKET.split('<p>주1)')[0]),2025),'geography',2025,total))
        self.assertIsNone(d.select_breakdown(d.business_report_candidates(notes(MARKET.replace('<td>수출</td><td>-</td>','<td>수출</td><td></td>',1)),2025),'geography',2025,total))

    def test_foreign_amount_diagnostic_not_fabricated_won(self):
        self.assertEqual(v.statement_foreign_currencies('<p>단위 : USD</p>'),['USD'])
        facts,_=dart_facts([{'currency':'USD','sj_div':'IS','account_id':'ifrs-full_Revenue','thstrm_amount':'100'}],2025,4,'OFS')
        self.assertEqual(facts,[])

    def test_progress_trace_is_bounded_and_not_repeated(self):
        with job_progress.track(293):
            for i in range(10):job_progress.step('business',f'stage {i}',period='2025')
            job_progress.step('business','stage 9',period='2025')
            actual=job_progress.snapshot(293)[0]
            self.assertEqual(actual['label'],'stage 9')
            self.assertEqual([r['label'] for r in actual['history']],['stage 3','stage 4','stage 5','stage 6','stage 7','stage 8'])
        self.assertEqual(job_progress.snapshot(293),[])
