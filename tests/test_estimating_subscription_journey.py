"""Real app/SDK/receiver/worker/PG TLS; only provider HTTP and imagery are fictional.
No real Stripe result, hosted request or customer-record access is claimed.
"""
import os,sys,tempfile,time,json,uuid,copy,math,hmac,hashlib,unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[1]/'scripts'),str(Path(__file__).resolve().parent)]
TEMP=tempfile.TemporaryDirectory(prefix='aq-estimating-import-')
for key in ['DATABASE_URL','GOOGLE_API_KEY','GOOGLE_MAPS_API_KEY','MAPBOX_ACCESS_TOKEN','RESEND_API_KEY','AERIQUOTE_SANDBOX_CUSTOMER_APP']:os.environ.pop(key,None)
os.environ['ESTIMATE_DB_PATH']=TEMP.name+'/new.sqlite'
import app as customer
from sandbox_billing_service import ACCOUNT,database_factory,Worker,heartbeat,initialize as jobs_init
from sandbox_customer_gateway import assemble,dispatch
from initial_subscription_application import initialize as checkout_init,ApplicationService
from initial_subscription_reconciliation import initialize as grants_init
from initial_subscription_fixture_provider import FixtureProvider
from stripe_initial_provider import StripeCreationGuard
from subscription_webhook_inbox import Inbox
from estimating_customer_fixture import JourneyStripeHTTP,provider,install_imagery_fixture
from qa_estimate_fixture import price_fixture
from measurement_integrity import polygon_sqft
from werkzeug.test import Client
from werkzeug.wrappers import Response

URL=os.environ.get('AQ_ESTIMATING_QA_PG_URL')
SCHEMA='aq_sandbox_billing';SECRET='whsec_FICTIONAL_ESTIMATING_NOT_VALID'
CAT={p:'price_fictional'+p for p in ['basic','pro','business']}
NOW=int(time.time());EVIDENCE=[]

def make_db(role=None):
    from psycopg.conninfo import conninfo_to_dict,make_conninfo
    options=conninfo_to_dict(URL)
    assert options.get('host')=='127.0.0.1' and options.get('dbname')=='aq_estimating_dec6' and options.get('port')=='55489','New isolated local database only'
    if role:options['user']=role
    return database_factory(dict(url=make_conninfo(**options),schema=SCHEMA,sslmode='require'))

class Journey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not URL:raise unittest.SkipTest('AQ_ESTIMATING_QA_PG_URL must name new local PostgreSQL/TLS')
        import psycopg
        with psycopg.connect(URL,sslmode='require') as raw:
            assert raw.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()[0]
            raw.execute('CREATE SCHEMA aq_sandbox_billing')
        cls.admin=staticmethod(make_db());con=cls.admin()
        try:
            customer.DATABASE_URL=URL
            customer._initialize_estimate_schema(con)
            checkout_init(con);grants_init(con);FixtureProvider.initialize(con);StripeCreationGuard.initialize(con);JourneyStripeHTTP.initialize(con);con.commit()
        finally:con.close()
        Inbox(cls.admin).initialize();jobs_init(cls.admin)
        con=cls.admin()
        try:
            con.execute('CREATE ROLE aq_sandbox_customer_web LOGIN')
            con.execute((Path(__file__).resolve().parents[1]/'docs/customer_web_role_grants.sql').read_text());con.commit()
        finally:con.close()
        cls.attach()
    @classmethod
    def attach(cls):
        cls.admin=staticmethod(make_db())
        clock=time.time if os.environ.get('AQ_ESTIMATING_REALTIME')=='1' else lambda:NOW
        cls.web=staticmethod(make_db('aq_sandbox_customer_web'))
        cls.http=JourneyStripeHTTP(cls.admin)
        cls.creator=provider(cls.web,cls.http,CAT,writes=True)
        cls.reader=provider(cls.admin,cls.http,CAT,writes=False)
        customer.DATABASE_URL=''  # Managed authority must NOT inherit dev bypasses.
        customer.app.config.update(TESTING=True,SECRET_KEY='FICTIONAL_ESTIMATING_LOCAL_SESSION')
        cls.application=assemble(customer,cls.web,cls.creator,CAT,cls.admin,lambda:SECRET,clock,origin=os.environ.get('AQ_ESTIMATING_ORIGIN','http://localhost'),pilot_token=None)
        cls.service=customer.app.extensions['initial_subscription_customer']
        cls.worker_service=ApplicationService(cls.admin,cls.reader,CAT,ACCOUNT,clock)
        cls.worker=Worker(cls.admin,cls.worker_service,clock=clock)
        install_imagery_fixture(customer)
        heartbeat(cls.admin,'running')
        cls.client=staticmethod(lambda:Client(cls.application,Response))
    def sql(self,sql,params=()):
        con=self.admin()
        try:
            cur=con.execute(sql,params);rows=cur.fetchall() if cur.description else [];con.commit();return [dict(r) for r in rows]
        finally:con.close()
    def signup(self,label='Customer'):
        c=self.client();mail='fictional-'+uuid.uuid4().hex+'@example.invalid'
        r=c.post('/api/public/signup',json=dict(name='Fictional '+label,company='Fictional QA '+label,email=mail,password='FICTIONAL-LOCAL-ONLY',industry='roofing'))
        self.assertEqual(r.status_code,200,r.text)
        profile=c.get('/api/account/profile');self.assertEqual(profile.status_code,200,profile.text)
        return c,profile.json['id'],mail
    def balances(self,c):
        r=c.get('/api/account/profile');self.assertEqual(r.status_code,200,r.text);return r.json['balance_summary']
    def checkout(self,c,plan='basic'):
        current=c.get('/api/subscriptions/initial');self.assertEqual(current.status_code,200,current.text)
        return c.post('/api/subscriptions/initial',json={'plan':plan},headers={'Origin':'http://localhost','X-CSRF-Token':current.json['csrf']})
    def property(self,c,address,operation):
        r=c.post('/property',json={'address':address,'industry':'roofing','prepare_only':True},headers={'Idempotency-Key':operation})
        self.assertEqual(r.status_code,200,r.text)
        response=r.json
        accept=c.post('/property/accept',json={'operation_id':operation,'token':response['token']})
        self.assertEqual(accept.status_code,200,accept.text)
        return response
    def roof(self,address,rate=2):
        points=[[10,10],[10,10.0001],[10.0001,10.0001],[10.0001,10]];pitch=math.degrees(math.atan(5/12));ground=polygon_sqft(points)
        return price_fixture(dict(address=address,customer_name='Fictional Estimate Customer',quote=dict(businessType='roofing',measurementMode='auto',measureSource='manual',manualRoofWorkflow=True,roofScopeConfirmed=True,manualPlanes=[dict(name='Fictional main roof',points=points,pitch_degrees=pitch,ground_sqft=ground,surface_sqft=ground/math.cos(math.radians(pitch)),manual_roof_qa=True,pitch_confirmed=True)]),pricing=dict(price=rate,gst=5,pst=0)))
    def save(self,c,payload,operation,headers=None):
        r=c.post('/api/estimates',json=payload,headers={'Idempotency-Key':operation,**(headers or {})})
        self.assertEqual(r.status_code,200,r.text);return r.json
    def deliver(self,c,invoice,event=None):
        event=event or 'evt_fictional'+uuid.uuid4().hex
        body=json.dumps(dict(id=event,object='event',livemode=False,api_version='2026-11-18.endive',created=NOW,type='invoice.paid',data={'object':{'id':invoice,'object':'invoice','livemode':False}}),separators=(',',':')).encode()
        ts=int(time.time());signature=hmac.new(SECRET.encode(),str(ts).encode()+b'.'+body,hashlib.sha256).hexdigest()
        r=c.post('/stripe/initial-subscription',data=body,headers={'Content-Type':'application/json','Stripe-Signature':f't={ts},v1={signature}'})
        self.assertEqual(r.status_code,200,r.text);return event
    def drain(self):
        before=len(self.http.calls)
        for _ in range(12):self.worker.seed();self.worker.run_one()
        self.assertTrue(all(r['method']=='get' for r in self.http.calls[before:]),'Worker must not create or pay provider objects')
    def activate(self,c,did):
        r=self.checkout(c);self.assertEqual(r.status_code,202,r.text);self.assertIn('checkout_url',r.json)
        invoice=self.http.settle(did);event=self.deliver(c,invoice);self.drain()
        self.assertEqual(self.balances(c)['phase'],'active');return invoice,event
    def test_actual_signup_checkout_worker_measurement_and_estimate_journey(self):
        c,did,mail=self.signup('Journey')
        self.assertEqual(c.get('/').status_code,200)
        self.assertIn('id="traceBtn"',c.get('/').text)
        self.assertNotIn('AeriQuote sandbox account</h1>',c.get('/').text)
        self.assertIn('new_subscription_checkout.js',c.get('/site/upgrade').text)
        self.assertEqual(self.balances(c)['measurements_remaining'],3)
        first=self.property(c,'Fictional Pre-subscription Roof','prior-load-'+did)
        prior=self.roof('Fictional Pre-subscription Roof')
        saved=self.save(c,prior,'prior-save-'+did);original=c.get('/api/estimates/'+saved['id']).json
        con=self.admin()
        try:
            from account_credits import lock_account
            from extra_allowance_ledger import grant_administrative
            lock_account(con,did);grant_administrative(con,did,7,'fictional-existing-grant-'+did);con.commit()
        finally:con.close()
        draft='fictional-draft-'+uuid.uuid4().hex
        headers={'X-AeriQuote-Principal':'owner:'+did,'Origin':'http://localhost'}
        r=c.put('/api/workspace-drafts/'+draft,json={'version':0,'workspace':{'schema':1,'quote':{'address':'Fictional unsaved work'},'customerName':'Fictional draft'}},headers=headers)
        self.assertEqual(r.status_code,200,r.text)
        intent_response=self.checkout(c);self.assertEqual(intent_response.status_code,202,intent_response.text)
        intent=self.service.intent(did)
        self.assertEqual(self.balances(c)['measurements_remaining'],2)
        self.assertEqual(c.get('/subscription/return?intent='+intent['intent_id']+'&paid=true',headers={'Accept':'application/json'}).json['status'],'waiting')
        self.assertEqual(c.get('/subscription/return?intent='+intent['intent_id'],headers={'Accept':'text/html'}).headers['Location'],'/?subscription=return')
        self.assertEqual(c.get('/api/account/profile').json['plan_code'],'trial')
        self.worker.seed();self.assertEqual(self.worker.run_one(),'pending')
        delayed=self.sql("SELECT next_at,attempts FROM sandbox_billing_jobs WHERE account_scope=? AND kind='binding' AND job_key=?",(ACCOUNT,did))[0]
        self.assertGreater(delayed['next_at'],NOW);self.assertEqual(delayed['attempts'],0)
        invoice=self.http.settle(did);event=self.deliver(c,invoice);self.drain()
        b=self.balances(c);self.assertEqual((b['measurements_remaining'],b['estimates_remaining'],b['extra_measurements_remaining'],b['extra_estimates_remaining']),(25,25,7,7),b)
        self.assertEqual(c.get('/api/estimates/'+saved['id']).json,original)
        self.assertEqual(c.get('/api/workspace-drafts/'+draft,headers=headers).json['workspace']['customerName'],'Fictional draft')
        prior['customer_notes']='Fictional changed note'
        self.save(c,prior,'revision-'+did)
        self.assertEqual(self.balances(c)['estimates_remaining'],25)
        response=self.property(c,'Fictional Paid Roof','paid-load-'+did)
        self.assertEqual(self.balances(c)['measurements_remaining'],24)
        c.post('/property/accept',json={'operation_id':'paid-load-'+did,'token':response['token']})
        self.assertEqual(self.balances(c)['measurements_remaining'],24)
        payload=self.roof('Fictional Paid Roof');new=self.save(c,payload,'paid-save-'+did)
        self.assertEqual(self.save(c,payload,'paid-save-'+did)['id'],new['id'])
        b=self.balances(c);self.assertEqual((b['measurements_remaining'],b['estimates_remaining'],b['extra_measurements_remaining'],b['extra_estimates_remaining']),(24,24,7,7))
        self.deliver(c,invoice,event);self.drain();self.assertEqual(self.balances(c),b)
        self.assertEqual(self.sql('SELECT count(*) AS n FROM initial_subscription_grants WHERE business_id=?',(did,))[0]['n'],1)
        c.get('/logout');login=c.post('/dealer-login',data={'email':mail,'password':'FICTIONAL-LOCAL-ONLY'});self.assertEqual(login.headers['Location'],'/')
        self.assertEqual(c.get('/api/estimates/'+new['id']).status_code,200)
        self.assertEqual(self.checkout(c,'pro').status_code,409)
        EVIDENCE.append(dict(case='actual_app_journey',business='fictional-only',phase='mocked_provider_PG_TLS',allowance=[25,25],after_normal_operations=[24,24],extras=[7,7],grant_count=1,saved_before_payment_preserved=True,draft_preserved=True,worker_provider_reads_only=True))
    def test_managed_trial_cap_and_failed_imagery_do_not_spend(self):
        c,did,_=self.signup('Trial cap')
        r=c.post('/property',json={'address':'Fictional FAIL','industry':'roofing'},headers={'Idempotency-Key':'failed-'+did});self.assertEqual(r.status_code,503)
        self.assertEqual(self.balances(c)['measurements_remaining'],3)
        for n in range(3):self.property(c,'Fictional Trial '+str(n),'trial-'+str(n)+'-'+did)
        r=c.post('/property',json={'address':'Fictional fourth','industry':'roofing','prepare_only':True},headers={'Idempotency-Key':'fourth-'+did});self.assertEqual(r.status_code,403,r.text)
        self.assertEqual(self.balances(c)['measurements_remaining'],0)
        self.assertEqual(self.sql('SELECT property_lookups FROM dealer_usage WHERE dealer_id=?',(did,))[0]['property_lookups'],3)
    def test_business_isolation_preserves_saved_work(self):
        c,did,_=self.signup('Owner A');other,oid,_=self.signup('Owner B')
        saved=self.save(c,self.roof('Fictional Shared Address'),'owner-a-'+did)
        self.assertEqual(other.get('/api/estimates/'+saved['id']).status_code,404)
        self.assertEqual(other.post('/api/estimates/'+saved['id']+'/editing-session',json={}).status_code,404)
        self.assertEqual(other.get('/api/account/profile',headers={'X-AeriQuote-Account':did}).status_code,409)
        other_saved=self.save(other,self.roof('Fictional Shared Address',3),'owner-b-'+oid)
        self.assertNotEqual(saved['id'],other_saved['id'])
        self.assertEqual(c.get('/api/estimates/'+saved['id']).json['payload']['pricing']['price'],2)
        self.assertEqual(other.get('/api/estimates/'+other_saved['id']).json['payload']['pricing']['price'],3)
    def test_legacy_complimentary_and_extra_spending_preserved(self):
        legacy,lid,_=self.signup('Legacy');comp,cid,_=self.signup('Complimentary')
        self.sql("UPDATE dealers SET plan_code='legacy',lookup_limit=250,estimate_limit=150 WHERE id=?",(lid,))
        self.sql('INSERT INTO account_allowances(dealer_id,complimentary,lookup_bonus,estimate_bonus) VALUES(?,1,9,11)',(cid,))
        before={x:self.sql('SELECT * FROM dealers WHERE id=?',(x,)) for x in [lid,cid]}
        self.property(legacy,'Fictional Legacy Roof','legacy-'+lid)
        self.save(legacy,self.roof('Fictional Legacy Roof'),'legacy-save-'+lid)
        self.property(comp,'Fictional Complimentary Roof','comp-'+cid)
        self.save(comp,self.roof('Fictional Complimentary Roof'),'comp-save-'+cid)
        self.assertEqual(self.balances(comp)['phase'],'complimentary')
        self.assertEqual((self.balances(comp)['measurements_remaining'],self.balances(comp)['estimates_remaining']),(199,199))
        for c in [legacy,comp]:self.assertEqual(self.checkout(c).status_code,409)
        new,did,_=self.signup('Extras');self.activate(new,did)
        self.sql('INSERT INTO account_allowances(dealer_id,lookup_bonus,estimate_bonus) VALUES(?,3,4)',(did,))
        # Existing counters are deliberately near exhaustion; no provider/payment
        # operation is repeated to exercise normal extra spending.
        self.sql('UPDATE account_subscription_usage SET lookups=25,estimates=25 WHERE dealer_id=?',(did,))
        response=self.property(new,'Fictional Extra Roof','extra-load-'+did)
        self.save(new,self.roof('Fictional Extra Roof'),'extra-save-'+did)
        self.assertEqual((self.balances(new)['extra_measurements_remaining'],self.balances(new)['extra_estimates_remaining']),(2,3))
        new.post('/property/accept',json={'operation_id':'extra-load-'+did,'token':response['token']});self.save(new,self.roof('Fictional Extra Roof'),'extra-save-'+did)
        self.assertEqual((self.balances(new)['extra_measurements_remaining'],self.balances(new)['extra_estimates_remaining']),(2,3))
        from extra_allowance_ledger import reconciliation
        con=self.admin()
        try:self.assertTrue(reconciliation(con,did)['balanced'])
        finally:con.close()
        for x in [lid,cid]:self.assertEqual(self.sql('SELECT * FROM dealers WHERE id=?',(x,)),before[x])
        self.assertEqual((self.balances(comp)['extra_measurements_remaining'],self.balances(comp)['extra_estimates_remaining']),(9,11))
    def test_paid_event_waits_for_existing_binding_lock_then_grants_once(self):
        c,did,_=self.signup('Binding lock')
        self.assertEqual(self.checkout(c).status_code,202)
        self.worker.seed();self.assertEqual(self.worker.run_one(),'pending')
        invoice=self.http.settle(did);event=self.deliver(c,invoice);self.worker.seed()
        lock=int.from_bytes(hashlib.sha256((ACCOUNT+'binding'+did).encode()).digest()[:8],'big',signed=True)
        holder=self.admin()
        try:
            holder.execute('SELECT pg_advisory_lock(?)',(lock,));holder.commit()
            self.assertEqual(self.worker.run_one(),'pending')
            job=self.sql("SELECT attempts,state,next_at FROM sandbox_billing_jobs WHERE account_scope=? AND kind='event' AND job_key=?",(ACCOUNT,event))[0]
            self.assertEqual((job['attempts'],job['state']),(0,'pending'))
            self.assertFalse(self.sql('SELECT * FROM initial_subscription_grants WHERE business_id=?',(did,)))
        finally:
            holder.execute('SELECT pg_advisory_unlock(?)',(lock,));holder.commit();holder.close()
        self.worker.clock=lambda:NOW+2
        try:self.drain()
        finally:self.worker.clock=lambda:NOW
        self.assertEqual(self.balances(c)['phase'],'active')
        self.assertEqual(self.sql('SELECT count(*) AS n FROM initial_subscription_grants WHERE business_id=?',(did,))[0]['n'],1)
        EVIDENCE.append(dict(case='binding_lock_race',grant_count=1,locked_attempts=0,worker_provider_reads_only=True))

    def test_other_invoice_cannot_bind_the_customer_checkout(self):
        from initial_subscription_reconciliation import ReviewRequired
        c,did,_=self.signup('Other invoice')
        self.assertEqual(self.checkout(c).status_code,202)
        self.worker.seed();self.assertEqual(self.worker.run_one(),'pending')
        invoice=self.http.settle(did);other='in_fictional_unrelated'+uuid.uuid4().hex
        original=self.http.handler
        def other_invoice(method,path,params,headers):
            if method=='get' and path=='/v1/invoices/'+other:
                result=copy.deepcopy(original(method,'/v1/invoices/'+invoice,params,headers));result['id']=other;return result
            return original(method,path,params,headers)
        self.http.handler=other_invoice
        try:
            event=self.deliver(c,other)
            with self.assertRaises(ReviewRequired):self.worker_service.pending_business_for_invoice(event)
            self.worker.seed();self.assertEqual(self.worker.run_one(),'review')
            self.assertFalse(self.sql('SELECT * FROM initial_subscription_grants WHERE business_id=?',(did,)))
        finally:self.http.handler=original
        actual=self.deliver(c,invoice);self.drain()
        self.assertEqual(self.balances(c)['phase'],'active')
        self.assertEqual(self.sql('SELECT count(*) AS n FROM initial_subscription_grants WHERE business_id=?',(did,))[0]['n'],1)
        EVIDENCE.append(dict(case='other_invoice_rejected',unrelated_job='review',correct_receipt_grants=1))

    def test_canonical_invoice_lag_waits_without_burning_attempts(self):
        c,did,_=self.signup('Canonical lag')
        self.assertEqual(self.checkout(c).status_code,202)
        self.worker.seed();self.assertEqual(self.worker.run_one(),'pending')
        invoice=self.http.settle(did);event=self.deliver(c,invoice)
        original=self.http.handler
        def lag(method,path,params,headers):
            result=original(method,path,params,headers)
            if method=='get' and path=='/v1/invoices/'+invoice:
                result=copy.deepcopy(result);result['status']='open'
            return result
        self.http.handler=lag
        try:
            self.worker.seed();self.assertEqual(self.worker.run_one(),'pending')
            job=self.sql("SELECT attempts,next_at FROM sandbox_billing_jobs WHERE account_scope=? AND kind='event' AND job_key=?",(ACCOUNT,event))[0]
            self.assertEqual((job['attempts'],job['next_at']),(0,NOW+5))
            self.assertFalse(self.sql('SELECT * FROM initial_subscription_grants WHERE business_id=?',(did,)))
        finally:self.http.handler=original
        self.worker.clock=lambda:NOW+6
        try:self.drain()
        finally:self.worker.clock=lambda:NOW
        self.assertEqual(self.balances(c)['phase'],'active')
        EVIDENCE.append(dict(case='canonical_invoice_visibility_lag',retry_attempts=0,retry_delay_seconds=5,then_active=True))

    def test_verified_paid_period_does_not_require_legacy_migration_marker(self):
        c,did,_=self.signup('Missing legacy marker')
        self.activate(c,did)
        marker=self.sql("SELECT started_at FROM account_billing_migration WHERE id='monthly-v1'")[0]['started_at']
        self.sql("DELETE FROM account_billing_migration WHERE id='monthly-v1'")
        try:
            before=self.balances(c)
            self.assertEqual((before['measurements_remaining'],before['estimates_remaining']),(25,25))
            response=self.property(c,'Fictional Canonical Period Roof','canonical-load-'+did)
            payload=self.roof('Fictional Canonical Period Roof')
            saved=self.save(c,payload,'canonical-save-'+did)
            self.assertEqual(self.save(c,payload,'canonical-save-'+did)['id'],saved['id'])
            c.post('/property/accept',json={'operation_id':'canonical-load-'+did,'token':response['token']})
            after=self.balances(c)
            self.assertEqual((after['measurements_remaining'],after['estimates_remaining']),(24,24))
            self.assertEqual(c.get('/api/estimates/'+saved['id']).json['payload']['quote'],payload['quote'])
            self.assertEqual(self.sql('SELECT count(*) AS n FROM initial_subscription_grants WHERE business_id=?',(did,))[0]['n'],1)
            EVIDENCE.append(dict(case='verified_period_without_legacy_marker',scope='local mocked provider PG TLS',before=[25,25],after=[24,24],grant_count=1,retries_deduct_once=True))
        finally:
            self.sql("INSERT INTO account_billing_migration(id,started_at) VALUES('monthly-v1',?)",(marker,))
    def test_web_role_cannot_change_plans_or_apply_payment_grants(self):
        import psycopg
        con=self.web()
        try:
            for sql in ["UPDATE dealers SET plan_code='business'",'INSERT INTO initial_subscription_grants DEFAULT VALUES','INSERT INTO initial_subscription_bindings DEFAULT VALUES','DELETE FROM estimates','DELETE FROM initial_checkout_customers','CREATE TABLE forbidden_qa(id int)']:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):con.execute(sql)
                con.rollback()
        finally:con.close()
    @classmethod
    def tearDownClass(cls):
        if os.environ.get('AQ_ESTIMATING_EVIDENCE'):
            Path(os.environ['AQ_ESTIMATING_EVIDENCE']).write_text(json.dumps(dict(scope='actual estimating application / PostgreSQL TLS / pinned Stripe SDK with mocked HTTP',cases=EVIDENCE,no_actual_stripe_payment=True,no_hosted_changes=True),indent=2))

if __name__=='__main__':unittest.main(verbosity=2)
