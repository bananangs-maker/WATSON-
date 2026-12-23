import os, tempfile, unittest
from datetime import date
from unittest.mock import patch
from ci_studio import db, store, debt_intelligence as di
from ci_studio.models import BundleIn

INVENTORY='''<p>(기준일 : 2026년 09월 30일) (단위 : 원, 주)</p><table>
<tr><th rowspan="2">종류＼구분</th><th rowspan="2">회차</th><th rowspan="2">발행일</th><th rowspan="2">만기일</th><th rowspan="2">권면(전자등록)총액</th><th colspan="2">미상환사채</th></tr>
<tr><th>권면(전자등록)총액</th><th>전환가능주식수</th></tr>
<tr><td>무기명식 공모 전환사채</td><td>제14회</td><td>2024.11.29</td><td>2029.11.29</td><td>250,000,000,000</td><td>238,157,518,000</td><td>2,113,198</td></tr>
<tr><td>합계</td><td>-</td><td>-</td><td>-</td><td>250,000,000,000</td><td>238,157,518,000</td><td>2,113,198</td></tr></table>'''
OLD='''<table><tr><td>1. 사채의 종류</td><td>회차</td><td>14</td><td>종류</td><td>전환사채</td></tr><tr><td>5. 사채만기일</td><td>2029년 11월 29일</td></tr><tr><td>9-1. 옵션에 관한 사항</td><td>사채권자는 발행일로부터 24개월(2026년 11월 29일)이 경과하는 날 및 그 이후 3개월에 해당하는 날(이하 조기상환기일)에 조기상환을 청구할 수 있다.</td></tr></table>'''
NEW='''<table><tr><td>정정 전</td><td>정정 후</td></tr><tr><td>조기상환일 2026년 11월 29일</td><td>해당사항 없음</td></tr></table>
<table><tr><td>1. 사채의 종류</td><td>회차</td><td>14</td><td>종류</td><td>전환사채</td></tr><tr><td>5. 사채만기일</td><td>2029년 11월 29일</td></tr><tr><td>9-1. 옵션에 관한 사항</td><td>가. 조기상환청구권(Put-Option)에 관한 사항 해당사항 없습니다.</td></tr></table>
<p>단계적 장내 매입·소각: 당사는 2026년 11월 29일, 2027년 11월 29일, 2028년 11월 29일에 각각 금 25,000,000,000원(총 75,000,000,000원)을 장내 채권시장에서 매입하여 즉시 소각하여야 한다.</p>'''
class ParserTest(unittest.TestCase):
    def test_face_and_balance(self):
        r=di.inventory_rows(INVENTORY)
        self.assertEqual(len(r),1)
        self.assertEqual(r[0]['balance'],238157518000)
        self.assertEqual(r[0]['face'],250000000000)
        self.assertEqual(di.inventory_rows(INVENTORY.replace('단위 : 원, 주','')) ,[])
    def test_terms_correction(self):
        old=di.terms_from(OLD,'CB');new=di.terms_from(NEW,'CB')
        self.assertEqual(old['first_put'],'2026-11-29')
        self.assertEqual(new['put_status'],'삭제')
        self.assertIsNone(new['first_put'])
        self.assertEqual([(r['date'],r['amount']) for r in new['obligations']],[(f'{y}-11-29',25000000000) for y in (2026,2027,2028)])
    def test_recurring_put_terms(self):
        contract=OLD.replace('24개월(2026년 11월 29일)이 경과하는 날 및 그 이후 3개월에 해당하는 날','24개월이 되는 2025년 05월 11일 및 이후 매 3개월에 해당되는 날')
        t=di.terms_from(contract,'CB')
        self.assertEqual(t['first_put'],'2025-05-11')
        self.assertEqual(t['repeat_months'],3)
        self.assertEqual(di.next_exercise(t['first_put'],3,date(2026,11,16),'2028-05-11'),'2027-02-11')
        self.assertIsNone(di.next_exercise(t['first_put'],None,date(2026,11,16),'2028-05-11'))
    def test_no_invented_dates_or_amount(self):
        self.assertEqual(di.mandatory('매년 250억 원씩 매입 소각 예정'),[])
        self.assertEqual(di.mandatory('2026년 11월 29일에 금 250억 원 매입·소각 제안 예정'),[])
    def test_replay_filters_and_no_double_count(self):
        docs=[{'id':1,'provider':di.INVENTORY,'title':'분기보고서','url':'https://dart.fss.or.kr','external_id':'20260930000111','reference_date':'2026-09-30','published_at':'2026-10-01T14:59:59+00:00','content':INVENTORY},
              {'id':2,'provider':di.TERMS,'title':'주요사항보고서(전환사채권발행결정)','url':'https://dart.fss.or.kr','external_id':'20241129000111','reference_date':'2024-11-29','published_at':'2024-11-29T14:59:59+00:00','content':OLD},
              {'id':3,'provider':di.TERMS,'title':'[기재정정]주요사항보고서(전환사채권발행결정)','url':'https://dart.fss.or.kr','external_id':'20261020000185','reference_date':'2026-10-20','published_at':'2026-10-20T14:59:59+00:00','content':NEW}]
        def stored(cid,d):return [dict(x) for x in docs if x['published_at'][:10]<=str(d)]
        cash={'cash':96000000,'available_cash':None,'current_ratio':26.4,'source_ids':[4]}
        with patch.object(di,'stored',stored),patch.object(di,'cash_snapshot',return_value=cash),patch.object(di.store,'records',return_value=[]):
            before=di.build('test','2026-10-10',replay=False)
            after=di.build('test','2026-11-16',replay=False)
        self.assertEqual(before['instruments'][0]['put_status'],'확인')
        self.assertEqual(after['instruments'][0]['put_status'],'삭제')
        self.assertEqual(after['bands'][0]['due'],25000000000)
        self.assertAlmostEqual(after['bands'][0]['coverage'],.384)
        self.assertEqual(sum(x['amount'] for x in after['scheduled']),238157518000)
        self.assertFalse(after['puts'])
        self.assertEqual(after['grade'],'심각')
        self.assertEqual(after['events'],[])
        default={'category':'event','state':'확인','source_type':'기업 공시','document_id':99,'published_at':'2026-12-10T14:59:59+00:00','payload':{'event_type':'default','title':'사채 원리금 미지급 발생','occurred_at':'2026-12-10','published_on':'2026-12-10','debt_details':{'instruments':[{'round':14,'instrument':'전환사채(CB)','face_value':250000000000,'unpaid_principal':238157518000,'unpaid_interest':71773498,'unpaid_total':238229291498}]}}}
        with patch.object(di,'stored',stored),patch.object(di,'cash_snapshot',return_value=cash),patch.object(di.store,'records',return_value=[default]):
            post=di.build('test','2026-12-11',replay=False)
        self.assertEqual(post['grade'],'사건 확인')
        self.assertEqual(post['scheduled'],[])
        self.assertEqual(post['past'][0]['amount'],238157518000)
        self.assertEqual(post['instruments'][0]['credit_source_id'],99)
        self.assertEqual(post['bands'][0]['due'],238229291498)
        self.assertEqual(post['bands'][0]['cash_gap'],238229291498-96000000)
if __name__=='__main__':unittest.main()


class StressTest(unittest.TestCase):
    def test_30d_zero_is_only_known_scope(self):
        from ci_studio.debt_stress import stress
        rows,_,_=stress([],[],[],[],{'cash':100},date(2026,12,1),True)
        self.assertEqual(rows[0]['cash_gap'],0)
        self.assertEqual(rows[0]['cash_basis'],'현금성자산 상한')
        rows,_,_=stress([],[],[],[],{'cash':100},date(2026,12,1),False)
        self.assertIsNone(rows[0]['cash_gap'])
    def test_realised_event_absorbs_schedule_and_restricted_cash(self):
        from ci_studio.debt_stress import stress
        instrument={'kind':'CB','round':14,'balance':238157518000,'source_id':1}
        schedule=[dict(instrument,date='2026-12-24',amount=25000000000)]
        immediate=[dict(instrument,amount=238229291498,source_id=99)]
        r,_,_=stress([instrument],[],[],immediate,{'cash':10000000000,'available_cash':9000000000},date(2026,12,11),True)
        self.assertEqual(r[0]['due'],238229291498)
        self.assertEqual(r[0]['cash_gap'],229229291498)
        self.assertEqual(r[0]['cash_used'],9000000000)
    def test_concentration_and_put_no_double_count(self):
        from ci_studio.debt_stress import stress
        a={'kind':'CB','round':14,'balance':238157518000,'source_id':1}
        scheduled=[dict(a,amount=25000000000,date='2026-12-25')]
        puts=[dict(a,amount=a['balance'],date='2026-12-24',next_confirmed=True)]
        r,_,_=stress([a],scheduled,puts,[],{'cash':10000000000,'cfo':-3650000000},date(2026,12,10),True)
        self.assertEqual(r[0]['stress_due'],a['balance'])
        self.assertEqual(r[0]['scenarios'][-1]['gap'],228157518000)
        self.assertEqual(r[0]['expected_cfo'],-300000000)
    def test_cross_requires_evidence_threshold_and_type_and_deduplicates(self):
        from ci_studio.debt_stress import cascade
        by_key={('CB',i):{'kind':'CB','round':i,'balance':100,'source_id':i} for i in (1,2,3)}
        edge=lambda a,b,typ='cross_acceleration',v=True: {'from':('CB',a),'to':('CB',b),'threshold':90,'threshold_inclusive':True,'condition':typ,'activation':'자동','verified':v,'source_id':b}
        seed=[dict(by_key[('CB',1)],amount=100,event_type='default')]
        r,_=cascade(seed,[edge(1,2,'cross_default'),edge(2,3),edge(3,2)],by_key)
        self.assertEqual(sum(x['amount'] for x in r),300)
        r,_=cascade(seed,[edge(1,2,'cross_default',False)],by_key)
        self.assertEqual(len(r),1)
        r,_=cascade(seed,[edge(1,2)],by_key)
        self.assertEqual(len(r),1)
    def test_clause_requires_explicit_auto(self):
        from ci_studio.debt_stress import clause_candidates
        a=clause_candidates('회생절차 개시 신청 시 당연히 기한이익을 상실한다.')
        self.assertEqual(a[0]['condition'],'rehabilitation')
        self.assertEqual(a[0]['activation'],'자동')
        a=clause_candidates('회생절차 개시 신청 시 기한이익을 상실한다.')
        self.assertEqual(a[0]['activation'],'미확인')
