import os,tempfile,unittest
from datetime import date
from unittest.mock import patch,AsyncMock
from ci_studio import db, production, v2_routes
from ci_studio.seed import seed
from ci_studio.models import BundleIn
from ci_studio.store import save_bundle
from ci_studio.parsing import parse_notes

# Structural fixtures from the publicly filed production disclosures:
# multi-row merged headers, independently labelled average rate, and a
# separate production-volume table with a conflicting overseas amount.
def enchem(year=2025,q=4,cap=(30000,570000,20000),out=(1041,58091,7661),shown=(1041,57091,7661),rate=('3.47%','10.19%','38.31%'),total='10.77%'):
    period=f'{year}년 말' if q==4 else f'{year}년 {q}분기'
    def separate(name,values):
        return f"""<p>1) {name}</p><table><tr><td>(단위 : 톤)</td></tr></table>
        <table><tr><td>사업부문</td><td>품목</td><td>사업소</td><td>제14기 ({period})</td></tr>
        <tr><td rowspan="2">전해액</td><td rowspan="2">XEV, IT, EDLC, ESS 등</td><td>국내</td><td>{values[0]}</td></tr>
        <tr><td>해외</td><td>{values[1]}</td></tr><tr><td>NMP</td><td>NMP</td><td>해외</td><td>{values[2]}</td></tr>
        <tr><td colspan="3">합 계</td><td>{sum(values)}</td></tr></table>"""
    return f"""<html><body><p>3. 원재료 및 생산설비</p>
    {separate('생산능력',cap)}<p>※ 연결 재무제표 기준으로 작성하였습니다.</p>
    <p>다. 생산실적 및 가동률</p>{separate('생산실적',out)}
    <p>2) 가동률</p><table><tr><td>(단위 : 톤, %)</td></tr></table><table>
    <tr><td rowspan="2">사업부문</td><td rowspan="2">품목</td><td rowspan="2">사업소</td><td colspan="2">제14기 ({period})</td><td rowspan="2">평균가동률</td></tr>
    <tr><td>생산능력</td><td>생산실적</td></tr>
    <tr><td rowspan="2">전해액</td><td rowspan="2">XEV, IT, EDLC, ESS 등</td><td>국내</td><td>{cap[0]}</td><td>{shown[0]}</td><td>{rate[0]}</td></tr>
    <tr><td>해외</td><td>{cap[1]}</td><td>{shown[1]}</td><td>{rate[1]}</td></tr>
    <tr><td>NMP</td><td>NMP</td><td>해외</td><td>{cap[2]}</td><td>{shown[2]}</td><td>{rate[2]}</td></tr>
    <tr><td colspan="3">합 계</td><td>{sum(cap)}</td><td>{sum(out)}</td><td>{total}</td></tr></table>
    </body></html>"""

def source(content):return [n|{'document_id':1,'receipt':'20260326004943','url':'https://dart.fss.or.kr/'} for n in parse_notes(content)]

class Parser(unittest.TestCase):
    def test_merged_source_rate_and_conflicting_volume(self):
        ev={};rows=production.extract(source(enchem()),2025,4,'CFS',ev)
        rates={(r['branch'],r['site']):r for r in rows if r['metric']=='가동률'}
        self.assertEqual(len(rates),4)
        self.assertEqual(rates['전해액','국내']['value'],3.47)
        self.assertEqual(rates['전해액','해외']['value'],10.19)
        self.assertEqual(rates['전해액','해외']['status'],'원문 수치 불일치')
        self.assertAlmostEqual(rates['전해액','해외']['calculated'],57091/570000*100)
        alternate=[r for r in rows if r['branch']=='전해액' and r['site']=='해외' and r['metric']=='생산실적']
        self.assertEqual({r['value'] for r in alternate},{57091,58091})
        self.assertEqual(rates['합계','']['value'],10.77)
        self.assertEqual(production.extract(source(enchem()),2025,4,'OFS',{}),[])
    def test_percent_column_without_sign(self):
        s=enchem(2026,1,(7500,142500,5000),(272,11883,1378),(272,11883,1378),('3.62','8.34','27.56'),'8.7')
        rows=production.extract(source(s),2026,1,'CFS',{})
        rates=[r for r in rows if r['metric']=='가동률']
        self.assertEqual(len(rates),4)
        self.assertEqual(next(r['value'] for r in rates if r['total']),8.7)
        self.assertTrue(all('불일치' not in r['status'] for r in rates))
    def test_compute_from_separate_tables_only(self):
        s=enchem()
        s=s[:s.index('<p>2) 가동률</p>')]+'</body></html>'
        rows=production.extract(source(s),2025,4,'CFS',{})
        rates=[r for r in rows if r['metric']=='가동률']
        self.assertEqual(len(rates),4)
        self.assertTrue(all(r['method']=='산출' for r in rates))
        self.assertAlmostEqual(next(r['value'] for r in rates if r['total']),66793/620000*100)
    def test_wrong_year_is_not_filled(self):
        self.assertEqual(production.extract(source(enchem()),2026,4,'CFS',{}),[])

class Saved(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_ENABLE_DEMO':'false'});self.env.start();db.init();seed()
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    def save(self,y,q,content,receipt,published):
        save_bundle(BundleIn(document={'company_id':'enchem','provider':'DART 사업보고서','title':'원재료 및 생산설비','url':'https://dart.fss.or.kr/','external_id':receipt+':business:'+production.SECTION,'reference_date':str(production.period_end(y,q)),'published_at':published,'scope':'CFS','source_type':'기업 공시','content':content},parse_notes=False))
    def test_independent_no_financial_facts_and_no_lookahead(self):
        self.save(2025,4,enchem(),'20260326004943','2026-03-26')
        self.save(2026,1,enchem(2026,1,(7500,142500,5000),(272,11883,1378),(272,11883,1378),('3.62','8.34','27.56'),'8.7'),'20260515004305','2026-05-15')
        data=production.series('enchem',date(2026,4,30),2026,1,'quarter','CFS',2025)
        self.assertEqual(len(data['points'][-1]['production']),0)
        self.assertEqual(len(data['points'][-2]['production'])>0,True)
        data=production.series('enchem',date(2026,5,16),2026,1,'quarter','CFS',2025)
        self.assertEqual(next(r['value'] for r in data['points'][-1]['production'] if r['metric']=='가동률' and r['total']),8.7)
        self.assertIn('공시 기간',data['basis'])
