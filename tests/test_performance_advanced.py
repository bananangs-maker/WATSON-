import json
import unittest
from pathlib import Path
from ci_studio import performance_advanced as a, market_cost, benchmark

class EquityTest(unittest.TestCase):
    def test_total_only_reconciles_excludes_parent_and_components(self):
        docs={1:{'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260301000001'}}
        def row(name,value,detail='자본 [member]'):
            return dict(sj_div='SCE',account_nm=name,account_detail=detail,currency='KRW',document_id=1,
                        receipt='20260301000001',locator=name+detail,thstrm_amount=str(value))
        rows=[row('기초자본',100),row('기말자본',135),row('당기순이익',30),row('기타포괄손익',10),
              row('총포괄손익',40),row('배당금',-5),row('당기순이익',99,'이익잉여금 [member]')]
        e={};b=a.equity_bridge(rows,2025,100,135,docs,e)
        self.assertEqual(b['residual'],0);self.assertTrue(b['coverage_complete'])
        self.assertEqual({r['label'] for r in b['effects']},{'당기순이익','기타포괄손익','배당'})
        self.assertIsNone(a.equity_bridge(rows,2025,98,135,docs,{}))
    def test_unverified_total_withheld(self):
        self.assertFalse(a.total_equity_dimension('자본 [member]|비지배지분 [member]'))
        self.assertFalse(a.total_equity_dimension(''))
        self.assertTrue(a.total_equity_dimension('자본 [member]|자본 [member]'))
    def test_unknown_equity_residual(self):
        def row(n,v):
            return dict(sj_div='SCE',account_nm=n,account_detail='자본합계 [member]',currency='KRW',document_id=1,receipt='x',locator=n,thstrm_amount=str(v))
        e={};b=a.equity_bridge([row('기초',100),row('기말',130),row('당기순이익',20)],2025,100,130,{1:{'url':'https://dart.fss.or.kr'}},e)
        self.assertEqual(b['residual'],10);self.assertFalse(b['coverage_complete'])

class MarketTest(unittest.TestCase):
    def points(self):
        rows=[];stock=100;index=100
        for i in range(37):
            yr,m=divmod(2022*12+i,12)
            if i:
                r=0.006 if i%2 else -0.004
                stock*=1+2*r;index*=1+r
            rows.append({'month':f'{yr}{m+1:02}','stock':stock,'index':index,'shares':1000,'market':'KOSPI'})
        return rows
    def test_beta_aligned(self):
        self.assertAlmostEqual(market_cost.monthly_beta(self.points()),2)
    def test_beta_discontinuous_or_share_change_missing(self):
        rows=self.points();rows[5]['shares']=2000
        self.assertIsNone(market_cost.monthly_beta(rows))
        self.assertIsNone(market_cost.monthly_beta(self.points()[1:]))
        rows=self.points();rows[5]['market']='KOSDAQ'
        self.assertIsNone(market_cost.monthly_beta(rows))
    def test_valuation_inputs_zero_negative_denominators(self):
        data={2024:{'debt':50},2025:{'debt':100,'interest':6,'effective_tax':.2}}
        getter=lambda y,k:data.get(y,{}).get(k)
        w=a.wacc_inputs(getter,lambda y,*k:['e'],2025)
        self.assertEqual(w['debtRate']['value'],8);self.assertNotIn('premium',w)
        self.assertEqual(w['tax']['value'],20)

class IndustryTest(unittest.TestCase):
    def fixtures(self):
        def yearly(y,revenue,margin):
            return {'year':y,'calendar_verified':True,'metrics':{'revenue':{'value':revenue,'evidence_ids':['r'+str(y)]},
                'operating_margin':{'value':margin,'evidence_ids':['m'+str(y)]}}}
        analysis={'period':'annual','quarter':4,'benchmark_series':[yearly(2024,100,10),yearly(2025,110,8)]}
        data={'data':[{'org':'101','table':'foo','match':{'sector':'반도체'},'series':[{'name':'생산지수','item_name':'생산지수','rows':[
            {'month':f'{y}{m:02}','value':100 if y==2024 else 120} for y in [2024,2025] for m in range(1,13)]}]}]}
        return data,analysis
    def test_same_period_comparison(self):
        d,f=self.fixtures();r=a.industry_cross(d,f)[0]
        self.assertAlmostEqual(r['industry_growth'],20);self.assertEqual(r['revenue_growth'],10);self.assertEqual(r['margin_change'],-2)
        self.assertAlmostEqual(r['growth_gap'],-10)
    def test_missing_month_and_noncalendar_and_revision(self):
        d,f=self.fixtures();d['data'][0]['series'][0]['rows'].pop();self.assertEqual(a.industry_cross(d,f),[])
        d,f=self.fixtures();f['benchmark_series'][0]['calendar_verified']=False;self.assertEqual(a.industry_cross(d,f),[])
        d,f=self.fixtures();f['benchmark_series'][1]['revision_pending']=True;self.assertEqual(a.industry_cross(d,f),[])
    def test_duplicate_month_rejected(self):
        d,f=self.fixtures();rows=d['data'][0]['series'][0]['rows'];rows.append(rows[0]);self.assertEqual(a.industry_cross(d,f),[])

class PricesCostsTest(unittest.TestCase):
    def test_prices_not_margin_and_short_series_no_lag(self):
        rows=[{'year':2025,'rows':[{'branch':'A','sale':{'value':2,'receipt':'r','evidence_ids':['s']},'input':{'value':5,'receipt':'r','evidence_ids':['i']}}]}]
        r=a.price_context(rows)[0];self.assertEqual(r['points'][0]['relative_ratio'],40);self.assertEqual(r['points'][0]['spread'],-3);self.assertEqual(r['lag_association'],[])
        rows[0]['rows'][0]['input']['receipt']='other';self.assertEqual(a.price_context(rows),[])
    def test_lag_minimum_samples(self):
        rows=[{'year':y,'sale':y-2000,'input':(y-2000)*2,'approximate':False,'evidence_ids':['x']} for y in range(2016,2026)]
        lag=a.lag_association(rows);self.assertEqual([r['n'] for r in lag],[10,9,8]);self.assertAlmostEqual(lag[0]['correlation'],1)
    def test_cost_behavior_not_guessed(self):
        rows={'rows':[{'raw_label':'전력비','label':'전력비','previous':2,'current':5},{'raw_label':'고정제조간접비','label':'고정제조간접비','previous':3,'current':4}]}
        r=a.operating_cost_context(rows);self.assertIn('미확인',r[0]['classification']);self.assertEqual(r[1]['classification'],'명시된 고정비')
    def test_cohort_manifest_identical(self):
        root=Path(__file__).resolve().parents[1]
        self.assertEqual(json.loads((root/'ci_studio/cohort_expected.json').read_text()),json.loads((root/'tests/cohort_expected.json').read_text()))

class PeerTest(unittest.TestCase):
    def analysis(self,name,profile,calendar):
        return {'company_id':name,'company':name,'scope':'CFS','as_of':'2026-12-30','financials':{'statement_profile':profile},
                'evidence':{'x':{}},'business':[],'operations':[{'year':2025,'production':[]}],
                'business_metrics':[{'year':2025,'projects':[]}],
                'benchmark_series':[{'year':2025,'calendar_verified':calendar,'metrics':{}}],
                'performance':{'scope':'CFS','annual':True,'series':[{'key':'gpa','points':[{'year':2025,'value':10,'evidence_ids':['x']}]}]}}
    def test_comparison_uses_explicit_scope_and_calendar(self):
        result=benchmark.compare([self.analysis('A','general',True),self.analysis('B','general',False)])
        self.assertEqual(result['coverage']['gpa'][0]['available'],1);self.assertIsNone(result['coverage']['gpa'][0]['median'])
    def test_bank_has_no_manufacturing_comparison(self):
        result=benchmark.compare([self.analysis('A','general',True),self.analysis('B','financial_institution',True)])
        self.assertNotIn('gpa',result['indicators'])

class SourceEquityTest(unittest.TestCase):
    def test_original_shape_calendar_period_and_total_equity(self):
        from ci_studio.dart_viewer import audit_statements
        values=[
            ('2024.01.01 (기초자본)',918822162392),('당기순이익',119611878137),('2024.12.31 (기말자본)',1037335849194),
            ('2025.01.01 (기초자본)',1037335849194),('당기순이익',83989215352),('당기총포괄이익',83448057487),
            ('배당금의 지급 (주25)',-17809226600),('자기주식의 취득 (주23)',-14981200050),
            ('비지배주주의 납입자본금',23562000000),('기타',20333333),('소유주와의 거래 총액',-9208093317),
            ('2025.12.31 (기말자본)',1111575813364)]
        body=''.join('<tr><td>'+n+'</td><td>0</td><td>'+str(v)+'</td></tr>' for n,v in values)
        html='<html><body><p>연결 자본변동표</p><p>2025.01.01~2025.12.31</p><p>2024.01.01~2024.12.31</p><p>(단위 : 원)</p><table><tr><td rowspan="2">항목</td><td colspan="2">자본</td></tr><tr><td>소유주 귀속</td><td>자본 합계</td></tr>'+body+'</table></body></html>'
        rows,_=audit_statements(html,2025,'CFS')
        self.assertEqual(len(rows),9)
        e={};rows=[r|{'document_id':1,'receipt':'20260316000000'} for r in rows]
        b=a.equity_bridge(rows,2025,1037335849194,1111575813364,{1:{'url':'https://kind.krx.co.kr/external/2026/03/16/002524/20260316007098/11011.htm'}},e)
        self.assertIsNotNone(b)
        self.assertEqual(b['residual'],20333333)
        self.assertEqual(next(x['amount'] for x in b['effects'] if x['label'].startswith('기타포괄손익')),-541157865)
        self.assertEqual(audit_statements(html,2025,'OFS')[0],[])
