"""Append-only evidence store. No network or secrets in persisted records."""
import asyncio
import json
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = '''
CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_version VALUES(1);
CREATE TABLE IF NOT EXISTS companies(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, corp_code TEXT UNIQUE,
 stock_code TEXT, identity_status TEXT NOT NULL DEFAULT '미검증',
 industry TEXT NOT NULL DEFAULT '소재 제조업', demo INTEGER NOT NULL DEFAULT 0,
 watched INTEGER NOT NULL DEFAULT 1, profile TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS documents(
 id INTEGER PRIMARY KEY, company_id TEXT REFERENCES companies(id),
 provider TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
 external_id TEXT NOT NULL DEFAULT '', source_type TEXT NOT NULL,
 reference_date TEXT NOT NULL, published_at TEXT NOT NULL, collected_at TEXT NOT NULL,
 scope TEXT NOT NULL, unit TEXT NOT NULL, revision_of INTEGER REFERENCES documents(id),
 checksum TEXT NOT NULL, content TEXT NOT NULL, demo INTEGER NOT NULL DEFAULT 0,
 UNIQUE(company_id,provider,external_id,checksum));
CREATE INDEX IF NOT EXISTS doc_time ON documents(company_id,published_at);
CREATE INDEX IF NOT EXISTS doc_disclosure_view ON documents(company_id,provider,demo,reference_date,published_at);
CREATE TABLE IF NOT EXISTS facts(
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
 document_id INTEGER NOT NULL REFERENCES documents(id), metric TEXT NOT NULL,
 fiscal_year INTEGER NOT NULL, quarter INTEGER NOT NULL CHECK(quarter BETWEEN 1 AND 4),
 basis TEXT NOT NULL CHECK(basis IN ('instant','ytd','quarter')),
 scope TEXT NOT NULL CHECK(scope IN ('CFS','OFS')), currency TEXT NOT NULL DEFAULT 'KRW',
 value REAL, state TEXT NOT NULL, unit TEXT NOT NULL, locator TEXT NOT NULL,
 method TEXT NOT NULL DEFAULT '', UNIQUE(document_id,metric,fiscal_year,quarter,basis,scope,currency));
CREATE INDEX IF NOT EXISTS fact_context ON facts(company_id,scope,fiscal_year,quarter);
CREATE TABLE IF NOT EXISTS records(
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
 document_id INTEGER NOT NULL REFERENCES documents(id), category TEXT NOT NULL,
 record_key TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL,
 UNIQUE(document_id,category,record_key));
CREATE TABLE IF NOT EXISTS notes(
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
 title TEXT NOT NULL, standard_key TEXT NOT NULL, body TEXT NOT NULL,
 tables_json TEXT NOT NULL, review_status TEXT NOT NULL, locator TEXT NOT NULL, scope TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS note_document_scope ON notes(document_id,scope);
CREATE TABLE IF NOT EXISTS note_datasets(
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
 document_id INTEGER NOT NULL REFERENCES documents(id), note_id INTEGER NOT NULL REFERENCES notes(id),
 data TEXT NOT NULL, created_at TEXT NOT NULL, review_status TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS note_dataset_document ON note_datasets(document_id);
CREATE TABLE IF NOT EXISTS templates(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, sections TEXT NOT NULL,
 docx_base64 TEXT, created_at TEXT NOT NULL, review_status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, company_id TEXT NOT NULL REFERENCES companies(id),
 template_id INTEGER REFERENCES templates(id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS report_versions(
 id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL REFERENCES reports(id),
 version INTEGER NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
 context TEXT NOT NULL, sections TEXT NOT NULL, source_ids TEXT NOT NULL,
 UNIQUE(report_id,version));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, expires_at REAL NOT NULL, content TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS cache_expiry ON cache(expires_at);
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
 operation TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS job_operation_latest ON jobs(operation,id DESC);
CREATE INDEX IF NOT EXISTS job_running_operation ON jobs(operation) WHERE status='running';
CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, calls INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS risk_runs(
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
 evaluated_at TEXT NOT NULL, as_of TEXT NOT NULL, context TEXT NOT NULL,
 fingerprint TEXT NOT NULL, result TEXT NOT NULL,
 UNIQUE(company_id,as_of,context,fingerprint));
CREATE TABLE IF NOT EXISTS alerts(
 id INTEGER PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
 context TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
 previous_grade TEXT, grade TEXT, reason TEXT NOT NULL, UNIQUE(company_id,context,fingerprint));
'''


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def db_path():
    return Path(os.environ.get('CI_DATA_DIR', './data')) / 'ci_studio.sqlite3'


@contextmanager
def connection(timeout=20):
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=timeout)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute(f'PRAGMA busy_timeout={int(timeout*1000)}')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init():
    with connection() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript(SCHEMA)
        # Different legal entities can have the same Korean company name.
        legacy=any(row['unique'] and [x['name'] for x in db.execute('PRAGMA index_info('+row['name']+')')]==['name'] for row in db.execute('PRAGMA index_list(companies)'))
        if legacy:
            db.execute('PRAGMA foreign_keys=OFF')
            db.executescript('''BEGIN IMMEDIATE;
                CREATE TABLE companies_new(id TEXT PRIMARY KEY,name TEXT NOT NULL,corp_code TEXT UNIQUE,
                  stock_code TEXT,identity_status TEXT NOT NULL DEFAULT '미검증',industry TEXT NOT NULL DEFAULT '소재 제조업',
                  demo INTEGER NOT NULL DEFAULT 0,watched INTEGER NOT NULL DEFAULT 1,profile TEXT NOT NULL DEFAULT '{}');
                INSERT INTO companies_new SELECT * FROM companies;
                DROP TABLE companies;
                ALTER TABLE companies_new RENAME TO companies;
                COMMIT;''')
            db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE INDEX IF NOT EXISTS companies_name_lookup ON companies(name)')
        db.execute('CREATE INDEX IF NOT EXISTS companies_stock_lookup ON companies(stock_code)')


def rows(db, sql, args=()):
    return [dict(x) for x in db.execute(sql, args).fetchall()]


def setting(key, default=None):
    with connection() as db:
        x = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return json.loads(x[0]) if x else default

def recover_interrupted_jobs():
    """Only invoked at application startup, when no in-process jobs are alive."""
    with connection() as db:
        for row in db.execute("SELECT id,detail FROM jobs WHERE status='running'").fetchall():
            try: detail=json.loads(row['detail'] or '{}')
            except (ValueError,TypeError): detail={}
            if not isinstance(detail,dict):detail={}
            reason='서버 재시작으로 수집이 중단되었습니다. 다시 확인하면 저장된 자료를 재사용합니다.'
            detail['reason']=reason
            detail['errors']=[reason]
            db.execute("UPDATE jobs SET status='interrupted',finished_at=?,detail=? WHERE id=?",
                       (now(),json.dumps(detail,ensure_ascii=False),row['id']))

def job_detail(value):
    try:detail=json.loads(value or '{}')
    except (ValueError,TypeError):return {}
    return detail if isinstance(detail,dict) else {}


def update_job_detail(job_id,detail):
    """Retain request identity while publishing partial progress."""
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT detail FROM jobs WHERE id=? AND status='running'",(job_id,)).fetchone()
        if row is None:return False
        merged={**job_detail(row['detail']),**detail}
        db.execute("UPDATE jobs SET detail=? WHERE id=? AND status='running'",(json.dumps(merged,ensure_ascii=False),job_id))
        return True


def finish_job(job_id,status,detail,*,timeout=20):
    """A late or repeated finalizer cannot change an already terminal job."""
    with connection(timeout=timeout) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT detail FROM jobs WHERE id=? AND status='running'",(job_id,)).fetchone()
        if row is None:return False
        old=job_detail(row['detail'])
        preserved={k:old[k] for k in ('request_id','request_fingerprint','company_id') if k in old}
        if 'results' not in detail and 'results' in old:preserved['results']=old['results']
        db.execute("UPDATE jobs SET status=?,finished_at=?,detail=? WHERE id=? AND status='running'",
                   (status,now(),json.dumps({**preserved,**detail},ensure_ascii=False),job_id))
        return True


# A completed collection can outlive a temporary writer lock. Retain only
# its terminal metadata (not source documents) until the next poll can commit.
_PENDING_FINISH={}
_PENDING_LOCK=threading.Lock()
_PENDING_LIMIT=256


def _busy(exc):
    return any(word in str(exc).lower() for word in ('locked','busy'))


def retry_pending_finish(job_id):
    key=(str(db_path().resolve()),job_id)
    with _PENDING_LOCK:pending=_PENDING_FINISH.get(key)
    if pending is None:return None
    status,detail=pending
    try:
        # Polling should not wait another 20 seconds behind a writer.
        applied=finish_job(job_id,status,detail,timeout=.25)
    except sqlite3.OperationalError as exc:
        if _busy(exc):return None
        raise
    with _PENDING_LOCK:
        if _PENDING_FINISH.get(key) is pending:_PENDING_FINISH.pop(key,None)
    return applied


async def finish_job_reliably(job_id,status,detail):
    # A temporary SQLite writer conflict must not leave a finished job polling
    # forever. Keep retries bounded and never overwrite a terminal transition.
    for attempt in range(3):
        try:return await asyncio.to_thread(finish_job,job_id,status,detail)
        except sqlite3.OperationalError as exc:
            if not _busy(exc):raise
            if attempt==2:
                key=(str(db_path().resolve()),job_id)
                with _PENDING_LOCK:
                    if key not in _PENDING_FINISH:
                        if len(_PENDING_FINISH)>=_PENDING_LIMIT:raise
                        # Freeze the original terminal result before returning.
                        _PENDING_FINISH[key]=(status,json.loads(json.dumps(detail,ensure_ascii=False)))
                logging.getLogger(__name__).warning('ARGUS job finalization deferred id=%s',job_id)
                return False
            logging.getLogger(__name__).warning('ARGUS job finalization retry id=%s',job_id)
            await asyncio.sleep(.25*(2**attempt))
