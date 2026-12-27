import unittest
from ci_studio.executive_intelligence import build, qualifications, tenure
from datetime import date

def row(name, birth='1970년 03월', career='', tenure='10년 6개월', **kw):
    return {'nm':name,'birth_ym':birth,'main_career':career,'hffc_pd':tenure,'ofcps':'상무',**kw}

def period(day, rows):
    return {'date':day,'source_id':3,'receipt':'20260331000001','rows':rows}

class ExecutiveIntelligenceTests(unittest.TestCase):
    def test_education_and_employers(self):
        self.assertEqual(qualifications('서울대 경제학과 졸업; 연세대학교 경영학 석사; 前 삼성전자 상무'),
                         (['서울대학교','연세대학교'],['경제학','경영학'],'석사',['삼성전자']))
        self.assertEqual(qualifications('서울대학교 교수; KAIST 박사과정 수료')[:3],(['KAIST'],[],None))
    def test_duplicate_identity_and_unknown_coverage(self):
        a=row('김가람',career='서울대학교 화학공학 학사\nKAIST 화학공학 박사\n前 삼성전자 상무\n외부 영입',chrg_job='생산·품질')
        b=row('박가람','1975.11',career='-',tenure='-',chrg_job='재무')
        p=build({'executives':[period('2025-12-31',[a,a,b])]})['periods'][0]
        self.assertEqual(p['total'],2)
        self.assertEqual(p['advanced_share'],50)
        self.assertEqual(p['external_share'],50)
        self.assertEqual(p['average_age'],52.5)
        self.assertEqual(p['average_tenure'],10.5)
        self.assertEqual(p['coverage']['degree'],1)
        self.assertEqual(p['coverage']['origin'],1)
        self.assertEqual(p['distributions']['degree'][-1]['label'],'미확인')
    def test_unknown_cannot_be_zero(self):
        p=build({'executives':[period('2025-12-31',[row('가람',career='前 삼성전자 상무',tenure='-')])]})['periods'][0]
        self.assertIsNone(p['external_share'])
        self.assertIsNone(p['advanced_share'])
        self.assertIsNone(p['average_tenure'])
    def test_new_departed_and_gap(self):
        a,b,c=row('가람'),row('나라'),row('다라')
        points=build({'executives':[period('2023-12-31',[a,b]),period('2024-12-31',[a,c]),period('2026-12-31',[a])]})['periods']
        self.assertEqual((points[1]['new'],points[1]['departed'],points[1]['retained']),(1,1,1))
        self.assertIsNone(points[-1]['departed'])
        self.assertIsNone(build({'executives':[period('2023-12-31',[a]),period('2024-12-31',[b])]},period='quarter')['periods'][1]['new'])
    def test_original_fallback(self):
        def cells(values):return [{'text':v,'rowSpan':1,'colSpan':1} for v in values]
        orig={'date':'2025-12-31','source_id':4,'section':'임원현황','blocks':[{'type':'table','rows':[cells(['성명','직위','출생년월','학력','주요경력','재직기간']),cells(['김가람','상무','1970.03','서울대 경영학 석사','내부 승진','0년'])]}]}
        p=build({},[orig])['periods'][0]
        self.assertEqual(p['source_id'],4)
        self.assertEqual(p['advanced_share'],100)
        self.assertEqual(p['average_tenure'],0)
        self.assertEqual(p['external_share'],0)
    def test_tenure(self):
        self.assertEqual(tenure('2015.06~현재',date(2025,12,31)),10.5)
        self.assertIsNone(tenure('10',date(2025,12,31)))
