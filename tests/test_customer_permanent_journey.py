"""Fictional full-app HTTP + unchanged receiver/worker. SQLite mode simulates PG locks.
Set AQ_CUSTOMER_QA_PG_URL only for a NEW disposable local PG database, never source.
"""
import os,sys,tempfile,sqlite3,json,time,hashlib,hmac,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory(prefix='aq-customer-qa-')
os.environ['ESTIMATE_DB_PATH']=TMP.name+'/app.sqlite'
os.environ.pop('DATABASE_URL',None)
os.environ.pop('AERIQUOTE_SANDBOX_CUSTOMER_APP',None)
import app as customer
from initial_subscription_application import initialize,install,ApplicationService
from initial_subscription_reconciliation import initialize as grants_init
from initial_subscription_fixture_provider import FixtureProvider
from stripe_initial_provider import StripeCreationGuard,StripeInitialProvider,StripeSdkTransport,MOCK_KEY,AccessPaused,ReviewRequired
from sandbox_billing_service import ACCOUNT,receiver,Worker,initialize as jobs_init
from sandbox_customer_journey import CustomerSetup,managed_factory
from sandbox_customer_gateway import dispatch
from subscription_webhook_inbox import Inbox
from werkzeug.test import Client
from werkzeug.wrappers import Response
NOW=int(time.time());SCOPE=ACCOUNT;CAT={p:'price_fictional_'+p for p in ('basic','pro','business')}
SECRET='whsec_FICTIONAL_LOCAL_NOT_VALID'
class Connection:
    postgres=False
    def __init__(self):
        self.raw=sqlite3.connect(os.environ['ESTIMATE_DB_PATH']);self.raw.row_factory=sqlite3.Row
    def execute(self,s,p=()):
        s=s.replace(' FOR UPDATE','')
        if s.startswith('SELECT pg_try_advisory_lock'):return self.raw.execute('SELECT 1 AS ok')
        if s.startswith('SELECT pg_advisory_unlock'):return self.raw.execute('SELECT 1')
        if s.startswith('BEGIN') and self.raw.in_transaction:return self.raw.execute('SELECT 1')
        return self.raw.execute(s,p)
    def commit(self):self.raw.commit()
    def rollback(self):self.raw.rollback()
    def close(self):self.raw.close()
PG_URL=os.environ.get('AQ_CUSTOMER_QA_PG_URL')
class PGConnection:
    postgres=True
    def __init__(self,web=False):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        from psycopg.rows import dict_row
        options=conninfo_to_dict(PG_URL)
        assert options.get('host')=='127.0.0.1' and options.get('dbname')=='aq_customer_dec6', 'New local QA database only'
        if web:options['user']='aq_sandbox_customer_web'
        self.raw=psycopg.connect(**options,sslmode='require',row_factory=dict_row)
        self.raw.execute('SET search_path TO aq_sandbox_billing, pg_catalog');self.raw.commit()
    def execute(self,s,p=()):return self.raw.execute(s.replace('?', '%s'),p)
    def commit(self):self.raw.commit()
    def rollback(self):self.raw.rollback()
    def close(self):self.raw.close()
def db():return PGConnection() if PG_URL else Connection()
def webdb():return PGConnection(web=True) if PG_URL else Connection()
class FictionalProvider(FixtureProvider):
    def __init__(self,db):super().__init__(db);self.customers={};self.customer_posts=0;self.lose=False;self.bad_url=False
    def create_customer(self,business,*,idempotency_key):
        if idempotency_key not in self.customers:
            self.customer_posts+=1
            self.customers[idempotency_key]=dict(id='cus_fictional_'+hashlib.sha256(business.encode()).hexdigest()[:20],account_scope=SCOPE,business_id=business,livemode=False)
        if self.lose:self.lose=False;raise TimeoutError('Fictional lost ack')
        return self.customers[idempotency_key]
    def retrieve_checkout(self,checkout):
        c=super().retrieve_checkout(checkout)
        c['url']='https://evil.invalid/no' if self.bad_url else 'https://checkout.stripe.com/c/pay/FICTIONAL_NOT_VALID'
        return c
    def settle_fictionally(self,intent):
        # Recorded contract objects only. No SDK, network or actual payment.
        start=NOW-30
        from datetime import datetime,timezone
        from account_credits import subscription_period
        anchor=datetime.fromtimestamp(start,timezone.utc).isoformat();end=int(datetime.fromisoformat(subscription_period(anchor)[1]).timestamp())
        cid=intent['checkout_id'];cus=intent['customer_id'];price=intent['price_id'];amount=intent['approved_total'];sub='sub_fictional_'+intent['intent_id'];inv='in_fictional_'+intent['intent_id'];pi='pi_fictional_'+intent['intent_id'];ch='ch_fictional_'+intent['intent_id']
        c=self.retrieve_checkout(cid);c.update(status='complete',payment_status='paid',subscription=sub,invoice=inv)
        ls=lambda x:dict(object='list',has_more=False,data=x)
        payload=dict(fixture_contract='initial-canonical-v1',account_scope=SCOPE,checkout=c,
          subscription=dict(object='subscription',id=sub,customer=cus,livemode=False,pending_update=None,items=ls([dict(id='si_fictional',price=price,quantity=1)]),period_start=start,period_end=end,anchor=start,status='active'),
          invoice=dict(object='invoice',id=inv,customer=cus,subscription=sub,livemode=False,currency='usd',billing_reason='subscription_create',lines=ls([dict(id='il_fictional',price=price,subscription=sub,invoice=inv,currency='usd',quantity=1,proration=False,period=dict(start=start,end=end),amount=amount,taxes=[],discounts=[])]),payments=ls([dict(id='ip_fictional',invoice=inv,payment_intent=pi,currency='usd',amount_requested=amount,amount_paid=amount,status='paid')]),taxes=[],discounts=[],credits=0,subtotal=amount,total=amount,amount_due=amount,amount_paid=amount,amount_remaining=0,status='paid'),
          price=dict(object='price',id=price,livemode=False,currency='usd',unit_amount=amount,recurring=dict(interval='month',interval_count=1)),
          payment=dict(object='payment_intent',id=pi,customer=cus,livemode=False,currency='usd',amount=amount,amount_received=amount,status='succeeded',latest_charge=ch),
          charge=dict(object='charge',id=ch,livemode=False,payment_intent=pi,customer=cus,currency='usd',amount_captured=amount,amount=amount,captured=True,paid=True,refunded=False,amount_refunded=0,disputed=False))
        con=db();con.execute('UPDATE fixture_provider_records SET payload=? WHERE checkout_id=?',(json.dumps(payload),cid));con.commit();con.close();return inv

class Journey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if PG_URL:
            customer.DATABASE_URL=PG_URL
            con=db();con.execute('CREATE SCHEMA IF NOT EXISTS aq_sandbox_billing');con.commit()
            customer._initialize_estimate_schema(con);con.commit();con.close()
        con=db();initialize(con);grants_init(con);FixtureProvider.initialize(con);StripeCreationGuard.initialize(con);con.commit();con.close();Inbox(db).initialize();jobs_init(db)
        if PG_URL:
            con=db();con.execute('CREATE ROLE aq_sandbox_customer_web LOGIN');con.execute((Path(__file__).resolve().parents[1]/'docs/customer_web_role_grants.sql').read_text());con.commit();con.close()
        customer._MANAGED_CUSTOMER_DB=webdb
        customer.app.config.update(TESTING=True,SECRET_KEY='fictional-isolated-session')
        cls.provider=FictionalProvider(db)
        cls.service=install(customer.app,webdb,lambda:customer.session.get('dealer_id') if customer.is_dealer_owner() else None,cls.provider,CAT,SCOPE,SECRET,lambda:NOW,customer_setup=CustomerSetup(webdb,cls.provider,SCOPE),checkout_handoff=True,register_hook=False)
        cls.worker_service=ApplicationService(db,cls.provider,CAT,SCOPE,lambda:NOW)
        cls.client=lambda _:Client(dispatch(customer.app,receiver(db,lambda:SECRET)),Response)
    def signup(self):
        c=self.client();email='fictional-'+os.urandom(6).hex()+'@example.invalid'
        r=c.post('/api/public/signup',json=dict(name='Fictional Owner',company='Fictional Roof QA',email=email,password='FICTIONAL-LOCAL-ONLY'))
        self.assertEqual(r.status_code,200,r.text)
        profile=c.get('/api/account/profile');self.assertEqual(profile.status_code,200,profile.text);did=profile.json['id'];return c,did
    def checkout(self,c,plan='basic'):
        token=c.get('/api/subscriptions/initial').json['csrf']
        return c.post('/api/subscriptions/initial',json={'plan':plan},headers={'Origin':'http://localhost','X-CSRF-Token':token})
    def signed(self,c,invoice):
        body=json.dumps(dict(id='evt_fictional_'+invoice,object='event',livemode=False,api_version='2026-11-18.endive',created=NOW,type='invoice.paid',data={'object':{'id':invoice,'object':'invoice','livemode':False}}),separators=(',',':')).encode()
        ts=int(time.time());sig=hmac.new(SECRET.encode(),str(ts).encode()+b'.'+body,hashlib.sha256).hexdigest()
        return c.post('/stripe/initial-subscription',data=body,headers={'Stripe-Signature':f't={ts},v1={sig}','Content-Type':'application/json'})
    def test_signup_checkout_receiver_worker_balance_consumption(self):
        c,did=self.signup();self.assertEqual(c.get('/api/account/profile').json['plan_code'],'trial')
        con=db();self.assertIsNone(con.execute('SELECT * FROM initial_checkout_customers WHERE business_id=?',(did,)).fetchone());con.close()
        r=self.checkout(c);self.assertEqual(r.status_code,202,r.text);self.assertIn('checkout_url',r.json)
        intent=self.service.intent(did)
        ret=c.get('/subscription/return?intent='+intent['intent_id']+'&success=1&paid=true',headers={'Accept':'application/json'});self.assertEqual(ret.json['status'],'waiting')
        self.assertEqual(c.get('/api/account/profile').json['plan_code'],'trial')
        invoice=self.provider.settle_fictionally(intent)
        self.assertEqual(self.signed(c,invoice).status_code,200)
        worker=Worker(db,self.worker_service,clock=lambda:NOW)
        for _ in range(6):worker.seed();worker.run_one()
        profile=c.get('/api/account/profile').json
        self.assertEqual(profile['plan_code'],'basic',profile)
        self.assertEqual(profile['balance_summary']['phase'],'active',profile)
        self.assertEqual(profile['balance_summary']['measurements_remaining'],25)
        self.assertEqual(profile['balance_summary']['estimates_remaining'],25)
        with customer.app.test_request_context('/'):
            customer.session.update(dealer_id=did,account_type='owner')
            con=db()
            from account_credits import lock_account
            try:
                lock_account(con,did)
                self.assertTrue(customer.consume_property_lookup(did,connection=con)[0]);con.commit()
            finally:con.close()
        self.assertEqual(c.get('/api/account/profile').json['balance_summary']['measurements_remaining'],24)
        self.assertEqual(self.signed(c,invoice).status_code,200)
        for _ in range(3):worker.seed();worker.run_one()
        con=db();self.assertEqual(con.execute('SELECT count(*) AS n FROM initial_subscription_grants WHERE business_id=?',(did,)).fetchone()['n'],1);con.close()
        self.assertEqual(c.get('/api/account/profile').json['balance_summary']['measurements_remaining'],24)
        self.assertEqual(self.checkout(c,'pro').status_code,409)
    def test_login_resume_same_business(self):
        c,did=self.signup();email=c.get('/api/account/profile').json['email']
        c.get('/logout');self.assertEqual(c.get('/api/account/profile').status_code,401)
        r=c.post('/dealer-login',data={'email':email,'password':'FICTIONAL-LOCAL-ONLY'})
        self.assertEqual(r.status_code,302,r.text);self.assertEqual(r.headers['Location'],'/')
        self.assertEqual(c.get('/api/account/profile').json['id'],did)
    def test_private_pilot_gate_preserves_receiver_route(self):
        import base64
        c=Client(dispatch(customer.app,receiver(db,lambda:SECRET),pilot_token='fictional-local-access'),Response)
        self.assertEqual(c.get('/dealer-login').status_code,401)
        header='Basic '+base64.b64encode(b'qa:fictional-local-access').decode()
        self.assertEqual(c.get('/dealer-login',headers={'Authorization':header}).status_code,200)
        self.assertEqual(c.get('/healthz').status_code,200)
    def test_customer_retry_after_lost_ack(self):
        c,did=self.signup();before=self.provider.customer_posts;self.provider.lose=True
        self.assertEqual(self.checkout(c).json['status'],'pending')
        self.assertIn('checkout_url',self.checkout(c).json)
        self.assertEqual(self.provider.customer_posts-before,1)
    def test_scoping_csrf_and_no_unrelated_routes(self):
        c,did=self.signup();self.assertEqual(c.post('/api/subscriptions/initial',json={'plan':'basic'}).status_code,403)
        before=self.provider.customer_posts
        self.assertEqual(self.checkout(c,'upgrade').status_code,409);self.assertEqual(before,self.provider.customer_posts)
        self.assertEqual(c.get('/qa/initial-subscription/webhook').status_code,404)
        self.assertEqual(c.get('/head-office/dealers').status_code,404)
        other,oid=self.signup();self.checkout(c);intent=self.service.intent(did)
        self.assertEqual(other.get('/subscription/return?intent='+intent['intent_id']).status_code,404)
        self.assertEqual(other.get('/api/account/profile',headers={'X-AeriQuote-Account':did}).status_code,409)
    def test_untrusted_checkout_url_blocked(self):
        c,_=self.signup();self.provider.bad_url=True
        try:
            r=self.checkout(c);self.assertEqual(r.status_code,409);self.assertNotIn('checkout_url',r.json)
        finally:self.provider.bad_url=False
    @unittest.skipUnless(PG_URL,'PostgreSQL privilege coverage only')
    def test_restricted_web_role_cannot_apply_grants_or_change_plans(self):
        import psycopg
        con=webdb()
        try:
            for sql in ["UPDATE dealers SET plan_code='business'",'INSERT INTO initial_subscription_grants DEFAULT VALUES','DELETE FROM initial_checkout_customers','CREATE TABLE forbidden_qa (id int)']:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):con.execute(sql)
                con.rollback()
        finally:con.close()
    def test_configuration_default_off_and_wrong_authority(self):
        self.assertIsNone(managed_factory({}))
        env=dict(AERIQUOTE_SANDBOX_CUSTOMER_APP='true',AERIQUOTE_SANDBOX_BILLING_ENABLED='true',AERIQUOTE_STRIPE_SANDBOX_ACCOUNT=ACCOUNT,AERIQUOTE_SANDBOX_SCHEMA='aq_sandbox_billing',AERIQUOTE_SANDBOX_PRICE_CATALOG=json.dumps({p:'price_fictional'+p for p in CAT}),AERIQUOTE_SANDBOX_DATABASE_URL='postgresql://receiver:fictional@dpg-dcasjne7bikc73dkim3g-a/aeriquote_sandbox_billing_db',AERIQUOTE_SANDBOX_WEB_DATABASE_URL='postgresql://web:fictional@different.invalid/other')
        with self.assertRaises(ValueError):managed_factory(env)
        env['AERIQUOTE_SANDBOX_WEB_DATABASE_URL']='postgresql://aq_sandbox_customer_web:fictional@dpg-dcasjne7bikc73dkim3g-a/aeriquote_sandbox_billing_db'
        from unittest.mock import patch
        sentinel=object()
        with patch('sandbox_customer_journey.database_factory',return_value=sentinel):self.assertIs(managed_factory(env),sentinel)
        env['AERIQUOTE_SANDBOX_WEB_DATABASE_URL']=env['AERIQUOTE_SANDBOX_WEB_DATABASE_URL'].replace('aq_sandbox_customer_web:','worker:')
        with self.assertRaises(ValueError):managed_factory(env)

if __name__=='__main__':unittest.main(verbosity=2)
