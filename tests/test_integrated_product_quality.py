"""Cross-view financial consistency, conservative identity and checkpoint regression."""
import os
import tempfile
import sqlite3
import threading
import unittest
from unittest.mock import patch
from ci_studio import db, store, performance, disclosure_detail as dd, filing_analysis, risk, v2_analysis, turso
from ci_studio.seed import seed
from ci_studio.models import BundleIn
from tests.test_performance import SOL, COST, source_price

class IntegratedQuality(unittest.TestCase):
    def test_source_fixture_across_views_and_cutoff(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CI_DATA_DIR=temp, CI_ENABLE_DEMO='false'):
            db.init();seed()
            receipt='20260316007098'
            def document(ext, provider, pub, reference, values=(), content='', scope='CFS'):
                return store.save_bundle(BundleIn(document={
                    'company_id':'soulbrain','provider':provider,'title':'비용의 성격별 분류',
                    'external_id':ext,'reference_date':reference,'published_at':pub,'scope':scope,
                    'url':'https://dart.fss.or.kr/','source_type':'기업 공시','content':content},
                    facts=[dict(metric=k,fiscal_year=y,quarter=4,basis='ytd',scope=scope,value=v,state='확인',locator=k) for y,k,v in values],
                    parse_notes=bool(content)))
            document(receipt,'OpenDART','2026-03-16','2025-12-31',[(y,k,v) for y,row in SOL.items() for k,v in row.items()])
            content='<h2>비용의 성격별 분류</h2><p>(단위 : 천원)</p><table><thead><tr><th>구분</th><th>당기</th><th>전기</th></tr></thead>'+''.join(f'<tr><td>{n}</td><td>{b:,}</td><td>{a:,}</td></tr>' for n,a,b in COST)+'</table>'
            document(receipt+':viewer-notes','OpenDART 원문','2026-03-16','2026-03-16',content=content)
            cutoff='2026-03-17'
            fin=store.financials('soulbrain',cutoff,'CFS',True,False,True)
            a=fin.report(2025,4,'annual');b=fin.report(2024,4,'annual')
            self.assertEqual(a['values']['ebitda'],198527939522)
            self.assertEqual(b['values']['ebitda'],226915996594)
            self.assertEqual(a['ebitda_basis'],'손익 반영 상각')
            chart=v2_analysis.build('soulbrain',cutoff,2025,4,'annual','CFS',False,2024)
            self.assertEqual(chart['rows'][-1]['values']['ebitda'],a['values']['ebitda'])
            report=filing_analysis.build('soulbrain',cutoff,2025,4,'annual','CFS',False,2024)
            self.assertEqual(report['financials']['values']['ebitda'],a['values']['ebitda'])
            self.assertEqual(report['performance']['status'],'available')
            r=risk.evaluate(fin,2025,4,[])
            self.assertEqual(r['ebitda_basis'],a['ebitda_basis'])
            self.assertEqual(next(x for x in r['rules'] if x['code']=='D03')['observed']['EBITDA'],a['values']['ebitda'])
            with db.connection() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM cache WHERE key LIKE 'filing-analysis:%'").fetchone()[0],0)
            self.assertIsNone(store.financials('soulbrain','2026-03-15','CFS',True,False,True).value('pnl_da',2025,4,'annual'))
            self.assertIsNone(store.financials('soulbrain',cutoff,'OFS',True,False,True).value('pnl_da',2025,4,'annual'))
            document('20260401000001','DART 공시 버전','2026-04-01','2025-12-31')
            self.assertIsNone(store.financials('soulbrain','2026-04-02','CFS',True,False,True).value('pnl_da',2025,4,'annual'))

    def test_wal_snapshot_with_concurrent_commits(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CI_DATA_DIR=temp):
            db.init()
            checkpoint=turso.Checkpoints()
            checkpoint.state['mode']='active'
            snapshots=[]
            start=threading.Event()
            end=threading.Event()
            def writer():
                with sqlite3.connect(checkpoint.path) as conn:
                    start.wait(timeout=3)
                    for i in range(25):
                        conn.execute("INSERT OR REPLACE INTO settings VALUES ('concurrent',?)",(str(i),))
                        conn.commit()
                    end.set()
            def save(path):
                # The source read transaction must be released before network I/O.
                self.assertFalse(checkpoint.source.in_transaction)
                with sqlite3.connect(path) as conn:
                    self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0],'ok')
                    snapshots.append(conn.execute("SELECT value FROM settings WHERE key='concurrent'").fetchone())
            with db.connection() as conn:
                conn.execute("INSERT INTO cache VALUES ('large',9999999999,hex(randomblob(1000000)))")
            thread=threading.Thread(target=writer)
            thread.start()
            try:
                with patch.object(checkpoint,'save',side_effect=save):
                    start.set()
                    self.assertIsNone(checkpoint.sync()['error'])
                    self.assertTrue(end.wait(5))
                    self.assertIsNone(checkpoint.sync()['error'])
                    self.assertEqual(snapshots[-1],('24',))
            finally:
                thread.join(timeout=5)
                checkpoint.close()

    def test_price_heading_and_receipt(self):
        notes=source_price()
        notes[0]['body']=notes[0]['body'].replace('반도체 소재의 판매가격','주요 제품 등의 가격변동추이 반도체 소재의 판매가격').replace('반도체 소재의 원재료 가격','주요 원재료 등의 가격변동추이 반도체 소재의 원재료 가격')
        rows=performance.price_changes(notes,2025,{})
        self.assertEqual(next(r for r in rows if r['branch']=='반도체 소재')['spread'],-1)

    def test_verified_rename_requires_entire_comparative_match(self):
        snapshot={'rows':[{'name':'반도체소재','revenue':{'value':70}},{'name':'디스플레이소재','revenue':{'value':30}}]}
        valid={'revenue':{'반도체':{'value':70},'디스플레이':{'value':30}}}
        self.assertEqual(dd._snapshot_mapping(snapshot,valid,'segment'),{'반도체소재':'반도체','디스플레이소재':'디스플레이'})
        valid['revenue']['디스플레이']['value']=31
        self.assertIsNone(dd._snapshot_mapping(snapshot,valid,'segment'))
        self.assertIsNone(dd._snapshot_mapping(snapshot,valid,'geography'))

if __name__=='__main__':unittest.main()
