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
from ci_studio.risk import backtest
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
