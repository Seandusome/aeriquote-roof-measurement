"""Opt-in, session-limited receiver for ONE existing sandbox event.

Never imported by the customer application. No Checkout, subscription, payment,
forwarding or destination-management operations. Explicit setup owns the journal
schema; incoming requests never initialize schemas or grant allowances.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import re
import stat
import time
import uuid
from flask import Flask, jsonify, request
from subscription_webhook_inbox import Inbox, MAX_BODY, register_test_intake

SANDBOX_ACCOUNT = 'acct_1UfQQbBKglCn6T4r'
HOOK = '/stripe/initial-subscription'
EVENT_TYPES = ('invoice.paid',)
MAX_LEASE = 3600


@dataclass(frozen=True)
class Lease:
    account: str
    endpoint: str
    event: str
    invoice: str
    started: int
    expires: int

    def __post_init__(self):
        if (self.account != SANDBOX_ACCOUNT
                or not re.fullmatch(r'we_[A-Za-z0-9_]{1,180}', self.endpoint)
                or not re.fullmatch(r'evt_[A-Za-z0-9_]{1,180}', self.event)
                or not re.fullmatch(r'in_[A-Za-z0-9_]{1,180}', self.invoice)
                or type(self.started) is not int or type(self.expires) is not int
                or not 0 < self.expires-self.started <= MAX_LEASE):
            raise ValueError('Invalid isolated receiver lease')

    def current(self, now):
        return self.started <= now < self.expires


def private_signing_secret(path):
    """Read a task-owned 0600 file inside a task-owned 0700 directory.

    Store the Stripe-generated endpoint secret here after approved creation;
    never reuse the CLI listener secret. Missing/insecure state fails closed.
    """
    path = Path(path)
    parent, file = path.parent.lstat(), path.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or not stat.S_ISREG(file.st_mode)
            or parent.st_uid != os.geteuid() or file.st_uid != os.geteuid()
            or stat.S_IMODE(parent.st_mode) != 0o700
            or stat.S_IMODE(file.st_mode) != 0o600):
        raise ValueError('Signing-secret storage unavailable')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        raw = os.read(fd, 513)
    finally:
        os.close(fd)
    value = raw.decode('ascii')
    if not re.fullmatch(r'whsec_[A-Za-z0-9]{12,200}', value):
        raise ValueError('Signing-secret storage unavailable')
    return value


def initialize_journal(con):
    """Explicit isolated PostgreSQL setup; not called by receiver requests."""
    if not con.postgres:
        raise ValueError('Isolated PostgreSQL required')
    con.execute('''CREATE TABLE IF NOT EXISTS qa_registered_delivery_journal (
        attempt_id TEXT PRIMARY KEY, endpoint_id TEXT NOT NULL,
        account_scope TEXT NOT NULL, event_id TEXT NOT NULL,
        received_at BIGINT NOT NULL)''')
    con.commit()


class AuditedInbox:
    def __init__(self, factory, lease, clock):
        self.factory, self.lease, self.clock = factory, lease, clock
        self.inbox = Inbox(factory)

    def record(self, receipt):
        lease = self.lease
        if (receipt.scope != lease.account or receipt.event_id != lease.event
                or receipt.object_id != lease.invoice
                or receipt.event_type not in EVENT_TYPES):
            return  # Authenticated unrelated sandbox events are not retained.
        self.inbox.record(receipt)  # Existing durable event-id deduplication.
        con = self.factory()
        try:
            con.execute('''INSERT INTO qa_registered_delivery_journal
                (attempt_id,endpoint_id,account_scope,event_id,received_at)
                VALUES(?,?,?,?,?)''',
                (str(uuid.uuid4()), lease.endpoint, lease.account,
                 receipt.event_id, int(self.clock())))
            con.commit()  # No HTTP200 until receipt AND journal are durable.
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()


def create_receiver(factory, lease, signing_secret, *, ready=lambda: False,
                    clock=time.time):
    app = Flask('isolated_registered_receiver', static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=MAX_BODY)

    def answer(code):
        out = jsonify(received=code == 200)
        out.status_code = code
        out.headers['Cache-Control'] = 'no-store'
        return out

    @app.before_request
    def boundary():
        if request.path == '/healthz' and request.method == 'GET':
            return None
        if request.path != HOOK or request.method != 'POST':
            return answer(404)
        if not lease.current(clock()):
            return answer(503)

    @app.get('/healthz')
    def health():
        try:
            secret = signing_secret()
            ok = (lease.current(clock()) and isinstance(secret, str)
                  and secret.startswith('whsec_') and ready() is True)
        except Exception:
            ok = False
        return answer(200 if ok else 503)

    @app.errorhandler(413)
    def oversized(_):
        return answer(413)

    register_test_intake(app, AuditedInbox(factory, lease, clock),
                         scope=lease.account, signing_secret=signing_secret,
                         enabled=True, path=HOOK)
    return app


def process_existing_event(factory, reconciler, lease, *, clock=time.time):
    """Supervised worker tick; all durable state remains in PostgreSQL.

    Only this lease's existing event is eligible. Never calls Checkout recovery.
    A replacement process resumes the same receipt/result; terminal done/review
    never invoke provider retrieval or the allowance transaction again.
    """
    if not lease.current(clock()):
        return 'expired'
    con = factory()
    try:
        receipt = con.execute('''SELECT event_id FROM initial_subscription_inbox
            WHERE account_scope=? AND event_id=?''',
            (lease.account, lease.event)).fetchone()
        result = con.execute('''SELECT status FROM initial_subscription_results
            WHERE account_scope=? AND event_id=?''',
            (lease.account, lease.event)).fetchone()
    finally:
        con.close()
    if result and result['status'] in ('done', 'review'):
        return result['status']
    if not receipt:
        return 'waiting'
    return reconciler.process(lease.account, lease.event)
