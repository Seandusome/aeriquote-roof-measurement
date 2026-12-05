"""Actual loopback HTTP + official SDK signatures + fictional SQLite only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid

from flask import Flask
from werkzeug.serving import make_server, WSGIRequestHandler

from subscription_webhook_inbox import Inbox, MAX_BODY, SNAPSHOT_VERSION, register_test_intake

SECRET = "whsec_FICTIONAL_LOCAL_SIGNATURE_ONLY"
PATH = "/qa/initial-subscription/webhook"


class Quiet(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class TrackedConnection(sqlite3.Connection):
    closed_for_test = False

    def close(self):
        self.closed_for_test = True
        super().close()


class IntakeTests(unittest.TestCase):
    def setUp(self):
        root = Path(os.environ["AERIQUOTE_INBOX_QA_DIR"])
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / (self.id().split(".")[-1] + "-" + uuid.uuid4().hex + ".db")
        self.connections = []
        self.commit_unknown = False
        self.read_only = False
        self.factory_calls = 0

        def factory():
            self.factory_calls += 1
            if self.read_only:
                con = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True,
                                      factory=TrackedConnection, isolation_level=None)
            else:
                con = sqlite3.connect(self.path, factory=TrackedConnection,
                                      isolation_level=None, timeout=2)
            con.row_factory = sqlite3.Row
            self.connections.append(con)
            if self.commit_unknown:
                self.commit_unknown = False

                class LostAck:
                    def execute(_, *args, **kwargs):
                        return con.execute(*args, **kwargs)

                    def commit(_):
                        con.commit()
                        raise RuntimeError("PRIVATE_SENTINEL_MUST_NOT_LEAK")

                    def rollback(_):
                        con.rollback()

                    def close(_):
                        con.close()

                return LostAck()
            return con

        self.factory = factory
        self.inbox = Inbox(factory)
        self.inbox.initialize()
        with closing(sqlite3.connect(self.path)) as con:
            con.execute("CREATE TABLE fictional_existing_state (payload TEXT)")
            con.execute("INSERT INTO fictional_existing_state VALUES (?)", (json.dumps({
                "plan": "trial", "used": 1, "extras": 17, "extras_spent": 5,
                "saved_estimate": {"roofingOptions": [{"total": 100}, {"total": 200}]},
            }, sort_keys=True),))
            con.commit()
        self.before = self.existing_state()
        self.start_server()

    def start_server(self):
        self.app = Flask(self.id())
        register_test_intake(self.app, self.inbox, scope="acct_fictional",
                             signing_secret=lambda: SECRET, enabled=True)
        self.server = make_server("127.0.0.1", 0, self.app, threaded=True,
                                  request_handler=Quiet)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.server.server_port) + PATH

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(all(c.closed_for_test for c in self.connections))
        self.assertEqual(self.existing_state(), self.before)
        # Fixtures remain available for recovery inspection; never deleted.

    def existing_state(self):
        with closing(sqlite3.connect(self.path)) as con:
            return con.execute("SELECT payload FROM fictional_existing_state").fetchone()[0]

    def count(self):
        with closing(sqlite3.connect(self.path)) as con:
            return con.execute("SELECT count(*) FROM initial_subscription_inbox").fetchone()[0]

    def event(self, **updates):
        value = {"id": "evt_fictional_1", "object": "event", "livemode": False,
                 "api_version": SNAPSHOT_VERSION, "created": int(time.time()),
                 "type": "invoice.paid", "pending_webhooks": 2,
                 "data": {"object": {"id": "in_fictional_1", "object": "invoice",
                                      "livemode": False, "paid": True,
                                      "customer_email": "fictional@example.invalid"}}}
        value.update(updates)
        return value

    def encode(self, value):
        return json.dumps(value, separators=(",", ":")).encode()

    def signature(self, body, *, secret=SECRET, timestamp=None):
        timestamp = int(time.time()) if timestamp is None else timestamp
        digest = hmac.new(secret.encode(), str(timestamp).encode() + b"." + body,
                          hashlib.sha256).hexdigest()
        return "t=" + str(timestamp) + ",v1=" + digest

    def post(self, value=None, *, body=None, signature=None):
        body = self.encode(self.event() if value is None else value) if body is None else body
        signature = self.signature(body) if signature is None else signature
        req = urllib.request.Request(self.url, data=body,
                                     headers={"Content-Type": "application/json",
                                              "Stripe-Signature": signature})
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                result = res.status, json.loads(res.read()), res.headers
        except urllib.error.HTTPError as res:
            with closing(res):
                result = res.code, json.loads(res.read()), res.headers
        self.assertEqual(result[2]["Cache-Control"], "no-store")
        return result[:2]

    def test_valid_signature_persists_metadata_only_without_provisioning(self):
        self.assertEqual(self.post(), (200, {"received": True}))
        self.assertEqual(self.count(), 1)
        with closing(sqlite3.connect(self.path)) as con:
            row = con.execute("SELECT * FROM initial_subscription_inbox").fetchone()
            self.assertNotIn("fictional@example.invalid", repr(row))
            self.assertNotIn(SECRET, repr(row))

    def test_forged_or_missing_signature_never_opens_store(self):
        calls = self.factory_calls
        for signature in ["", self.signature(self.encode(self.event()), secret="wrong")]:
            self.assertEqual(self.post(signature=signature), (400, {"received": False}))
        self.assertEqual(self.factory_calls, calls)
        self.assertEqual(self.count(), 0)

    def test_mutated_raw_body_rejected(self):
        body = self.encode(self.event())
        self.assertEqual(self.post(body=body + b" ", signature=self.signature(body))[0], 400)

    def test_expired_signature_rejected(self):
        body = self.encode(self.event())
        self.assertEqual(self.post(body=body, signature=self.signature(
            body, timestamp=int(time.time()) - 360))[0], 400)

    def test_multiple_v1_and_unsigned_debug_metadata_use_real_signature(self):
        body = self.encode(self.event())
        header = "secret=not-proof,payload=not-proof,v1=wrong," + self.signature(body)
        self.assertEqual(self.post(body=body, signature=header)[0], 200)

    def test_duplicates_survive_restart_and_changed_delivery_fields(self):
        event = self.event()
        self.assertEqual(self.post(event)[0], 200)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.inbox = Inbox(self.factory)
        self.start_server()  # New actual HTTP receiver, same durable database.
        event["pending_webhooks"] = 1
        self.assertEqual(self.post(event)[0], 200)
        self.assertEqual(self.count(), 1)

    def test_concurrent_duplicate_delivery_has_one_receipt(self):
        body = self.encode(self.event())
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.post(body=body)[0], range(6)))
        self.assertEqual(results, [200] * 6)
        self.assertEqual(self.count(), 1)

    def test_same_event_id_different_object_is_conflict(self):
        event = self.event()
        self.assertEqual(self.post(event)[0], 200)
        event["data"]["object"]["id"] = "in_different"
        self.assertEqual(self.post(event), (409, {"received": False}))
        self.assertEqual(self.count(), 1)

    def test_distinct_event_ids_for_same_invoice_do_not_mean_two_grants(self):
        event = self.event()
        self.assertEqual(self.post(event)[0], 200)
        event["id"] = "evt_fictional_2"
        self.assertEqual(self.post(event)[0], 200)
        self.assertEqual(self.count(), 2)  # Worker still needs invoice/period idempotency.

    def test_live_wrong_account_wrong_version_and_invalid_objects_rejected(self):
        for update in [{"livemode": True}, {"livemode": 0}, {"account": "acct_other"},
                       {"api_version": "unknown"}, {"data": {}}, {"created": True}]:
            self.assertEqual(self.post(self.event(**update))[0], 400)
        self.assertEqual(self.count(), 0)

    def test_unrelated_authenticated_event_is_ignored(self):
        self.assertEqual(self.post(self.event(type="customer.created"))[0], 200)
        self.assertEqual(self.count(), 0)

    def test_out_of_order_events_are_queued_without_applying_snapshot_state(self):
        newer = self.event()
        older = self.event(id="evt_older", created=newer["created"] - 60,
                           type="invoice.payment_failed")
        self.assertEqual(self.post(newer)[0], 200)
        self.assertEqual(self.post(older)[0], 200)
        self.assertEqual(self.count(), 2)

    def test_unpaid_checkout_then_async_success_are_hints_not_plan_authority(self):
        event = self.event(type="checkout.session.completed", data={"object": {
            "id": "cs_test_fictional", "object": "checkout.session",
            "livemode": False, "payment_status": "unpaid"}})
        self.assertEqual(self.post(event)[0], 200)
        event["id"] = "evt_async_success"
        event["type"] = "checkout.session.async_payment_succeeded"
        event["data"]["object"]["payment_status"] = "paid"
        self.assertEqual(self.post(event)[0], 200)
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.existing_state(), self.before)

    def test_precommit_storage_failure_503_then_retry(self):
        self.read_only = True
        self.assertEqual(self.post(), (503, {"received": False}))
        self.assertEqual(self.count(), 0)
        self.read_only = False
        self.assertEqual(self.post()[0], 200)
        self.assertEqual(self.count(), 1)

    def test_commit_then_lost_ack_retry_is_durable_and_deduplicated(self):
        event = self.event()
        self.commit_unknown = True
        result = self.post(event)
        self.assertEqual(result, (503, {"received": False}))
        self.assertNotIn("PRIVATE_SENTINEL", repr(result))
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.post(event)[0], 200)
        self.assertEqual(self.count(), 1)

    def test_malformed_and_oversize_payloads_fail_closed(self):
        self.assertEqual(self.post(body=b"not json")[0], 400)
        self.assertEqual(self.post(body=b"x" * (MAX_BODY + 1))[0], 413)
        self.assertEqual(self.count(), 0)

    def test_disabled_missing_secret_and_bad_config_never_open_database(self):
        for options in [{}, {"enabled": True}, {"enabled": "true"},
                        {"enabled": True, "scope": 123}]:
            app = Flask(str(options))
            calls = []
            register_test_intake(app, Inbox(lambda: calls.append("forbidden")),
                                 **dict({"scope": "acct_fictional"}, **options))
            response = app.test_client().post(PATH, data=self.encode(self.event()))
            self.assertEqual(response.status_code, 503)
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
