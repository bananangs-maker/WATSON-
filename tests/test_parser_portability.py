"""Regression fixtures derived from diverse public filing structures.
Names/numbers retained only as test inputs; no issuer-specific parsing paths.
"""
import unittest
import tempfile
import os
from unittest.mock import patch
from datetime import date
from ci_studio.parsing import parse_notes
from ci_studio import disclosure_detail as D, production, executive_intelligence as E, liquidity

def notes(html):
    return [n|{'document_id':1,'receipt':'20260312001296','url':'https://dart.fss.or.kr/'} for n in parse_notes(html)]

def table(headers, rows):
    tr=lambda r,tag:'<tr>'+''.join(f'<{tag}>{x}</{tag}>' for x in r)+'</tr>'
    return '<table><thead>'+''.join(tr(r,'th') for r in headers)+'</thead><tbody>'+''.join(tr(r,'td') for r in rows)+'</tbody></table>'

def group_cube():
    return '<h2>3. 부문정보</h2><p>당기 (단위: 천원)</p>'+table([
        ['', '기업 전체 총계','기업 전체 총계','기업 전체 총계','기업 전체 총계 합계'],
        ['', '영업부문','영업부문','중요한 조정사항','기업 전체 총계 합계'],
        ['', '부문','부문','부문간 제거한 금액','기업 전체 총계 합계'],
        ['', '기초화학사업부','첨단소재사업부','부문 합계','기업 전체 총계 합계']],
        [['매출','100000','30000','(15000)','115000'],['영업이익(손실)','(9000)','2000','(1000)','(8000)'],
        ['감가상각비 및 무형상각비','8000','3000','500','11500']])

class PublicReportShapes(unittest.TestCase):
    def test_vertical_region_report_with_explicit_elimination(self):
        # The real XBRL cube uses five path columns then the amount.
        h='<h2>3. 부문정보</h2><p>당기 (단위: 천원)</p>'+table(
            [['','','','','','매출','집계 기준']],
            [['기업 전체 총계','영업부문','','지역','대한민국','14598594083',''],
             ['기업 전체 총계','영업부문','','지역','중국','528376398',''],
             ['기업 전체 총계','영업부문','','지역','유럽','460233592',''],
             ['기업 전체 총계','영업부문','','지역','미국','1062661854',''],
             ['기업 전체 총계','영업부문','','지역','아시아','3335726339',''],
             ['기업 전체 총계','영업부문','','지역','기타','11396795',''],
             ['기업 전체 총계','영업부문','','지역 합계','','19996989061',''],
             ['기업 전체 총계','중요한 조정사항','부문간 제거한 금액','지역 합계','', '(1513983746)',''],
             ['기업 전체 총계 합계','','','','','18483005315','지배기업 및 종속기업의 소재 국가 기준입니다.']])
        choices=D.business_candidates(notes(h),2025)
        result=D.select_breakdown(choices,'geography',2025,{'revenue':18483005315*1000,'operating_profit':None})
        self.assertIsNotNone(result)
        self.assertTrue(result['reconciled'])
        self.assertEqual(result['basis'],'법인 소재지')
        self.assertEqual(result['revenue']['미국']['value'],1062661854000)
        self.assertNotIn('지역합계',result['revenue'])

    def test_horizontal_xbrl_cube_and_da(self):
        n=notes(group_cube())
        result=D.select_breakdown(D.business_candidates(n,2025),'segment',2025,{'revenue':115000000,'operating_profit':-8000000})
        self.assertTrue(result['reconciled'])
        self.assertEqual(result['revenue']['내부거래 조정']['value'],-15000000)
        self.assertEqual(result['profit']['첨단소재사업부']['value'],2000000)
        self.assertEqual(D.combined_da(n[0],2025,115000000,-8000000)['value'],11500000)
        self.assertIsNone(D.combined_da(n[0],2025,115000000,-9000000))

    def test_product_scoped_other_and_signed_total(self):
        h='<h2>2. 주요 제품</h2><p>(단위: 백만원, %)</p>'+table(
            [['사업구분','주요 생산 품목','2025년','2025년'],['사업구분','주요 생산 품목','매출액','비중']],
            [['기초화학','PE','60','60'],['기초화학','기타','40','40'],['기초화학','소계','100','100'],
             ['첨단소재','PC','20','67'],['첨단소재','기타','10','33'],['첨단소재','소계','30','100'],
             ['연결 조정','연결 조정','△15',''],['합계','합계','115','']])
        n=notes(h)
        result=D.select_breakdown(D.business_report_candidates(n,2025),'product',2025,{'revenue':115e6,'operating_profit':None})
        self.assertTrue(result['reconciled'])
        self.assertEqual(result['revenue']['기초화학 · 기타']['value'],40e6)
        self.assertEqual(result['revenue']['첨단소재 · 기타']['value'],10e6)
        self.assertEqual(result['revenue']['내부거래 조정']['value'],-15e6)

    def test_subsidiary_r_and_d_is_not_parent(self):
        a='<h2>연구개발활동</h2><p>연구개발비용 (단위: 백만원)</p>'+table(
            [['과목','2025년','2024년','2023년']],
            [['연구개발비용','135072','148185','120369'],['(정부보조금)','2072','1234','2322'],
             ['연구개발비/매출액 비율','0.7%','0.7%','0.6%']])
        b='<h2>종속기업 연구개발</h2><p>연구개발비용 (단위: 천원)</p>'+table(
            [['과목','2025년','2024년','2023년']],
            [['Ⅰ. 연구개발비용 총액','19938236','20476200','17501462'],
             ['정부보조금','(174365)','(279352)','(307579)'],['연구개발비/매출액 비율','1.1%','1.2%','1.0%']])
        out=D.operations({2025:notes(a+b)},{},{2025:{'revenue':18483005315000}},lambda *_:[],{})[0]
        self.assertTrue(out['rd_ratio_verified'])
        self.assertEqual(out['rd']['rd_total']['value'],135072e6)
        self.assertEqual(out['rd']['rd_subsidy']['value'],2072e6)
        self.assertEqual(out['rd']['rd_ratio']['value'],.7)
        self.assertNotIn('rd_capitalized',out['rd'])

    def test_unmatched_ratio_cannot_pollute_company_total(self):
        h='<h2>종속기업 연구개발</h2><p>연구개발비용 (단위: 백만원)</p>'+table(
            [['과목','2025년']],[['연구개발비용','200'],['연구개발비/매출액 비율','1.1%']])
        out=D.operations({2025:notes(h)},{},{2025:{'revenue':2000e6}},lambda *_:[],{})[0]
        self.assertFalse(out['rd_ratio_verified'])
        self.assertEqual(out['rd'],{})
        self.assertEqual(out['rd_review']['rd_total']['value'],200e6)

    def test_da_from_saved_source_respects_revision_and_scope(self):
        from ci_studio import db,store
        from ci_studio.seed import seed
        from ci_studio.models import BundleIn
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'CI_DATA_DIR':temp,'CI_ENABLE_DEMO':'false'}):
            db.init();seed()
            def source(receipt,provider,pub,content='',facts=(),scope='CFS'):
                return store.save_bundle(BundleIn(document={'company_id':'enchem','provider':provider,
                    'title':'부문정보','url':'https://dart.fss.or.kr/','external_id':receipt,
                    'reference_date':'2025-12-31','published_at':pub,'scope':scope,'source_type':'기업 공시',
                    'content':content},facts=[{'metric':m,'fiscal_year':2025,'quarter':4,'basis':'ytd',
                    'scope':scope,'value':v,'state':'확인','locator':'fixture'} for m,v in facts],parse_notes=bool(content)))
            rc='20260312001296'
            source(rc,'OpenDART','2026-03-12',facts=[('revenue',115e6),('operating_profit',-8e6)])
            source(rc+':viewer-notes','OpenDART 원문','2026-03-12',group_cube())
            fin=store.financials('enchem','2026-03-13','CFS',True,False,True)
            self.assertEqual(fin.report(2025,4,'annual')['values']['ebitda'],3500000)
            self.assertIsNone(store.financials('enchem','2026-03-11','CFS',True,False,True).value('da',2025,4,'annual'))
            self.assertIsNone(store.financials('enchem','2026-03-13','OFS',True,False,True).value('da',2025,4,'annual'))
            # Newer correction without note data must not reuse prior-receipt D&A.
            source('20260401000001','DART 공시 버전','2026-04-01')
            self.assertIsNone(store.financials('enchem','2026-04-02','CFS',True,False,True).value('da',2025,4,'annual'))

    def test_production_identity_and_bare_rate(self):
        h='<h2>원재료 및 생산설비</h2><p>생산실적 및 가동률 (단위 : 톤, 매)</p>'+table(
            [['사업구분','대상 회사','품목','2025년','2025년','2025년'],
             ['사업구분','대상 회사','품목','생산능력','생산실적','가동률(%)']],
            [['기초화학','롯데케미칼(주)','NC','3521000','2562301','73.0'],
             ['기초화학','LC TITAN','NC','1299000','585024','45.0'],
             ['정밀화학','B사','가성소다','100','105','105.0']])
        rows=production.extract(notes(h),2025,4,'CFS',{})
        rates={x['site']:x['value'] for x in rows if x['metric']=='가동률'}
        self.assertEqual(rates,{'롯데케미칼(주)':73.,'LC TITAN':45.,'B사':105.})
        h='<h2>원재료 및 생산설비</h2><p>가동률</p><p>(단위 : 톤)</p>'+table(
            [['사업부문','품목','사업소','2022년']],[['케미칼사업부문','가성소다(50%)','본사','684102']])
        self.assertFalse(any(x['metric']=='가동률' for x in production.extract(notes(h),2022,4,'CFS',{})))

    def test_executive_compact_tenure_and_career(self):
        rows=[{'nm':'A','birth_ym':'1970.01','hffc_pd':'21.6','main_career':'(주)삼양사 AM BU장\n한국바스프(주) 첨가제사업부문장'},
              {'nm':'B','birth_ym':'1972.01','hffc_pd':'1.8','main_career':'서울대 경영학 석사'}]
        p=E.point({'date':'2025-12-31','rows':rows})
        self.assertEqual(p['coverage']['tenure'],2)
        self.assertEqual(p['average_tenure'],11.7)
        self.assertIn('삼양사',p['people'][0]['prior_companies'])
        self.assertIn('한국바스프',p['people'][0]['prior_companies'])
        self.assertIsNone(p['external_share'])

    def test_bond_maturity_partial_not_entire_liabilities(self):
        h='<h2>회사채 미상환 잔액 - 지배회사</h2><p>기준일 : 2026년 09월 30일 (단위 : 백만원)</p>'+table(
            [['잔여만기','구분','1년 이하','1년초과2년이하','2년 초과','합계']],
            [['미상환 잔액','공모','200000','155000','880000','1235000'],
             ['미상환 잔액','사모','60000','-','-','60000'],
             ['합계','합계','260000','155000','880000','1295000']])
        tables=liquidity.bond_maturity_tables(notes(h),date(2026,9,30))
        self.assertEqual(len(tables),1)
        self.assertEqual(tables[0]['rows'][0]['bands'][0]['amount'],260000e6)
        self.assertFalse(tables[0]['complete'])
        self.assertIsNone(tables[0]['aggregate'])
        self.assertEqual(liquidity.bond_maturity_tables(notes(h.replace('지배회사','종속회사')),date(2026,9,30)),[])

if __name__=='__main__':unittest.main()
