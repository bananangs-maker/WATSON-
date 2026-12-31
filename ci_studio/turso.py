"""Single-writer SQLite checkpoints on Turso. No network on the query path."""
import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
import zlib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import httpx

from . import db

BLOCK = 256 * 1024
MAX_SIZE = 512 * 1024 * 1024
GROUP = 4
INTERVAL = 15
LOG = logging.getLogger('uvicorn.error')
SCHEMA = [
    'CREATE TABLE IF NOT EXISTS argos_blocks_v1 (digest TEXT PRIMARY KEY, payload TEXT NOT NULL)',
    '''CREATE TABLE IF NOT EXISTS argos_head_v1 (
        id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT NOT NULL, manifest TEXT NOT NULL, previous TEXT)''',
]
HEAD = 'SELECT revision, manifest FROM argos_head_v1 WHERE id=1'
# Check even the reused blocks at publication time. Another instance may have
# pruned a staged block between readback and this atomic compare-and-swap.
COMPLETE = """NOT EXISTS (SELECT 1 FROM json_each(?, '$.blocks') b
              WHERE NOT EXISTS (SELECT 1 FROM argos_blocks_v1 WHERE digest=b.value))"""


class StorageError(Exception):
    pass


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def endpoint(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('https', 'libsql') or parsed.path not in ('', '/')
            or parsed.query or parsed.fragment
            or not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.turso\.io', parsed.netloc)):
        raise StorageError('configuration')
    return 'https://' + parsed.netloc + '/v2/pipeline'


class Turso:
    def __init__(self, url, token, transport=None):
        self.url = endpoint(url)
        if not token or not token.isascii() or not token.isprintable():
            raise StorageError('configuration')
        self.http = httpx.Client(headers={'Authorization': 'Bearer ' + token},
                                 timeout=httpx.Timeout(10, connect=4), follow_redirects=False,
                                 trust_env=False, transport=transport)

    def execute(self, *statements):
        requests = []
        for sql, *args in statements:
            requests.append({'type':'execute', 'stmt':{'sql':sql,
                'args':[{'type':'text','value':arg} for arg in args]}})
        response = self.http.post(self.url, json={'requests':requests + [{'type':'close'}]})
        if response.status_code in (401, 403):
            raise StorageError('authorization')
        if response.status_code == 429:
            raise StorageError('quota')
        if response.status_code != 200:
            raise StorageError('connection')
        results = response.json()['results']
        if len(results) < len(requests) or any(r['type'] != 'ok' for r in results):
            raise StorageError('sql')
        return [r['response']['result'] for r in results[:len(requests)]]

    def rows(self, sql, *args):
        result, = self.execute((sql, *args))
        return [[cell['value'] for cell in row] for row in result['rows']]

    def read(self, keys):
        rows = self.rows('SELECT digest,payload FROM argos_blocks_v1 WHERE digest IN ('
                         + ','.join('?' for _ in keys) + ')', *keys)
        blocks = {}
        for key, value in rows:
            stream = zlib.decompressobj()
            raw = stream.decompress(base64.b64decode(value, validate=True), BLOCK + 1)
            if not stream.eof or stream.unused_data or len(raw) > BLOCK or digest(raw) != key:
                raise StorageError('integrity')
            blocks[key] = raw
        if set(blocks) != set(keys):
            raise StorageError('integrity')
        return blocks

    def stage(self, blocks):
        self.execute(*[('INSERT OR IGNORE INTO argos_blocks_v1(digest,payload) VALUES(?,?)',
                        key, base64.b64encode(zlib.compress(raw, 3)).decode('ascii'))
                       for key, raw in blocks.items()])
        if self.read(list(blocks)) != blocks:
            raise StorageError('integrity')

    def publish(self, expected, revision, manifest):
        if expected:
            stmt = ('UPDATE argos_head_v1 SET revision=?, previous=manifest, manifest=? '
                    'WHERE id=1 AND revision=? AND ' + COMPLETE, revision, manifest, expected, manifest)
        else:
            stmt = ('INSERT OR IGNORE INTO argos_head_v1(id,revision,manifest) SELECT 1,?,? WHERE '
                    + COMPLETE, revision, manifest, manifest)
        result, = self.execute(stmt)
        if result['affected_row_count'] != 1:
            raise StorageError('conflict')

    def claim(self, expected):
        """Fence the previous instance without changing the saved content."""
        revision = uuid.uuid4().hex
        result, = self.execute(('UPDATE argos_head_v1 SET revision=? WHERE id=1 AND revision=?',
                                revision, expected))
        return revision if result['affected_row_count'] == 1 else None

    def prune(self, revision):
        self.execute(("""DELETE FROM argos_blocks_v1
            WHERE EXISTS (SELECT 1 FROM argos_head_v1 WHERE id=1 AND revision=?)
            AND digest NOT IN (SELECT value FROM argos_head_v1,json_each(manifest,'$.blocks')
                UNION SELECT value FROM argos_head_v1,json_each(previous,'$.blocks'))""", revision))


def validate(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
        conn.execute('PRAGMA trusted_schema=OFF')
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if (not {'companies','documents','settings','reports','facts','schema_version'} <= tables
                or conn.execute('PRAGMA quick_check').fetchone() != ('ok',)):
            raise StorageError('integrity')


def materialize(remote, manifest, target):
    keys, size = manifest['blocks'], manifest['size']
    if (not 0 < size <= MAX_SIZE or len(keys) != (size + BLOCK - 1) // BLOCK
            or any(not re.fullmatch('[0-9a-f]{64}', k) for k in keys)):
        raise StorageError('integrity')
    checksum = hashlib.sha256()
    with target.open('xb') as f:
        for i in range(0, len(keys), GROUP):
            group = keys[i:i+GROUP]
            blocks = remote.read(group)
            for key in group:
                f.write(blocks[key])
                checksum.update(blocks[key])
    if checksum.hexdigest() != manifest['sha256'] or target.stat().st_size != size:
        raise StorageError('integrity')
    validate(target)


class Checkpoints:
    def __init__(self, transport=None):
        self.path = db.db_path().resolve()
        self.marker = self.path.with_suffix('.turso-revision')
        self.transport = transport
        self.remote = self.source = None
        self.revision = self.version = None
        self.manifest = {}
        self.lock = threading.Lock()
        self.state = dict(mode='local', error=None, restored=False, last_saved=None,
                          syncing=False, interval=INTERVAL)

    def status(self):
        return self.state.copy()

    def failure(self, exc, pause=False):
        code = (str(exc) if isinstance(exc, StorageError) else
                'connection' if isinstance(exc, httpx.HTTPError) else
                'integrity' if isinstance(exc, (ValueError, zlib.error, KeyError)) else 'local')
        if pause or code == 'conflict':
            self.state['mode'] = 'paused'
        self.state['error'] = code
        LOG.warning('ARGOS Turso mode=%s error=%s', self.state['mode'], code)

    def start(self):
        url = os.getenv('TURSO_DATABASE_URL', '').strip()
        token = os.getenv('TURSO_AUTH_TOKEN', '').strip()
        if not (url or token):
            return
        try:
            self.remote = Turso(url, token, self.transport)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            for attempt in range(2):
                try:
                    self.remote.execute(*[(sql,) for sql in SCHEMA])
                    rows = self.remote.rows(HEAD)
                    break
                except (httpx.HTTPError, StorageError) as exc:
                    if attempt or isinstance(exc, StorageError) and str(exc) != 'connection':
                        raise
                    time.sleep(0.5)
            if rows:
                self.restore_and_claim(rows)
            elif self.marker.exists():
                raise StorageError('conflict')
            self.state['mode'] = 'active'
            LOG.info('ARGOS Turso workspace ready')
        except Exception as exc:
            # Never publish a fresh default DB if the existing head is unknown.
            self.failure(exc, pause=True)

    def restore_and_claim(self, rows):
        # Render may start a replacement while the old instance is still
        # saving. Verify a snapshot, then claim that exact head atomically.
        # If the head advanced during download, retry the new snapshot before
        # opening the service. Never overwrite an unrelated local workspace.
        has_local = self.has_local_data()
        for attempt in range(3):
            if not rows:
                raise StorageError('conflict')
            expected, encoded = rows[0]
            manifest = json.loads(encoded)
            self.state['last_saved'] = manifest['saved']
            if has_local:
                if not self.marker.exists() or self.marker.read_text() != expected:
                    raise StorageError('conflict')
                revision = self.remote.claim(expected)
                if not revision:
                    raise StorageError('conflict')
            else:
                with TemporaryDirectory(dir=self.path.parent) as tmp:
                    target = Path(tmp) / 'restored.db'
                    try:
                        materialize(self.remote, manifest, target)
                    except StorageError as exc:
                        # The prior writer may have pruned an old snapshot.
                        # Retry only if the remote head actually advanced.
                        if str(exc) != 'integrity':
                            raise
                        latest = self.remote.rows(HEAD)
                        if not latest or latest[0][0] == expected:
                            raise
                        rows = latest
                        continue
                    revision = self.remote.claim(expected)
                    if not revision:
                        rows = self.remote.rows(HEAD)
                        continue
                    os.replace(target, self.path)
            self.marker.write_text(revision)
            self.revision, self.manifest = revision, manifest
            if not has_local:
                self.state['restored'] = True
                LOG.info('ARGOS Turso restored: checksum and SQLite quick_check passed')
            LOG.info('ARGOS Turso checkpoint ownership claimed')
            return
        raise StorageError('conflict')

    def has_local_data(self):
        if any(Path(str(self.path) + suffix).exists() for suffix in ('-wal','-shm','-journal')):
            return True
        if not self.path.exists() or not self.path.stat().st_size:
            return False
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
            return bool(conn.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone())

    def sync(self):
        with self.lock:
            if self.state['mode'] != 'active':
                return self.status()
            self.state['syncing'] = True
            try:
                if self.source is None:
                    self.source = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True,
                                                  check_same_thread=False, timeout=2)
                # A single persistent reader sees commits from all other connections,
                # including writes made while a previous upload was in flight.
                version = self.source.execute('PRAGMA data_version').fetchone()[0]
                if version != self.version:
                    with TemporaryDirectory(dir=self.path.parent) as tmp:
                        target = Path(tmp) / 'snapshot.db'
                        deadline = time.monotonic() + 30

                        def progress(*_):
                            if time.monotonic() > deadline:
                                raise StorageError('busy')

                        if self.source.execute('PRAGMA page_count').fetchone()[0] * self.source.execute(
                                'PRAGMA page_size').fetchone()[0] > MAX_SIZE:
                            raise StorageError('size')
                        # Hold a WAL read snapshot only during the local copy.
                        # Without it, concurrent collection writes repeatedly
                        # restart incremental backup from page one.
                        self.source.execute('BEGIN')
                        try:
                            self.source.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
                            with closing(sqlite3.connect(target)) as dest:
                                self.source.backup(dest, pages=256, progress=progress, sleep=0.05)
                        finally:
                            self.source.rollback()
                        self.save(target)
                    self.version = version
                self.state['error'] = None
            except Exception as exc:
                self.failure(exc)
            finally:
                self.state['syncing'] = False
            return self.status()

    def save(self, path):
        size = path.stat().st_size
        if not 0 < size <= MAX_SIZE:
            raise StorageError('size')
        known = set(self.manifest.get('blocks', []))
        first = not self.revision
        checksum = hashlib.sha256()
        keys, pending = [], {}
        with path.open('rb') as f:
            while raw := f.read(BLOCK):
                key = digest(raw)
                keys.append(key)
                checksum.update(raw)
                if key not in known:
                    pending[key] = raw
                    known.add(key)
                if len(pending) >= GROUP:
                    self.remote.stage(pending)
                    pending.clear()
        if pending:
            self.remote.stage(pending)
        if self.manifest.get('sha256') == checksum.hexdigest():
            return
        manifest = dict(size=size, blocks=keys, sha256=checksum.hexdigest(), saved=db.now())
        if first:
            materialize(self.remote, manifest, path.with_suffix('.verify'))
            LOG.info('ARGOS Turso readback: checksum and SQLite quick_check passed')
        else:
            validate(path)
        revision = uuid.uuid4().hex
        encoded = json.dumps(manifest, separators=(',', ':'))
        self.remote.publish(self.revision, revision, encoded)
        self.revision, self.manifest = revision, manifest
        self.marker.write_text(revision)
        self.state['last_saved'] = manifest['saved']
        LOG.info('ARGOS Turso checkpoint committed and verified')
        if not first:
            try:
                self.remote.prune(revision)
            except Exception:
                LOG.warning('ARGOS Turso cleanup deferred')

    async def run(self):
        while self.state['mode'] == 'active':
            await asyncio.to_thread(self.sync)
            await asyncio.sleep(INTERVAL if not self.state['error'] else 60)

    def close(self):
        with self.lock:
            if self.source:
                self.source.close()
            if self.remote:
                self.remote.http.close()
            self.state['mode'] = 'closed'
