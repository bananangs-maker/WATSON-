"""Reproducible tests with abbreviated, synthetic table fixtures reflecting
public Enchem filing fields. These are not raw production filings or data."""
import unittest
from unittest.mock import patch
from ci_studio import debt_intelligence as di, deep_analysis as da, credit_events as ce
from test_debt_intelligence import INVENTORY,OLD,NEW

def notice(main,day,round_=14):
    return f'<table><tr><td>1. 상장채권명</td><td>표본 {round_}CB</td></tr><tr><td>2. 주요내용</td><td>{main}</td></tr><tr><td>3. 결정(확인)일자</td><td>{day}</td></tr></table>'
def doc(i,provider,title,day,body,ref=None):
    return dict(id=i,provider=provider,title=title,url='https://dart.fss.or.kr',external_id=day.replace('-','')+f'{i:06d}',reference_date=ref or day,published_at=day+'T14:59:59+00:00',content=body)
def row(label,value):return f'<tr><td>{label}</td><td>{value}</td></tr>'

class EffectiveChronology(unittest.TestCase):
    def setUp(self):
        title='주요사항보고서(전환사채권발행결정)'
        self.docs=[
            doc(1,di.INVENTORY,'분기보고서','2026-10-01',INVENTORY,'2026-09-30'),
            doc(2,di.TERMS,title,'2024-11-22',OLD),
            doc(3,di.NOTICE,'사채권자집회결의','2026-08-27',notice('조기상환청구권 삭제 및 매입·소각 결의. 인가 결정 확정 후 효력 발생 예정','2026-08-27')),
            doc(4,di.TERMS,'[기재정정]'+title,'2026-10-20',NEW),
            doc(5,di.NOTICE,'상장채권관련기타주요사항','2026-10-27',notice('법원의 인가 결정이 2026년 10월 27일자로 확정되어 다음의 효력이 발생하였습니다. 조기상환청구권 삭제 및 매입·소각.','2026-10-27')),
            doc(6,di.NOTICE,'상장채권관련기타주요사항','2026-12-01',notice('회사는 2026년 11월 29일, 2027년 11월 29일, 2028년 11월 29일에 각각 금 250억원 규모 전환사채 매입·소각할 의무를 부담합니다. 회사는 2026년 11월 29일까지 매입의무를 이행하지 못하였습니다.','2026-11-30')),
        ]
    def run_at(self,day):
        cash={'cash':96000000,'available_cash':None,'current_ratio':26.4,'source_ids':[7]}
        with patch.object(di,'stored',lambda cid,d:[dict(x) for x in self.docs if x['published_at'][:10]<=str(d)]),patch.object(di,'cash_snapshot',return_value=cash),patch.object(di.store,'records',return_value=[]):
            return di.build('fixture',day,replay=False,include_notes=False)
    def test_pending_then_final_then_breach(self):
        before=self.run_at('2026-10-21')
        self.assertEqual(before['instruments'][0]['put_status'],'확인')
        after=self.run_at('2026-11-16')
        self.assertEqual(after['instruments'][0]['put_status'],'삭제')
        self.assertEqual(after['instruments'][0]['terms']['effective_source_id'],5)
        self.assertEqual(after['bands'][0]['due'],25_000_000_000)
        self.assertEqual(after['grade'],'심각')
        self.assertFalse(after['events'])
        breach=self.run_at('2026-12-01')
        self.assertEqual(breach['bands'][0]['due'],25_000_000_000)
        self.assertEqual(breach['immediate'][0]['event_type'],'covenant_breach')
        self.assertEqual(sum(x['amount'] for x in breach['scheduled']+breach['immediate']),238157518000)
    def test_unrelated_round_does_not_effect_amendment(self):
        self.docs[4]['content']=self.docs[4]['content'].replace('14CB','15CB')
        r=self.run_at('2026-11-16')
        self.assertEqual(r['instruments'][0]['put_status'],'확인')
    def test_substantive_collateral_clause_over_empty_summary(self):
        html=NEW.replace('<tr><td>5. 사채만기일', '<tr><td>2. 사채의 권면(전자등록)총액 (원)</td><td>100,000,000,000</td></tr><tr><td>16. 담보제공에 관한 사항</td><td>-</td></tr><tr><td>5. 사채만기일')
        html+='<p>(7) 담보제공 본건 사채에 자회사 지분을 제1순위 질권으로 설정한다.</p><p>(8) 전환사채 매입 및 상환할증금 지급</p>'
        fields=di.terms_from(html,'CB')['contract_fields']
        self.assertEqual(fields['issue_amount'],100_000_000_000)
        self.assertIn('제1순위 질권',fields['security'])
    def test_applicable_contract_deadline(self):
        t=di.terms_from(NEW+'<p>매입소각일 하루 전까지 매입을 완료해야 한다.</p>','CB')
        self.assertEqual(t['obligations'][0]['payment_deadline'],'2026-11-28')

class Causes(unittest.TestCase):
    def test_reason_gate_and_source(self):
        docs={1:doc(1,'DART','정기보고서','2026-03-20','')}
        n={'document_id':1,'locator':'/section/3','body':'원재료 가격 상승으로 인해 영업이익이 감소하였습니다. 향후 수요 둔화로 인해 매출이 감소할 가능성이 있습니다. 생산량이 증가하였습니다.'}
        r=da.reasons([n],docs)
        self.assertEqual(len(r['financial']),1)
        self.assertIn('원재료',r['financial'][0][0])
        self.assertEqual(r['financial'][0][1][0]['published_on'],'2026-03-20')
        self.assertFalse(da.reasons([n],{}))
        self.assertIsNone(da.claim('추정 수치',da.FACT,[]))
    def test_contract_reason_and_confirmed_link(self):
        h='<table>'+row('1. 상장채권명','표본 14CB')+row('3. 기한이익 상실 사유','회생절차 개시 신청')+row('4. 기한이익 상실 근거','사채관리계약 제19조의 즉시 상실 조항')+row('5. 기한이익 상실일','2026-12-09')+'</table>'
        e=ce.parse('상장채권기한의이익상실 (제14회차)',h)
        self.assertIn('제19조',e['debt_details']['trigger_clause'])
        events=[dict(event_type='covenant_breach',title='매입 의무 미이행',source_id=1,published_on='2026-12-01',occurred_at='2026-11-30'),
                dict(event_type='rehabilitation',title='회생 신청',source_id=2,published_on='2026-12-09',occurred_at='2026-12-09'),
                e|dict(source_id=3,published_on='2026-12-10'),
                dict(event_type='default',title='미지급',source_id=4,published_on='2026-12-10',occurred_at='2026-12-10',debt_details={'cause':'기한이익 상실 후 지급자금 부족','instruments':[{'round':14,'instrument':'전환사채(CB)'}]})]
        docs=[doc(n,'DART','공시',ev['published_on'],'') for n,ev in enumerate(events,1)]
        r=da.debt({'as_of':'2026-12-10','events':events},docs)['cases']['risk']
        self.assertEqual(len(r['relationships']),2)
        self.assertTrue(all('미이행 →' not in x['text'] for x in r['relationships']))
        self.assertEqual(r['root_causes'][0]['classification'],da.UNKNOWN)
        # A different instrument's event does not establish direct causality.
        events[-1]['debt_details']['instruments'][0]['round']=15
        r=da.debt({'as_of':'2026-12-10','events':events},docs)['cases']['risk']
        self.assertEqual(len(r['relationships']),1)

if __name__=='__main__':unittest.main()
