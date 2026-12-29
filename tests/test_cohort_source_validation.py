"""Source-derived fixtures, not claims of live retrieval. Actual numeric values
and published table shapes are kept distinct from production parsing rules."""
import os,tempfile,unittest
from unittest.mock import patch,AsyncMock
from ci_studio import annual_summary, dart_viewer, dart, db, store, risk, credit_events
from ci_studio.models import BundleIn
from ci_studio.finance import Financials
from ci_studio.parsing import dart_facts
from ci_studio.seed import seed

def table(rows):
    return '<table>'+''.join('<tr>'+''.join('<td>'+str(x)+'</td>' for x in r)+'</tr>' for r in rows)+'</table>'

# FY2025 report, March 18: KRX 20260318008780 / DART 20260318001341.
FX='<p>당사의 재무제표 등은 USD로 표시되어 있으며 재무상태표 항목은 기말환율을, 손익계산서, 현금흐름표 항목은 평균환율을 적용하였습니다.</p><p>* 출처 : 서울외국환중개 고시, 단위 : 원</p>'+table([
    ['구분','2025년','2024년','2023년'],['기말 환율','1,434.90','1,470.00','1,289.40'],['평균 환율','1,422.22','1,363.98','1,305.41']])
SUMMARY=FX+'<p>[원화 기준]</p><p>(단위 : 원)</p>'+table([
    ['구 분','2025년','2024년','2023년'],['자산총계','423,990,239,838','222,288,124,170','134,910,381,026'],['부채총계','359,909,238,754','76,384,445,760','19,947,001,238'],['자본총계','64,081,001,084','145,903,678,410','114,963,379,789'],['[유동자산]','86,291,891,364','7,415,347,380','32,030,579,813'],
    ['매출액','5,158,704,828','5,073,436,820','3,706,058,990'],
    ['영업이익(영업손실)','(22,323,162,276)','(21,997,354,209)','(20,504,264,154)'],
    ['당기순이익(당기순손실)','(192,587,476,504)','(33,798,813,337)','(17,224,364,091)']])
def stmt(title,header,rows,unit='원'):
    return '<p>'+title+'</p><p>제27기 2025.12.31 현재</p><p>제26기 2024.12.31 현재</p><p>(단위 : '+unit+')</p>'+table([header]+rows)
USD=stmt('재무상태표',['과목','제27기','제26기'],[
    ['자산총계','295,484,173','151,216,411'],['부채총계','250,825,311','51,962,208'],['자본총계','44,658,862','99,254,203'],
    ['유동자산','60,137,913','5,044,454'],['유동부채','247,878,986','48,374,639']],unit='USD')+stmt(
    '포괄손익계산서',['과목','제27기','제26기'],[['매출액','3,627,220','3,719,583'],['영업이익(영업손실)','(15,695,998)','(16,127,329)'],
    ['당기순이익(당기순손실)','(135,413,281)','(24,779,552)']],unit='USD')

# KB 2026-03-24 corrected annual report, summary consolidated income statement.
BANK_ROWS=[['순이자이익','13,073,093','12,826,714'],['순수수료이익','4,098,287','3,849,627'],
    ['보험서비스결과','1,303,373','1,649,761'],['신용손실충당금 반영전 영업이익','10,880,589','10,089,547'],
    ['신용손실충당금전입액','(2,362,878)','(2,044,286)'],['영업이익','8,517,711','8,045,261'],
    ['당기순이익','5,833,162','']] # comparator not asserted.

class SourceReconciliation(unittest.TestCase):
    def test_foreign_disclosed_rate_and_reference_amounts(self):
        rates=annual_summary.disclosed_usd_rates(FX,2025)
        self.assertEqual(rates[2025],{'BS':1434.9,'FLOW':1422.22})
        self.assertEqual(annual_summary.disclosed_usd_rates(FX.replace('평균환율을 적용','특정환율을 적용'),2025),{})
        self.assertEqual(annual_summary.disclosed_usd_rates(FX.replace('단위 : 원','단위 : USD'),2025),{})
        self.assertEqual(annual_summary.krw_summary(SUMMARY.replace('(단위 : 원)','(단위 : USD)'),2025,'OFS',scope_verified=True),[])
        _,facts=dart_viewer.audit_statements(USD,2025,'OFS',fx_rates=rates)
        current={f['metric']:f for f in facts if f['fiscal_year']==2025}
        self.assertAlmostEqual(current['assets']['value'],295484173*1434.9,delta=1)
        self.assertEqual(current['revenue']['value'],5158704828)
        self.assertEqual(current['operating_profit']['value'],-22323162276)
        self.assertEqual(current['revenue']['state'],'산출')
        self.assertIn('USD/KRW',current['revenue']['method'])
        self.assertEqual(dart_viewer.audit_statements(USD,2025,'OFS')[1],[])
        facts=annual_summary.krw_summary(SUMMARY,2025,'OFS',scope_verified=True)
        actual={f['metric']:f['value'] for f in facts if f['fiscal_year']==2025}
        self.assertEqual(actual['current_assets'],86291891364)
        self.assertEqual(actual['revenue'],5158704828)
        self.assertEqual(actual['assets'],423990239838)
        self.assertEqual(annual_summary.krw_summary(SUMMARY,2025,'CFS'),[])
    def test_bank_shape_exact_values_and_manufacturing_signal_guard(self):
        html=stmt('연결포괄손익계산서',['과목','제27기','제26기'],BANK_ROWS,'백만원').replace('27기','18기').replace('26기','17기')
        _,facts=dart_viewer.audit_statements(html,2025,'CFS')
        vals={f['metric']:f['value'] for f in facts if f['fiscal_year']==2025}
        self.assertEqual(vals['net_interest_income'],13073093000000)
        self.assertEqual(vals['net_fee_income'],4098287000000)
        self.assertEqual(vals['pre_provision_profit']+vals['credit_loss_charge'],vals['operating_profit'])
        self.assertNotIn('revenue',vals)
        rf=[dict(f,id=i,document_id=1,published_at='2026-03-24') for i,f in enumerate(facts)]
        fin=Financials(rf)
        report=fin.report(2025,4,'annual')
        self.assertEqual(report['statement_profile'],'financial_institution')
        self.assertIsNone(report['values']['current_ratio'])
        self.assertEqual(risk.evaluate(fin,2025,4,[])['grade'],'평가 유보')
        self.assertEqual(dart_viewer.audit_statements(html,2025,'OFS')[1],[])
        api=[{'sj_div':'IS','account_nm':label,'account_id':'extension_'+str(i),'currency':'KRW','thstrm_amount':str(int(float(v.replace(',','').replace('(','-').replace(')',''))*1e6))} for i,(label,v,_) in enumerate(BANK_ROWS)]
        parsed,_=dart_facts(api,2025,4,'CFS')
        self.assertEqual({f['metric']:f['value'] for f in parsed}['net_interest_income'],13073093000000)
    def test_merged_period_samsung_audited_cashflow(self):
        # Samsung shareholders' meeting disclosure uses separate amount/total columns.
        h='<p>연결현금흐름표</p><p>제57기 2025년 1월 1일부터 2025년 12월 31일까지</p><p>제56기 2024년 1월 1일부터 2024년 12월 31일까지</p><p>(단위 : 백만원)</p><table><tr><th rowspan="2">과목</th><th colspan="2">제57(당)기</th><th colspan="2">제56(전)기</th></tr><tr><th>금액</th><th>합계</th><th>금액</th><th>합계</th></tr><tr><td>I. 영업활동 현금흐름</td><td></td><td>85,315,148</td><td></td><td>72,982,621</td></tr></table>'
        _,facts=dart_viewer.audit_statements(h,2025,'CFS')
        self.assertEqual([f['value'] for f in facts if f['metric']=='cfo'],[85315148000000,72982621000000])
    def test_purit_exact_separate_and_no_fake_connection(self):
        h=stmt('포괄손익계산서',['구분','제27기','제26기'],[['수익(매출액)','142,546,874,717','122,537,087,251'],['영업이익','17,217,719,000','13,959,159,000']],unit='원').replace('27기','16기').replace('26기','15기')
        _,facts=dart_viewer.audit_statements(h,2025,'OFS')
        self.assertEqual(next(f['value'] for f in facts if f['metric']=='revenue' and f['fiscal_year']==2025),142546874717)
        self.assertEqual(dart_viewer.audit_statements(h,2025,'CFS')[1],[])
    def test_enchem_report_actual_principal_and_interest(self):
        h=table([['1. 미지급금액','원금(원)','238,157,518,000'],['이자(원)','71,773,498'],['합계(원)','238,229,291,498'],['2. 미지급 발생일자','2026-12-10'],['3. 미지급사유 및 대책','회생절차 개시 신청 및 채무이행자금 부족']])
        result=credit_events.parse('사채원리금미지급발생',h)
        self.assertEqual(result['occurred_at'],'2026-12-10')
        self.assertEqual(result['debt_details']['unpaid_total'],238229291498)

class SourcePipeline(unittest.IsolatedAsyncioTestCase):
    async def test_annual_currency_viewer_to_store_and_asof(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CI_DATA_DIR':d,'CI_ENABLE_DEMO':'false'}):
            db.init();seed()
            with db.connection() as c:c.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('testfx','외화 표본','12345678','123456')")
            reader=dart.DartClient()
            async def section(receipt,heading):
                self.assertEqual(receipt,'20260318001341')
                return {'재무제표':USD,'연결재무제표':'<p>해당사항이 없습니다</p>','요약재무정보':SUMMARY}[heading]
            reader.viewer_section=AsyncMock(side_effect=section)
            filing={'rcept_no':'20260318001341','report_nm':'사업보고서 (2025.12)'}
            result=await reader.sync_periodic_viewer(store.company('testfx'),2025,4,'OFS',filing)
            self.assertEqual(result['status'],'collected',result)
            f=store.financials('testfx','2026-12-29','OFS',strict=True)
            self.assertEqual(f.value('revenue',2025,4,'annual'),5158704828)
            self.assertIsNone(store.financials('testfx','2026-03-17','OFS',strict=True).value('revenue',2025,4,'annual'))
            self.assertIsNone(store.financials('testfx','2026-12-29','CFS',strict=True).value('revenue',2025,4,'annual'))

    async def test_partial_api_source_preserved_when_viewer_recovers_income(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CI_DATA_DIR':d,'CI_ENABLE_DEMO':'false'}):
            db.init()
            with db.connection() as c:c.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('p','표본','12345678','123456')")
            reader=dart.DartClient()
            receipt='20260312001234'
            reader.request=AsyncMock(return_value={'list':[{'rcept_no':receipt,'sj_div':'BS','account_id':'ifrs-full_Assets','account_nm':'자산총계','currency':'KRW','thstrm_amount':'1000000000'}]})
            reader.periodic_filing=AsyncMock(return_value={'rcept_no':receipt,'report_nm':'사업보고서 (2025.12)'})
            reader.viewer_section=AsyncMock(return_value=stmt('포괄손익계산서',['과목','제27기','제26기'],[['매출액','1000','900'],['영업이익','100','90']]))
            result=await reader.sync('p',2025,4,'OFS','2026-12-29')
            self.assertEqual(result['status'],'collected',result)
            f=store.financials('p','2026-12-29','OFS',strict=True)
            self.assertEqual(f.value('assets',2025,4,'annual'),1000000000)
            self.assertEqual(f.value('revenue',2025,4,'annual'),1000)
            self.assertTrue(any(x['provider']=='OpenDART' for x in store.documents('p','2026-12-29')))


class CohortAudit(unittest.TestCase):
    def test_audit_snapshot_source_cutoff_scope_and_secondary(self):
        from scripts.cohort_audit import audit
        import json
        from pathlib import Path
        data=json.loads((Path(__file__).parent/'cohort_expected.json').read_text())
        self.assertEqual(len(data['issuers']),13)
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CI_DATA_DIR':d,'CI_ENABLE_DEMO':'false'}):
            db.init()
            with db.connection() as c:
                c.execute("INSERT INTO companies(id,name,stock_code) VALUES('sample','표본','950160')")
            def save(scope,published,revenue):
                return store.save_bundle(BundleIn(document={'company_id':'sample','provider':'OpenDART','title':'표본 공시',
                    'url':'https://dart.fss.or.kr/','external_id':published.replace('-','')+'001234',
                    'source_type':'기업 공시','reference_date':'2025-12-31','published_at':published,'scope':scope,'content':'본 표는 테스트 전용'},
                    facts=[{'metric':'revenue','scope':scope,'fiscal_year':2025,'quarter':4,'basis':'ytd','value':revenue,'locator':'table/row/1','state':'확인'}]))
            save('OFS','2026-03-18',5158704828)
            save('OFS','2026-04-01',123)
            with db.connection() as c:
                prior=audit(c,data,'2026-03-29')
                now=audit(c,data,'2026-12-29')
            def status(result,scope,metric):
                return next(x['status'] for x in result['checks'] if x['issuer']=='코오롱티슈진' and x['scope']==scope and x['metric']==metric)
            self.assertEqual(status(prior,'OFS','revenue'),'matched')
            self.assertEqual(status(prior,'CFS','revenue'),'no_contradiction')
            self.assertEqual(status(prior,'OFS','net_income'),'missing')
            self.assertEqual(status(now,'OFS','revenue'),'revision_review')
            self.assertIn('uncollected',prior['counts'])
