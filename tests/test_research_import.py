"""Annual research evidence registration and isolation regression tests."""
import csv
import io
import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch
from fastapi.testclient import TestClient
from ci_studio import db, research_import as ri, research_workforce as rw
from ci_studio.app import app


class ResearchImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'CI_DATA_DIR':self.tmp.name,'CI_REQUIRE_AUTH':'false','CI_ENABLE_DEMO':'false'})
        self.env.start();db.init()
        with db.connection() as conn:
            conn.executemany('INSERT INTO companies(id,name,demo) VALUES(?,?,?)',[('a','테스트회사',0),('b','동명별도회사',0),('demo','가상회사',1)])
    def tearDown(self):
        self.env.stop();self.tmp.cleanup()
    def row(self,**overrides):
        r=dict(zip(ri.HEADERS,['테스트회사','연구소','테스트 연구소','2024-12-31','2025-12-01','7','5','2','0','국가연구안전정보시스템','https://labs.go.kr/']))
        return r|overrides
    def csv(self,*rows):
        f=io.StringIO();w=csv.DictWriter(f,fieldnames=ri.HEADERS);w.writeheader();w.writerows(rows);return '\ufeff'+f.getvalue()
    def series(self,cutoff=date(2026,1,1),cid='a',scope='OFS'):
        return rw.build(cid,cutoff,2024,4,'annual',scope,2024,cid=='demo')['points'][0]
    def test_institute_data_are_not_company_headcount(self):
        raw=self.csv(self.row(),self.row(기관명='테스트 2호',전체인원='11',전담연구원='8',연구보조원='3'))
        self.assertEqual(ri.register('a',raw,True),{'registered':2,'duplicates':0})
        self.assertEqual(ri.register('a',raw,True),{'registered':0,'duplicates':2})
        point=self.series()
        self.assertIsNone(point['value']);self.assertEqual([x['total'] for x in point['registered']],[7,11])
        self.assertEqual(self.series(date(2025,11,30))['registered'],[])
        self.assertEqual(self.series(cid='b')['registered'],[])
        self.assertEqual(self.series(cid='demo')['registered'],[])
    def test_company_total_is_labeled_user_registered_and_not_benchmark(self):
        raw=self.csv(self.row(집계범위='법인전체',기관명='테스트회사',제공기관='테스트회사 공식 IR',원문URL='https://example.com/ir'))
        ri.register('a',raw,True)
        point=self.series(scope='CFS')
        self.assertEqual((point['status'],point['scope'],point['value']),('등록','OFS',7))
        self.assertIsNone(point['rd_per_person'])
        self.assertEqual(point['confidence'],'사용자 확인')
        sample={'actual':point['actual'],'rd_total':{'scope':'OFS','as_of':'2024-12-31','value':700},'year':2024}
        self.assertIsNone(rw.comparable(sample,'rd_total','OFS'))
    def test_invalid_batch_atomic_and_unsigned(self):
        valid=self.row()
        for bad in (self.row(회사명='다른 회사'),self.row(전체인원='-7'),self.row(전담연구원='6'),self.row(집계범위='법인전체',기관명='테스트회사'),
                    self.row(기준일='2025-12-31'),self.row(원문URL='javascript:alert(1)'),self.row(공개확인일='2024-12-31')):
            with self.assertRaises(ValueError):ri.register('a',self.csv(valid,bad),True)
        with self.assertRaises(ValueError):ri.register('a',self.csv(valid),False)
        with self.assertRaises(ValueError):ri.register('demo',self.csv(valid),True)
        with db.connection() as conn:self.assertEqual(conn.execute('SELECT COUNT(*) FROM documents').fetchone()[0],0)
    def test_revision_uses_stable_institute_key_and_cutoff(self):
        ri.register('a',self.csv(self.row()),True)
        ri.register('a',self.csv(self.row(전체인원='9',전담연구원='7',공개확인일='2025-12-15',원문URL='https://labs.go.kr/updated')),True)
        self.assertEqual(self.series(date(2025,12,10))['registered'][0]['total'],7)
        self.assertEqual([r['total'] for r in self.series()['registered']],[9])
    def test_http_contract_and_user_source_type(self):
        with TestClient(app) as client:
            url='/api/v2/research-workforce/a/import'
            self.assertEqual(client.post(url,json={'csv_text':self.csv(self.row()),'confirmed':False}).status_code,422)
            self.assertEqual(client.post(url,json={'csv_text':self.csv(self.row()),'confirmed':True}).json()['registered'],1)
            res=client.get('/api/v2/research-workforce/a',params={'as_of':'2026-01-01','year':2024,'quarter':4,'scope':'OFS','start_year':2024})
            self.assertEqual(res.status_code,200);self.assertEqual(res.json()['points'][0]['registered'][0]['total'],7)
        with db.connection() as conn:self.assertEqual(conn.execute('SELECT source_type FROM documents WHERE provider=?',(ri.PROVIDER,)).fetchone()[0],'사용자 입력')


if __name__=='__main__':unittest.main()
