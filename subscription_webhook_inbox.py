"""Isolated, test-mode snapshot-event intake. Not registered by AeriQuote.

Receipts are reconciliation hints, never proof of payment or grant authority.
No Stripe API calls, entitlement changes, collection, or upgrade operations.
The signing secret/account binding must be independently verified before wiring.
"""
from dataclasses import dataclass
import hashlib
import json
import re
import time

from flask import jsonify, request

SNAPSHOT_VERSION = "2026-11-18.endive"
MAX_BODY = 1024 * 1024
EVENT_OBJECTS = {
    "checkout.session.completed": "checkout.session",
    "checkout.session.async_payment_succeeded": "checkout.session",
    "checkout.session.async_payment_failed": "checkout.session",
    "checkout.session.expired": "checkout.session",
    "invoice.paid": "invoice",
    "invoice.payment_failed": "invoice",
    "invoice.payment_action_required": "invoice",
    "customer.subscription.created": "subscription",
    "customer.subscription.updated": "subscription",
    "customer.subscription.deleted": "subscription",
    "charge.refunded": "charge",
    "charge.dispute.created": "dispute",
    "radar.early_fraud_warning.created": "radar.early_fraud_warning",
}


class ReceiptConflict(Exception):
    """An authenticated event ID was reused for another object/type/time."""


@dataclass(frozen=True)
class Receipt:
    scope: str
    event_id: str
    event_type: str
    object_id: str
    created_at: int

    @property
    def fingerprint(self):
        # Delivery-specific fields (for example pending_webhooks) can change.
        # We reconcile the object later; no snapshot payment fields are trusted.
        stable = [self.scope, self.event_id, self.event_type,
                  self.object_id, self.created_at]
        return hashlib.sha256(json.dumps(stable, separators=(",", ":")).encode()).hexdigest()


class Inbox:
    """Connection factory uses the app's qmark SQL interface; caller owns setup.

    Tests cover fictional SQLite and PostgreSQL with a minimal injected adapter.
    Full-app wiring remains unverified. No database URL is imported.
    """
    def __init__(self, connection_factory):
        self.connection_factory = connection_factory

    def initialize(self):
        con = self.connection_factory()
        try:
            con.execute("""CREATE TABLE IF NOT EXISTS initial_subscription_inbox (
                account_scope TEXT NOT NULL, event_id TEXT NOT NULL,
                event_type TEXT NOT NULL, object_id TEXT NOT NULL,
                created_at BIGINT NOT NULL, received_at BIGINT NOT NULL,
                fingerprint TEXT NOT NULL,
                PRIMARY KEY(account_scope, event_id))""")
            con.commit()
        finally:
            con.close()

    def record(self, receipt):
        con = self.connection_factory()
        try:
            con.execute("BEGIN")
            con.execute("""INSERT INTO initial_subscription_inbox
                (account_scope,event_id,event_type,object_id,created_at,received_at,fingerprint)
                VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(account_scope,event_id) DO NOTHING""",
                (receipt.scope, receipt.event_id, receipt.event_type, receipt.object_id,
                 receipt.created_at, int(time.time()), receipt.fingerprint))
            row = con.execute("""SELECT fingerprint FROM initial_subscription_inbox
                WHERE account_scope=? AND event_id=?""",
                (receipt.scope, receipt.event_id)).fetchone()
            if not row or row["fingerprint"] != receipt.fingerprint:
                raise ReceiptConflict()
            con.commit()  # Only this success allows an HTTP acknowledgement.
        except Exception:
            try:
                con.rollback()
            finally:
                raise
        finally:
            con.close()


def receipt_from_event(event, scope):
    if not isinstance(event, dict) or event.get("object") != "event":
        raise ValueError()
    if event.get("livemode") is not False:
        raise ValueError()  # Live events cannot enter this isolated implementation.
    if event.get("account") not in (None, scope):
        raise ValueError()
    if event.get("api_version") != SNAPSHOT_VERSION:
        raise ValueError()  # Thin/other-version events need a separate contract.
    event_id, kind = event.get("id"), event.get("type")
    if not isinstance(event_id, str) or not re.fullmatch(r"evt_[A-Za-z0-9_]{1,180}", event_id):
        raise ValueError()
    if kind not in EVENT_OBJECTS:
        return None  # Authenticated unrelated events are ignored, not retried.
    created = event.get("created")
    if type(created) is not int or created <= 0:
        raise ValueError()
    obj = (event.get("data") or {}).get("object")
    if not isinstance(obj, dict) or obj.get("object") != EVENT_OBJECTS[kind]:
        raise ValueError()
    object_id = obj.get("id")
    if not isinstance(object_id, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,200}", object_id):
        raise ValueError()
    if "livemode" in obj and obj["livemode"] is not False:
        raise ValueError()
    return Receipt(scope, event_id, kind, object_id, created)


def register_test_intake(app, inbox, *, scope, signing_secret=None,
                         enabled=False, path="/qa/initial-subscription/webhook"):
    """Opt-in route for a standalone QA app; disabled and keyless by default.

    A valid signature authenticates delivery, not successful payment. All accepted
    events require future canonical reconciliation and invoice/period deduplication.
    This function is deliberately never called by app.py.
    """
    def response(code):
        out = jsonify(received=code == 200)
        out.status_code = code
        out.headers["Cache-Control"] = "no-store"
        return out

    @app.post(path, endpoint="initial_subscription_test_intake")
    def receive():
        if (enabled is not True or not isinstance(scope, str)
                or not re.fullmatch(r"acct_[A-Za-z0-9_]{1,180}", scope)):
            return response(503)
        try:
            secret = signing_secret() if signing_secret else None
            if not isinstance(secret, str) or not secret.startswith("whsec_"):
                return response(503)
        except Exception:
            return response(503)
        if request.content_length is not None and request.content_length > MAX_BODY:
            return response(413)
        # Bound reads even when Content-Length is absent; preserve exact raw bytes.
        body = request.stream.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            return response(413)
        try:
            from stripe import Webhook
        except ImportError:
            return response(503)
        try:
            # Official SDK handles timestamp tolerance, multiple v1 signatures,
            # constant-time comparison and unknown signature/debug header entries.
            Webhook.construct_event(body, request.headers.get("Stripe-Signature", ""),
                                    secret, tolerance=300)
            receipt = receipt_from_event(json.loads(body), scope)
        except Exception:
            return response(400)
        if receipt is None:
            return response(200)
        try:
            inbox.record(receipt)
        except ReceiptConflict:
            return response(409)
        except Exception:
            # No exception text, credentials, payloads or customer contents logged.
            app.logger.warning("initial_subscription_intake_storage_unavailable")
            return response(503)
        return response(200)
