"""Actual full-app loopback HTTP + PostgreSQL TLS, fictional provider only."""
from pathlib import Path
import os,sys,subprocess,socket,json,time,hashlib,hmac,unittest,uuid
from concurrent.futures import ThreadPoolExecutor
import requests,psycopg
from psycopg.rows import dict_row
ROOT=Path('/workspaces/aq-launch-dec5/application-integration');ROOT.mkdir(parents=True,exist_ok=True)
R=Path('/tmp/aq-initial-application-dec5');PG=Path('/usr/lib/postgresql/16/bin');DATA=Path('/workspaces/aq-focused-resume-dec4/postgres-evidence/cluster')
def port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
PN,HP=port(),port();SCHEMA='initial_app_'+str(time.time_ns())
URL=f'postgresql://qa_admin@127.0.0.1:{PN}/postgres?sslmode=require';BASE=f'http://127.0.0.1:{HP}';NOW=1796472000;END=1799150400
ENV={k:v for k,v in os.environ.items() if not any(x in k.upper() for x in ['DATABASE','PG','STRIPE','GOOGLE','MAPBOX','RESEND','SMTP','MAILGUN'])}
ENV.update(DATABASE_URL=URL,PGOPTIONS='-c search_path='+SCHEMA,PGSSLMODE='require',FLASK_SECRET_KEY='FICTIONAL_FULL_APP_QA_ONLY',AERIQUOTE_INITIAL_SUBSCRIPTION_QA='1',QA_HTTP_PORT=str(HP),ESTIMATE_DB_PATH=str(ROOT/'never.sqlite'))
RUNNER=R/'tests/app_subscription_qa_runner.py';SERVER=None

def run(args,**kw):return subprocess.run([str(x) for x in args],check=True,capture_output=True,text=True,**kw)
def sql(q,args=()):
    with psycopg.connect(URL,autocommit=True,row_factory=dict_row,options='-c search_path='+SCHEMA) as c:
        r=c.execute(q,args)
        return r.fetchall() if r.description else None
def drain(extra=None):
    result=subprocess.run(['python3',str(RUNNER),'--drain'],env=dict(ENV,**(extra or {})),cwd=R,capture_output=True,text=True)
    with open(ROOT/'worker-runs.log','a') as f:f.write(result.stdout+'\n'+result.stderr+'\n')
    result.check_returncode()
    return json.loads(result.stdout.strip().splitlines()[-1])
def start_server():
    global SERVER
    log=open(ROOT/'server.log','a')
    SERVER=subprocess.Popen(['python3',str(RUNNER)],env=ENV,cwd=R,stdout=log,stderr=subprocess.STDOUT)
    for _ in range(100):
        if SERVER.poll() is not None:raise RuntimeError('QA server exited; inspect retained log')
        try:
            if requests.get(BASE+'/healthz',timeout=1).status_code==200:return
        except requests.RequestException:pass
        time.sleep(.1)
    raise RuntimeError('QA server startup deadline')
def stop_server():
    global SERVER
    if SERVER and SERVER.poll() is None:SERVER.terminate();SERVER.wait(timeout=10)
    SERVER=None
class Tests(unittest.TestCase):
    def setUp(self):
        self.did='qa-fictional-'+uuid.uuid4().hex[:12];self.email=self.did+'@example.invalid';self.customer='cus_'+self.did
        salt='fictional';pw=salt+'$'+hashlib.pbkdf2_hmac('sha256',b'Fictional-QA-Only-987!',salt.encode(),200000).hex()
        sql('INSERT INTO dealers(id,dealer_name,email,password_hash,status,created_at,plan_code,lookup_limit,estimate_limit) VALUES(%s,%s,%s,%s,%s,%s,%s,3,3)',(self.did,'Fictional QA',self.email,pw,'active','2026-11-01T00:00:00+00:00','trial'))
        sql('INSERT INTO initial_checkout_customers VALUES(%s,%s,%s)',(self.did,'acct_fictional',self.customer))
        sql('INSERT INTO account_allowances(dealer_id,lookup_bonus,estimate_bonus) VALUES(%s,17,13)',(self.did,))
        self.client=requests.Session();self.login(self.client,self.email)
        self.token=self.client.get(BASE+'/api/subscriptions/initial',timeout=5).json()['csrf']
        self.headers={'Origin':BASE,'X-CSRF-Token':self.token,'X-AeriQuote-Account':self.did}
    def tearDown(self):
        sql('UPDATE fixture_provider_control SET unavailable=0,lost_create_ack=0 WHERE id=1')
        self.assertEqual(sql('SELECT lookup_bonus,estimate_bonus FROM account_allowances WHERE dealer_id=%s',(self.did,)),[{'lookup_bonus':17,'estimate_bonus':13}]);self.client.close()
    def login(self,client,email):
        r=client.post(BASE+'/dealer-login',data={'email':email,'password':'Fictional-QA-Only-987!'},allow_redirects=False,timeout=8);self.assertEqual(r.status_code,302)
    def create(self,plan='basic',client=None,headers=None,payload=None):return (client or self.client).post(BASE+'/api/subscriptions/initial',json={'plan':plan} if payload is None else payload,headers=self.headers if headers is None else headers,timeout=8)
    def intent(self):return sql('SELECT * FROM initial_checkout_intents WHERE business_id=%s',(self.did,))[0]
    def grants(self):return sql('SELECT * FROM initial_subscription_grants WHERE business_id=%s',(self.did,))
    def canonical(self,paid=True,adjustment=False):
        t=self.intent();c=json.loads(sql('SELECT payload FROM fixture_provider_records WHERE intent_id=%s',(t['intent_id'],))[0]['payload'])['checkout'];suffix=t['intent_id'];sub='sub_'+suffix;inv='in_'+suffix;pi='pi_'+suffix;ch='ch_'+suffix;amount=t['approved_total'];price=t['price_id']
        c.update(status='complete' if paid else 'open',payment_status='paid' if paid else 'unpaid',subscription=sub,invoice=inv)
        listing=lambda a:{'object':'list','has_more':False,'data':a}
        x=dict(fixture_contract='initial-canonical-v1',account_scope='acct_fictional',checkout=c,
          subscription=dict(object='subscription',pending_update=None,id=sub,customer=self.customer,livemode=False,items=listing([dict(id='si_'+suffix,price=price,quantity=1)]),period_start=NOW,period_end=END,anchor=NOW,status='active' if paid else 'incomplete'),
          invoice=dict(object='invoice',id=inv,customer=self.customer,subscription=sub,livemode=False,currency='usd',billing_reason='subscription_create',lines=listing([dict(id='il_'+suffix,price=price,subscription=sub,invoice=inv,currency='usd',quantity=1,proration=False,period={'start':NOW,'end':END},amount=amount,taxes=[],discounts=[])]),payments=listing([dict(id='ip_'+suffix,invoice=inv,payment_intent=pi,currency='usd',amount_requested=amount,status='paid' if paid else 'open',amount_paid=amount if paid else 0)]),taxes=[1] if adjustment else [],discounts=[],credits=0,subtotal=amount,total=amount,amount_due=amount,amount_paid=amount if paid else 0,amount_remaining=0 if paid else amount,status='paid' if paid else 'open'),
          price=dict(object='price',id=price,livemode=False,currency='usd',unit_amount=amount,recurring={'interval':'month','interval_count':1}),
          payment=dict(object='payment_intent',id=pi,livemode=False,customer=self.customer,currency='usd',amount=amount,amount_received=amount if paid else 0,status='succeeded' if paid else 'requires_action',latest_charge=ch if paid else None),
          charge=dict(object='charge',id=ch,livemode=False,payment_intent=pi,customer=self.customer,currency='usd',amount=amount,amount_captured=amount,captured=True,paid=True,refunded=False,amount_refunded=0,disputed=False) if paid else None)
        sql('UPDATE fixture_provider_records SET payload=%s WHERE intent_id=%s',(json.dumps(x),t['intent_id']));return x
    def webhook(self,x,event=None):
        e=dict(id=event or 'evt_'+uuid.uuid4().hex,object='event',livemode=False,api_version='2026-11-18.endive',created=NOW,type='invoice.paid',data={'object':{'id':x['invoice']['id'],'object':'invoice','livemode':False}})
        body=json.dumps(e,separators=(',',':')).encode();stamp=str(int(time.time()));sig=hmac.new(b'whsec_FICTIONAL_APP_QA',stamp.encode()+b'.'+body,hashlib.sha256).hexdigest()
        return requests.post(BASE+'/qa/initial-subscription/webhook',data=body,headers={'Stripe-Signature':f't={stamp},v1={sig}'},timeout=8)
    def test_owner_checkout_webhook_worker_all_three_plans(self):
        self.assertEqual(self.create('pro').status_code,202);self.assertEqual(self.grants(),[])
        x=self.canonical();self.assertEqual(self.webhook(x).status_code,200);self.assertEqual(self.grants(),[])
        drain();self.assertEqual(self.grants()[0]['allowance'],75);self.assertEqual(self.client.get(BASE+'/api/subscriptions/initial',timeout=5).json()['status'],'active')
        self.assertEqual(sql('SELECT plan_code FROM dealers WHERE id=%s',(self.did,))[0]['plan_code'],'pro');self.assertEqual(self.client.get(BASE+'/api/account/profile',timeout=5).json()['lookup_limit'],75)
    def test_return_redirect_flags_cannot_grant_or_claim(self):
        self.create();t=self.intent();r=self.client.get(BASE+'/subscription/return',params={'intent':t['intent_id'],'success':'true','paid':'true','invoice':'in_fake'},timeout=5)
        self.assertEqual(r.status_code,200);self.assertEqual(self.grants(),[])
        self.assertEqual(self.client.get(BASE+'/subscription/return?intent=foreign',timeout=5).status_code,404)
    def test_employee_and_foreign_business_claims_blocked(self):
        self.create();t=self.intent();con_pw=sql('SELECT password_hash FROM dealers WHERE id=%s',(self.did,))[0]['password_hash']
        emp='employee_'+uuid.uuid4().hex;email=emp+'@example.invalid';sql('INSERT INTO dealer_employees(id,dealer_id,employee_name,email,password_hash,status,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s)',(emp,self.did,'Fictional Employee',email,con_pw,'active','2026-11-01'))
        with requests.Session() as other:
            self.login(other,email);self.assertEqual(other.get(BASE+'/api/subscriptions/initial',timeout=5).status_code,403)
            self.assertEqual(self.create(client=other).status_code,403)
            self.assertEqual(other.get(BASE+'/subscription/return?intent='+t['intent_id'],timeout=5).status_code,403)
        self.assertEqual(self.create(payload={'plan':'basic','business_id':'foreign'}).status_code,400)
        self.assertEqual(self.create(headers={**self.headers,'X-AeriQuote-Account':'foreign'}).status_code,409)
        # A different real fictional owner cannot read the first owner's return.
        foreign='qa-fictional-foreign-'+uuid.uuid4().hex[:8];mail=foreign+'@example.invalid';sql('INSERT INTO dealers(id,dealer_name,email,password_hash,status,created_at,plan_code,lookup_limit,estimate_limit) VALUES(%s,%s,%s,%s,%s,%s,%s,3,3)',(foreign,'Fictional Other',mail,con_pw,'active','2026-11-01','trial'))
        with requests.Session() as other:
            self.login(other,mail);self.assertEqual(other.get(BASE+'/subscription/return?intent='+t['intent_id'],timeout=5).status_code,404)
    def test_csrf_origin_unauthenticated_and_disabled_paths(self):
        self.assertEqual(requests.post(BASE+'/api/subscriptions/initial',json={'plan':'basic'},timeout=5).status_code,401)
        self.assertEqual(self.create(headers={'Origin':BASE}).status_code,403)
        self.assertEqual(self.create(headers={**self.headers,'Origin':'https://other.invalid'}).status_code,403)
        sql("UPDATE dealers SET status='disabled' WHERE id=%s",(self.did,));self.assertEqual(self.create().status_code,401)
    def test_provider_outage_create_retry_and_actual_server_restart(self):
        sql('UPDATE fixture_provider_control SET lost_create_ack=1 WHERE id=1');self.assertEqual(self.create().status_code,202)
        t=self.intent();self.assertIsNone(t['checkout_id']);self.assertEqual(sql('SELECT count(*) AS n FROM fixture_provider_records WHERE intent_id=%s',(t['intent_id'],))[0]['n'],1)
        stop_server();start_server();self.assertEqual(self.create().status_code,202);self.assertEqual(self.intent()['intent_id'],t['intent_id'])
        self.assertEqual(sql('SELECT count(*) AS n FROM fixture_provider_records WHERE intent_id=%s',(t['intent_id'],))[0]['n'],1)
        x=self.canonical();self.webhook(x);sql('UPDATE fixture_provider_control SET unavailable=1 WHERE id=1');drain();self.assertEqual(self.grants(),[])
        sql('UPDATE fixture_provider_control SET unavailable=0 WHERE id=1');drain();self.assertEqual(len(self.grants()),1)
    def test_webhook_before_binding_then_duplicate_processing(self):
        self.create('business');x=self.canonical();event='evt_'+uuid.uuid4().hex
        self.assertEqual(self.webhook(x,event).status_code,200);self.assertEqual(self.webhook(x,event).status_code,200)
        drain();drain();self.assertEqual(len(self.grants()),1);self.assertEqual(self.grants()[0]['allowance'],200);self.assertEqual(self.client.get(BASE+'/api/account/profile',timeout=5).json()['estimate_limit'],200)
    def test_unpaid_authentication_then_success_no_new_checkout(self):
        self.create();old=self.intent();x=self.canonical(paid=False);self.webhook(x);drain();self.assertEqual(self.grants(),[])
        x=self.canonical(paid=True);drain();self.assertEqual(self.grants()[0]['allowance'],25);self.assertEqual(self.intent()['checkout_id'],old['checkout_id'])
    def test_adjusted_or_cross_customer_canonical_objects_blocked(self):
        self.create();x=self.canonical(adjustment=True);self.webhook(x);drain();self.assertEqual(self.grants(),[])
    def test_cross_customer_canonical_payment_is_blocked(self):
        self.create();x=self.canonical();self.webhook(x);x['payment']['customer']='cus_foreign';sql('UPDATE fixture_provider_records SET payload=%s WHERE intent_id=%s',(json.dumps(x),self.intent()['intent_id']));drain();self.assertEqual(self.grants(),[])
    def test_concurrent_owner_checkout_retries_share_one_intent(self):
        def post(_):return requests.post(BASE+'/api/subscriptions/initial',json={'plan':'basic'},headers=self.headers,cookies=self.client.cookies,timeout=10).status_code
        with ThreadPoolExecutor(max_workers=5) as pool:self.assertEqual(list(pool.map(post,range(5))),[202]*5)
        t=self.intent();self.assertEqual(sql('SELECT count(*) AS n FROM fixture_provider_records WHERE intent_id=%s',(t['intent_id'],))[0]['n'],1)
        self.assertEqual(self.grants(),[])

    def test_review_is_held_and_new_work_not_starved_by_old_pending_receipts(self):
        # 50 older authenticated receipts cannot block a newly bound paid invoice.
        for n in range(50):
            sql("INSERT INTO initial_subscription_inbox VALUES(%s,%s,%s,%s,%s,%s,%s)",('acct_fictional','evt_old_'+self.did+'_'+str(n),'invoice.paid','in_unbound_'+self.did+'_'+str(n),NOW,0,'FICTIONAL'))
        self.create();x=self.canonical();self.webhook(x)
        drain();drain();self.assertEqual(len(self.grants()),1)

    def test_old_pending_checkout_batch_rotates_to_later_work(self):
        # Exercise the bounded checkout scheduler without creating any payments.
        for n in range(51):
            did='aaa_pending_'+self.did+'_'+str(n)
            sql("INSERT INTO initial_checkout_intents(business_id,intent_id,account_scope,customer_id,plan_code,price_id,approved_total,checkout_id,status) VALUES(%s,%s,%s,%s,%s,%s,%s,NULL,'pending')",(did,'aqi_'+did,'acct_fictional','cus_'+did,'basic','price_fixture_basic',2900))
        self.create();x=self.canonical();self.webhook(x)
        for _ in range(4):
            drain()
            if self.grants():break
        self.assertEqual(len(self.grants()),1)

    def test_missing_canonical_subscription_state_fails_closed(self):
        self.create();x=self.canonical();del x['subscription']['pending_update']
        sql('UPDATE fixture_provider_records SET payload=%s WHERE intent_id=%s',(json.dumps(x),self.intent()['intent_id']))
        self.webhook(x);drain();self.assertEqual(self.grants(),[])
        self.assertEqual(self.client.get(BASE+'/api/subscriptions/initial',timeout=5).json()['status'],'review')

    def test_retry_metadata_change_during_retrieval_is_not_purchase_change(self):
        self.create();x=self.canonical();self.webhook(x)
        drain({'QA_ADVANCE_RETRY_METADATA':'1'})
        self.assertEqual(len(self.grants()),1)
        self.assertNotEqual(self.intent()['status'],'review')
        self.assertGreaterEqual(self.intent()['attempts'],3)

    def test_concurrent_worker_processes_apply_one_initial_grant(self):
        self.create();x=self.canonical();self.webhook(x)
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(lambda _:drain(),range(3)))
        drain();self.assertEqual(len(self.grants()),1)
        self.assertNotEqual(self.intent()['status'],'review')

    def test_trial_caps_are_replaced_atomically_and_four_lookups_use_no_extras(self):
        before=self.client.get(BASE+'/api/account/profile',timeout=5).json()
        self.assertEqual((before['lookup_limit'],before['estimate_limit']),(3,3))
        self.create();self.assertEqual(self.client.get(BASE+'/api/account/profile',timeout=5).json()['lookup_limit'],3)
        x=self.canonical();self.webhook(x);drain()
        after=self.client.get(BASE+'/api/account/profile',timeout=5).json()
        self.assertEqual((after['lookup_limit'],after['estimate_limit']),(25,25))
        self.assertEqual(after['subscription_usage']['limit'],25)
        result=run(['python3',RUNNER,'--consume-fixture',self.did],env=ENV,cwd=R)
        self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1]),[[True,n,25] for n in range(1,5)])
        self.assertEqual(self.client.get(BASE+'/api/account/profile',timeout=5).json()['subscription_usage']['lookups'],4)
        drain();self.assertEqual(self.client.get(BASE+'/api/account/profile',timeout=5).json()['subscription_usage']['lookups'],4)

    def test_upgrades_and_changing_pending_plan_unavailable(self):
        self.create();self.assertEqual(self.create('pro').status_code,409)
        x=self.canonical();self.webhook(x);drain();self.assertEqual(self.create('pro').status_code,409)
        self.assertEqual(self.grants()[0]['allowance'],25)

if __name__=='__main__':
    started=False;result=None
    try:
        assert subprocess.run(['pgrep','-x','postgres'],capture_output=True).returncode!=0
        run([PG/'pg_ctl','-D',DATA,'-l',ROOT/'postgres.log','-o',f'-c ssl=on -c port={PN} -c listen_addresses=127.0.0.1','-w','start']);started=True
        with psycopg.connect(URL,autocommit=True) as c:
            assert c.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()[0];c.execute('CREATE SCHEMA '+SCHEMA)
        drain();start_server();result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
        (ROOT/'results.json').write_text(json.dumps({'success':result.wasSuccessful(),'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'schema':SCHEMA,'scope':'Actual AeriQuote full app HTTP + local PostgreSQL16.15/TLS; fictional provider objects only'},indent=2))
    finally:
        stop_server()
        if started:run([PG/'pg_ctl','-D',DATA,'-m','fast','-w','stop'])
    sys.exit(0 if result and result.wasSuccessful() else 1)
