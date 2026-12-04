"""Focused real loopback HTTP checks; only fictional SQLite and labelled PG doubles."""
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import socket
import sqlite3
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ['AQ_READINESS_EVIDENCE']).resolve()
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
os.environ.update(DATABASE_URL='', ESTIMATE_DB_PATH=str(OUT / 'fictional-app.db'),
                  FLASK_SECRET_KEY='fictional-readiness-local-only')
import app as application
import database_readiness as readiness
import psycopg
from werkzeug.serving import make_server


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Readiness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = OUT / 'fictional-probe.db'
        assert not cls.db.exists(), 'Preserve previous fixtures; use a new evidence directory'
        with sqlite3.connect(cls.db) as con:
            con.execute('CREATE TABLE fictional_saved_work (value TEXT)')
            con.execute("INSERT INTO fictional_saved_work VALUES ('FICTIONAL retained work')")
        cls.original_factory = application.estimate_db
        def forbidden_factory():
            raise AssertionError('Readiness must never initialize schema or use application tables')
        application.estimate_db = forbidden_factory
        cls.server = make_server('127.0.0.1', 0, application.app, threaded=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.start()
        cls.url = 'http://127.0.0.1:' + str(cls.server.server_port)
        cls.opener = urllib.request.build_opener(NoRedirect())
        cls.results = []

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)
        application.estimate_db = cls.original_factory
        (OUT / 'HTTP_Results.json').write_text(json.dumps({
            'cases': cls.results, 'server_stopped': not cls.thread.is_alive(),
            'actual_database': 'Disposable SQLite only; no actual PostgreSQL server available',
            'all_requests': 'Actual loopback HTTP against the complete candidate Flask app',
        }, indent=2))

    def setUp(self):
        application.DATABASE_URL = ''
        application.ESTIMATE_DB = str(self.db)

    def request(self, path='/healthz', expected=200, label='actual SQLite', method='GET'):
        started = time.monotonic()
        try:
            response = self.opener.open(urllib.request.Request(self.url + path, method=method), timeout=6)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            body = response.read()
            self.assertEqual(response.status, expected)
            if path == '/healthz' and method != 'POST':
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                if method != 'HEAD':
                    self.assertEqual(json.loads(body), {'status': 'ok' if expected == 200 else 'unavailable'})
            self.results.append({'test': self._testMethodName, 'label': label, 'path': path,
                                 'status': response.status, 'seconds': round(time.monotonic() - started, 3)})
        return body

    def test_actual_sqlite_readonly_and_cleanup(self):
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        connections, statements = [], []
        connect = sqlite3.connect
        def spy(*args, **kwargs):
            self.assertTrue(args[0].endswith('?mode=ro'))
            self.assertEqual(kwargs['timeout'], 1)
            con = connect(*args, **kwargs)
            con.set_trace_callback(statements.append)
            connections.append(con)
            return con
        with patch.object(readiness.sqlite3, 'connect', spy):
            self.request()
        self.assertEqual(statements, ['PRAGMA schema_version', 'SELECT 1'])
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)
        self.assertFalse(Path(str(self.db) + '-journal').exists())
        with self.assertRaises(sqlite3.ProgrammingError):
            connections[0].execute('SELECT 1')

    def test_actual_missing_sqlite_not_created(self):
        missing = OUT / 'must-not-be-created.db'
        application.ESTIMATE_DB = str(missing)
        self.request(expected=503)
        self.assertFalse(missing.exists())

    def test_actual_corrupt_sqlite_not_changed(self):
        bad = OUT / 'fictional-corrupt.db'
        bad.write_bytes(b'FICTIONAL deliberately invalid SQLite')
        application.ESTIMATE_DB = str(bad)
        self.request(expected=503)
        self.assertEqual(bad.read_bytes(), b'FICTIONAL deliberately invalid SQLite')

    def test_actual_sqlite_lock_timeout_and_recovery(self):
        before = self.db.read_bytes()
        lock = sqlite3.connect(self.db)
        lock.execute('BEGIN EXCLUSIVE')
        started = time.monotonic()
        connections = []
        connect = sqlite3.connect
        def spy(*args, **kwargs):
            con = connect(*args, **kwargs)
            connections.append(con)
            return con
        try:
            with patch.object(readiness.sqlite3, 'connect', spy):
                self.request(expected=503, label='actual SQLite exclusive-lock busy timeout')
        finally:
            lock.rollback()
            lock.close()
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual(self.db.read_bytes(), before)
        with self.assertRaises(sqlite3.ProgrammingError):
            connections[0].execute('SELECT 1')
        self.request()

    def test_sqlite_query_deadline_interrupt(self):
        with patch.object(readiness, 'QUERY_MILLISECONDS', 0):
            self.request(expected=503, label='simulated zero query budget; actual SQLite interrupt')

    def test_account_routes_stay_protected_and_health_is_exact(self):
        for path in ['/api/account/profile', '/api/estimates']:
            self.request(path, expected=401, label='actual anonymous authentication guard')
        self.request('/', expected=302, label='actual anonymous authentication guard')
        self.request('/healthz/private', expected=302, label='health prefix does not grant access')
        self.request('/healthz', method='HEAD')
        self.request('/healthz', expected=405, label='health is not writable', method='POST')

    def test_pg_actual_connection_refusal(self):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        application.DATABASE_URL = f'host=127.0.0.1 port={port} dbname=fictional user=fictional'
        self.request(expected=503, label='actual pinned psycopg/libpq refused local socket; not a PG database')

    def test_pg_actual_connection_timeout(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        release = threading.Event()
        def stall():
            connection, _ = listener.accept()
            try:
                release.wait(4)
            finally:
                connection.close()
        thread = threading.Thread(target=stall)
        thread.start()
        application.DATABASE_URL = f'host=127.0.0.1 port={listener.getsockname()[1]} dbname=fictional user=fictional'
        started = time.monotonic()
        try:
            self.request(expected=503, label='actual libpq connect timeout against simulated stalled TCP peer')
            self.assertLess(time.monotonic() - started, 4)
        finally:
            release.set()
            listener.close()
            thread.join(5)

    def test_pg_simulated_query_failures_cleanup_tls_contract_and_redaction(self):
        for url_mode, env_mode, expected in [('disable', 'disable', 'require'),
                                             ('verify-ca', 'require', 'verify-ca'),
                                             ('require', 'verify-full', 'verify-full'),
                                             ('verify-full', 'verify-ca', 'verify-full')]:
            for failure in [False, True]:
                state = {'closed': False, 'cursor_closed': False, 'sql': []}
                class Cursor:
                    def __enter__(self): return self
                    def __exit__(self, *args): state['cursor_closed'] = True
                    def execute(self, sql):
                        state['sql'].append(sql)
                        if failure: raise psycopg.errors.QueryCanceled('PRIVATE_CREDENTIAL_SENTINEL')
                    def fetchone(self): return (1,)
                class Connection:
                    def cursor(self): return Cursor()
                    def close(self): state['closed'] = True
                def connect(dsn, **kwargs):
                    self.assertEqual(kwargs['sslmode'], expected)
                    self.assertEqual(kwargs['connect_timeout'], 2)
                    self.assertTrue(kwargs['autocommit'])
                    self.assertIn('statement_timeout=1000', kwargs['options'])
                    self.assertTrue(kwargs['options'].endswith('default_transaction_read_only=on'))
                    self.assertIn('application_name=fictional', kwargs['options'])
                    return Connection()
                application.DATABASE_URL = f"host=fictional sslmode={url_mode} sslrootcert=/fictional/root.crt options='-c application_name=fictional'"
                with patch.dict(os.environ, PGSSLMODE=env_mode), patch.object(psycopg, 'connect', connect):
                    body = self.request(expected=503 if failure else 200, label='simulated PostgreSQL query/TLS contract')
                self.assertNotIn(b'PRIVATE', body)
                self.assertTrue(state['closed'] and state['cursor_closed'])
                self.assertEqual(state['sql'], ['SELECT 1'])

    def test_pg_simulated_close_failure_is_generic(self):
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, sql): pass
            def fetchone(self): return (1,)
        class Connection:
            def cursor(self): return Cursor()
            def close(self): raise RuntimeError('PRIVATE_CREDENTIAL_SENTINEL')
        application.DATABASE_URL = 'host=fictional'
        with patch.object(psycopg, 'connect', return_value=Connection()):
            self.request(expected=503, label='simulated cleanup failure')


if __name__ == '__main__':
    unittest.main(verbosity=2)
