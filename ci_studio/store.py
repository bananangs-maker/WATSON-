import hashlib,json,uuid
import threading
from collections import OrderedDict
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


_DA_CACHE=OrderedDict()
_DA_LOCK=threading.Lock()

def cached_combined_da(row,d,y,q,revenue,profit):
    from .disclosure_detail import combined_da
    key=(d['checksum'],row['locator'],d['scope'],y,q,revenue,profit)
    with _DA_LOCK:
        if key in _DA_CACHE:
            val=_DA_CACHE.pop(key);_DA_CACHE[key]=val
            return dict(val,document_id=d['id'],url=d['url']) if val else None
    row['tables']=json.loads(row.pop('tables_json'))
    row.update(receipt=d['external_id'].split(':')[0],url=d['url'])
    value=combined_da(row,y,revenue,profit)
    with _DA_LOCK:
        _DA_CACHE[key]=value
        while len(_DA_CACHE)>128:_DA_CACHE.popitem(last=False)
    return value

def supplement_da(company_id,as_of,scope,facts_list,demo=False,docs=None):
    """Read only the latest official same-receipt notes for missing D&A.
    Derived facts exist in the current analysis only; the original DB is unchanged."""
    if demo:return facts_list
    import re
    from .disclosure_detail import unique_cell
    fin=Financials(facts_list)
    missing={(y,q) for (k,y,q,b),f in fin.index.items() if k=='revenue' and b=='ytd'
             and f['value'] is not None and fin.get('da',y,q,'ytd') is None
             and fin.get('operating_profit',y,q,'ytd') is not None}
    annual={(y,q) for (k,y,q,b),f in fin.index.items() if k=='revenue' and q==4 and b=='ytd'
            and f['value'] is not None and fin.get('operating_profit',y,q,'ytd') is not None}
    if not (missing or annual):return facts_list
    if docs is None:
        with connection() as conn:
            docs=rows(conn,"""SELECT id,scope,source_type,external_id,reference_date,published_at,
                provider,title,url,checksum FROM documents
                WHERE company_id=? AND scope=? AND demo=0 AND published_at<=?
                AND provider IN ('DART 공시 버전','OpenDART','OpenDART 원문','DART 감사보고서','DART 정기보고서 재무제표')""",
                (company_id,scope,timestamp(as_of)))
    source=[d for d in docs if d['scope']==scope and d['source_type'] in ('기업 공시','공공기관 공식 데이터')
            and re.fullmatch(r'\d{14}',d['external_id'].split(':')[0])]
    latest={}
    for d in source:
        if d['provider'] not in ('DART 공시 버전','OpenDART','DART 감사보고서','DART 정기보고서 재무제표'):continue
        ref=d['reference_date'];key=(int(ref[:4]),4 if d['provider']=='DART 감사보고서' else (int(ref[5:7])+2)//3)
        if key not in missing and key not in annual:continue
        receipt=d['external_id'].split(':')[0]
        stamp=(d['published_at'],receipt)
        if key not in latest or stamp>latest[key][0]:latest[key]=(stamp,receipt)
    if not latest:return facts_list
    # Original note documents often use the publication date as their
    # reference_date. Only the anchored statement/filing receipt identifies
    # the actual report period. Never interpret its publication year as FY.
    periods={receipt:key for key,(_,receipt) in latest.items()}
    byid={d['id']:d for d in source if d['provider'] in ('OpenDART 원문','DART 감사보고서','DART 정기보고서 재무제표')
          and d['external_id'].split(':')[0] in periods}
    if not byid:return facts_list
    viewer_receipts={d['external_id'].split(':')[0] for d in byid.values() if d['external_id'].endswith(':viewer-notes')}
    byid={i:d for i,d in byid.items() if d['provider']!='OpenDART 원문' or d['external_id'].endswith(':viewer-notes') or d['external_id'].split(':')[0] not in viewer_receipts}
    candidates={}
    with connection() as conn:
        for row in rows(conn,"SELECT * FROM notes WHERE scope=? AND document_id IN ("+','.join('?' for _ in byid)+") AND (title LIKE '%부문%' OR title LIKE '%감가상각%')", (scope,*byid)):
            d=byid[row['document_id']];y,q=periods[d['external_id'].split(':')[0]]
            if (y,q) not in missing and (y,q) not in annual:continue
            cell=cached_combined_da(row,d,y,q,fin.get('revenue',y,q,'ytd'),fin.get('operating_profit',y,q,'ytd'))
            if cell:candidates.setdefault((y,q),[]).append(cell)
    derived=[]
    for (y,q),cells in candidates.items():
        cell=unique_cell(cells)
        if not cell:continue
        d=byid[cell['document_id']]
        if (y,q) not in missing:continue
        derived.append({'id':-d['id'],'company_id':company_id,'document_id':d['id'],'metric':'da',
            'fiscal_year':y,'quarter':q,'basis':'ytd','scope':scope,'currency':'KRW','value':cell['value'],
            'unit':'KRW 원','state':'산출','locator':cell['locator'],'method':'동일 공시 기업 전체 합계 감가·상각비; 매출·영업이익 대조',
            **{k:d[k] for k in ('published_at','provider','title','url','source_type','reference_date')}})
    # The expense-nature reconciliation is the same one used by the
    # performance engine. Keep operating P&L D&A separate from legacy D&A.
    from .performance import cost_nature,nature_da
    from .disclosure_detail import filing_terms
    nature={}
    from .filing_analysis import read_receipt
    by_receipt={}
    for d in source:
        receipt=d['external_id'].split(':')[0]
        if receipt in periods and (d['provider']=='OpenDART' or d['id'] in byid):
            by_receipt.setdefault(receipt,[]).append(d)
    for receipt,selected in by_receipt.items():
        y,q=periods[receipt]
        if (y,q) not in annual or not any(d['id'] in byid for d in selected):continue
        values={z:{k:fin.get(k,z,4,'ytd') for k in ('revenue','operating_profit')} for z in (y-1,y)}
        key=('nature-v2',tuple(sorted(d['checksum'] for d in selected)),y,
             tuple(tuple(v.values()) for v in values.values()))
        with _DA_LOCK:cached=_DA_CACHE.get(key,False)
        if cached is False:
            # Same reader as deep analysis: old stored tables are re-parsed
            # and explicit reporting-term headers inherit statement metadata.
            with connection() as conn:
                notes,statements=read_receipt(conn,selected,receipt,y,scope)
            evidence={}
            n=cost_nature(notes,y,values,evidence,filing_terms(notes,statements,y))
            cached={}
            if n:
                for z,side in ((y-1,'previous'),(y,'current')):
                    da=nature_da(n,side)
                    if da:
                        ev=[evidence[i] for i in da['evidence_ids']]
                        if len({e['document_id'] for e in ev})==1:
                            source_doc=byid[ev[0]['document_id']]
                            cached[z]=(da['value'],source_doc['checksum'],' / '.join(e['locator'] for e in ev))
            with _DA_LOCK:
                _DA_CACHE[key]=cached
                while len(_DA_CACHE)>128:_DA_CACHE.popitem(last=False)
        for z,(value,checksum,locator) in cached.items():
            if (z,4) not in annual:continue
            # Never fill an annual period whose latest receipt is a pending
            # correction. A verified later comparative may supersede an
            # older value, but not a correction published after that table.
            own=latest.get((z,4))
            doc=next((d for d in selected if d['checksum']==checksum),None)
            if doc is None:continue
            receipt=doc['external_id'].split(':')[0]
            if own and own[0]>(doc['published_at'],receipt):continue
            if own and own[1]!=receipt and not any(d['external_id'].split(':')[0]==own[1] and d['provider'] in ('OpenDART','DART 감사보고서','DART 정기보고서 재무제표') for d in source):continue
            stamp=(doc['published_at'],receipt)
            if z not in nature or stamp>nature[z][0]:nature[z]=(stamp,value,doc,locator)
    for y,q in annual:
        if fin.get('pnl_da',y,q,'ytd') is not None:continue
        if y in nature:
            _,value,d,locator=nature[y]
            method='비용의 성격별 분류 · 당기/비교 비용합계 및 매출−영업이익 대조'
        else:
            cell=unique_cell(candidates.get((y,q),[]))
            if not cell:continue
            d=byid[cell['document_id']];value=cell['value'];locator=cell['locator']
            method='동일 공시 기업 전체 합계 감가·상각비; 매출·영업이익 대조'
        derived.append({'id':-((d['id']+1)*10000+y),'company_id':company_id,'document_id':d['id'],'metric':'pnl_da',
            'fiscal_year':y,'quarter':q,'basis':'ytd','scope':scope,'currency':'KRW','value':value,
            'unit':'KRW 원','state':'산출','locator':locator,'method':method,
            **{k:d[k] for k in ('published_at','provider','title','url','source_type','reference_date')}})
    return facts_list+derived


def financials(company_id,as_of,scope='CFS',exclude_news=True,demo=False,strict=False):
    official=facts(company_id,as_of,scope,exclude_news,demo,strict)
    if strict and exclude_news:official=supplement_da(company_id,as_of,scope,official,demo)
    return Financials(official)


class CompanyNotFound(ValueError):
    """A selection may outlive an ephemeral server database."""


def company(company_id):
    with connection() as db:
        c=db.execute('SELECT * FROM companies WHERE id=?',(company_id,)).fetchone()
    if not c: raise CompanyNotFound('등록 기업을 찾을 수 없습니다. 공식 고유번호를 다시 확인합니다.')
    return dict(c)
