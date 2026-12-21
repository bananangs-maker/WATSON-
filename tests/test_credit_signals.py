"""Regression tests for quarterly disclosures and point-in-time credit alerts."""
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from ci_studio.app import app
from ci_studio.credit_events import parse
from ci_studio.dart import DartClient
from ci_studio.db import connection
from ci_studio.models import BundleIn
from ci_studio.finance import Financials
from ci_studio.risk import backtest, evaluate
from ci_studio.store import save_bundle


class CreditSignals(unittest.TestCase):
    def test_quarterly_note_can_alert_independently_of_covered_grade(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,
              {'CI_DATA_DIR':tmp,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false'}), TestClient(app) as client:
            receipt='20261116002239'
            document={'company_id':'jaewon','provider':'OpenDART','title':'3분기보고서','scope':'CFS',
                      'reference_date':'2026-09-30','published_at':'2026-11-16','source_type':'기업 공시',
                      'external_id':receipt,'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt}
            save_bundle(BundleIn(document=document,facts=[{'metric':'revenue','value':100e6,'basis':'ytd',
                'scope':'CFS','fiscal_year':2026,'quarter':3,'locator':'매출액'}]))
            content='<p>1. 계속기업의 불확실성 (연결)</p><p>계속기업으로서의 존속능력에 중요한 불확실성이 존재합니다.</p>'
            save_bundle(BundleIn(document=document|{'provider':'OpenDART 원문','external_id':receipt+':viewer-notes',
                                                    'content':content},parse_notes=True))
            args={'year':2026,'quarter':3,'scope':'CFS'}
            earlier=client.get('/api/risk/jaewon',params=args|{'as_of':'2026-11-15'}).json()
            self.assertFalse(any(s['code']=='N07' for s in earlier['signals']))
            risk=client.post('/api/risk/jaewon/monitor',json=args|{'as_of':'2026-11-16'}).json()['risk']
            self.assertEqual(risk['grade'],'평가 유보')
            self.assertIn('N07',risk['urgent_codes'])
            self.assertEqual(risk['signals'][0]['evidence'][0]['receipt'],receipt)
            outcome={'company_id':'jaewon','grade':'평가 유보','as_of':'2026-11-16','event_date':'2026-12-09',
                     'followup_until':'2026-12-18','note_signal_codes':['N07']}
            score=backtest([outcome])
            self.assertEqual(score['aggregate_grade']['eligible'],0)
            self.assertEqual(score['note_alerts']['tp'],1)
            self.assertEqual(score['note_alerts']['lead_days'],[23])

    def test_confirmed_positive_title_is_distinct_from_disputed_or_breach(self):
        self.assertIsNone(parse('조회공시요구(풍문또는보도등)에대한답변(부인)', '기한의 이익 상실설'))
        title='상장채권관련기타주요사항'
        self.assertIsNone(parse(title,'<table><tr><td>장내 매입을 검토합니다.</td></tr></table>'))
        story='<table><tr><td>장내 매입의무를 이행하지 못하였습니다.</td></tr></table>'
        self.assertEqual(parse(title,story)['event_type'],'covenant_breach')
        notice='<table><tr><td>2. 미지급 발생일자</td><td>2026-12-10</td></tr></table>'
        event=parse('[기재정정]사채원리금미지급발생',notice)
        self.assertEqual((event['event_type'],event['occurred_at']),('default','2026-12-10'))

    def test_current_ratio_severity_tracks_amount_depth_and_comparative(self):
        def financials(assets, liabilities, prior=95):
            metrics=[('current_assets',assets,2026),('current_liabilities',liabilities,2026),
                     ('current_assets',prior,2025),('current_liabilities',100,2025)]
            return Financials([{'id':i,'metric':key,'fiscal_year':year,'quarter':3,'basis':'instant',
                 'value':value,'published_at':'2026-11-16','document_id':year,'scope':'CFS'}
                 for i,(key,value,year) in enumerate(metrics)])
        for ratio,level,severity in ((105,'기준 충족',0),(100,'기준 충족',0),(95,'관심',35),(90,'관심',35),
                                     (70,'주의',50),(69,'경계',70),(50,'경계',70),(46,'심각',90)):
            with self.subTest(ratio=ratio):
                result=evaluate(financials(ratio,100),2026,3,[])
                signal=next(signal for signal in result['rules'] if signal['code']=='L02')
                self.assertEqual((signal['level'],signal['severity']),(level,severity))
                self.assertEqual(signal['observed']['shortfall'],max(100-ratio,0))
                self.assertAlmostEqual(signal['observed']['change_pp'],ratio-95)
                self.assertEqual(signal['source_ids'],[2025,2026])
        missing=evaluate(financials(40,0),2026,3,[])
        self.assertIsNone(missing['liquidity'])

    def test_default_credit_details_are_backfilled_from_saved_disclosure(self):
        source='''<table>
         <tr><td>미지급 발생일자</td><td>2026-12-10</td></tr>
         <tr><td>미지급사유 및 대책</td><td>미지급사유: 회생절차 신청에 따른 기한이익 상실 후 상환자금 부족 - 대책: 협의</td></tr></table>
         <table><tr><th>사채종류</th><th>발행회차</th><th>권면(전자등록)총액(원)</th>
         <th>발행일</th><th>미지급 발생일자</th><th>미지급금액</th><th>비고</th></tr>
         <tr><td>무기명 무보증 전환사채</td><td>14</td><td>250,000,000,000</td><td>2024-11-29</td>
         <td>2026-12-10</td><td>238,157,518,000</td><td>71,773,498</td><td>238,229,291,498</td><td>-</td></tr></table>'''
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,
              {'CI_DATA_DIR':tmp,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false'}), TestClient(app) as client:
            receipt='20261211901264'
            title='[기재정정]사채원리금미지급발생'
            with connection() as conn:
                conn.execute("UPDATE companies SET corp_code='77777777' WHERE id='jaewon'")
            document={'company_id':'jaewon','provider':'DART 신용사건 원문','title':title,'scope':'OFS',
                      'reference_date':'2026-12-10','published_at':'2026-12-11','source_type':'기업 공시',
                      'external_id':receipt,'content':source}
            save_bundle(BundleIn(document=document,records=[{'category':'event','record_key':'credit:'+receipt,
                'payload':{'event_type':'default','title':'사채 원리금 미지급 발생','occurred_at':'2026-12-10'}}]))
            filings=AsyncMock(return_value=[{'rcept_no':receipt,'report_nm':title}])
            with patch.object(DartClient,'disclosures',filings), patch.object(DartClient,'viewer_nodes',
                    side_effect=AssertionError('already held')):
                r=client.post('/api/risk/jaewon/disclosures',json={'as_of':'2026-12-21'})
                r.raise_for_status()
                self.assertEqual(r.json()['added'],1)
                self.assertEqual(client.post('/api/risk/jaewon/disclosures',json={'as_of':'2026-12-21'}).json()['added'],0)
            risk=client.get('/api/risk/jaewon',params={'as_of':'2026-12-21'}).json()
            details=risk['event_state']['debt_details']
            self.assertEqual(details['unpaid_total'],238229291498)
            self.assertEqual(details['instruments'][0]['face_value'],250000000000)
            self.assertIn('상환자금 부족',details['cause'])
            report=client.post('/api/reports',json={'company_id':'jaewon','as_of':'2026-12-21',
                'start_year':2025,'end_year':2025,'sections':['risks']}).json()
            self.assertIn('2,382.29억원',report['sections'][0]['blocks'][1]['text'])

    def test_credit_event_is_published_once_and_visible_in_both_scopes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,
              {'CI_DATA_DIR':tmp,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false'}), TestClient(app) as client:
            receipt='20261209000483'
            with connection() as conn:
                conn.execute("UPDATE companies SET corp_code='77777777' WHERE id='jaewon'")
            filings=AsyncMock(return_value=[{'rcept_no':receipt,'report_nm':'주요사항보고서(회생절차개시신청)'}])
            nodes=AsyncMock(return_value=[('회생절차개시신청',{})])
            html=AsyncMock(return_value='<table><tr><td>4. 신청일자</td><td>2026-12-09</td></tr></table>')
            path='/api/risk/jaewon/disclosures'
            with patch.object(DartClient,'disclosures',filings),patch.object(DartClient,'viewer_nodes',nodes),patch.object(DartClient,'public_viewer',html):
                first=client.post(path,json={'as_of':'2026-12-18'})
                second=client.post(path,json={'as_of':'2026-12-18'})
            first.raise_for_status()
            second.raise_for_status()
            self.assertEqual(first.json()['added'],1)
            self.assertEqual(second.json()['added'],0)
            for scope in ('CFS','OFS'):
                result=client.get('/api/risk/jaewon',params={'scope':scope,'as_of':'2026-12-18'}).json()
                self.assertEqual(result['event_state']['occurred_at'],'2026-12-09')
                self.assertEqual(result['grade'],'평가 유보')
