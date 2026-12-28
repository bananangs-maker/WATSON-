import hashlib,json,uuid
from contextlib import nullcontext
from .db import connection,rows,now
from .models import timestamp
from .finance import Financials
from .parsing import parse_notes


def save_bundle(bundle,demo=False,*,conn=None):
    d=bundle.document.model_dump()
    # Parse before taking the SQLite write lock so progress reads stay responsive.
    notes=parse_notes(d['content'],d['scope']) if bundle.parse_notes and d['content'] else []
    with (connection() if conn is None else nullcontext(conn)) as db:
        company=db.execute('SELECT * FROM companies WHERE id=?',(d['company_id'],)).fetchone()
        if not company: raise ValueError('등록된 기업을 선택하십시오.')
        if bool(company['demo'])!=demo: raise ValueError('실제/가상 데이터 영역이 일치하지 않습니다.')
        if d['revision_of']:
            old=db.execute('SELECT company_id,scope,published_at FROM documents WHERE id=?',(d['revision_of'],)).fetchone()
            if not old or old['company_id']!=d['company_id'] or old['scope']!=d['scope']:
                raise ValueError('정정 대상의 기업·범위 불일치')
            if d['published_at']<old['published_at']: raise ValueError('정정일은 원본 공개일 이후여야 합니다.')
        body=d['content'] or json.dumps({'facts':[x.model_dump() for x in bundle.facts],
            'records':[x.model_dump() for x in bundle.records]},sort_keys=True,ensure_ascii=False)
        # Metadata is part of immutable identity; corrections cannot silently mutate a source.
        checksum=hashlib.sha256(json.dumps({**d,'content':body,'facts':[f.model_dump() for f in bundle.facts],'records':[r.model_dump() for r in bundle.records]},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        existing=db.execute('SELECT id FROM documents WHERE company_id=? AND provider=? AND external_id=? AND checksum=?',
            (d['company_id'],d['provider'],d['external_id'],checksum)).fetchone()
        if existing:
            note_count=db.execute('SELECT COUNT(*) FROM notes WHERE document_id=?',(existing[0],)).fetchone()[0]
            return {'document_id':existing[0],'deduplicated':True,'facts':len(bundle.facts),'records':len(bundle.records),'notes':note_count}
        fields=['company_id','provider','title','url','external_id','source_type','reference_date','published_at','scope','unit','revision_of']
        cur=db.execute(f'INSERT INTO documents ({",".join(fields)},collected_at,checksum,content,demo) VALUES ({",".join("?" for _ in range(len(fields)+4))})',
            [d[k] for k in fields]+[now(),checksum,body,int(demo)])
        did=cur.lastrowid
        for f in bundle.facts:
            x=f.model_dump()
            if f.scope!=d['scope']: raise ValueError('문서와 재무값의 연결·별도 범위 불일치')
            keys=list(x)
            db.execute(f'INSERT INTO facts(company_id,document_id,{",".join(keys)}) VALUES ({",".join("?" for _ in range(len(keys)+2))})',
                [d['company_id'],did]+list(x.values()))
        for rec in bundle.records:
            db.execute('INSERT INTO records(company_id,document_id,category,record_key,payload,state) VALUES(?,?,?,?,?,?)',
                (d['company_id'],did,rec.category,rec.record_key,json.dumps(rec.payload,ensure_ascii=False),rec.state))
        for n in notes:
            db.execute('INSERT INTO notes(document_id,title,standard_key,body,tables_json,review_status,locator,scope) VALUES(?,?,?,?,?,?,?,?)',
             (did,n['title'],n['standard_key'],n['body'],json.dumps(n['tables'],ensure_ascii=False),n['review_status'],n['locator'],n['scope']))
    return {'document_id':did,'deduplicated':False,'facts':len(bundle.facts),'records':len(bundle.records),'notes':len(notes)}


def documents(company_id=None,as_of=None,exclude_news=True,demo=False):
    cutoff=timestamp(as_of or now())
    fields='id company_id provider title url external_id source_type reference_date published_at collected_at scope unit revision_of checksum demo'.split()
    sql='SELECT '+','.join('d.'+f for f in fields)+' FROM documents d JOIN companies c ON c.id=d.company_id WHERE c.demo=? AND d.published_at<=?'
    args=[int(demo),cutoff]
    if company_id: sql+=' AND d.company_id=?';args.append(company_id)
    if exclude_news: sql+=" AND d.source_type!='언론 보도'"
    with connection() as db: out=rows(db,sql+' ORDER BY d.published_at,d.id',args)
    return out


def facts(company_id,as_of,scope='CFS',exclude_news=True,demo=False,strict=False):
    # Filter the official publication cutoff at the join instead of first
    # fetching every document's metadata and constructing an unbounded IN list.
    sql="""SELECT f.*,d.published_at,d.provider,d.title,d.url,d.source_type,d.reference_date
         FROM facts f JOIN documents d ON d.id=f.document_id JOIN companies c ON c.id=d.company_id
         WHERE c.demo=? AND d.published_at<=? AND f.scope=?"""
    args=[int(demo),timestamp(as_of or now()),scope]
    if company_id:sql+=" AND d.company_id=?";args.append(company_id)
    if exclude_news:sql+=" AND d.source_type!='언론 보도'"
    if strict:sql+=" AND d.source_type IN ('공공기관 공식 데이터','기업 공시') AND f.state IN ('확인','산출')"
    with connection() as db:return rows(db,sql+' ORDER BY f.id',args)


def records(company_id,as_of,exclude_news=True,demo=False,scope=None):
    sql="""SELECT r.*,d.published_at,d.reference_date,d.source_type,d.url,d.title,d.provider,d.scope
         FROM records r JOIN documents d ON d.id=r.document_id JOIN companies c ON c.id=d.company_id
         WHERE c.demo=? AND d.published_at<=?"""
    args=[int(demo),timestamp(as_of or now())]
    if company_id:sql+=" AND d.company_id=?";args.append(company_id)
    if exclude_news:sql+=" AND d.source_type!='언론 보도'"
    if scope:sql+=' AND d.scope=?';args.append(scope)
    with connection() as db:
        allrows=rows(db,sql+' ORDER BY d.published_at,r.id',args)
    # Append-only revisions: same category/key replaced only when publicly available.
    latest={}
    for r in allrows:
        r['payload']=json.loads(r['payload'])
        latest[(r['category'],r['record_key'])]=r
    return list(latest.values())


def additional_credit_records(company_id,as_of,demo,scope):
    if scope!='CFS':
        return []
    return [record for record in records(company_id,as_of,True,demo,'OFS')
            if record['provider'] in ('DART 신용사건 원문','DART 공시 목록') and record['category']=='event']


def financials(company_id,as_of,scope='CFS',exclude_news=True,demo=False,strict=False):
    return Financials(facts(company_id,as_of,scope,exclude_news,demo,strict))


class CompanyNotFound(ValueError):
    """A selection may outlive an ephemeral server database."""


def company(company_id):
    with connection() as db:
        c=db.execute('SELECT * FROM companies WHERE id=?',(company_id,)).fetchone()
    if not c: raise CompanyNotFound('등록 기업을 찾을 수 없습니다. 공식 고유번호를 다시 확인합니다.')
    return dict(c)
