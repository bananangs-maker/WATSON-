import json, unittest, os, tempfile
from datetime import date
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
from ci_studio import causal_graph as cg, supplemental as s, deep_analysis as da, db, store, filing_analysis
from ci_studio.models import BundleIn

CTX=(2025,4,'annual','CFS')
def filing(i,title):
    return {'corp_code':'12345678','rcept_no':f'20260301{i:06d}','report_nm':title,'rm':''}
def doc(i):
    return {'id':i,'provider':s.DART_PROVIDER,'external_id':f'20260301{i:06d}',
        'title':'공시','scope':'CFS','published_at':'2026-03-01T14:59:59+00:00','reference_date':'2026-03-01','url':'https://dart.fss.or.kr'}
def note(i,body):
    return {'document_id':i,'locator':'주요내용','body':body,'supplemental':True}
PREFIX='2025년 연간 연결 기준 '
class ExactPaths(unittest.TestCase):
    def test_distinct_receipts_and_signed_intermediate(self):
        docs={i:doc(i) for i in range(1,4)}
        notes=[note(1,PREFIX+'원재료 가격 상승으로 인해 매출원가가 증가하였습니다.'),
            note(2,PREFIX+'매출원가 증가로 영업이익이 감소하였습니다.'),
            note(3,PREFIX+'영업이익 감소로 영업현금흐름이 감소하였습니다.')]
        edges=cg.extract(notes,docs,CTX)
        paths,conflict=cg.paths(edges)
        self.assertEqual(len(paths),1);self.assertEqual(len(paths[0]),3);self.assertFalse(conflict)
        same={i:docs[i]|{'external_id':docs[1]['external_id']+f':{i}'} for i in docs}
        self.assertFalse(cg.paths(cg.extract(notes,same,CTX))[0])
    def test_mismatches_and_forecasts_abstain(self):
        for phrase in ['2024년 연간 연결 기준 매출원가 증가로 영업이익이 감소하였습니다.',
                       '2025년 연간 별도 기준 매출원가 증가로 영업이익이 감소하였습니다.',
                       '2025년 4분기 연결 기준 매출원가 증가로 영업이익이 감소하였습니다.',
                       '2025년 연간 연결 기준 A사업부 매출원가 증가로 영업이익이 감소하였습니다.',
                       PREFIX+'매출원가 증가로 영업이익 감소가 예상됩니다.',
                       '매출원가 증가로 영업이익이 감소하였습니다.']:
            self.assertIsNone(cg.parse(phrase,CTX,True))
        self.assertIsNone(cg.parse(PREFIX+'매출원가 증가로 영업이익이 감소하였습니다.',(2025,4,'quarter','CFS'),True))
    def test_conflicting_signs_prevent_chain(self):
        docs={i:doc(i) for i in range(1,4)}
        notes=[note(1,PREFIX+'원재료 가격 상승으로 인해 매출원가가 증가하였습니다.'),
               note(2,PREFIX+'매출원가 증가로 영업이익이 감소하였습니다.'),
               note(3,PREFIX+'판매량 감소로 매출원가가 감소하였습니다.')]
        paths,conflicts=cg.paths(cg.extract(notes,docs,CTX));self.assertFalse(paths);self.assertIn('매출원가',conflicts)
    def test_price_is_not_expense(self):
        notes=[note(1,PREFIX+'수요 증가로 원재료 가격이 상승하였습니다.'),
               note(2,PREFIX+'원재료비 증가로 영업이익이 감소하였습니다.')]
        self.assertFalse(cg.paths(cg.extract(notes,{1:doc(1),2:doc(2)},CTX))[0])
class Sources(unittest.TestCase):
    def test_listing_excludes_future_other_company_and_flags_correction(self):
        rows=[filing(1,'기업설명회(IR)개최(안내공시)'),filing(2,'[기재정정]기업설명회(IR)개최(안내공시)'),
            filing(3,'증권신고서(채무증권)'),filing(4,'신규시설투자등'),filing(5,'주식등의대량보유상황보고서')]
        rows.extend([filing(6,'신용평가')|{'corp_code':'87654321'},filing(7,'신용평가')|{'rcept_no':'20270301000007'}])
        out=s.select_filings(rows,'12345678','20250101','20261228')
        self.assertEqual(len(out),4);self.assertTrue(all(r['ambiguous'] for r in out if '기업설명회' in r['title']))
        self.assertEqual(len({r['category'] for r in out}),3)
    def test_rss_source_scope_and_publication(self):
        xml=b'<rss><channel><title>KDI RSS</title><item><title>Battery</title><link>https://eiec.kdi.re.kr/policy/domesticView.do?ac=123</link><description>summary</description><pubDate>20261224</pubDate></item><item><title>Fake</title><link>https://example.com/policy/domesticView.do?ac=123</link><description>summary</description><pubDate>20261224</pubDate></item></channel></rss>'
        out=s.rss_items(xml);self.assertEqual(len(out),1)
        self.assertFalse(s.match_research([out[0]|{'title':'반도체 산업 전망'}],['반도체'],date(2026,12,23),2026))
        self.assertEqual(len(s.match_research([out[0]|{'title':'반도체 산업 전망'}],['반도체'],date(2026,12,28),2026)),1)
        with self.assertRaises(ValueError):s.rss_items(b'<!DOCTYPE rss><rss/>')
    def test_explicit_form_reason_needs_exact_scope_and_period(self):
        raw='<table><tr><td>1. 재무제표의 종류</td><td>연결</td></tr><tr><td>- 시작일</td><td>2025-01-01</td><td>2024-01-01</td></tr><tr><td>- 종료일</td><td>2025-12-31</td><td>2024-12-31</td></tr><tr><td>5. 매출액 또는 손익구조 변동 주요원인</td><td>전방 수요 감소 및 원재료 비용 증가</td></tr></table>'
        body=s.visible_text(raw)
        self.assertIn('전방 수요 감소',s.explicit_loss_reason(body,2025,'CFS'))
        self.assertFalse(s.explicit_loss_reason(body,2025,'OFS'));self.assertFalse(s.explicit_loss_reason(body,2024,'CFS'))
    def test_management_text_explicit_antecedent(self):
        body='당사는 전방산업의 성장세를 바탕으로 시장점유율을 확대하였습니다. 그 결과 매출액과 영업이익 모두 성장하였습니다. 향후 수요 확대를 통하여 영업이익이 증가할 전망입니다.'
        reasons=s.management_reasons(body)
        self.assertTrue(any(r['chain'] for r in reasons));self.assertFalse(any('전망' in r['text'] for r in reasons))
    def test_pipeline_separate_context_and_asof(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'CI_DATA_DIR':tmp}):
            db.init()
            with db.connection() as c:c.execute("INSERT INTO companies(id,name) VALUES('x','테스트')")
            receipt='20260301000001'
            payload={'category':'실적·IR 관련 공시','sections':[{'heading':'원문','body':'1. 재무제표의 종류 | 연결\n- 시작일 | 2025-01-01\n- 종료일 | 2025-12-31\n5. 매출액 또는 손익구조 변동 주요원인 | 제품 수요 감소 및 원재료비 증가'}],'source_kind':'공시 원문 일부 절'}
            store.save_bundle(BundleIn(document={'company_id':'x','provider':s.DART_PROVIDER,'title':'매출액또는손익구조30%이상변동','external_id':receipt,'reference_date':'2026-03-01','published_at':'2026-03-01','scope':'CFS','source_type':'기업 공시','content':json.dumps(payload)},parse_notes=False))
            before=filing_analysis.build('x','2026-02-28',2025,start_year=2025)
            self.assertFalse(before['deep_analysis']['supplemental_sources'])
            after=filing_analysis.build('x','2026-03-03',2025,start_year=2025)
            self.assertEqual(len(after['deep_analysis']['supplemental_sources']),1)
            self.assertFalse(any('제품 수요' in x['text'] for x in after['deep_analysis']['cases']['financial']['direct_causes']))
            with db.connection() as c:c.execute('INSERT INTO cache VALUES(?,?,?)',(s.manifest_key('x','CFS',2025,'2026-03-03'),9999999999,json.dumps([receipt])))
            valid=filing_analysis.build('x','2026-03-03',2025,start_year=2025)
            self.assertTrue(any('제품 수요' in x['text'] for x in valid['deep_analysis']['cases']['financial']['direct_causes']))
            self.assertIsNone(valid['financials']['values']['revenue'])
            self.assertNotEqual(after['fingerprint'],valid['fingerprint'])

class SameReceiptFallback(unittest.IsolatedAsyncioTestCase):
    async def test_limited_listing_still_reads_primary_management_without_claiming_revision_search(self):
        from ci_studio.dart import DartUnavailable
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'CI_DATA_DIR':tmp}):
            db.init()
            with db.connection() as c:c.execute("INSERT INTO companies(id,name,corp_code) VALUES('x','표본','12345678')")
            receipt='20260301000001'
            store.save_bundle(BundleIn(document={'company_id':'x','provider':'OpenDART','title':'재무제표','external_id':receipt,'reference_date':'2025-12-31','published_at':'2026-03-01','scope':'CFS','source_type':'기업 공시','content':'{}'}))
            cli=SimpleNamespace(disclosures=AsyncMock(side_effect=DartUnavailable('추가 자료 한도')))
            ctx=SimpleNamespace(year=2025,period='annual',scope='CFS',company_id='x',as_of=date(2026,12,30))
            sections=[{'heading':'재무상태및영업실적','body':'원재료 가격 하락으로 인해 영업이익이 증가하였습니다.','actual_scope':'CFS'}]
            with patch.object(s,'filing_sections',new=AsyncMock(return_value=sections)) as view:
                r=await s.collect_dart(ctx,store.company('x'),cli)
            self.assertEqual(r['collected'],1);self.assertTrue(r['errors'])
            view.assert_awaited_once_with(cli,receipt,True)
            self.assertEqual(s.manifest('x','CFS',2025,ctx.as_of),[])
            docs=store.documents('x',str(ctx.as_of),True,False)
            notes,sources=s.evidence(docs,2025,str(ctx.as_of),[],'CFS','annual')
            self.assertEqual(len(notes),1);self.assertTrue(notes[0]['management_reason']['receipt_only'])
            self.assertFalse(notes[0]['body'])  # no cross-document inferred path
            self.assertIn('동일 접수번호',sources[0]['source_kind'])
            self.assertFalse(s.evidence(docs,2025,'2026-02-28',[],'CFS','annual')[0])
            # A later correction marker blocks use of the earlier management text.
            store.save_bundle(BundleIn(document={'company_id':'x','provider':'DART 공시 버전','title':'정정','external_id':'20260401000001','reference_date':'2025-12-31','published_at':'2026-04-01','scope':'CFS','source_type':'기업 공시','content':'{}'}))
            self.assertFalse(s.evidence(store.documents('x',str(ctx.as_of),True,False),2025,str(ctx.as_of),[],'CFS','annual')[0])

class ManagementScopeRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_absence_notice_without_heading_confirms_sole_scope_and_loss_reason(self):
        receipt='20260301000001'
        fields={'length':'95','rcpNo':receipt}
        client=SimpleNamespace(viewer_nodes=AsyncMock(return_value=[
            ('재무상태및영업실적',fields|{'eleId':'1'}),('연결재무제표',fields|{'eleId':'2'})]))
        async def page(path,params,limit):
            if params['eleId']=='2':return '<p>해당사항이 없습니다</p>'
            return '<p>당기 영업손실은 법률비용이 감소함에 따라 축소되어 USD 150천입니다.</p><p>당기순손실 증가는 파생상품평가손실이 금융원가로 반영된 것이 주요한 원인입니다.</p>'
        client.public_viewer=AsyncMock(side_effect=page)
        sections=await s.filing_sections(client,receipt,True)
        self.assertEqual(sections[0]['actual_scope'],'OFS')
        reasons=s.management_reasons(sections[0]['body'])
        self.assertTrue(any('영업손실' in r['text'] for r in reasons))
        self.assertTrue(any('당기순손실' in r['text'] for r in reasons))

    async def test_mixed_scope_never_overridden(self):
        fields={'length':'95','rcpNo':'20260301000001'}
        client=SimpleNamespace(viewer_nodes=AsyncMock(return_value=[('재무상태및영업실적',fields|{'eleId':'1'}),('연결재무제표',fields|{'eleId':'2'})]))
        async def page(path,params,limit):
            if params['eleId']=='2':return '<p>해당사항이 없습니다</p>'
            return '<p>요약 재무상태표(연결) 및 요약 손익계산서(별도) 당기 매출액과 영업이익 증감 원인입니다.</p>'
        client.public_viewer=AsyncMock(side_effect=page)
        self.assertNotIn((await s.filing_sections(client,fields['rcpNo'],True))[0]['actual_scope'],('CFS','OFS'))
