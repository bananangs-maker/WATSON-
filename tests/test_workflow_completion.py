import gzip
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from ci_studio.app import app
from ci_studio.db import connection
from ci_studio.parsing import dart_facts
from ci_studio import filing_risk


NOTES = """<h2>매출채권 연체 현황</h2><p>매출채권 신용위험 (단위: 백만원)</p>
<table><thead><tr><th>구분</th><th>정상</th><th>6개월 이내 연체</th><th>계</th></tr></thead>
<tr><td>당기말</td><td></td><td></td><td></td></tr>
<tr><td>총장부금액 - 매출채권</td><td>80</td><td>20</td><td>100</td></tr>
<tr><td>전기말</td><td></td><td></td><td></td></tr>
<tr><td>총장부금액 - 매출채권</td><td>95</td><td>5</td><td>100</td></tr>
</table>
<h2>재고자산</h2><p>(단위: 백만원)</p>
<table><thead><tr><th>구분</th><th colspan="3">당기</th><th colspan="3">전기</th></tr>
<tr><th>구분</th><th>취득원가</th><th>평가손실충당금</th><th>장부금액</th>
<th>취득원가</th><th>평가손실충당금</th><th>장부금액</th></tr></thead>
<tr><td>합계</td><td>200</td><td>(30)</td><td>170</td><td>200</td><td>(5)</td><td>195</td></tr></table>
<h2>유동성위험</h2><p>당기말 계약상 현금흐름 (단위: 백만원)</p>
<table><thead><tr><th>구분</th><th>1년 미만</th><th>1년 이상 2년 미만</th><th>2년 이상</th><th>합계</th></tr></thead>
<tr><td>차입금</td><td>80</td><td>15</td><td>5</td><td>100</td></tr>
</table>
<h2>영업부문</h2><p>(단위: 백만원)</p><table>
<thead><tr><th>구분</th><th>당기 매출액</th><th>전기 매출액</th><th>당기 영업이익</th><th>전기 영업이익</th></tr></thead>
<tr><td>소재</td><td>100</td><td>80</td><td>12</td><td>10</td></tr>
<tr><td>합계</td><td>100</td><td>80</td><td>12</td><td>10</td></tr></table>"""

RECEIPT = '20260319000264'
DAY = '2026-12-18'
CONTEXT = {'company_id':'jaewon','start_year':2024,'end_year':2025,'as_of':DAY,'scope':'CFS',
           'sections':['financial','business'],'exclude_news':True}


def source(content, receipt=RECEIPT, year=2025, provider='OpenDART'):
    day=receipt[:8]
    return {'company_id':'jaewon','provider':provider,'title':f'{year} 기업 공시',
            'url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt,
            'external_id':receipt+(':viewer-notes' if provider!='OpenDART' else ''),
            'source_type':'기업 공시','reference_date':f'{year}-12-31',
            'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','scope':'CFS','unit':'KRW 원','content':content}


def fact(metric,year,value):
    return {'metric':metric,'fiscal_year':year,'quarter':4,'scope':'CFS',
            'basis':'instant' if metric in {'inventory','cash','restricted_cash'} else 'ytd',
            'value':value*1_000_000,'state':'확인','locator':metric+' '+str(year)}


class AnnualComparatives(unittest.TestCase):
    def test_only_explicit_annual_comparative_revises_previous_period(self):
        line={'account_id':'ifrs-full_Revenue','sj_div':'IS','thstrm_amount':'100','frmtrm_amount':'80',
              'thstrm_nm':'제 37 기','frmtrm_nm':'제 36 기','currency':'KRW'}
        rows,rejected=dart_facts([line],2025,4,'CFS')
        self.assertFalse(rejected)
        self.assertEqual({(row['fiscal_year'],row['value']) for row in rows},{(2025,100),(2024,80)})
        self.assertIn('frmtrm_amount',rows[-1]['locator'])
        rows,_=dart_facts([line | {'frmtrm_nm':'제 34 기'}],2025,4,'CFS')
        self.assertEqual(len(rows),1)
        rows,_=dart_facts([line],2025,3,'CFS')
        self.assertNotIn(2024,{row['fiscal_year'] for row in rows})

    def test_no_concentration_when_buckets_do_not_reconcile(self):
        from ci_studio.parsing import parse_notes
        notes=[n | {'document_id':1,'receipt':RECEIPT,'url':''}
               for n in parse_notes(NOTES.replace('<td>80</td><td>15</td><td>5</td><td>100</td>',
                                                '<td>80</td><td>15</td><td>5</td><td>150</td>'))]
        out=filing_risk.observations(notes,2025,{'inventory':170e6,'available_cash':None,'cash':20e6},
                                    {'inventory':195e6},lambda *_:[],{})
        self.assertNotIn('contract',out)
        self.assertNotIn('principal',out)
        overlap=[n | {'document_id':1,'receipt':RECEIPT,'url':''}
                 for n in parse_notes(NOTES.replace('2년 이상','1년 이상'))]
        out=filing_risk.observations(overlap,2025,{'inventory':170e6,'available_cash':None,'cash':20e6},
                                    {'inventory':195e6},lambda *_:[],{})
        self.assertNotIn('contract',out)


class CompletedWorkflow(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.temp.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)
        self.client=TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)

    def import_filings(self):
        older_receipt='20250319000123'
        old=self.client.post('/api/import',json={'document':source('{"list":[]}',older_receipt,2024),
            'facts':[fact('revenue',2024,77),fact('operating_profit',2024,10),fact('inventory',2024,195),
                     fact('cfo',2024,21),fact('capex',2024,15)]}).json()
        rows=[fact(k,y,v) for k,y,v in [('revenue',2025,100),('revenue',2024,80),('operating_profit',2025,12),
            ('cfo',2025,20),('capex',2025,30),('cash',2025,22),('restricted_cash',2025,2),('inventory',2025,170)]]
        current=self.client.post('/api/import',json={'document':source('{"list":[]}'),'facts':rows})
        current.raise_for_status()
        response=self.client.post('/api/import',json={'document':source(NOTES,provider='OpenDART 원문'),'parse_notes':True})
        response.raise_for_status()
        return old['document_id'],current.json()['document_id'],response.json()['document_id']

    def add_report_data(self):
        version=self.client.post('/api/reports',json=CONTEXT)
        version.raise_for_status()
        rid=version.json()['report_id']
        selection=self.client.get(f'/api/reports/{rid}/filing-blocks').json()
        self.assertIn('cash_chart',{b['key'] for b in selection['blocks']})
        payload={'expected_version':1,'section_key':'financial','keys':['segment_table','cash_chart']}
        response=self.client.post(f'/api/reports/{rid}/filing-blocks',json=payload)
        response.raise_for_status()
        later=response.json()
        self.assertEqual(later['version'],2)
        self.assertEqual(self.client.post(f'/api/reports/{rid}/filing-blocks',json=payload).status_code,422)
        self.assertEqual(self.client.post(f'/api/reports/{rid}/filing-blocks',json=payload|{'expected_version':2}).json()['version'],2)
        return rid,later

    def test_scoped_backup_preserves_risk_run_alert_and_settings(self):
        from ci_studio import workspace_backup
        from ci_studio.db import connection
        from ci_studio.risk import DEFAULT
        with connection() as cx:
            cx.execute("UPDATE companies SET watched=0 WHERE id='dongjin'")
            payload={'year':2025,'scope':'CFS'}
            rating={'grade':'평가 유보','signals':[]}
            cx.execute("INSERT INTO risk_runs(company_id,evaluated_at,as_of,context,fingerprint,result) VALUES('jaewon',?,?,?,?,?)",
                       (DAY,DAY,json.dumps(payload),'matched',json.dumps(rating)))
            cx.execute("INSERT INTO alerts(company_id,context,fingerprint,created_at,grade,reason) VALUES('jaewon','CFS:rules-0.3','matched',?,'평가 유보','[]')",(DAY,))
            cx.execute("INSERT INTO settings(key,value) VALUES('risk_config',?)",(json.dumps(DEFAULT),))
        good=self.client.get('/api/workspace/backup',params={'company_id':'jaewon','start_year':2025,'end_year':2025})
        good.raise_for_status()
        tables,_,settings=workspace_backup.decode(good.content)
        self.assertEqual([row['id'] for row in tables['companies']],['jaewon'])
        self.assertEqual(len(tables['risk_runs']),1)
        self.assertEqual(len(tables['alerts']),1)
        self.assertEqual(settings,DEFAULT)
        with connection() as cx:
            cx.execute("DELETE FROM alerts")
            cx.execute("DELETE FROM risk_runs")
            cx.execute("DELETE FROM settings WHERE key='risk_config'")
        restored=self.client.post('/api/workspace/restore',content=good.content,headers={'Content-Type':'application/octet-stream'})
        restored.raise_for_status()
        self.assertEqual(restored.json()['counts']['alerts'],1)
        self.assertEqual(restored.json()['counts']['risk_runs'],1)

    def test_risk_revisions_and_same_grade_alert(self):
        old,current,notes=self.import_filings()
        results=self.client.get('/api/filing-analysis/jaewon',params={'as_of':DAY,'year':2025}).json()
        revision=next(c for c in results['revision_checks'] if c['label']=='매출액')
        self.assertEqual((revision['before']['document_id'],revision['after']['document_id']),(old,current))
        self.assertEqual(revision['kind'],'후속 공시 비교 열 변경')
        before=self.client.get('/api/filing-analysis/jaewon',params={'as_of':'2025-12-31','year':2024}).json()
        self.assertFalse(before['revision_checks'])
        risk=self.client.get('/api/risk/jaewon',params={'as_of':DAY,'year':2025}).json()
        signals={x['code']:x for x in risk['signals']}
        self.assertTrue({'N01','N02','N04','N06'}<=set(signals))
        self.assertNotIn('N03',signals)
        self.assertEqual(signals['N01']['observed']['difference_pp'],15)
        self.assertEqual(signals['N06']['source_ids'],[current,notes])
        self.assertTrue(all(ref['receipt']==RECEIPT for ref in signals['N06']['evidence']))
        params={'year':2025,'as_of':DAY,'scope':'CFS'}
        old_risk=risk | {'signals':[]}
        with connection() as cx:
            cx.execute("INSERT INTO risk_runs(company_id,evaluated_at,as_of,context,fingerprint,result) VALUES('jaewon',?,?,?,?,?)",
                       (DAY,DAY,json.dumps(params),'old',json.dumps(old_risk)))
        path='/api/risk/jaewon/monitor'
        self.assertEqual(self.client.post(path,json=params).json()['state'],'변경 알림 기록')
        self.assertIn('중복 알림 없음',self.client.post(path,json=params).json()['state'])
        self.assertEqual(len(self.client.get('/api/alerts?company_id=jaewon&scope=CFS').json()),1)

    def test_auto_report_review_refresh_and_brief(self):
        from pptx import Presentation
        from openpyxl import load_workbook
        self.import_filings()
        draft=self.client.post('/api/reports',json=CONTEXT|{'auto_evidence':True,
            'sections':['financial','business','risks']})
        draft.raise_for_status()
        report=draft.json()
        rid=report['report_id']
        by_key={section['key']:section for section in report['sections']}
        business=by_key['business']
        self.assertTrue(any(b.get('filing_key')=='segment_table' and b['evidence_cells'] for b in business['blocks']))
        self.assertTrue(any(b.get('filing_key')=='cash_chart' for b in by_key['financial']['blocks']))
        self.assertLessEqual(sum(b['type']=='paragraph' for b in by_key['executive_summary']['blocks']),7)
        section_url=f'/api/reports/{rid}/sections/business'
        reviewed=self.client.post(section_url,json={'expected_version':1,'action':'review'})
        reviewed.raise_for_status()
        self.assertEqual(reviewed.json()['version'],2)
        revised=self.client.post(f'/api/reports/{rid}/refresh',json={'keys':['business'],'expected_version':2,'as_of':DAY})
        revised.raise_for_status()
        preserved=next(s for s in revised.json()['sections'] if s['key']=='business')
        self.assertIn('reviewed_at',preserved)
        self.assertIn('refresh_proposal',preserved)
        proposal=self.client.get(section_url+'/proposal',params={'expected_version':3})
        proposal.raise_for_status()
        self.assertIn('changes',proposal.json())
        self.assertEqual(self.client.post(section_url,json={'expected_version':3,'action':'review'}).status_code,422)
        self.assertEqual(self.client.post(section_url,json={'expected_version':2,'action':'keep'}).status_code,422)
        kept=self.client.post(section_url,json={'expected_version':3,'action':'keep'})
        kept.raise_for_status()
        difference=self.client.get(f'/api/reports/{rid}/diff',params={'v1':1,'v2':4}).json()
        self.assertTrue(any(c['kind']=='검토 상태 변경' for section in difference['sections'] for c in section['changes']))
        full=self.client.get(f'/api/reports/{rid}/export/pptx')
        brief=self.client.get(f'/api/reports/{rid}/export/pptx',params={'brief':True})
        for response in (full,brief):response.raise_for_status()
        self.assertLess(len(Presentation(io.BytesIO(brief.content)).slides),len(Presentation(io.BytesIO(full.content)).slides))
        xlsx=self.client.get(f'/api/reports/{rid}/export/xlsx',params={'version':1})
        xlsx.raise_for_status()
        workbook=load_workbook(io.BytesIO(xlsx.content))
        self.assertIn('검토 항목',workbook.sheetnames)
        self.assertIn('공시 표·셀 위치',workbook.sheetnames)

    def test_official_default_is_headline_with_insufficient_financial_coverage(self):
        breach='20261211000001'
        result=self.client.post('/api/import',json={'document':source('',receipt=breach,year=2026,provider='DART 신용사건 원문')|
            {'scope':'OFS','reference_date':'2026-12-10'},
            'records':[{'category':'event','record_key':'default-test','state':'확인','payload':{
                'event_type':'default','title':'사채 원리금 미지급 발생','occurred_at':'2026-12-10','published_on':'2026-12-11'}}]})
        result.raise_for_status()
        before=self.client.get('/api/risk/jaewon',params={'as_of':'2026-12-10'}).json()
        after=self.client.get('/api/risk/jaewon',params={'as_of':DAY}).json()
        self.assertIsNone(before['event_state'])
        self.assertEqual(after['grade'],'평가 유보')
        self.assertEqual(after['headline']['label'],'채무불이행 공시 확인')
        history=self.client.get('/api/risk/jaewon/history',params={'as_of':DAY}).json()['timeline']
        self.assertEqual(history[-1]['headline']['label'],'채무불이행 공시 확인')
        self.assertIsNone(history[-1]['year'])
        for scope in ('CFS','OFS'):
            with self.subTest(scope=scope):
                response=self.client.post('/api/reports',json=CONTEXT|{'scope':scope,'sections':['risks'],'auto_evidence':True})
                response.raise_for_status()
                summary=response.json()['sections'][0]
                self.assertIn('채무불이행 공시 확인',summary['blocks'][1]['text'])
                self.assertEqual(summary['blocks'][1]['source_ids'],[result.json()['document_id']])

    def test_native_line_exports_and_backup_preserves_reports(self):
        _,_,doc=self.import_filings()
        rid,report=self.add_report_data()
        section=next(item for item in report['sections'] if item['key']=='financial')
        cash=next(block for block in section['blocks'] if block.get('filing_key')=='cash_chart')
        self.assertTrue(cash['evidence_cells'])
        for suffix,filename in [('docx','word/charts/chart'),('pptx','ppt/charts/chart'),('xlsx','xl/charts/chart')]:
            result=self.client.get(f'/api/reports/{rid}/export/{suffix}')
            result.raise_for_status()
            with ZipFile(io.BytesIO(result.content)) as package:
                charts=[name for name in package.namelist() if name.startswith(filename) and name.endswith('.xml')]
                self.assertTrue(any(b'lineChart' in package.read(path) for path in charts),suffix)
        pdf=self.client.get(f'/api/reports/{rid}/export/pdf')
        pdf.raise_for_status()
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        archive=self.client.get('/api/workspace/backup')
        archive.raise_for_status()
        self.assertNotIn('settings',json.loads(gzip.decompress(archive.content))['tables'])
        with tempfile.TemporaryDirectory() as other, patch.dict(os.environ,{'CI_DATA_DIR':other}):
            with TestClient(app) as target:
                target.post('/api/reports',json=CONTEXT).raise_for_status()
                opt={'headers':{'Content-Type':'application/octet-stream'},'content':archive.content}
                imported=target.post('/api/workspace/restore',**opt)
                imported.raise_for_status()
                self.assertEqual(imported.json()['counts']['reports'],1)
                reports=target.get('/api/reports').json()
                self.assertEqual(len(reports),2)
                restored=target.get('/api/reports/'+str(reports[0]['id'])).json()
                self.assertEqual(restored['version'],2)
                contents=json.dumps(restored,ensure_ascii=False)
                self.assertIn('cash_chart',contents)
                self.assertIn(RECEIPT,contents)
                self.assertEqual(target.post('/api/workspace/restore',**opt).json()['status'],'already_restored')
                self.assertEqual(len(target.get('/api/reports').json()),2)
                damaged=json.loads(gzip.decompress(archive.content))
                damaged['tables']['report_versions'][-1]['report_id']=-1
                invalid=target.post('/api/workspace/restore',**(opt | {'content':gzip.compress(json.dumps(damaged).encode())}))
                self.assertEqual(invalid.status_code,422)
                self.assertEqual(len(target.get('/api/reports').json()),2)
