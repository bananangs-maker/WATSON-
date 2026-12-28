"""User-registered annual research staffing evidence, not a scraper.

All CSV rows are validated before atomic append-only storage. Exact selected
company matching prevents a similarly named research institute being assigned
to another company. Lab-level observations are not company-level headcounts.
"""
import csv
import hashlib
import io
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from . import db, store
from .models import BundleIn, timestamp
from .research_workforce import count_value, point

HEADERS=('회사명','집계범위','기관명','기준일','공개확인일','전체인원','전담연구원','연구보조원','학생연구원','제공기관','원문URL')
PROVIDER='연구인력 자료 등록'
KIND='annual_research_evidence'
MAX_ROWS=200


def parse_csv(text, company_name):
    reader=csv.DictReader(io.StringIO(text.lstrip('\ufeff'),newline=''),strict=True)
    if tuple(reader.fieldnames or ())!=HEADERS:
        raise ValueError('CSV 열 이름과 순서가 양식과 일치하지 않습니다.')
    records=[];seen=set()
    today=datetime.now(ZoneInfo('Asia/Seoul')).date()
    for row in reader:
        line=reader.line_num
        if not any(row.values()):continue
        def fail(msg):raise ValueError(f'CSV {line}행: {msg}')
        if len(records)>=MAX_ROWS:fail(f'최대 {MAX_ROWS}행까지 등록할 수 있습니다.')
        if None in row or any(v is None for v in row.values()):fail('열 수가 잘못되었습니다.')
        r={k:v.strip() for k,v in row.items()}
        if r['회사명']!=company_name:fail('선택한 법인명과 일치하지 않습니다.')
        scope=r['집계범위']
        if scope not in ('연구소','법인전체'):fail('집계범위는 연구소 또는 법인전체입니다.')
        if not r['기관명'] or len(r['기관명'])>150:fail('기관명을 확인하십시오.')
        source=r['제공기관']
        if not source or len(source)>100:fail('제공기관을 입력하십시오.')
        url=r['원문URL']; u=urlsplit(url)
        if u.scheme not in ('https','http') or not u.hostname or u.username or u.password or len(url)>2000 or any(ord(c)<32 for c in url):fail('원문 URL을 확인하십시오.')
        labs=u.hostname.lower()=='labs.go.kr' or u.hostname.lower().endswith('.labs.go.kr') or '국가연구안전정보시스템' in source
        try:ref=date.fromisoformat(r['기준일']);published=date.fromisoformat(r['공개확인일'])
        except ValueError:fail('날짜는 YYYY-MM-DD 형식이어야 합니다.')
        if ref.year<2015 or ref.month!=12 or ref.day!=31 or not ref<published<=today:fail('연말 기준일과 이후 실제 공개 확인일을 입력하십시오.')
        if labs and (scope!='연구소' or published.year<ref.year+1):fail('연구안전 공표는 연구소 단위이며 공표연도 전년 말 기준입니다.')
        vals=[]
        for field in ('전체인원','전담연구원','연구보조원','학생연구원'):
            v=count_value(r[field]) if r[field] else None
            if r[field] and (v is None or v>10_000_000):fail(f'{field}: 0 이상의 정수를 입력하십시오.')
            vals.append(v)
        total,dedicated,assistant,student=vals
        if total is None:fail('전체인원은 필수입니다.')
        parts=[v for v in vals[1:] if v is not None]
        if sum(parts)>total or len(parts)==3 and sum(parts)!=total:fail('상세 인원의 합계와 전체인원이 일치하지 않습니다.')
        if scope=='법인전체' and (r['기관명']!=company_name or student not in (None,0)):fail('법인전체는 회사명과 같은 기관명 및 임직원 연구인력 수만 입력하십시오.')
        key=(scope,r['기관명'],str(ref),source)
        if key in seen:fail('같은 기관·기준일·제공기관의 중복 행입니다.')
        seen.add(key)
        records.append({'kind':KIND,'company_name':company_name,'coverage':scope,'institute':r['기관명'],
                        'as_of':str(ref),'public_date':str(published),'total':total,'dedicated':dedicated,
                        'assistant':assistant,'student':student,'source':source,'url':url})
    if not records:raise ValueError('등록할 자료가 없습니다.')
    return records


def register(cid,text,confirmed):
    if not confirmed:raise ValueError('자료의 출처, 집계범위 및 이용 권한 확인이 필요합니다.')
    company=store.company(cid)
    if company['demo']:raise ValueError('실제 기업에만 등록할 수 있습니다.')
    try:records=parse_csv(text,company['name'])
    except (csv.Error,UnicodeError) as exc:raise ValueError('CSV 형식을 확인하십시오.') from exc
    bundles=[]
    for r in records:
        # Use stable identities independent of the imported file's row order.
        identity=json.dumps([r[k] for k in ('coverage','institute','as_of','source')],ensure_ascii=False)
        key=hashlib.sha256(identity.encode()).hexdigest()
        bundles.append(BundleIn(document={'company_id':cid,'provider':PROVIDER,'title':r['institute']+' · '+r['as_of']+' 연구인력',
            'external_id':'annual-research:'+key,'source_type':'사용자 입력',
            'reference_date':r['as_of'],'published_at':r['public_date'],'scope':'OFS','unit':'명','url':r['url'],
            'content':json.dumps(r,ensure_ascii=False,sort_keys=True)},
            records=[{'category':'research','record_key':'annual-research:'+key,'payload':r,'state':'확인'}]))
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        results=[store.save_bundle(bundle,conn=conn) for bundle in bundles]
    return {'registered':sum(not x['deduplicated'] for x in results),'duplicates':sum(x['deduplicated'] for x in results)}


def observations(conn,cid,first,last,as_of,demo):
    if demo:return {}
    rows=db.rows(conn,'''SELECT r.payload,d.id,d.external_id,d.published_at,d.reference_date
        FROM records r JOIN documents d ON r.document_id=d.id WHERE d.company_id=? AND d.demo=0
        AND d.provider=? AND r.category='research' AND r.state='확인'
        AND d.reference_date BETWEEN ? AND ? AND d.published_at<=?
        ORDER BY d.published_at,d.id,r.id''',(cid,PROVIDER,f'{first}-12-31',f'{last}-12-31',timestamp(str(as_of))))
    latest={}
    for row in rows:
        try:
            r=json.loads(row['payload'])
            if r.get('kind')!=KIND or r.get('as_of')!=row['reference_date'] or r.get('coverage') not in ('연구소','법인전체') or type(r.get('total')) is not int or not 0<=r['total']<=10_000_000:continue
            y=int(r['as_of'][:4])
            latest[y,row['external_id']]=r|{'document_id':row['id'],'published_at':row['published_at'],'external_id':row['external_id']}
        except (ValueError,TypeError,KeyError):continue
    result={}
    for (y,_),entry in latest.items():result.setdefault(y,[]).append(entry)
    return result


def company_points(items):
    return [point(r['total'],{'id':r['document_id'],'external_id':r['external_id'],'published_at':r['published_at']},
                  'OFS',r['as_of'],label='사용자 등록 공식 자료 · 법인전체')|{'user_registered':True} for r in items if r['coverage']=='법인전체']
