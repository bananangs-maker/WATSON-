"""Issuer-agnostic regression fixtures: no issuer-specific parsing rules."""
import os,tempfile,unittest
from unittest.mock import patch,AsyncMock
from ci_studio import db,store,dart,annual_summary,dart_viewer
from ci_studio.models import BundleIn

RECEIPT='20260312001234'
NEW='20260415001234'
BASE={'revenue':100,'operating_profit':0,'net_income':-10,'assets':250,'liabilities':150,'equity':100}

class Coverage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.patch=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name})
        self.patch.start();db.init()
        with db.connection() as conn:
            conn.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('issuer','검증','11111111','111111')")
            conn.execute("INSERT INTO companies(id,name,corp_code,stock_code) VALUES('other','다른 기업','22222222','222222')")
    async def asyncTearDown(self):
        self.patch.stop();self.tmp.cleanup()
    def save(self,values,scope='CFS',receipt=RECEIPT,provider='OpenDART',currency='KRW',basis=None,cid='issuer',quarter=4):
        date=receipt[:4]+'-'+receipt[4:6]+'-'+receipt[6:8]
        doc={'company_id':cid,'provider':provider,'external_id':receipt,'title':'synthetic statement','scope':scope,
             'reference_date':'2025-12-31' if quarter==4 else '2025-06-30','published_at':date,
             'source_type':'기업 공시','url':'https://dart.fss.or.kr/','content':repr(values)}
        facts=[{'metric':k,'value':v,'basis':basis or ('instant' if k in ('assets','liabilities','equity') else 'ytd'),
                'quarter':quarter,'fiscal_year':2025,'scope':scope,'currency':currency,'state':'확인','locator':k} for k,v in values.items()]
        store.save_bundle(BundleIn(document=doc,facts=facts))
    def coverage(self,scope='CFS',cutoff='2026-12-30',q=4):
        return dart.DartClient.period_coverage('issuer',2025,q,scope,False,False,cutoff)
    async def test_zero_negative_and_optional_absence(self):
        self.save(BASE)
        r=self.coverage()
        self.assertEqual(r['core_status'],'complete')
        self.assertEqual(r['balance_check'],'consistent')
        self.assertEqual(len(r['core_metrics']),6)
        self.assertEqual(len(r['optional_gaps']),2)
        self.assertEqual(self.coverage('OFS')['core_status'],'unverified')
    async def test_revision_and_scope_and_issuer_nonmixing(self):
        self.save(BASE)
        self.save({'revenue':150},receipt=NEW)
        self.save(BASE,scope='OFS',receipt=NEW)
        self.save(BASE,cid='other',receipt=NEW)
        self.assertEqual(self.coverage()['core_status'],'partial')
        self.assertEqual(len(self.coverage()['core_gaps']),5)
        self.assertEqual(self.coverage(cutoff='2026-04-01')['core_status'],'complete')
        self.save({k:v for k,v in BASE.items() if k!='revenue'},receipt=NEW,provider='DART 정기보고서 재무제표')
        self.assertEqual(self.coverage()['core_status'],'complete')
    async def test_bank_structure_and_wrong_period(self):
        self.save({k:v for k,v in BASE.items() if k!='revenue'}|{'net_interest_income':40,'net_fee_income':20})
        r=self.coverage()
        self.assertEqual(r['core_status'],'complete')
        self.assertNotIn('revenue',r['core_metrics'])
        self.assertEqual(len(r['core_metrics']),7)
        self.assertEqual(len(r['optional_gaps']),1)
        self.assertEqual(self.coverage(q=2)['core_status'],'unverified')
    async def test_core_incomplete_api_uses_viewer_if_balance_missing(self):
        client=dart.DartClient()
        client.request=AsyncMock(return_value={'list':[
            dict(rcept_no=RECEIPT,sj_div='IS',account_id='ifrs-full_Revenue',account_nm='매출액',thstrm_amount='100',currency='KRW'),
            dict(rcept_no=RECEIPT,sj_div='IS',account_id='dart_OperatingIncomeLoss',account_nm='영업이익',thstrm_amount='0',currency='KRW')
        ]})
        async def viewer(c,y,q,scope,filing,api_error=None):
            self.save({k:v for k,v in BASE.items() if k not in ('revenue','operating_profit')},provider='DART 정기보고서 재무제표')
            return {'status':'collected','receipt':RECEIPT}
        client.sync_periodic_viewer=AsyncMock(side_effect=viewer)
        result=await client.sync('issuer',2025,4,'CFS','2026-12-30')
        self.assertEqual(result['core_status'],'complete')
        client.sync_periodic_viewer.assert_awaited_once()
    async def test_single_invalid_optional_row_does_not_discard_valid_core(self):
        client=dart.DartClient()
        def row(k,value):
            ids={'revenue':'ifrs-full_Revenue','operating_profit':'dart_OperatingIncomeLoss',
                 'net_income':'ifrs-full_ProfitLoss','assets':'ifrs-full_Assets','liabilities':'ifrs-full_Liabilities','equity':'ifrs-full_Equity','interest':'ifrs-full_InterestExpense'}
            return dict(rcept_no=RECEIPT,sj_div='BS' if k in ('assets','liabilities','equity') else 'IS',
                        account_id=ids[k],account_nm=k,thstrm_amount=str(value),currency='KRW')
        client.request=AsyncMock(return_value={'list':[row(k,v) for k,v in (BASE|{'interest':-20}).items()]})
        client.viewer_section=AsyncMock(side_effect=dart.DartError('optional source unavailable'))
        result=await client.sync('issuer',2025,4,'CFS','2026-12-30')
        self.assertEqual(result['core_status'],'complete')
        self.assertIn('interest',[r['metric'] for r in result['mapping_review']])
    async def test_no_foreign_or_quarter_basis_substitution(self):
        self.save(BASE)
        with db.connection() as conn:conn.execute("UPDATE facts SET currency='USD' WHERE company_id='issuer'")
        self.assertEqual(self.coverage()['core_status'],'unverified')
        self.save({k:v for k,v in BASE.items() if k not in ('assets','liabilities','equity')},provider='DART 정기보고서 재무제표',basis='quarter')
        self.assertEqual(self.coverage()['core_status'],'unverified')
    async def test_accounting_identity_flag_not_rewritten(self):
        self.save(BASE|{'assets':999})
        self.assertEqual(self.coverage()['balance_check'],'review')

class BothScopes(unittest.TestCase):
    def test_foreign_summary_two_scopes_with_intervening_tables(self):
        def table(unit,base):
            return '<p>(단위 : '+unit+')</p><table><tr><th>구분</th><th>2025년</th><th>2024년</th></tr>'+''.join(
                '<tr><td>'+label+'</td><td>'+str(v)+'</td><td>'+str(v)+'</td></tr>' for label,v in
                [('자산총계',3*base),('부채총계',2*base),('자본총계',base),('매출액',10*base),('영업이익',base),('당기순이익',base)])+'</table>'
        h='<p>가. 요약 연결재무정보</p>'+table('USD',10)+table('원',100)+'<p>나. 요약 별도재무정보</p>'+table('USD',5)+table('원',50)
        for scope,expected in [('CFS',1000),('OFS',500)]:
            facts=annual_summary.krw_summary(h,2025,scope)
            self.assertEqual(next(f['value'] for f in facts if f['metric']=='revenue' and f['fiscal_year']==2025),expected)


class ForeignDualScopeRates(unittest.TestCase):
    def test_explicit_common_rates_and_missing_cash_flow_basis(self):
        fx='<p>당사의 요약 연결재무정보 및 별도재무정보는 USD로 표시되어 있으며, 재무상태표는 각 기말환율을 적용하였고, 포괄손익계산서는 각 해당 기간의 평균환율을 적용하였습니다.</p><p>[환율 정보] (단위 : 원/$)</p><table><tr><th>구분</th><th>제22기 (2025년)</th><th>제21기 (2024년)</th></tr><tr><td>기말환율</td><td>1,434.90</td><td>1,470.00</td></tr><tr><td>평균환율</td><td>1,422.22</td><td>1,363.98</td></tr></table>'
        rates=annual_summary.disclosed_usd_rates(fx,2025)
        self.assertEqual(rates[2025],{'BS':1434.9,'FLOW':1422.22,'CF':None})
        def statement(unit,vals):
            return '<p>연결 재무상태표</p><p>제22기 2025.12.31 현재</p><p>제21기 2024.12.31 현재</p><p>(단위 : '+unit+')</p><table><tr><th>과목</th><th>제22기</th><th>제21기</th></tr>'+''.join(
                '<tr><td>'+name+'</td><td>'+str(v)+'</td><td>'+str(v)+'</td></tr>' for name,v in vals.items())+'</table>'
        usd=statement('USD',{'자산총계':34693791,'부채총계':16772862,'자본총계':17920929})
        krw=statement('원',{'자산총계':49782120706,'부채총계':24067379684,'자본총계':25714741022})
        _,facts=dart_viewer.audit_statements(usd+krw,2025,'CFS',fx_rates=rates)
        values={f['metric']:f for f in facts if f['fiscal_year']==2025}
        self.assertEqual(values['assets']['value'],49782120706)
        self.assertEqual(values['assets']['state'],'확인')
        _,facts=dart_viewer.audit_statements(usd,2025,'CFS',fx_rates=rates)
        values={f['metric']:f for f in facts if f['fiscal_year']==2025}
        self.assertEqual(values['assets']['value'],49782120706)
        self.assertEqual(values['assets']['state'],'산출')
        self.assertFalse(dart_viewer.audit_statements(usd,2025,'OFS',fx_rates=rates)[1])
