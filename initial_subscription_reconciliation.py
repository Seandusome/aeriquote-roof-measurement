"""Isolated initial-subscription reconciliation. Never registered by app.py.

The injected provider must retrieve canonical objects server-side under the bound
account; webhook snapshots, browser returns and dictionaries are not this API.
Actual Stripe reader and Checkout binding remain unimplemented/unverified.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from account_credits import SUBSCRIPTION_LIMITS, lock_account, settings, subscription_period
import allowance_writer_guard

PRICE_CENTS = {'basic': 2900, 'pro': 5900, 'business': 9900}


class PaymentPending(Exception):
    pass


class ReviewRequired(ValueError):
    pass


@dataclass(frozen=True)
class PaidFacts:
    account: str
    customer: str
    checkout: str
    subscription: str
    invoice: str
    price: str
    currency: str
    unit_amount: int
    amount_paid: int
    amount_remaining: int
    period_start: int
    period_end: int
    anchor: int
    invoice_status: str
    subscription_status: str
    payment_status: str
    billing_reason: str
    livemode: bool
    quantity: int = 1
    adjustments: int = 0
    reversed: bool = False


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def initialize(con):
    """Explicit QA schema preparation only; worker never initializes schemas."""
    con.execute('''CREATE TABLE IF NOT EXISTS initial_subscription_bindings (
        business_id TEXT PRIMARY KEY, account_scope TEXT NOT NULL,
        customer_id TEXT NOT NULL, checkout_id TEXT NOT NULL,
        subscription_id TEXT NOT NULL, invoice_id TEXT NOT NULL,
        price_id TEXT NOT NULL, plan_code TEXT NOT NULL,
        approved_total BIGINT NOT NULL,
        UNIQUE(account_scope,subscription_id), UNIQUE(account_scope,checkout_id))''')
    con.execute('''CREATE TABLE IF NOT EXISTS initial_subscription_results (
        account_scope TEXT NOT NULL, event_id TEXT NOT NULL,
        status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(account_scope,event_id))''')
    con.execute('''CREATE TABLE IF NOT EXISTS initial_subscription_grants (
        business_id TEXT PRIMARY KEY, account_scope TEXT NOT NULL,
        invoice_id TEXT NOT NULL, subscription_id TEXT NOT NULL,
        price_id TEXT NOT NULL, period_start BIGINT NOT NULL,
        period_end BIGINT NOT NULL, allowance INTEGER NOT NULL,
        UNIQUE(account_scope,invoice_id),
        UNIQUE(account_scope,subscription_id,period_start,period_end))''')


class Reconciler:
    def __init__(self, connection_factory, provider, price_catalog, *, clock):
        # No provider default and no accepting caller-supplied success/facts flag.
        self.factory, self.provider = connection_factory, provider
        self.catalog = dict(price_catalog)
        self.clock = clock

    def _validate(self, binding, receipt, f):
        if type(f) is not PaidFacts:
            raise ReviewRequired('Canonical provider facts required')
        b = binding
        for field, column in [('account','account_scope'),('customer','customer_id'),
                              ('checkout','checkout_id'),('subscription','subscription_id'),
                              ('invoice','invoice_id'),('price','price_id')]:
            if getattr(f,field) != b[column] or not isinstance(getattr(f,field),str) or not getattr(f,field):
                raise ReviewRequired('Binding mismatch')
        plan = b['plan_code']
        if plan not in SUBSCRIPTION_LIMITS or self.catalog.get(plan) != f.price:
            raise ReviewRequired('Unknown server-owned USD price')
        if (f.currency != 'usd' or type(f.unit_amount) is not int
                or f.unit_amount != PRICE_CENTS[plan]
                or type(f.amount_paid) is not int or f.amount_paid != b['approved_total']
                or f.amount_paid != f.unit_amount or type(f.amount_remaining) is not int
                or f.amount_remaining != 0 or type(f.quantity) is not int or f.quantity != 1
                or type(f.adjustments) is not int or f.adjustments != 0):
            raise ReviewRequired('Unapproved amount or adjustment policy')
        if f.payment_status in ('pending','failed','requires_action') or f.invoice_status in ('open','draft') or f.subscription_status == 'incomplete':
            raise PaymentPending()
        if (f.livemode is not False or f.reversed is not False
                or f.invoice_status != 'paid' or f.payment_status != 'succeeded'
                or f.subscription_status != 'active' or f.billing_reason != 'subscription_create'):
            raise ReviewRequired('Successful initial payment not established')
        if (any(type(t) is not int for t in [f.period_start,f.period_end,f.anchor])
                or not 0 < f.period_start <= self.clock() < f.period_end
                or f.anchor != f.period_start):
            raise ReviewRequired('Initial provider period requires reconciliation')
        if subscription_period(iso(f.anchor),datetime.fromtimestamp(f.period_start,timezone.utc))[1] != iso(f.period_end):
            raise ReviewRequired('Provider period incompatible with existing monthly accounting')
        kinds = {'invoice':f.invoice,'subscription':f.subscription,'checkout.session':f.checkout}
        kind = receipt['event_type']
        object_kind = ('invoice' if kind.startswith('invoice.') else
                       'subscription' if kind.startswith('customer.subscription.') else
                       'checkout.session' if kind.startswith('checkout.session.') else None)
        if not object_kind or receipt['object_id'] != kinds[object_kind]:
            raise ReviewRequired('Receipt is not bound to the canonical initial payment')

    def _pending(self, scope, event, status):
        con = self.factory()
        try:
            con.execute('''INSERT INTO initial_subscription_results
                (account_scope,event_id,status,attempts) VALUES(?,?,?,1)
                ON CONFLICT(account_scope,event_id) DO UPDATE SET
                status=CASE WHEN initial_subscription_results.status='done' THEN 'done' ELSE excluded.status END,
                attempts=initial_subscription_results.attempts+1''',(scope,event,status))
            con.commit()
        finally:
            con.close()

    def process(self, scope, event):
        con = self.factory()
        try:
            receipt = con.execute('SELECT * FROM initial_subscription_inbox WHERE account_scope=? AND event_id=?', (scope,event)).fetchone()
            if not receipt:
                raise ReviewRequired('Authenticated inbox receipt required')
            binding = con.execute('''SELECT * FROM initial_subscription_bindings
                WHERE account_scope=? AND (invoice_id=? OR subscription_id=? OR checkout_id=?)''',
                (scope,receipt['object_id'],receipt['object_id'],receipt['object_id'])).fetchone()
            if not binding:
                self._pending(scope,event,'pending')
                return 'pending'
            binding, receipt = dict(binding), dict(receipt)
        finally:
            con.close()
        try:
            # Provider retrieval precedes locks. All validated identity fields are
            # checked again against locked server binding before application.
            facts = self.provider.retrieve_initial_payment(binding, receipt)
            self._validate(binding, receipt, facts)
        except ReviewRequired:
            self._pending(scope,event,'review')
            return 'review'
        except Exception:
            self._pending(scope,event,'pending')
            return 'pending'
        con = self.factory()
        try:
            con.execute('BEGIN')
            receipt_locked = con.execute('''SELECT * FROM initial_subscription_inbox
                WHERE account_scope=? AND event_id=? FOR UPDATE''',(scope,event)).fetchone()
            owner = lock_account(con,binding['business_id'])
            current = con.execute('SELECT * FROM initial_subscription_bindings WHERE business_id=? FOR UPDATE', (binding['business_id'],)).fetchone()
            if not owner or not current or dict(current) != binding or dict(receipt_locked) != receipt:
                raise ReviewRequired('Mapping changed')
            self._validate(binding, receipt, facts)
            existing = con.execute('SELECT * FROM initial_subscription_grants WHERE business_id=?',(binding['business_id'],)).fetchone()
            if existing:
                if any(existing[k] != v for k,v in [('account_scope',scope),('invoice_id',facts.invoice),('subscription_id',facts.subscription),('price_id',facts.price),('period_start',facts.period_start),('period_end',facts.period_end)]):
                    raise ReviewRequired('Existing paid grant cannot be overwritten')
            else:
                allowance_writer_guard.assert_writable(con)
                if settings(con,binding['business_id'])['complimentary'] or owner['plan_code'] not in ('trial','free') or owner['status'] != 'active':
                    raise ReviewRequired('Complimentary, disabled or legacy paid account protected')
                if con.execute('SELECT dealer_id FROM account_billing_periods WHERE dealer_id=?',(binding['business_id'],)).fetchone():
                    raise ReviewRequired('Existing billing basis must not be replaced')
                if con.execute('SELECT dealer_id FROM account_subscription_usage WHERE dealer_id=?',(binding['business_id'],)).fetchone():
                    raise ReviewRequired('Existing paid usage must not be reset')
                allowance = SUBSCRIPTION_LIMITS[binding['plan_code']]
                con.execute('''INSERT INTO initial_subscription_grants
                    (business_id,account_scope,invoice_id,subscription_id,price_id,period_start,period_end,allowance)
                    VALUES(?,?,?,?,?,?,?,?)''',(binding['business_id'],scope,facts.invoice,facts.subscription,facts.price,facts.period_start,facts.period_end,allowance))
                con.execute('''INSERT INTO account_billing_periods(dealer_id,anchor_at,seed_period,basis)
                    VALUES(?,?,?,'stripe_verified_initial')''',(binding['business_id'],iso(facts.anchor),iso(facts.period_start)))
                con.execute('''INSERT INTO account_subscription_usage(dealer_id,period_start,lookups,estimates)
                    VALUES(?,?,0,0)''',(binding['business_id'],iso(facts.period_start)))
                con.execute('UPDATE dealers SET plan_code=?,lookup_limit=?,estimate_limit=? WHERE id=?',(binding['plan_code'],allowance,allowance,binding['business_id']))
            con.execute('''INSERT INTO initial_subscription_results(account_scope,event_id,status,attempts)
                VALUES(?,?,'done',1) ON CONFLICT(account_scope,event_id) DO UPDATE SET
                status='done',attempts=initial_subscription_results.attempts+1''',(scope,event))
            con.commit()
            return 'done'
        except ReviewRequired:
            con.rollback()
            self._pending(scope,event,'review')
            return 'review'
        except Exception:
            con.rollback()
            self._pending(scope,event,'pending')
            return 'pending'
        finally:
            con.close()

    def recover(self, limit=50):
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError('Bounded batch required')
        con = self.factory()
        try:
            rows = con.execute('''SELECT i.account_scope,i.event_id FROM initial_subscription_inbox i
                LEFT JOIN initial_subscription_results r ON r.account_scope=i.account_scope AND r.event_id=i.event_id
                WHERE r.status IS NULL OR r.status='pending' ORDER BY COALESCE(r.attempts,0),i.received_at,i.event_id LIMIT ?''',(limit,)).fetchall()
        finally:
            con.close()
        return [self.process(row['account_scope'],row['event_id']) for row in rows]
