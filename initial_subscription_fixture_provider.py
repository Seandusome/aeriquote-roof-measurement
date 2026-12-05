"""Clearly fictional persisted provider; no network, Stripe SDK calls or payment."""
import json,hashlib
class FixtureProvider:
    fixture_only=True
    def __init__(self,db):self.db=db
    @staticmethod
    def initialize(con):
        con.execute('CREATE TABLE IF NOT EXISTS fixture_provider_records(intent_id TEXT PRIMARY KEY,checkout_id TEXT UNIQUE NOT NULL,payload TEXT NOT NULL)')
        con.execute('CREATE TABLE IF NOT EXISTS fixture_provider_control(id INTEGER PRIMARY KEY,unavailable INTEGER NOT NULL,lost_create_ack INTEGER NOT NULL)')
        con.execute('INSERT INTO fixture_provider_control VALUES(1,0,0) ON CONFLICT(id) DO NOTHING')
    def _control(self):
        c=self.db()
        try:return dict(c.execute('SELECT * FROM fixture_provider_control WHERE id=1').fetchone())
        finally:c.close()
    def create_checkout(self,intent,*,idempotency_key):
        if self._control()['unavailable']:raise TimeoutError('Fictional provider unavailable')
        assert idempotency_key==intent['intent_id']
        key=hashlib.sha256(idempotency_key.encode()).hexdigest()[:24]
        checkout=dict(object='checkout.session',id='cs_fixture_'+key,livemode=False,account_scope=intent['account_scope'],customer=intent['customer_id'],client_reference_id=intent['intent_id'],mode='subscription',price=intent['price_id'],currency='usd',amount_total=intent['approved_total'],status='open',payment_status='unpaid',subscription=None,invoice=None)
        c=self.db()
        try:
            c.execute('INSERT INTO fixture_provider_records VALUES(?,?,?) ON CONFLICT(intent_id) DO NOTHING',(intent['intent_id'],checkout['id'],json.dumps({'checkout':checkout})));c.commit()
            if self._control()['lost_create_ack']:
                c.execute('UPDATE fixture_provider_control SET lost_create_ack=0 WHERE id=1');c.commit();raise TimeoutError('Fictional lost create acknowledgement')
        finally:c.close()
        return self.retrieve_checkout(checkout['id'])
    def retrieve_canonical(self,checkout):
        if self._control()['unavailable']:raise TimeoutError('Fictional provider unavailable')
        c=self.db()
        try:
            row=c.execute('SELECT payload FROM fixture_provider_records WHERE checkout_id=?',(checkout,)).fetchone()
            if not row:raise ValueError('Fictional checkout not found')
            return json.loads(row['payload'])
        finally:c.close()
    def retrieve_checkout(self,checkout):return self.retrieve_canonical(checkout)['checkout']
