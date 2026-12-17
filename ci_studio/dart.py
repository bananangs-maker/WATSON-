"""Fixed-host OpenDART adapter. Credentials never enter URLs stored in DB/logs."""
import asyncio,hashlib,json,os,time,logging,re
from datetime import date,timedelta
import httpx
from lxml import etree
from .db import connection,rows,now
from .parsing import safe_zip_entries,dart_facts
from .models import BundleIn
from .store import save_bundle,company
from .dart_viewer import audit_statements, viewer_sections

logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

REPORT_CODES={1:'11013',2:'11012',3:'11014',4:'11011'}
BUSINESS_HEADINGS=('원재료및생산설비','주요계약및연구개발활동','매출및수주상황')
ALLOWED={'corpCode.xml','list.json','company.json','fnlttSinglAcntAll.json','empSttus.json','document.xml'}
GATE=asyncio.Lock()
CATALOG_GATE=asyncio.Lock()


def remember(key,value):
    with connection() as db:
        db.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))


class DartError(Exception):
    pass


class DartUnavailable(DartError):
    """A credential, service, or quota problem that affects every period."""


class DartClient:
    def __init__(self,client=None):
        self.client=client
        self.viewer_index={}
    async def request(self,endpoint,params=None,binary=False):
        if endpoint not in ALLOWED: raise DartError('허용되지 않은 OpenDART API')
        key=os.getenv('DART_API_KEY') or os.getenv('OPENDART_API_KEY')
        if not key: raise DartUnavailable('OpenDART 연동 대기: Render 환경변수 DART_API_KEY 설정 필요')
        params=params or {}
        cachekey=hashlib.sha256(json.dumps([endpoint,params],sort_keys=True).encode()).hexdigest()
        # Raw binary ZIP responses are stored as parsed source documents, not API cache.
        async with GATE:
            today=date.today().isoformat()
            with connection() as db:
                cached=db.execute('SELECT * FROM cache WHERE key=?',(cachekey,)).fetchone()
                if not binary and cached and cached['expires_at']>time.time(): return json.loads(cached['content'])
                db.execute('INSERT OR IGNORE INTO usage(day,calls) VALUES(?,0)',(today,))
                count=db.execute('SELECT calls FROM usage WHERE day=?',(today,)).fetchone()[0]
                if count>=int(os.getenv('DART_DAILY_LIMIT','500')): raise DartUnavailable('앱 일일 호출 상한 도달. 유료 전환/자동 상한 해제 없음')
            client=self.client
            owns=client is None
            if owns: client=httpx.AsyncClient(timeout=30,follow_redirects=False)
            try:
                attempts=1 if binary else 3
                for attempt in range(attempts):
                    with connection() as db:
                        count=db.execute('SELECT calls FROM usage WHERE day=?',(today,)).fetchone()[0]
                        if count>=int(os.getenv('DART_DAILY_LIMIT','500')): raise DartUnavailable('앱 일일 호출 상한 도달')
                        db.execute('UPDATE usage SET calls=calls+1 WHERE day=?',(today,))
                    try:
                        r=await asyncio.wait_for(client.get('https://opendart.fss.or.kr/api/'+endpoint,params={**params,'crtfc_key':key}),timeout=60 if binary else 35)
                        if r.status_code>=500 and attempt<attempts-1:
                            await asyncio.sleep(.5*(2**attempt)); continue
                        if r.status_code!=200: raise DartError(f'OpenDART HTTP 오류({r.status_code})')
                        if len(r.content)>30_000_000: raise DartError('응답 크기 한도 초과')
                        if binary and r.content.startswith(b'PK'):
                            remember('dart_verified_at',now())
                            return r.content
                        try: data=r.json()
                        except ValueError:
                            try:
                                xml=etree.fromstring(r.content,parser=etree.XMLParser(resolve_entities=False,no_network=True))
                                data={'status':xml.findtext('status')}
                            except (etree.XMLSyntaxError,ValueError):raise DartError('OpenDART 비정상 응답') from None
                        status=data.get('status')
                        if status not in ('000','013'):
                            explanation={'010':'등록되지 않은 인증키','011':'사용이 중지된 인증키','012':'허용되지 않은 IP','020':'OpenDART 요청 한도 초과','800':'OpenDART 점검 중'}.get(status,'인증 설정 또는 제공기관 응답 확인 필요')
                            error = DartUnavailable if status in ('010','011','012','020','800','901') else DartError
                            raise error(f'OpenDART 오류 {status}: {explanation}')
                        remember('dart_verified_at',now())
                        if status=='013': return {'status':'013','list':[]}
                        if not binary:
                            with connection() as db:
                                db.execute('INSERT OR REPLACE INTO cache(key,expires_at,content) VALUES(?,?,?)',
                                    (cachekey,time.time()+3600,json.dumps(data,ensure_ascii=False)))
                        return data
                    except (httpx.TransportError,asyncio.TimeoutError):
                        if attempt==attempts-1: raise DartError('OpenDART 응답 지연 또는 네트워크 오류. 잠시 후 다시 시도하십시오. 인증키는 로그에 기록하지 않았습니다.') from None
                        await asyncio.sleep(.5*(2**attempt))
            finally:
                if owns: await client.aclose()

    async def companies(self):
        data=await self.request('corpCode.xml',binary=True)
        if not isinstance(data,bytes): raise DartError('고유번호 ZIP 미제공')
        return await asyncio.to_thread(self.store_companies,data)

    @staticmethod
    def store_companies(data):
        entries=safe_zip_entries(data,80_000_000)
        xml=next((b for n,b in entries if n.lower().endswith('.xml')),None)
        if not xml: raise DartError('고유번호 XML 없음')
        root=etree.fromstring(xml,parser=etree.XMLParser(resolve_entities=False,no_network=True))
        count=0
        with connection() as db:
            for node in root.findall('list'):
                code=node.findtext('corp_code');name=node.findtext('corp_name');stock=(node.findtext('stock_code') or '').strip()
                if not code or not name: continue
                existing=db.execute('SELECT id FROM companies WHERE corp_code=? OR (name=? AND demo=0 AND corp_code IS NULL)',(code,name)).fetchone()
                if existing:
                    db.execute("UPDATE companies SET corp_code=?,stock_code=?,identity_status='공식 고유번호 확인' WHERE id=?",(code,stock,existing[0]))
                else:
                    db.execute("INSERT OR IGNORE INTO companies(id,name,corp_code,stock_code,identity_status,watched,industry) VALUES(?,?,?,?,'공식 고유번호 확인',0,'미확인')",('dart-'+code,name,code,stock))
                count+=1
        remember('dart_catalog_synced_at',now())
        return {'count':count}

    async def ensure_catalog(self):
        from .db import setting
        async with CATALOG_GATE:
            if not setting('dart_catalog_synced_at'):await self.companies()

    async def check(self):
        today=date.today()
        await self.request('list.json',{'bgn_de':(today-timedelta(days=7)).strftime('%Y%m%d'),'end_de':today.strftime('%Y%m%d'),'page_count':'1'})
        return {'status':'connected','message':'OpenDART 실제 응답으로 인증을 확인했습니다.'}

    async def disclosures(self,corp_code,start,end):
        result=[]
        for page in range(1,21):
            data=await self.request('list.json',{'corp_code':corp_code,'bgn_de':start,'end_de':end,'page_count':'100','page_no':str(page),'last_reprt_at':'N'})
            result.extend(data.get('list',[]))
            if page>=int(data.get('total_page',1)): return result
        raise DartError('공시 목록 2,000건 초과: 기간을 나눠 수집하십시오.')

    async def sync(self,company_id,year,quarter,scope):
        c=company(company_id)
        if c['demo']: raise DartError('가상 기업은 공식 API 수집 대상이 아닙니다.')
        if not c['corp_code']: raise DartError('공식 고유번호 목록을 먼저 동기화하십시오.')
        data=await self.request('fnlttSinglAcntAll.json',{'corp_code':c['corp_code'],'bsns_year':str(year),'reprt_code':REPORT_CODES[quarter],'fs_div':scope})
        items=data.get('list',[])
        if not items:
            if quarter==4:return await self.sync_audit(c,year,scope)
            return {'status':'no_data','message':'해당 분기의 재무 API 자료가 없습니다. 연간 감사보고서는 연간에서 조회할 수 있습니다.'}
        receipts=set(i['rcept_no'] for i in items if i.get('rcept_no'))
        if len(receipts)!=1: raise DartError('서로 다른 접수번호 혼합: 원문 확인 필요')
        receipt=receipts.pop()
        facts,rejected=dart_facts(items,year,quarter,scope)
        ref=f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}'
        published=f'{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}'
        bundle=BundleIn(document={'company_id':company_id,'provider':'OpenDART','title':f'{c["name"]} {year} Q{quarter} 재무제표',
            'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt,
            'source_type':'기업 공시','reference_date':ref,'published_at':published,'scope':scope,
            'content':json.dumps(data,ensure_ascii=False)},facts=facts)
        result=save_bundle(bundle)
        return {**result,'status':'collected','mapping_review':rejected,'receipt':receipt,
            'note':'API 현재 응답만으로 과거 정정 전 재무값이 복원되지는 않습니다. 최초 수집 이후의 응답 버전을 보존합니다.'}

    async def public_viewer(self,path,params,limit):
        """Read official public HTML on a fixed host without forwarding the API key."""
        async def download():
            async with httpx.AsyncClient(timeout=20,follow_redirects=False) as client:
                async with client.stream('GET','https://dart.fss.or.kr'+path,params=params) as response:
                    response.raise_for_status()
                    body=bytearray()
                    async for block in response.aiter_bytes():
                        if len(body)+len(block)>limit:raise DartError('DART 뷰어의 선택 절이 수집 크기 한도를 초과합니다.')
                        body.extend(block)
                    return body.decode('utf-8-sig')
        try:return await asyncio.wait_for(download(),timeout=30)
        except (httpx.HTTPError,asyncio.TimeoutError,UnicodeDecodeError) as exc:
            raise DartError('DART 뷰어의 원문을 받지 못했습니다.') from exc

    async def viewer_nodes(self,receipt):
        if receipt not in self.viewer_index:
            page=await self.public_viewer('/dsaf001/main.do',{'rcpNo':receipt},2_000_000)
            self.viewer_index[receipt]=list(viewer_sections(page,receipt))
        return self.viewer_index[receipt]

    async def viewer_section(self,receipt,heading):
        candidates=[params for title,params in await self.viewer_nodes(receipt) if title==heading]
        if len(candidates)!=1:raise DartError('DART 뷰어에서 요청한 범위의 원문 절을 확정하지 못했습니다.')
        return await self.public_viewer('/report/viewer.do',candidates[0],18_000_000)

    async def business_sections(self, company_id, year, receipt, scope):
        headings = BUSINESS_HEADINGS
        with connection() as conn:
            saved = dict(conn.execute(
                "SELECT external_id,MAX(id) FROM documents WHERE company_id=? AND scope=? "
                "AND provider='DART 사업보고서' AND external_id LIKE ? GROUP BY external_id",
                (company_id, scope, receipt + ':business:%')))
        missing = [heading for heading in headings if f'{receipt}:business:{heading}' not in saved]
        errors = []
        if missing:
            nodes = await self.viewer_nodes(receipt)
            day = receipt[:8]
            published = f'{day[:4]}-{day[4:6]}-{day[6:8]}'
            for heading in missing:
                choices = [params for title, params in nodes if title == heading]
                if len(choices) != 1:
                    errors.append(heading + ' 원문 절 미식별')
                    continue
                try:
                    content = await self.public_viewer('/report/viewer.do', choices[0], 8_000_000)
                    external_id = f'{receipt}:business:{heading}'
                    bundle = BundleIn(document={'company_id': company_id, 'provider': 'DART 사업보고서',
                        'title': f'{year}년 사업보고서 · {heading}',
                        'url': f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}',
                        'external_id': external_id, 'source_type': '기업 공시',
                        'reference_date': f'{year}-12-31', 'published_at': published,
                        'scope': scope, 'content': content}, parse_notes=True)
                    saved[external_id] = (await asyncio.to_thread(save_bundle, bundle))['document_id']
                except (DartError, ValueError):
                    errors.append(heading + ' 원문 수집 실패')
        return {'document_ids': list(saved.values()), 'gaps': errors}

    @staticmethod
    def saved_period(company_id, year, quarter, scope, include_notes, include_business):
        reference=f'{year}-{["03-31","06-30","09-30","12-31"][quarter-1]}'
        with connection() as conn:
            document=conn.execute("""SELECT d.id,d.external_id,d.provider,
               (SELECT COUNT(*) FROM facts f WHERE f.document_id=d.id AND f.fiscal_year=? AND f.quarter=?) facts
               FROM documents d WHERE d.company_id=? AND d.scope=? AND d.reference_date=?
               AND d.source_type='기업 공시' AND d.provider IN ('DART 감사보고서','OpenDART')
               ORDER BY d.published_at DESC,d.id DESC LIMIT 1""",
               (year,quarter,company_id,scope,reference)).fetchone()
            if not document or not document['facts'] or not re.fullmatch(r'\d{14}',document['external_id']):
                return None
            receipt=document['external_id']
            audit=document['provider']=='DART 감사보고서'
            notes=conn.execute("""SELECT COUNT(*) FROM notes n JOIN documents d ON n.document_id=d.id
                WHERE n.scope=? AND d.company_id=? AND d.scope=? AND d.source_type='기업 공시'
                AND (d.id=? OR (d.external_id=? AND d.provider='OpenDART 원문'))""",
                (scope,company_id,scope,document['id'],receipt+':viewer-notes')).fetchone()[0]
            if include_notes and not notes:
                return None
            if include_business and quarter==4 and not audit:
                saved={row[0] for row in conn.execute("""SELECT external_id FROM documents WHERE
                       company_id=? AND scope=? AND source_type='기업 공시' AND provider='DART 사업보고서'
                       AND external_id LIKE ?""",(company_id,scope,receipt+':business:%'))}
                if any(f'{receipt}:business:{heading}' not in saved for heading in BUSINESS_HEADINGS):
                    return None
        return {'status':'reused','receipt':receipt,'facts':document['facts'],
                'notes':{'status':'extracted'} if notes else None,
                'message':'이 기간은 보관한 공식 재무제표와 원문을 사용했습니다.'}

    async def sync_audit(self,c,year,scope):
        """Use the audited annual statement when the structured financial API has no rows."""
        title='연결감사보고서' if scope=='CFS' else '감사보고서'
        filings=await self.disclosures(c['corp_code'],f'{year+1}0101',f'{year+1}1231')
        def matches(item):
            name=re.sub(r'\s|\[(?:기재정정|첨부정정)\]','',item.get('report_nm',''))
            return name==f'{title}({year}.12)' and bool(re.fullmatch(r'\d{14}',item.get('rcept_no','')))
        filing=max((item for item in filings if matches(item)),key=lambda item:item['rcept_no'],default=None)
        if not filing:
            return {'status':'no_data','message':f'재무 API 자료와 {year}년 {title}를 찾지 못했습니다.'}
        receipt=filing['rcept_no']
        with connection() as conn:
            saved=conn.execute("""SELECT d.id document_id,
                   (SELECT COUNT(*) FROM facts WHERE document_id=d.id AND fiscal_year=?) facts,
                   (SELECT COUNT(*) FROM notes WHERE document_id=d.id AND scope=?) notes
                   FROM documents d WHERE d.company_id=? AND d.external_id=? AND d.scope=?
                   AND d.provider='DART 감사보고서' AND d.reference_date=?
                   AND d.source_type='기업 공시' ORDER BY d.id DESC LIMIT 1""",
                   (year,scope,c['id'],receipt,scope,f'{year}-12-31')).fetchone()
        if saved and saved['facts'] and saved['notes']:
            result=dict(saved)|{'deduplicated':True}
            return {**result,'status':'collected','receipt':receipt,'basis':'audit',
                    'notes':{'documents':[result],'status':'extracted'},
                    'message':'최신 공개 감사보고서 접수번호와 보관 자료가 일치하여 재사용했습니다.'}
        content=await self.viewer_section(receipt,'연결재무제표' if scope=='CFS' else '재무제표')
        _,facts=await asyncio.to_thread(audit_statements,content,year,scope)
        if not any(fact['fiscal_year']==year for fact in facts):
            raise DartError(f'{year}년 {title} 원문을 찾았으나 재무제표 기간·단위 또는 금액 열을 확인하지 못했습니다.')
        day=receipt[:8]
        bundle=BundleIn(document={'company_id':c['id'],'provider':'DART 감사보고서','title':filing['report_nm'],
            'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt,
            'source_type':'기업 공시','reference_date':f'{year}-12-31','published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}',
            'scope':scope,'content':content},facts=facts,parse_notes=True)
        result=await asyncio.to_thread(save_bundle,bundle)
        return {**result,'status':'collected','receipt':receipt,'basis':'audit',
                'notes':{'documents':[result],'status':'extracted'},'message':f'{title} 원문에서 재무제표와 주석을 수집했습니다.'}

    async def document(self,company_id,receipt,scope,prefer_viewer=False):
        c=company(company_id)
        if not c['corp_code']: raise DartError('기업 고유번호 확인 필요')
        if prefer_viewer:
            with connection() as conn:
                saved=conn.execute("""SELECT d.id document_id,COUNT(n.id) notes
                       FROM documents d JOIN notes n ON n.document_id=d.id AND n.scope=d.scope
                       WHERE d.company_id=? AND d.external_id=? AND d.scope=?
                       AND d.provider='OpenDART 원문' AND d.source_type='기업 공시'
                       GROUP BY d.id ORDER BY d.id DESC LIMIT 1""",
                       (company_id,receipt+':viewer-notes',scope)).fetchone()
            if saved:
                return {'documents':[dict(saved)|{'deduplicated':True}],'status':'extracted',
                        'note':'동일 접수번호와 범위의 보관 주석을 재사용했습니다.'}
        # Verify that the receipt belongs to the selected legal entity.
        day=receipt[:8]
        filings=await self.disclosures(c['corp_code'],day,day)
        filing=next((x for x in filings if x['rcept_no']==receipt),None)
        if not filing: raise DartError('접수번호와 기업 일치 확인 실패')
        published=f'{day[:4]}-{day[4:6]}-{day[6:8]}'
        if prefer_viewer:
            heading='연결재무제표주석' if scope=='CFS' else '재무제표주석'
            try:
                content=await self.viewer_section(receipt,heading)
                bundle=BundleIn(document={'company_id':company_id,'provider':'OpenDART 원문','title':filing['report_nm']+' '+heading,
                    'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}','external_id':receipt+':viewer-notes',
                    'source_type':'기업 공시','reference_date':published,'published_at':published,'scope':scope,'content':content},parse_notes=True)
                result=await asyncio.to_thread(save_bundle,bundle)
                if result['notes']:
                    return {'documents':[result],'status':'extracted','note':'DART 뷰어의 선택 범위 주석 절을 수집했습니다.'}
            except (DartError,ValueError):
                # Some filings have no standalone notes node. Keep the ZIP path.
                pass
        data=await self.request('document.xml',{'rcept_no':receipt},binary=True)
        if not isinstance(data,bytes):raise DartError('공시 원문 ZIP 없음')
        entries=safe_zip_entries(data)
        accepted=[]
        for name,body in entries:
            if not name.lower().endswith(('.xml','.html','.htm')):continue
            try:content=body.decode('utf-8')
            except UnicodeDecodeError:content=body.decode('euc-kr',errors='replace')
            result=await asyncio.to_thread(save_bundle,BundleIn(document={'company_id':company_id,'provider':'OpenDART 원문','title':filing['report_nm']+' '+name,
             'url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}', 'external_id':receipt+':'+name,
             'source_type':'기업 공시','reference_date':f'{day[:4]}-{day[4:6]}-{day[6:8]}',
             'published_at':f'{day[:4]}-{day[4:6]}-{day[6:8]}','scope':scope,'content':content},parse_notes=True))
            accepted.append(result)
        return {'documents':accepted,'status':'extracted','note':'주석 범위와 수치·병합표는 사용자 검토 필요'}
