"""Read-only connectivity probe; never uses the schema-initializing app factory."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import time

from flask import jsonify

CONNECT_SECONDS = 2
QUERY_MILLISECONDS = 1000


def database_ready(database_url, sqlite_path):
    if database_url:
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        settings = conninfo_to_dict(database_url)
        # Honor the strongest configured TLS verification, including environment.
        modes = (settings.get('sslmode'), os.environ.get('PGSSLMODE'))
        mode = 'verify-full' if 'verify-full' in modes else 'verify-ca' if 'verify-ca' in modes else 'require'
        options = settings.get('options', os.environ.get('PGOPTIONS', ''))
        options += ' -c statement_timeout=1000 -c default_transaction_read_only=on'
        with closing(psycopg.connect(database_url, sslmode=mode, connect_timeout=CONNECT_SECONDS,
                                     options=options, autocommit=True)) as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
                return cursor.fetchone() == (1,)
    # mode=ro avoids creating a missing file, changing schema or writing a journal.
    uri = Path(sqlite_path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=QUERY_MILLISECONDS / 1000)) as connection:
        deadline = time.monotonic() + QUERY_MILLISECONDS / 1000
        connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1)
        # Read metadata to ensure SQLite actually opens the file (SELECT 1 alone
        # can succeed without reading a corrupt database). No application tables.
        with closing(connection.cursor()) as cursor:
            cursor.execute('PRAGMA schema_version')
            cursor.fetchone()
            cursor.execute('SELECT 1')
            return cursor.fetchone() == (1,)


def register_readiness(app, database_url, sqlite_path):
    @app.get('/healthz')
    def database_health():
        try:
            ready = database_ready(database_url(), sqlite_path())
        except Exception:
            ready = False
        response = jsonify(status='ok' if ready else 'unavailable')
        response.status_code = 200 if ready else 503
        response.headers['Cache-Control'] = 'no-store'
        return response
