import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from ci_studio import db, turso
from ci_studio.app import app


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, CI_DATA_DIR=str(self.root / 'local'),
            TURSO_DATABASE_URL='libsql://example.turso.io', TURSO_AUTH_TOKEN='test-only',
            CI_ENABLE_DEMO='false', CI_REQUIRE_AUTH='false'))
        self.sql = sqlite3.connect(':memory:', isolation_level=None, check_same_thread=False)
        self.addCleanup(self.sql.close)
        self.status = 200
        self.staged = 0
        self.fail_stage = False

    def pipeline(self, request):
        self.assertEqual(request.url, 'https://example.turso.io/v2/pipeline')
        self.assertEqual(request.headers['Authorization'], 'Bearer test-only')
        if self.status != 200:
            return httpx.Response(self.status, text='test-only')
        results = []
        for req in json.loads(request.content)['requests']:
            if req['type'] == 'close':
                results.append({'type':'ok','response':{'type':'close'}})
                continue
            stmt = req['stmt']
            if 'INTO argos_blocks_v1' in stmt['sql']:
                self.staged += 1
                if self.fail_stage:
                    results.append({'type':'error','error':{'message':'test-only'}})
                    continue
            cursor = self.sql.execute(stmt['sql'], [a['value'] for a in stmt['args']])
            rows = [[dict(type='text', value=c) for c in row] for row in cursor]
            result = dict(affected_row_count=max(0,cursor.rowcount), rows=rows)
            results.append({'type':'ok','response':{'type':'execute','result':result}})
        return httpx.Response(200, json={'results':results})

    def storage(self, directory='local'):
        os.environ['CI_DATA_DIR'] = str(self.root / directory)
        obj = turso.Checkpoints(httpx.MockTransport(self.pipeline))
        self.addCleanup(obj.close)
        obj.start()
        return obj

    def first(self):
        obj = self.storage()
        db.init()
        with db.connection() as conn:
            conn.execute("INSERT INTO companies(id,name) VALUES('a','테스트')")
            conn.execute("INSERT INTO settings VALUES('risk_config','{}')")
            conn.execute("INSERT INTO cache VALUES('test',9999999999,hex(randomblob(650000)))")
        self.assertIsNone(obj.sync()['error'])
        self.assertIsNotNone(obj.revision)
        return obj

    def change(self, name):
        with db.connection() as conn:
            conn.execute("UPDATE companies SET name=? WHERE id='a'", (name,))

    def test_restore_and_incremental_updates(self):
        one = self.first()
        uploaded = self.staged
        one.sync()
        self.assertEqual(self.staged, uploaded)
        self.change('두번째')
        self.assertIsNone(one.sync()['error'])
        self.assertTrue(0 < self.staged - uploaded < uploaded)
        self.change('세번째')
        self.assertIsNone(one.sync()['error'])
        manifest, previous = self.sql.execute('SELECT manifest,previous FROM argos_head_v1').fetchone()
        self.assertEqual({r[0] for r in self.sql.execute('SELECT digest FROM argos_blocks_v1')},
                         set(json.loads(manifest)['blocks'] + json.loads(previous)['blocks']))
        restored = self.storage('empty')
        self.assertTrue(restored.status()['restored'])
        with db.connection() as conn:
            self.assertEqual(conn.execute("SELECT name FROM companies WHERE id='a'").fetchone()[0],'세번째')
            self.assertEqual(conn.execute("SELECT value FROM settings").fetchone()[0], '{}')
            self.assertEqual(conn.execute("SELECT count(*) FROM cache").fetchone()[0], 1)

    def test_restarted_local_writer(self):
        one = self.first()
        one.close()
        self.change('재시작')
        writer = self.storage()
        self.assertEqual(writer.status()['mode'],'active')
        self.assertIsNone(writer.sync()['error'])
        self.assertTrue(self.storage('fresh').status()['restored'])

    def test_changed_head_cannot_be_overwritten(self):
        one = self.first()
        other = self.storage('other')
        self.change('원격')
        other.sync()
        os.environ['CI_DATA_DIR'] = str(one.path.parent)
        self.change('로컬')
        self.assertEqual(one.sync()['error'],'conflict')
        self.assertEqual(one.status()['mode'],'paused')
        self.assertEqual(self.sql.execute(turso.HEAD).fetchone()[0], other.revision)
        self.assertEqual(self.storage().status()['error'],'conflict')

    def test_replacement_retries_a_checkpoint_saved_during_restore(self):
        old = self.first()
        old_revision = old.revision
        original = turso.materialize
        calls = []

        def during_restore(remote, manifest, target):
            original(remote, manifest, target)
            calls.append(manifest['sha256'])
            if len(calls) == 1:
                # A real overlapping deployment: the old process commits
                # after the replacement downloads the first checkpoint.
                with patch.dict(os.environ, CI_DATA_DIR=str(old.path.parent)):
                    self.change('이전 서버 최종 저장')
                    self.assertIsNone(old.sync()['error'])

        with patch.object(turso, 'materialize', side_effect=during_restore):
            new = self.storage('replacement')
        self.assertTrue(new.status()['restored'])
        self.assertEqual(new.status()['mode'],'active')
        self.assertEqual(len(calls),2)
        self.assertNotEqual(old.revision,old_revision)
        self.assertNotEqual(new.revision,old.revision)
        with db.connection() as conn:
            self.assertEqual(conn.execute("SELECT name FROM companies WHERE id='a'").fetchone()[0],
                             '이전 서버 최종 저장')
        with patch.dict(os.environ, CI_DATA_DIR=str(old.path.parent)):
            self.change('이전 서버 지연 저장')
            self.assertEqual(old.sync()['error'],'conflict')
        self.change('새 서버 정상 저장')
        self.assertIsNone(new.sync()['error'])
        self.assertTrue(self.storage('verified').status()['restored'])
        with db.connection() as conn:
            self.assertEqual(conn.execute("SELECT name FROM companies WHERE id='a'").fetchone()[0],
                             '새 서버 정상 저장')

    def test_claim_keeps_saved_manifest_and_previous(self):
        old = self.first()
        self.change('최종 저장')
        old.sync()
        before = self.sql.execute('SELECT revision,manifest,previous FROM argos_head_v1').fetchone()
        next_writer = self.storage('replacement')
        after = self.sql.execute('SELECT revision,manifest,previous FROM argos_head_v1').fetchone()
        self.assertNotEqual(before[0],after[0])
        self.assertEqual(before[1:],after[1:])
        self.assertEqual(next_writer.revision,after[0])

    def test_failed_upload_does_not_advance_head(self):
        storage = self.first()
        original = storage.revision
        self.change('변경')
        self.fail_stage = True
        self.assertEqual(storage.sync()['error'],'sql')
        self.assertEqual(self.sql.execute(turso.HEAD).fetchone()[0],original)
        self.fail_stage = False
        self.assertIsNone(storage.sync()['error'])
        self.assertNotEqual(storage.revision,original)

    def test_corruption_never_replaces_or_resets_data(self):
        one = self.first()
        self.sql.execute("UPDATE argos_blocks_v1 SET payload='AAAA'")
        other = self.storage('empty')
        self.assertEqual(other.status()['error'],'integrity')
        self.assertFalse(other.path.exists())
        db.init()
        self.assertEqual(other.sync()['mode'],'paused')
        self.assertEqual(self.sql.execute(turso.HEAD).fetchone()[0],one.revision)

    def test_missing_credentials_and_redaction(self):
        self.status = 401
        with self.assertLogs('uvicorn.error') as logs:
            storage = self.storage()
        self.assertEqual(storage.status()['error'],'authorization')
        self.assertNotIn('test-only',str(logs.output)+str(storage.status()))
        os.environ['TURSO_DATABASE_URL'] = 'https://test.turso.io.evil.example'
        self.assertEqual(self.storage().status()['error'],'configuration')
        os.environ['TURSO_DATABASE_URL'] = ''
        os.environ['TURSO_AUTH_TOKEN'] = ''
        self.assertEqual(self.storage().status()['mode'],'local')

    def test_app_restart(self):
        with patch.object(turso, 'Checkpoints', new=lambda: cls(httpx.MockTransport(self.pipeline))):
            with TestClient(app) as client:
                with db.connection() as conn:
                    conn.execute("INSERT INTO companies(id,name) VALUES('fresh','재시작 검증')")
                response = client.post('/api/workspace/storage/sync',json={}).json()
                self.assertTrue(response['last_saved'])
                self.assertNotIn('test-only',str(response))
            os.environ['CI_DATA_DIR'] = str(self.root / 'clean')
            with TestClient(app) as client:
                self.assertTrue(client.get('/api/workspace/storage').json()['restored'])
                with db.connection() as conn:
                    self.assertEqual(conn.execute("SELECT name FROM companies WHERE id='fresh'").fetchone()[0],'재시작 검증')


cls = turso.Checkpoints
