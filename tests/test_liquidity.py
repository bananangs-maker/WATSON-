import unittest
from datetime import date
from unittest.mock import patch
from ci_studio import liquidity as L
from ci_studio.debt_stress import clause_candidates

D=date(2026,9,30)
def bond(n,amount,when):
    return {'kind':'CB','round':n,'amount':amount,'balance':amount,'date':when,'source_id':n}
def debt(cash=100,cfo=0,rows=(),put=(),immediate=(),clauses=(),edges=(),ar=None):
    return {'cash':{'cash':cash,'available_cash':cash,'cfo':cfo,'receivables':ar,'date':str(D),'source_ids':[99]},
            'coverage':{'inventory':True},'scheduled':list(rows),'puts':list(put),'immediate':list(immediate),
            'instruments':[r for r in rows],'contract_clauses':list(clauses),'cross_edges':list(edges)}
def note(grid,ctx='당분기말\n(단위 : 백만원)\n계약상 현금흐름',header=1):
    return {'title':'금융위험관리 - 유동성위험','document_id':4,'url':'https://dart.fss.or.kr','receipt':'20261116000111',
            'tables':[{'expanded_rows':grid,'context':ctx,'locator':'/table[1]','header_rows':header}]}

class FinancialLiquidityTests(unittest.TestCase):
    def test_broad_interval_no_imputed_30d(self):
        n=note([['구분','1년 이내','1년 초과~5년 이내','5년 초과','합계','장부금액'],
                ['차입금','80','100','20','200','180'],['매입채무','30','-','-','30','30'],
                ['합계','110','100','20','230','210']])
        out=L.maturity_tables([n],D)[0]
        self.assertTrue(out['complete'])
        h=L.aggregate_bounds(out['aggregate']['bands'],D)
        self.assertEqual((h[0]['lower'],h[0]['upper'],h[0]['exact']),(0,110_000_000,None))
        self.assertEqual(h[-1]['exact'],110_000_000)
        self.assertEqual(len(out['rows']),3)
        self.assertEqual(sum(b['amount'] for b in out['aggregate']['bands']),230_000_000)
    def test_prior_and_unknown_units_are_not_used(self):
        grid=[['구분','1년 이내','1년 초과','합계'],['차입금','1','2','3'],['합계','1','2','3']]
        self.assertEqual(L.maturity_tables([note(grid,'전기말\n(단위 : 백만원)\n계약상 현금흐름')],D),[])
        self.assertEqual(L.maturity_tables([note(grid,'당분기말\n계약상 현금흐름')],D),[])
    def test_no_unreconciled_total_or_carrying_value(self):
        grid=[['구분','1년 이내','1년 초과','합계'],['차입금','1','2','3'],['합계','1','2','800']]
        self.assertFalse(L.maturity_tables([note(grid)],D)[0]['complete'])
        review=L.maturity_tables([note(grid,'당분기말\n(단위 : 백만원)\n장부금액')],D)
        self.assertFalse(review[0]['complete']);self.assertIn('기준 미확인',review[0]['basis'])
    def test_calendar_and_explicit_boundaries(self):
        self.assertEqual(L.interval('1개월 초과~3개월 이내',D),(date(2026,10,31),date(2026,12,30)))
        self.assertEqual(L.interval('1~2년',D),(date(2027,9,30),date(2028,9,30)))
    def test_normal_vs_distressed_same_cash_and_static_ratio(self):
        early=debt(rows=[bond(1,150,'2026-10-10')],cfo=365)
        later=debt(rows=[bond(1,150,'2027-06-01')],cfo=365)
        a,b=[L.project(x,D) for x in (early,later)]
        self.assertEqual(a['summary']['first_gap'],'2026-10-10')
        self.assertEqual(a['summary']['max_gap'],40)
        self.assertIsNone(b['summary']['first_gap'])
        self.assertEqual(b['summary']['max_gap'],0)
        self.assertIsNone(a['full_horizons'][0]['gap'])
    def test_unknown_not_zero_and_restricted_cash(self):
        x=debt(rows=[bond(1,150,'2026-10-10')])
        x['cash']['available_cash']=20
        self.assertEqual(L.project(x,D)['summary']['partial_gap_30'],130)
        x['cash']={}
        self.assertIsNone(L.project(x,D)['summary']['partial_gap_30'])
        self.assertIsNone(L.project(x,D)['full_horizons'][0]['gap'])
    def test_put_acceleration_replaces_future_principal(self):
        rows=[bond(1,40,'2026-10-01')|{'type':'normal'},bond(1,60,'2027-05-01')|{'type':'normal'}]
        p=bond(1,100,'2026-11-01')
        new=L.replace_schedule(rows,[p,p],D)
        self.assertEqual(sum(x['amount'] for x in new),100)
        self.assertEqual([x['amount'] for x in new if x['type']=='conditional'],[60])
    def test_cfo_and_receivables_are_mutually_exclusive(self):
        x=debt(cash=0,cfo=365,ar=100,rows=[bond(1,150,'2026-12-30')])
        a=L.project(x,D,{'receivable_recovery_pct':50,'receivable_days':10,'collection_delay_days':30})
        base,_,ar=a['scenarios'][:3]
        self.assertEqual(base['horizons'][1]['estimated_cfo'],30)
        self.assertIsNone(ar['horizons'][1]['estimated_cfo'])
        self.assertEqual(ar['horizons'][1]['funding'],0)
        self.assertEqual(ar['horizons'][2]['funding'],50)
        self.assertEqual(L.project(x,D)['scenarios'][2]['status'],'미확인')
    def test_negative_cfo_worsens_and_refinance_failure(self):
        x=debt(cash=100,cfo=-365,rows=[bond(1,150,'2026-10-10')])
        scenarios=L.project(x,D,{'refinance_pct':100,'cfo_decline':50})['scenarios']
        self.assertGreater(scenarios[1]['max_gap'],scenarios[0]['max_gap'])
        self.assertGreater(scenarios[3]['max_gap'],scenarios[0]['max_gap'])
    def test_actual_event_and_contract_condition(self):
        x=debt(cash=20,rows=[bond(2,90,'2027-07-01')],immediate=[bond(1,100,'2026-09-22')])
        a=L.project(x,D)
        self.assertEqual(a['partial']['first_gap'],str(D))
        self.assertEqual(a['partial']['horizons'][0]['due'],100)
        self.assertEqual(a['scenarios'][5]['status'],'미확인')
        c=clause_candidates('회생절차 개시 신청 시 당연히 기한이익을 상실한다.')[0]
        x['contract_clauses']=[c|bond(2,90,'2027-07-01')]
        a=L.project(x,D)
        self.assertEqual(a['scenarios'][5]['horizons'][0]['due'],190)
        self.assertEqual(a['partial']['horizons'][0]['due'],100)
    def test_ambiguous_period_is_review_only(self):
        grid=[['구분','1년 이내','1년 초과','합계'],['차입금','1','2','3'],['합계','1','2','3']]
        review=L.maturity_tables([note(grid,'(단위 : 백만원)\n계약상 현금흐름')],D)[0]
        self.assertFalse(review['complete'])
        self.assertIsNone(review['rows'][0]['bands'][0]['start'])
    def test_overdue_replaces_bond_principal_and_does_not_claim_payment(self):
        x=debt(cash=5,rows=[bond(1,100,'2027-06-01')],cfo=0)
        x['past']=[bond(1,40,'2026-09-01')|{'status':'이행 여부 별도 확인'}]
        x['events']=[{'event_type':'covenant_breach','published_on':'2026-09-20','source_id':8,'debt_details':{'bond_round':1,'instrument':'전환사채(CB)','purchase_obligation':40}}]
        a=L.project(x,D)
        self.assertEqual(a['partial']['horizons'][1]['due'],0)
        self.assertEqual(a['overdue_sensitivity']['horizons'][0]['due'],40)
        self.assertEqual(a['overdue_sensitivity']['horizons'][-1]['due'],100)
        self.assertEqual(a['overdue'][0]['event_source_ids'],[8])
    def test_note_selection_never_loads_future_receipt(self):
        def docs(cid,cutoff,*args):
            self.assertEqual(cutoff,'2026-11-16')
            return [{'scope':'OFS','provider':'OpenDART','reference_date':str(D),'external_id':'20261116000111'}]
        with patch.object(L.store,'documents',side_effect=docs),patch.object(L,'read_receipt',return_value=([],[])) as read:
            out=L.note_view('x',date(2026,11,16),{'date':str(D)},None)
            self.assertEqual(out['receipt'],'20261116000111')
            self.assertEqual(read.call_args.args[2],'20261116000111')
