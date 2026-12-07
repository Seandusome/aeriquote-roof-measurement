"""Standalone sandbox-only receiver/worker; never imported by customer app.

No Checkout creation, payments, destination management or runtime schema setup.
PostgreSQL holds receipts, retry schedules and worker freshness across restarts.
"""
import hashlib
import json
import logging
import os
import re
import signal
import threading
import time
from flask import Flask, jsonify, request
from subscription_webhook_inbox import Inbox, register_test_intake
from initial_subscription_application import ApplicationService
from initial_subscription_reconciliation import ReviewRequired, PaymentPending
from safe_logging import install_safe_logging

ACCOUNT = 'acct_1UfQQbBKglCn6T4r'
HOOK = '/stripe/initial-subscription'
MAX_ATTEMPTS = 10
LEASE_SECONDS = 120
install_safe_logging()
log = logging.getLogger('sandbox_billing')


class ConfigurationError(ValueError):
    pass


def configuration(env=None):
    env = os.environ if env is None else env
    try:
        if env.get('AERIQUOTE_SANDBOX_BILLING_ENABLED') != 'true':
            raise ValueError()
        if env.get('AERIQUOTE_STRIPE_SANDBOX_ACCOUNT') != ACCOUNT:
            raise ValueError()
        # Never inherit the hosted application's DATABASE_URL or live secrets.
        url = env['AERIQUOTE_SANDBOX_DATABASE_URL']
        schema = env['AERIQUOTE_SANDBOX_SCHEMA']
        catalog = json.loads(env['AERIQUOTE_SANDBOX_PRICE_CATALOG'])
        if not re.fullmatch(r'aq_sandbox_[a-z0-9_]{1,48}', schema):
            raise ValueError()
        if set(catalog) != {'basic', 'pro', 'business'} or not all(
                isinstance(v, str) and re.fullmatch(r'price_[A-Za-z0-9]+', v)
                for v in catalog.values()):
            raise ValueError()
        return dict(url=url, schema=schema, catalog=catalog,
                    sslmode=env.get('PGSSLMODE', 'require'))
    except Exception:
        raise ConfigurationError('Sandbox billing configuration unavailable') from None


class Connection:
    postgres = True
    def __init__(self, raw): self.raw = raw
    def execute(self, sql, params=()):
        return self.raw.execute(sql.replace('?', '%s'), params)
    def commit(self): self.raw.commit()
    def rollback(self): self.raw.rollback()
    def close(self): self.raw.close()


def database_factory(cfg):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from psycopg.rows import dict_row
    from psycopg import sql
    try:
        options = conninfo_to_dict(cfg['url'])
        # Preserve the strongest configured mode from URL/environment.
        modes = [options.get('sslmode'), cfg['sslmode']]
        mode = ('verify-full' if 'verify-full' in modes else
                'verify-ca' if 'verify-ca' in modes else 'require')
    except Exception:
        raise ConfigurationError('Sandbox database configuration unavailable') from None

    def connect():
        raw = None
        try:
            raw = psycopg.connect(cfg['url'], sslmode=mode, connect_timeout=5,
                                  row_factory=dict_row)
            raw.execute('SET statement_timeout=5000')
            raw.execute('SET lock_timeout=2000')
            raw.execute('SET idle_in_transaction_session_timeout=15000')
            raw.execute(sql.SQL('SET search_path TO {}, pg_catalog').format(
                sql.Identifier(cfg['schema'])))
            if raw.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()['ssl'] is not True:
                raise ConfigurationError('Encrypted database required')
            raw.commit()
            return Connection(raw)
        except Exception:
            if raw is not None: raw.close()
            raise ConfigurationError('Sandbox database unavailable') from None
    return connect


def initialize(factory):
    """Explicit additive migration. Baseline application tables required first."""
    con = factory()
    try:
        con.execute('''CREATE TABLE IF NOT EXISTS sandbox_billing_jobs (
            account_scope TEXT NOT NULL, kind TEXT NOT NULL, job_key TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, next_at BIGINT NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT 'pending',
            PRIMARY KEY(account_scope,kind,job_key))''')
        con.execute('''CREATE TABLE IF NOT EXISTS sandbox_billing_worker (
            account_scope TEXT PRIMARY KEY, tick BIGINT NOT NULL, state TEXT NOT NULL)''')
        con.commit()
    finally: con.close()


def heartbeat(factory, state, clock=time.time):
    assert state in ('running', 'unavailable', 'stopped')
    con = factory()
    try:
        con.execute('''INSERT INTO sandbox_billing_worker VALUES(?,?,?)
            ON CONFLICT(account_scope) DO UPDATE SET tick=excluded.tick,state=excluded.state''',
            (ACCOUNT, int(clock()), state))
        con.commit()
    finally: con.close()


def diagnostics(factory, clock=time.time):
    """Private CLI aggregate diagnostics; no payloads, object IDs or business data."""
    con = factory()
    try:
        h = con.execute('SELECT tick,state FROM sandbox_billing_worker WHERE account_scope=?', (ACCOUNT,)).fetchone()
        rows = con.execute('''SELECT state,COUNT(*) AS count FROM sandbox_billing_jobs
            WHERE account_scope=? GROUP BY state''', (ACCOUNT,)).fetchall()
        overdue = con.execute("SELECT COUNT(*) AS count FROM sandbox_billing_jobs WHERE account_scope=? AND state='pending' AND next_at>0 AND next_at<?", (ACCOUNT,int(clock())-300)).fetchone()['count']
        return dict(overdue=overdue, worker_fresh=bool(h and h['state']=='running' and 0 <= clock()-h['tick'] < 45),
                    jobs={r['state']:r['count'] for r in rows})
    finally: con.close()


class InvoiceInbox:
    def __init__(self, factory): self.inbox = Inbox(factory)
    def record(self, receipt):
        if receipt.event_type == 'invoice.paid': self.inbox.record(receipt)


def receiver(factory, secret, *, enabled=True):
    app = Flask('sandbox_billing_receiver', static_folder=None)
    app.config['MAX_CONTENT_LENGTH'] = 1024*1024
    def answer(code):
        out = jsonify(received=code==200)
        out.status_code = code
        out.headers['Cache-Control'] = 'no-store'
        return out
    @app.before_request
    def boundary():
        if request.path in ('/healthz', '/readyz') and request.method=='GET': return None
        if request.path != HOOK or request.method != 'POST': return answer(404)
    @app.get('/healthz')
    def health():
        con = None
        try:
            if not enabled or not secret().startswith('whsec_'): return answer(503)
            con = factory()
            con.execute('SELECT 1').fetchone()
            return answer(200)
        except Exception: return answer(503)
        finally:
            if con is not None: con.close()
    @app.get('/readyz')
    def readiness():
        try:
            d = diagnostics(factory)
            return answer(200 if enabled and secret().startswith('whsec_') and d['worker_fresh'] and not d['jobs'].get('review',0) and not d['overdue'] else 503)
        except Exception: return answer(503)
    @app.errorhandler(500)
    def unexpected(_): return answer(503)
    @app.errorhandler(413)
    def oversized(_): return answer(413)
    register_test_intake(app, InvoiceInbox(factory), scope=ACCOUNT,
                         signing_secret=secret, enabled=enabled, path=HOOK)
    return app


class Worker:
    def __init__(self, factory, service, *, clock=time.time):
        self.db, self.service, self.clock = factory, service, clock

    def seed(self):
        con = self.db()
        try:
            # Only retrieve/bind existing Checkouts. Never call Checkout creation.
            rows = con.execute('''SELECT i.business_id FROM initial_checkout_intents i
                LEFT JOIN initial_subscription_grants g ON g.business_id=i.business_id
                LEFT JOIN sandbox_billing_jobs j ON j.account_scope=i.account_scope AND j.kind='binding' AND j.job_key=i.business_id
                WHERE j.job_key IS NULL AND i.account_scope=? AND i.checkout_id IS NOT NULL
                AND i.status<>'review' AND g.business_id IS NULL LIMIT 100''', (ACCOUNT,)).fetchall()
            jobs = [('binding', r['business_id']) for r in rows]
            rows = con.execute('''SELECT i.event_id FROM initial_subscription_inbox i
                LEFT JOIN initial_subscription_results r ON r.account_scope=i.account_scope AND r.event_id=i.event_id
                LEFT JOIN sandbox_billing_jobs j ON j.account_scope=i.account_scope AND j.kind='event' AND j.job_key=i.event_id
                WHERE j.job_key IS NULL AND i.account_scope=? AND i.event_type='invoice.paid'
                AND (r.status IS NULL OR r.status='pending') ORDER BY i.received_at LIMIT 100''', (ACCOUNT,)).fetchall()
            jobs += [('event', r['event_id']) for r in rows]
            for kind, key in jobs:
                con.execute('''INSERT INTO sandbox_billing_jobs(account_scope,kind,job_key)
                    VALUES(?,?,?) ON CONFLICT DO NOTHING''',(ACCOUNT,kind,key))
            con.commit()
        finally: con.close()

    def run_one(self):
        con = self.db()
        try:
            rows = con.execute('''SELECT * FROM sandbox_billing_jobs WHERE account_scope=?
                AND state='pending' AND next_at<=? ORDER BY next_at,kind,job_key LIMIT 50''',
                (ACCOUNT, int(self.clock()))).fetchall()
            con.commit()
            for row in rows:
                lock = int.from_bytes(hashlib.sha256((ACCOUNT+row['kind']+row['job_key']).encode()).digest()[:8], 'big', signed=True)
                if not con.execute('SELECT pg_try_advisory_lock(?) AS ok',(lock,)).fetchone()['ok']:
                    con.commit()
                    continue
                try:
                    # Recheck after lock; reserve a durable recovery delay BEFORE work.
                    current = con.execute('''SELECT * FROM sandbox_billing_jobs WHERE account_scope=? AND kind=? AND job_key=?''',
                                          (ACCOUNT,row['kind'],row['job_key'])).fetchone()
                    if current['state']!='pending' or current['next_at']>self.clock(): continue
                    attempts = current['attempts']+1
                    wait_delay = None
                    if attempts > MAX_ATTEMPTS:
                        state = 'review'
                    else:
                        con.execute('''UPDATE sandbox_billing_jobs SET attempts=?,next_at=?
                            WHERE account_scope=? AND kind=? AND job_key=?''',
                            (attempts,int(self.clock())+LEASE_SECONDS,ACCOUNT,row['kind'],row['job_key']))
                        con.commit()
                        try:
                            if row['kind']=='binding':
                                old = self.service.intent(row['job_key'])
                                if not old or old['account_scope']!=ACCOUNT or not old['checkout_id']:
                                    state = 'review'
                                elif old['status']=='review': state='review'
                                else:
                                    result = self.service._run_provider(row['job_key'],lambda:self.service.bind(row['job_key']))
                                    state = 'done' if result=='bound' else 'pending'
                            else:
                                terminal = con.execute('''SELECT status FROM initial_subscription_results WHERE account_scope=? AND event_id=?''',
                                                       (ACCOUNT,row['job_key'])).fetchone()
                                con.commit()
                                state = terminal['status'] if terminal and terminal['status'] in ('done','review') else self.service.worker.process(ACCOUNT,row['job_key'])
                                # A paid receipt must not wait for the unrelated
                                # five-minute unpaid-Checkout polling schedule.
                                if state=='pending' and hasattr(self.service,'pending_business_for_invoice'):
                                    business=self.service.pending_business_for_invoice(row['job_key'])
                                    if business:
                                        binding_lock=int.from_bytes(hashlib.sha256((ACCOUNT+'binding'+business).encode()).digest()[:8],'big',signed=True)
                                        if not con.execute('SELECT pg_try_advisory_lock(?) AS ok',(binding_lock,)).fetchone()['ok']:
                                            attempts,wait_delay=max(0,attempts-1),1
                                        else:
                                            try:
                                                bound=self.service._run_provider(business,lambda:self.service.bind(business))
                                                if bound=='bound':
                                                    con.execute("UPDATE sandbox_billing_jobs SET state='done',next_at=0,attempts=attempts+1 WHERE account_scope=? AND kind='binding' AND job_key=? AND state='pending'",(ACCOUNT,business))
                                                    state=self.service.worker.process(ACCOUNT,row['job_key'])
                                            finally:
                                                con.execute('SELECT pg_advisory_unlock(?)',(binding_lock,));con.commit()
                        except PaymentPending:
                            # A confirmed unpaid/action-required state is not an API failure.
                            attempts, state, wait_delay = 0, 'pending', (5 if row['kind']=='event' else 300)
                        except ReviewRequired:
                            state = 'review'
                        except Exception:
                            # Provider/application errors are already classified durably
                            # by the reused service. Infrastructure failures remain pending.
                            state = 'pending'
                        if state not in ('done','review'): state='pending'
                        if state=='pending' and attempts>=MAX_ATTEMPTS: state='review'
                    con.execute('''UPDATE sandbox_billing_jobs SET state=?,next_at=?,attempts=?
                        WHERE account_scope=? AND kind=? AND job_key=?''',
                        (state,int(self.clock())+(wait_delay if wait_delay is not None else min(300,2**min(attempts,9))),attempts,ACCOUNT,row['kind'],row['job_key']))
                    con.commit()
                    log.info('sandbox_billing_job_%s',state)
                    return state
                finally:
                    con.rollback()
                    con.execute('SELECT pg_advisory_unlock(?)',(lock,))
                    con.commit()
            return 'idle'
        finally: con.close()

    def run(self, stop):
        try:
            while not stop.is_set():
                try:
                    self.seed()
                    self.run_one()
                    heartbeat(self.db,'running',self.clock)
                except Exception:
                    log.warning('sandbox_billing_worker_unavailable')
                    try: heartbeat(self.db,'unavailable',self.clock)
                    except Exception: pass
                stop.wait(2)
        finally:
            try: heartbeat(self.db,'stopped',self.clock)
            except Exception: pass


def create_app():
    cfg = configuration()
    db = database_factory(cfg)
    # Receiver has no API key; endpoint-specific secret only.
    return receiver(db, lambda: os.environ['AERIQUOTE_STRIPE_SANDBOX_WEBHOOK_SECRET'])


def service(factory, cfg):
    import stripe
    from stripe_initial_provider import StripeInitialProvider, StripeSdkTransport
    key = os.environ['AERIQUOTE_STRIPE_SANDBOX_SECRET_KEY']
    transport = StripeSdkTransport(key, http_client=stripe.RequestsClient(timeout=10),
                                   allow_network=True, allow_writes=False)
    if transport.request('get','/v1/account')['id'] != ACCOUNT:
        raise ConfigurationError('Sandbox account mismatch')
    def lookup(checkout):
        con = factory()
        try:
            row = con.execute('SELECT * FROM initial_checkout_intents WHERE checkout_id=? AND account_scope=?',(checkout,ACCOUNT)).fetchone()
            return dict(row) if row else None
        finally: con.close()
    provider = StripeInitialProvider(transport,account_scope=ACCOUNT,catalog=cfg['catalog'],
        intent_lookup=lookup,creation_guard=None,
        success_url='https://example.invalid/unused',cancel_url='https://example.invalid/unused')
    return ApplicationService(factory,provider,cfg['catalog'],ACCOUNT,time.time)


def main():
    import sys
    cfg = configuration()
    db = database_factory(cfg)
    if sys.argv[1:] == ['migrate']:
        initialize(db)
    elif sys.argv[1:] == ['status']:
        print(json.dumps(diagnostics(db),sort_keys=True))
    elif sys.argv[1:] == ['worker']:
        stop = threading.Event()
        signal.signal(signal.SIGTERM,lambda *_:stop.set())
        signal.signal(signal.SIGINT,lambda *_:stop.set())
        Worker(db,service(db,cfg)).run(stop)
    else: raise ConfigurationError('Explicit service command required')


if __name__=='__main__':
    try: main()
    except Exception:
        log.error('sandbox_billing_startup_unavailable')
        raise SystemExit(1) from None
