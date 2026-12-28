"""Point-in-time research workforce disclosures and conservative estimates."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from ci_studio import db, store, research_workforce as rw, v2_routes
from ci_studio.app import app
from ci_studio.dart import DartClient
from ci_studio.models import BundleIn
from ci_studio.parsing import parse_notes


def report(year,cost=None,labor=None,count=None,scope='별도 기준',*,count_scope=None,ratio=None,per_head=None,unit='백만원'):
    text=''
    if count is not None:
        text+=f'<h2>연구인력 현황 ({count_scope if count_scope is not None else scope})</h2><p>(단위: 명, 기준일: {year}년 12월 31일)</p><table><tr><th>구분</th><th>인원</th></tr><tr><td>합계</td><td>{count}</td></tr></table>'
    if cost is not None or labor is not None or per_head is not None:
        text+=f'<h2>연구개발비 ({scope})</h2><p>(단위: {unit})</p><table><tr><th>구분</th><th>{year}년</th></tr>'
        if cost is not None:text+=f'<tr><td>연구개발비 총계</td><td>{cost}</td></tr>'
        if labor is not None:text+=f'<tr><td>인건비</td><td>{labor}</td></tr>'
        if per_head is not None:text+=f'<tr><td>연구개발인력 1인당 인건비</td><td>{per_head}</td></tr>'
        if ratio is not None:text+=f'<tr><td>연구개발비/매출액 비율</td><td>{ratio}%</td></tr>'
        text+='</table>'
    return '<html><body>'+text+'</body></html>'


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false','DART_API_KEY':'test'})
        self.env.start();db.init()
        with db.connection() as conn:
            conn.executemany('INSERT INTO companies(id,name,corp_code,demo) VALUES(?,?,?,?)',
                             [('a','A','00000001',0),('b','B','00000002',0),('c','C','00000003',0),('d','D','00000004',1)])
        self.seq=0
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    def add(self,cid,year,body,published=None,scope='OFS',provider='DART 사업보고서',external=None,notes=True,facts=(),records=(),source='기업 공시'):
        self.seq+=1
        day=published or f'{year+1}-03-20'
        receipt=day.replace('-','')+f'{self.seq:06}'
        external=external or receipt+':business:'+rw.SECTION
        result=store.save_bundle(BundleIn(document={'company_id':cid,'provider':provider,'title':f'{year}년 연구개발',
          'external_id':external,'source_type':source,'reference_date':f'{year}-12-31','published_at':day,'scope':scope,
          'url':'https://dart.fss.or.kr/','content':body},parse_notes=notes,facts=facts,records=records),demo=cid=='d')
        return result['document_id'],receipt
    def build(self,cid='a',start=2023,end=2025,cutoff=date(2026,6,1),scope='OFS',peers=()):
        return rw.build(cid,cutoff,end,4,'annual',scope,start,cid=='d',peers)['points']
    def test_reported_count_priority_even_zero_and_real_revisions(self):
        self.add('a',2024,report(2024,2000,1000,20))
        original,_=self.add('a',2025,report(2025,2500,1500,0))
        self.add('a',2025,report(2025,2500,1500,25),published='2026-07-01')
        p=self.build()[-1]
        self.assertEqual((p['status'],p['value'],p['scope']),('공시',0,'OFS'))
        self.assertIn(original,p['source_ids'])
        self.assertEqual(self.build(cutoff=date(2026,7,2))[-1]['value'],25)

    def test_historical_only_previous_years_and_both_cost_bases(self):
        first,_=self.add('a',2023,report(2023,10000,4000,40)) # labor/person 100m
        second,_=self.add('a',2024,report(2024,12000,6000,50)) # labor/person 120m
        target,_=self.add('a',2025,report(2025,15000,6600))
        p=self.build()[-1]
        self.assertEqual((p['value'],p['status'],p['cost_key']),(60,'추정','rd_personnel'))
        self.assertEqual((p['lower'],p['upper']),(55,66))
        self.assertEqual({s['year'] for s in p['samples']},{2023,2024})
        self.assertTrue({first,second,target}<=set(p['source_ids']))
        self.assertIsNone(p['rd_per_person']) # not a circular calculated benchmark

    def test_total_cost_fallback_with_no_labor(self):
        self.add('a',2024,report(2024,10000,count=40))
        self.add('a',2025,report(2025,15000))
        p=self.build()[-1]
        self.assertEqual((p['value'],p['cost_key'],p['confidence']),(60,'rd_total','낮음'))
        self.assertIsNone(p['lower'])

    def test_no_lookahead_or_recursive_estimate(self):
        self.add('a',2023,report(2023,10000))
        self.add('a',2024,report(2024,12000,count=40))
        self.add('a',2025,report(2025,15000))
        p=self.build()
        self.assertIsNone(p[0]['value'])
        self.assertEqual(p[2]['value'],50)
        self.assertEqual([s['year'] for s in p[2]['samples']],[2024])

    def test_peers_require_two_actual_same_year_same_scope_and_no_duplicates(self):
        self.add('a',2025,report(2025,15000))
        self.add('b',2025,report(2025,10000,count=40))
        self.add('c',2025,report(2025,12000,count=40,scope='연결 기준'),scope='CFS')
        self.assertIsNone(self.build(peers=['b','b','c'])[-1]['value'])
        self.add('c',2025,report(2025,12000,count=40),published='2026-03-21')
        p=self.build(peers=['b','c'])[-1]
        self.assertEqual(p['value'],55) # 150억 / 2.75억
        self.assertEqual((p['lower'],p['upper']),(50,60))
        self.assertEqual({s['name'] for s in p['samples']},{'B','C'})
        self.assertIsNone(self.build(peers=['b','c'],cutoff=date(2026,3,20))[-1]['value'])
        with self.assertRaises(ValueError):self.build(peers=['d'])

    def test_scope_without_evidence_never_assumes_saved_scope(self):
        self.add('a',2024,report(2024,10000,count=40,scope=''),scope='OFS')
        self.add('a',2025,report(2025,15000),scope='OFS')
        p=self.build()
        self.assertEqual(p[1]['status'],'공시');self.assertIsNone(p[1]['scope'])
        self.assertIsNone(p[-1]['value'])
        self.assertIsNone(self.build(scope='CFS')[-1]['value'])

    def test_same_receipt_cost_ratio_scope_reconciliation_requires_both_scopes(self):
        _,receipt=self.add('a',2025,report(2025,10000,count=40,scope='',count_scope='별도 기준',ratio=5))
        def revenue(v,scope):
            return {'metric':'revenue','fiscal_year':2025,'quarter':4,'basis':'ytd','scope':scope,'value':v,'locator':'revenue'}
        f1,_=self.add('a',2025,'{"list":[]}',provider='OpenDART',external=receipt,scope='OFS',facts=[revenue(200e9,'OFS')],notes=False)
        self.assertIsNone(self.build()[-1]['rd_total']['scope'])
        self.add('a',2025,'{"list":[]}',provider='OpenDART',external=receipt,scope='CFS',facts=[revenue(300e9,'CFS')],notes=False)
        p=self.build()[-1]
        self.assertEqual(p['rd_total']['scope'],'OFS')
        self.assertIn(f1,p['source_ids'])
        self.assertEqual(p['rd_per_person'],250e6)

    def test_conflict_and_forecast_count_are_not_estimated(self):
        self.add('a',2024,report(2024,10000,count=40))
        conflict=report(2025,15000,count=50).replace('</body></html>','')+report(2025,count=60).replace('<html><body>','')
        self.add('a',2025,conflict)
        p=self.build()[-1]
        self.assertIsNone(p['value']);self.assertIn('상충',p['method'])
        body='<h2>연구인력 채용계획 (별도 기준)</h2><p>(단위: 명)</p><table><tr><th>구분</th><th>인원</th></tr><tr><td>연구인력</td><td>100</td></tr></table><p>당사 연구인력 총 100명 채용 예정.</p>'
        self.add('b',2025,body)
        self.assertIsNone(self.build('b')[-1]['value'])

    def test_salary_scenario_requires_explicit_original_unit(self):
        self.add('a',2025,report(2025,15000,labor=6000))
        raw='<h2>직원 현황</h2><p>(단위 : 명, 백만원, 기준일: 2025년 12월 31일)</p><table><tr><th>구분</th><th>현원</th><th>1인 평균 급여액</th></tr><tr><td>합계</td><td>100</td><td>100</td></tr></table>'
        self.add('a',2025,raw.replace('백만원, ',''),provider='DART 정기보고서 상세',external='20260320009999:business:직원현황',notes=False)
        self.assertIsNone(self.build()[-1]['value'])
        self.add('a',2025,raw,published='2026-03-21',provider='DART 정기보고서 상세',external='20260321009999:business:직원현황',notes=False)
        p=self.build()[-1]
        self.assertEqual((p['status'],p['value']),('시나리오',60))
        self.assertIn('대용치',p['method'])
        self.assertIsNone(p['lower'])

    def test_explicit_alternate_scope_is_labelled_not_mixed(self):
        self.add('a',2024,report(2024,10000,count=40),scope='OFS')
        self.add('a',2025,report(2025,15000),scope='OFS')
        p=self.build(scope='CFS')[-1]
        self.assertEqual((p['value'],p['status'],p['scope']),(60,'추정','OFS'))

    def test_peer_labor_share_salary_fallback_uses_median_observed_share(self):
        self.add('a',2025,report(2025,15000))
        self.add('b',2025,report(2025,10000,labor=3000))
        self.add('c',2025,report(2025,10000,labor=6000))
        raw='<h2>직원 현황</h2><p>(단위 : 명, 백만원, 기준일: 2025년 12월 31일)</p><table><tr><th>구분</th><th>현원</th><th>1인 평균 급여액</th></tr><tr><td>합계</td><td>100</td><td>100</td></tr></table>'
        self.add('a',2025,raw,provider='DART 정기보고서 상세',external='20260320009999:business:직원현황',notes=False)
        p=self.build(peers=['b','c'])[-1]
        self.assertEqual((p['status'],p['value']),('시나리오',68))
        self.assertEqual((p['lower'],p['upper']),(45,90))
        self.assertIn('중앙값',p['method'])

    def test_newer_invalid_salary_or_unknown_peer_never_breaks_target(self):
        self.add('a',2025,report(2025,15000,count=60))
        self.add('a',2025,'',provider='DART 정기보고서 상세',external='20260320009999:business:직원현황',notes=False)
        p=self.build(peers=['unknown'])[-1]
        self.assertEqual((p['status'],p['value']),('공시',60))

    def test_direct_disclosed_research_cost_per_head_priority(self):
        self.add('a',2025,report(2025,15000,labor=6000,per_head=100))
        p=self.build()[-1]
        self.assertEqual((p['status'],p['value'],p['confidence']),('추정',60,'높음'))

    def test_employee_total_research_role_and_ratio(self):
        rows=[{'fo_bbm':b,'sexdstn':sex,'sm':n,'stlm_dt':'2025-12-31'} for b,sex,n in [('합계','남',80),('합계','여',20),('연구개발','남',25),('연구개발','여',5)]]
        self.add('a',2025,json.dumps({'list':rows}),provider='OpenDART 정기보고서 주요정보',external='20260320009876:v2:employees',notes=False)
        p=self.build()[-1]
        self.assertEqual((p['value'],p['status'],p['share']),(30,'공시',30))
        self.assertEqual(p['employee_total']['value'],100)

    def test_nonannual_and_future_filing_cutoff_and_api_readonly(self):
        self.add('a',2025,report(2025,15000,count=60))
        with TestClient(app) as client:
            res=client.get('/api/v2/research-workforce/a',params={'as_of':'2026-02-01','year':2026,'quarter':1,'period':'quarter','scope':'OFS','start_year':2024})
            self.assertEqual(res.status_code,200)
            self.assertEqual([p['year'] for p in res.json()['points']],[2024,2025])
            self.assertIsNone(res.json()['points'][-1]['value'])
            before=db.setting('unrelated')
            res=client.get('/api/v2/research-workforce/a',params=[('as_of','2026-06-01'),('year','2025'),('quarter','4'),('scope','OFS'),('start_year','2025'),('peer_ids','b'),('peer_ids','c')])
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.json()['points'][0]['value'],60)
            self.assertEqual(db.setting('unrelated'),before)

    def test_collection_fetches_only_annual_research_section_on_cfs(self):
        ctx=v2_routes.Context(company_id='a',as_of=date(2026,8,1),year=2026,quarter=2,period='quarter',scope='CFS',start_year=2024)
        async def run():
            with patch.object(DartClient,'periodic_filing',AsyncMock(side_effect=[{'rcept_no':'20260320000001'},{'rcept_no':'20250320000001'}])) as filing,patch.object(DartClient,'business_sections',AsyncMock(return_value={'document_ids':[1],'gaps':[]})) as sections,patch.object(DartClient,'sync',AsyncMock(side_effect=AssertionError('unrelated financial collection'))):
                value=await v2_routes.collect_research_workforce(ctx)
            self.assertEqual(value['collected'],2)
            self.assertEqual([c.args[1:3] for c in filing.call_args_list],[(2025,4),(2024,4)])
            self.assertTrue(all(c.args[-1]==(rw.SECTION,) for c in sections.call_args_list))
        asyncio.run(run())


if __name__=='__main__':unittest.main()
