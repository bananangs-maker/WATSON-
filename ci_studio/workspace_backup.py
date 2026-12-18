"""Portable workspace backup with transactional, non-overwriting restore."""

import gzip
import hashlib
import io
import json
import sqlite3
import uuid

from . import db, note_analysis
from .models import DocumentIn, FactIn, RecordIn

LEGACY_FORMAT = 'CI Studio workspace v1'
FORMAT = 'CI Studio workspace v2'
COMPRESSED_LIMIT = 8_000_000
CONTENT_LIMIT = 48_000_000
LEGACY_TABLES = ('companies','documents','facts','records','notes','note_datasets','templates','reports','report_versions')


TABLES = (*LEGACY_TABLES,'risk_runs','alerts')


def evidence_ids(value):
    if isinstance(value,list):
        for item in value:
            yield from evidence_ids(item)
    elif isinstance(value,dict):
        if isinstance(value.get('document_id'),int):
            yield value['document_id']
        yield from value.get('source_ids',[])
        for item in value.values():
            yield from evidence_ids(item)


def subset(conn, company_id, start, end):
    if not conn.execute('SELECT 1 FROM companies WHERE id=?',(company_id,)).fetchone():
        raise ValueError('백업할 기업을 찾을 수 없습니다.')
    if not 1990<=start<=end<=2100:
        raise ValueError('백업할 시작·종료 연도를 확인하십시오.')
    report_filter="""SELECT DISTINCT r.id FROM reports r JOIN report_versions v ON v.report_id=r.id
        WHERE r.company_id=? AND json_extract(v.context,'$.start_year')<=? AND json_extract(v.context,'$.end_year')>=?"""
    report_ids=json.dumps([row[0] for row in conn.execute(report_filter,(company_id,end,start))])
    risk_filter="company_id=? AND json_extract(context,'$.year') BETWEEN ? AND ?"
    risk_args=(company_id,start,end)
    refs=set()
    peers={company_id}
    for context,sections,source_ids in conn.execute(
        'SELECT context,sections,source_ids FROM report_versions WHERE report_id IN (SELECT value FROM json_each(?))',(report_ids,)):
        refs.update(json.loads(source_ids))
        refs.update(evidence_ids(json.loads(sections)))
        peers.update(json.loads(context).get('peer_ids',[]))
    for result, in conn.execute('SELECT result FROM risk_runs WHERE '+risk_filter,risk_args):
        refs.update(evidence_ids(json.loads(result)))
    period=(company_id,f'{start}-01-01',f'{end}-12-31')
    docs=conn.execute("""WITH RECURSIVE scoped(id) AS (
        SELECT id FROM documents WHERE company_id=? AND reference_date BETWEEN ? AND ?
        UNION SELECT value FROM json_each(?)
        UNION SELECT d2.id FROM documents d2 JOIN documents d1
          ON d1.company_id=d2.company_id AND d1.scope=d2.scope AND substr(d1.external_id,1,14)=substr(d2.external_id,1,14)
         WHERE length(d1.external_id)>=14 AND substr(d1.external_id,1,14) NOT GLOB '*[^0-9]*'
           AND d1.company_id=? AND d1.reference_date BETWEEN ? AND ?
        UNION SELECT d.revision_of FROM scoped s JOIN documents d ON d.id=s.id WHERE d.revision_of IS NOT NULL)
        SELECT d.id,d.company_id FROM scoped s JOIN documents d ON d.id=s.id""",(*period,json.dumps(list(refs)),*period)).fetchall()
    document_ids=json.dumps([row[0] for row in docs])
    peers.update(row[1] for row in docs if row[1] is not None)
    in_list=' IN (SELECT value FROM json_each(?))'
    return {'companies':('id'+in_list,(json.dumps(sorted(peers)),)),
            'documents':('id'+in_list,(document_ids,)),
            **dict.fromkeys(('facts','records','notes','note_datasets'),('document_id'+in_list,(document_ids,))),
            'templates':('id IN (SELECT template_id FROM reports WHERE id'+in_list+')',(report_ids,)),
            'reports':('id'+in_list,(report_ids,)),
            'report_versions':('report_id'+in_list,(report_ids,)),
            'risk_runs':(risk_filter,risk_args),
            'alerts':('company_id=? AND (substr(created_at,1,4) BETWEEN ? AND ? OR fingerprint IN '
                      '(SELECT fingerprint FROM risk_runs WHERE '+risk_filter+'))',
                      (company_id,str(start),str(end),*risk_args))}


def snapshot(company_id=None,start_year=None,end_year=None):
    output = io.BytesIO()
    length = 0
    with db.connection() as conn, gzip.GzipFile(fileobj=output,mode='wb',mtime=0) as archive:
        conn.execute('BEGIN')

        def write(text):
            nonlocal length
            raw = text.encode('utf-8')
            length += len(raw)
            if length > CONTENT_LIMIT:
                raise ValueError('백업 원본 48MB 한도를 초과했습니다. 기업과 기간을 좁혀 내려받으십시오.')
            archive.write(raw)

        filter_company=("watched=1 OR profile!='{}' OR id IN (SELECT company_id FROM documents UNION "
                        "SELECT company_id FROM reports UNION SELECT company_id FROM risk_runs UNION "
                        "SELECT company_id FROM alerts UNION SELECT value FROM report_versions JOIN json_each(context,'$.peer_ids'))")
        filters=subset(conn,company_id,start_year,end_year) if company_id else {'companies':(filter_company,())}
        config=conn.execute("SELECT value FROM settings WHERE key='risk_config'").fetchone()
        write('{"format":' + json.dumps(FORMAT) + ',"risk_config":'+(config[0] if config else 'null')+',"tables":{')
        for index,table in enumerate(TABLES):
            write((',' if index else '')+json.dumps(table)+':[')
            where,args=filters.get(table,('1=1',()))
            for i,row in enumerate(conn.execute(f'SELECT * FROM {table} WHERE {where} ORDER BY id',args)):
                write((',' if i else '')+json.dumps(dict(row),ensure_ascii=False,allow_nan=False))
            write(']')
        write('}}')
    if output.tell()>COMPRESSED_LIMIT:
        raise ValueError('압축 백업 8MB 한도를 초과했습니다. 기업과 기간을 좁혀 내려받으십시오.')
    return output.getvalue()


def decode(payload):
    if not payload or len(payload)>COMPRESSED_LIMIT:
        raise ValueError('8MB 이하의 CI Studio 백업 파일을 선택하십시오.')
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as archive:
            raw=archive.read(CONTENT_LIMIT+1)
        if len(raw)>CONTENT_LIMIT:
            raise ValueError('백업 원본 48MB 한도를 초과했습니다.')
        unpacked=json.loads(raw)
    except (OSError,EOFError,RecursionError,UnicodeError,json.JSONDecodeError):
        raise ValueError('CI Studio 백업 파일을 읽을 수 없습니다.') from None
    if not isinstance(unpacked,dict) or unpacked.get('format') not in (FORMAT,LEGACY_FORMAT):
        raise ValueError('지원하는 CI Studio 백업 형식이 아닙니다.')
    tables=unpacked.get('tables')
    if not isinstance(tables,dict) or set(tables)!=set(TABLES if unpacked['format']==FORMAT else LEGACY_TABLES):
        raise ValueError('백업 항목이 완전하지 않습니다.')
    return {key:tables.get(key,[]) for key in TABLES},hashlib.sha256(raw).hexdigest(),unpacked.get('risk_config')


def restore(payload, validate_blocks):
    tables,fingerprint,config=decode(payload)
    with db.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        stamp='workspace-backup:'+fingerprint
        if conn.execute('SELECT 1 FROM settings WHERE key=?',(stamp,)).fetchone():
            return {'status':'already_restored'}
        counts={table:0 for table in TABLES}
        ids={table:{} for table in TABLES}
        columns={table:{column['name'] for column in conn.execute('PRAGMA table_info('+table+')')} for table in TABLES}

        def rows(table):
            batch=tables[table]
            if not isinstance(batch,list):
                raise ValueError('백업 테이블 구조 오류')
            for row in batch:
                if not isinstance(row,dict) or set(row)!=columns[table] or row['id'] in ids[table]:
                    raise ValueError('백업 데이터 구조 오류')
                yield row.copy()

        def find(table, row, fields):
            if not fields:
                return None
            where=' AND '.join(f'{key} IS ?' for key in fields)
            return conn.execute(f'SELECT * FROM {table} WHERE {where} ORDER BY id LIMIT 1',
                                [row[key] for key in fields]).fetchone()

        def save(table, original, row, fields=()):
            match=find(table,row,fields)
            if match:
                ids[table][original]=match['id']
                return
            names=list(row)
            cur=conn.execute(f'INSERT INTO {table} ({",".join(names)}) VALUES ({",".join("?" for _ in names)})',
                             [row[key] for key in names])
            counts[table]+=1
            ids[table][original]=row['id'] if table=='companies' else cur.lastrowid

        def patch_sources(value):
            # Remap document references even within preserved refresh proposals.
            if isinstance(value,list):
                return [patch_sources(item) for item in value]
            if isinstance(value,dict):
                result={key:patch_sources(item) for key,item in value.items()}
                if 'source_ids' in result:
                    result['source_ids']=[ids['documents'][ref] for ref in result['source_ids'] if ref in ids['documents']]
                if 'document_id' in result:
                    result['document_id']=ids['documents'].get(result['document_id'])
                if result.get('evidence_cells'):
                    result['evidence_cells']=[item for item in result['evidence_cells'] if item['document_id'] is not None]
                return result
            return value

        try:
            for row in rows('companies'):
                original=row['id']
                if not isinstance(original,str) or not row['name'] or row['demo'] not in (0,1):
                    raise ValueError('백업 기업 식별 정보 오류')
                current=find('companies',row,('corp_code',)) if row['corp_code'] else None
                by_id=find('companies',row,('id',))
                if current is None and by_id and by_id['name']==row['name'] and by_id['demo']==row['demo']:
                    if not by_id['corp_code'] or not row['corp_code'] or by_id['corp_code']==row['corp_code']:
                        current=by_id
                if current:
                    if current['demo']!=row['demo']:
                        raise ValueError('실제/가상 기업의 백업 범위 불일치')
                    ids['companies'][original]=current['id']
                    conn.execute("UPDATE companies SET watched=MAX(watched,?), profile=CASE WHEN profile='{}' THEN ? ELSE profile END WHERE id=?",
                                 (row['watched'],row['profile'],current['id']))
                else:
                    if by_id:
                        row['id']='restored-'+uuid.uuid4().hex[:14]
                    save('companies',original,row)
            for table in TABLES[1:]:
                for row in rows(table):
                    original=row.pop('id')
                    if 'company_id' in row:
                        row['company_id']=ids['companies'][row['company_id']]
                    if 'document_id' in row:
                        row['document_id']=ids['documents'][row['document_id']]
                    fields=()
                    if table=='documents':
                        if row['revision_of'] is not None:
                            row['revision_of']=ids['documents'][row['revision_of']]
                        DocumentIn.model_validate({k:v for k,v in row.items() if k in DocumentIn.model_fields})
                        fields=('company_id','provider','external_id','checksum')
                    elif table=='facts':
                        FactIn.model_validate({k:v for k,v in row.items() if k in FactIn.model_fields})
                        fields=('document_id','metric','fiscal_year','quarter','basis','scope','currency')
                    elif table=='records':
                        RecordIn(category=row['category'],record_key=row['record_key'],state=row['state'],payload=json.loads(row['payload']))
                        fields=('document_id','category','record_key')
                    elif table=='notes':
                        fields=('document_id','locator','title','scope')
                    elif table=='note_datasets':
                        row['note_id']=ids['notes'][row['note_id']]
                        data=json.loads(row['data'])
                        data.update(note_id=row['note_id'],document_id=row['document_id'])
                        row['data']=json.dumps(note_analysis.validate_dataset(data),ensure_ascii=False,sort_keys=True)
                        fields=('document_id','note_id','data','created_at')
                    elif table=='templates':
                        fields=('name','sections','docx_base64','review_status')
                    elif table=='reports':
                        if row['template_id'] is not None:
                            row['template_id']=ids['templates'][row['template_id']]
                    elif table=='report_versions':
                        row['report_id']=ids['reports'][row['report_id']]
                        context=json.loads(row['context'])
                        context['company_id']=ids['companies'][context['company_id']]
                        context['peer_ids']=[ids['companies'][c] for c in context.get('peer_ids',[]) if c in ids['companies']]
                        sections=patch_sources(json.loads(row['sections']))
                        validate_blocks(sections)
                        row['context']=json.dumps(context,ensure_ascii=False)
                        row['sections']=json.dumps(sections,ensure_ascii=False)
                        row['source_ids']=json.dumps([ids['documents'][ref] for ref in json.loads(row['source_ids']) if ref in ids['documents']])
                    elif table=='risk_runs':
                        row['result']=json.dumps(patch_sources(json.loads(row['result'])),ensure_ascii=False)
                        fields=('company_id','as_of','context','fingerprint')
                    elif table=='alerts':
                        fields=('company_id','context','fingerprint')
                    save(table,original,row,fields)
        except (ValueError,KeyError,TypeError,sqlite3.IntegrityError,RecursionError) as exc:
            raise ValueError('백업의 자료 구조나 원문 참조를 확인할 수 없습니다. 기존 자료는 보존했습니다.') from exc
        if config is not None and not conn.execute("SELECT 1 FROM settings WHERE key='risk_config'").fetchone():
            from .risk import validate_config
            conn.execute("INSERT INTO settings(key,value) VALUES('risk_config',?)",(json.dumps(validate_config(config)),))
        conn.execute('INSERT INTO settings(key,value) VALUES(?,?)',(stamp,json.dumps(db.now())))
    return {'status':'restored','counts':counts}
