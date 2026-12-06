"""Explicit loopback-only process entrypoints for registered-destination QA.

No port forwarding, endpoint creation/update, Checkout or payment operations.
A supervisor must disable the registered destination before normal shutdown.
"""
from pathlib import Path
from datetime import datetime
import json
import os
import re
import signal
import time
from registered_webhook_qa import Lease, create_receiver, private_signing_secret, process_existing_event


def settings():
    path = Path(os.environ['AERIQUOTE_REGISTERED_QA_CONFIG'])
    cfg = json.loads(path.read_text())
    lease = Lease(**cfg['lease'])
    if not re.fullmatch(r'actual_initial_[0-9]+', cfg['schema']):
        raise ValueError('Existing isolated schema required')
    if type(cfg['pg_port']) is not int or not 1024 <= cfg['pg_port'] <= 65535:
        raise ValueError('Invalid isolated PostgreSQL port')
    # This standalone process may never inherit a hosted database configuration.
    url = 'postgresql://qa_admin@127.0.0.1:' + str(cfg['pg_port']) + '/postgres?sslmode=require'
    if os.environ.get('DATABASE_URL') not in (None, '', url):
        raise ValueError('Unexpected database configuration')
    os.environ.update(DATABASE_URL=url, PGSSLMODE='require',
                      PGOPTIONS='-c search_path=' + cfg['schema'])
    import app as account_app
    return cfg, lease, account_app.estimate_db


def create_app():
    cfg, lease, db = settings()
    heartbeat = Path(cfg['heartbeat'])

    def ready():
        try:
            h = json.loads(heartbeat.read_text())
            if not h.get('running') or not 0 <= time.time()-h['last_tick'] < 15:
                return False
            con = db()
            try:
                return con.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()['ssl'] is True
            finally:
                con.close()
        except Exception:
            return False

    return create_receiver(db, lease, lambda: private_signing_secret(cfg['secret_file']), ready=ready)


def worker():
    cfg, lease, db = settings()
    from initial_subscription_application import CanonicalVerifier
    from initial_subscription_reconciliation import Reconciler
    from stripe_initial_provider import StripeInitialProvider, StripeSdkTransport
    key = os.environ['AERIQUOTE_STRIPE_SANDBOX_SECRET_KEY']
    if not key.startswith(('sk_test_', 'rk_test_')):
        raise ValueError('Sandbox-only credential required')
    transport = StripeSdkTransport(key, allow_network=True, allow_writes=False)
    if transport.request('get', '/v1/account')['id'] != lease.account:
        raise ValueError('Sandbox account mismatch')

    def lookup(checkout):
        con = db()
        try:
            row = con.execute('SELECT * FROM initial_checkout_intents WHERE checkout_id=?', (checkout,)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    provider = StripeInitialProvider(transport, account_scope=lease.account,
        catalog=cfg['catalog'], intent_lookup=lookup, creation_guard=None,
        success_url='https://example.invalid/unused', cancel_url='https://example.invalid/unused')
    reconciler = Reconciler(db, CanonicalVerifier(provider), cfg['catalog'], clock=time.time)
    heartbeat = Path(cfg['heartbeat'])
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def report(state, active):
        # Only state and freshness, never credentials, payloads or customer facts.
        temp = heartbeat.with_suffix('.next')
        temp.write_text(json.dumps({'running': active, 'last_tick': time.time(), 'status': state}))
        temp.chmod(0o600)
        temp.replace(heartbeat)

    state, next_attempt = 'waiting', 0
    try:
        while running and lease.current(time.time()):
            if time.time() >= next_attempt:
                try:
                    state = process_existing_event(db, reconciler, lease)
                    # Retry scheduling comes from the durable attempt count after
                    # replacement/restart. Existing terminal done/review never re-run.
                    con = db()
                    try:
                        row = con.execute('SELECT attempts FROM initial_subscription_results WHERE account_scope=? AND event_id=?', (lease.account, lease.event)).fetchone()
                        attempts = int(row['attempts']) if row else 0
                    finally:
                        con.close()
                    next_attempt = time.time() + (min(60, 2 ** min(attempts, 6)) if state == 'pending' else 3)
                except Exception:
                    state, next_attempt = 'unavailable', time.time() + 10
            report(state, state not in ('unavailable', 'expired'))
            time.sleep(1)
    finally:
        report('stopped', False)


if __name__ == '__main__':
    worker()
