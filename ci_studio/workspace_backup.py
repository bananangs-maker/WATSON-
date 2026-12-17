"""Portable workspace backup with transactional, non-overwriting restore."""

import gzip
import hashlib
import io
import json
import sqlite3
import uuid

from . import db, note_analysis
from .models import DocumentIn, FactIn, RecordIn

FORMAT = 'CI Studio workspace v1'
COMPRESSED_LIMIT = 8_000_000
CONTENT_LIMIT = 48_000_000
TABLES = ('companies','documents','facts','records','notes','note_datasets','templates','reports','report_versions')


def snapshot():
    output = io.BytesIO()
    length = 0
    with db.connection() as conn, gzip.GzipFile(fileobj=output,mode='wb',mtime=0) as archive:
        conn.execute('BEGIN')

        def write(text):
            nonlocal length
            raw = text.encode('utf-8')
            length += len(raw)
            if length > CONTENT_LIMIT:
                raise ValueError('백업 원본 48MB 한도를 초과했습니다.')
            archive.write(raw)

        write('{"format":' + json.dumps(FORMAT) + ',"tables":{')
        for index,table in enumerate(TABLES):
            write((',' if index else '')+json.dumps(table)+':[')
            query='SELECT * FROM '+table
            if table=='companies':
                query+=" WHERE watched=1 OR profile!='{}' OR id IN (SELECT company_id FROM documents UNION SELECT company_id FROM reports UNION SELECT value FROM report_versions JOIN json_each(context,'$.peer_ids'))"
            for i,row in enumerate(conn.execute(query+' ORDER BY id')):
                write((',' if i else '')+json.dumps(dict(row),ensure_ascii=False,allow_nan=False))
            write(']')
        write('}}')
    if output.tell()>COMPRESSED_LIMIT:
        raise ValueError('압축 백업 8MB 한도를 초과했습니다.')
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
    if not isinstance(unpacked,dict) or unpacked.get('format')!=FORMAT:
        raise ValueError('지원하는 CI Studio 백업 형식이 아닙니다.')
    tables=unpacked.get('tables')
    if not isinstance(tables,dict) or set(tables)!=set(TABLES):
        raise ValueError('백업 항목이 완전하지 않습니다.')
    return tables, hashlib.sha256(raw).hexdigest()


def restore(payload, validate_blocks):
    tables,fingerprint=decode(payload)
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
                    save(table,original,row,fields)
        except (ValueError,KeyError,TypeError,sqlite3.IntegrityError,RecursionError) as exc:
            raise ValueError('백업의 자료 구조나 원문 참조를 확인할 수 없습니다. 기존 자료는 보존했습니다.') from exc
        conn.execute('INSERT INTO settings(key,value) VALUES(?,?)',(stamp,json.dumps(db.now())))
    return {'status':'restored','counts':counts}
