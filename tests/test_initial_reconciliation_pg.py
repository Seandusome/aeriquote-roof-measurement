"""Focused real PostgreSQL/TLS tests; fictional canonical provider, no Stripe I/O."""
from pathlib import Path
import sys, os, subprocess, socket, unittest, time, threading, json
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
for k in list(os.environ):
    if any(x in k.upper() for x in ['DATABASE','PG','STRIPE','GOOGLE','MAPBOX','RESEND','SMTP']):os.environ.pop(k,None)
sys.path[:0]=['/tmp/aq-initial-reconciliation-dec5']
import psycopg
from psycopg.rows import dict_row
from initial_subscription_reconciliation import Reconciler,PaidFacts,initialize,ReviewRequired
from subscription_webhook_inbox import Inbox,Receipt
import account_credits
ROOT=Path('/workspaces/aq-launch-dec5/application-integration/targeted-transaction');ROOT.mkdir(parents=True,exist_ok=True)
PG=Path('/usr/lib/postgresql/16/bin');DATA=Path('/workspaces/aq-focused-resume-dec4/postgres-evidence/cluster')
with socket.socket() as s:s.bind(('127.0.0.1',0));PN=s.getsockname()[1]
URL=f'postgresql://qa_admin@127.0.0.1:{PN}/postgres?sslmode=require'
NOW=1796472000 # Dec 5 2026 noon UTC
END=1799150400 # Jan 5 2027 noon UTC
CATALOG={p:'price_fictional_'+p for p in ['basic','pro','business']}
AMOUNTS={'basic':2900,'pro':5900,'business':9900}

def run(args):return subprocess.run([str(x) for x in args],check=True,capture_output=True,text=True)
class PGCon:
    postgres=True
    def __init__(self,schema,all_cons,mode=None):
        self.c=psycopg.connect(URL,autocommit=True,row_factory=dict_row,connect_timeout=2,options=f'-c search_path={schema} -c statement_timeout=4000 -c lock_timeout=3000')
        self.mode=mode; self.closed=False;all_cons.append(self)
    def execute(self,q,args=()):
        if self.mode and self.mode.get('fail') and q.startswith('UPDATE dealers SET plan_code='):
            self.mode['fail']=False
            self.c.execute('SELECT 1/0') # actual PostgreSQL transaction failure
        return self.c.execute(q.replace('?','%s'),args)
    def commit(self):
        self.c.execute('COMMIT')
        if self.mode and self.mode.get('unknown'):
            self.mode['unknown']=False;raise RuntimeError('simulated lost commit response')
    def rollback(self):self.c.execute('ROLLBACK')
    def close(self):self.c.close();self.closed=True
class Provider:
    def __init__(self,f):self.f=f;self.fail=False;self.hook=None;self.calls=0
    def retrieve_initial_payment(self,b,r):
        self.calls+=1
        if self.fail:raise TimeoutError('fictional provider timeout')
        if self.hook:self.hook()
        return self.f
class Tests(unittest.TestCase):
    def setUp(self):
        self.schema='initial_'+str(time.time_ns());self.cons=[];self.mode={}
        with psycopg.connect(URL,autocommit=True) as c:c.execute('CREATE SCHEMA '+self.schema)
        self.factory=lambda:PGCon(self.schema,self.cons,self.mode)
        c=self.factory()
        try:
            self.assertTrue(c.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()['ssl'])
            c.execute('''CREATE TABLE dealers(id TEXT PRIMARY KEY,plan_code TEXT,status TEXT,created_at TEXT,dealer_name TEXT,email TEXT,lookup_limit INTEGER DEFAULT 3,estimate_limit INTEGER DEFAULT 3)''')
            c.execute("INSERT INTO dealers(id,plan_code,status,created_at,dealer_name,email) VALUES('qa-fictional-business','trial','active','2026-11-01T00:00:00+00:00','Fictional QA','fictional@example.invalid')")
            c.execute('CREATE TABLE dealer_usage(dealer_id TEXT,property_lookups INTEGER)')
            c.execute("INSERT INTO dealer_usage VALUES('qa-fictional-business',2)")
            c.execute('CREATE TABLE estimates(dealer_id TEXT,payload TEXT)')
            c.execute("INSERT INTO estimates VALUES('qa-fictional-business','FICTIONAL two roofing options, saved measurement')")
            c.execute('CREATE TABLE estimate_revisions(id TEXT)')
            c.execute('CREATE TABLE estimate_save_receipts(id TEXT)')
            account_credits.init_credit_db(c)
            c.execute("INSERT INTO account_allowances(dealer_id,lookup_bonus,estimate_bonus) VALUES('qa-fictional-business',17,13)")
            c.execute('CREATE TABLE fictional_spent_extras(channel TEXT,spent INTEGER)')
            c.execute("INSERT INTO fictional_spent_extras VALUES('lookups',5),('estimates',7)")
            initialize(c)
        finally:c.close()
        Inbox(self.factory).initialize()
        self.seed_binding('basic')
        self.provider=Provider(self.facts('basic'));self.worker=self.new_worker()
        self.receipt('evt_one')
        self.before=self.protected()
    def new_worker(self):return Reconciler(self.factory,self.provider,CATALOG,clock=lambda:NOW+60)
    def sql(self,q,args=()):
        c=self.factory()
        try:return c.execute(q,args).fetchall() if q.lstrip().upper().startswith(('SELECT','TABLE')) else c.execute(q,args)
        finally:c.close()
    def seed_binding(self,plan):
        self.sql('''INSERT INTO initial_subscription_bindings VALUES(?,?,?,?,?,?,?,?,?)''',('qa-fictional-business','acct_fictional','cus_fictional','cs_fictional','sub_fictional','in_fictional',CATALOG[plan],plan,AMOUNTS[plan]))
    def facts(self,p):return PaidFacts('acct_fictional','cus_fictional','cs_fictional','sub_fictional','in_fictional',CATALOG[p],'usd',AMOUNTS[p],AMOUNTS[p],0,NOW,END,NOW,'paid','active','succeeded','subscription_create',False)
    def receipt(self,event,obj='in_fictional',kind='invoice.paid'):
        Inbox(self.factory).record(Receipt('acct_fictional',event,kind,obj,NOW))
    def protected(self):return {t:self.sql('SELECT * FROM '+t) for t in ['account_allowances','fictional_spent_extras','estimates','dealer_usage','account_month_usage']}
    def grants(self):return self.sql('SELECT * FROM initial_subscription_grants')
    def process(self,event='evt_one'):return self.worker.process('acct_fictional',event)
    def tearDown(self):
        self.assertEqual(self.protected(),self.before)
        self.assertTrue(all(c.closed and c.c.closed for c in self.cons))
    def test_all_three_plans_use_existing_caps_and_provider_period(self):
        for p,limit in [('basic',25),('pro',75),('business',200)]:
            with self.subTest(plan=p):
                if p!='basic':
                    # Independent businesses, never reset an applied account.
                    did='qa-fictional-paid-'+p
                    self.sql('INSERT INTO dealers(id,plan_code,status,created_at,dealer_name,email) VALUES(?,?,?,?,?,?)',(did,'trial','active','2026-11-01T00:00:00+00:00','Fictional','fictional@example.invalid'))
                    self.sql('INSERT INTO initial_subscription_bindings VALUES(?,?,?,?,?,?,?,?,?)',(did,'acct_fictional','cus_'+p,'cs_'+p,'sub_'+p,'in_'+p,CATALOG[p],p,AMOUNTS[p]))
                    f=replace(self.facts(p),customer='cus_'+p,checkout='cs_'+p,subscription='sub_'+p,invoice='in_'+p)
                    self.provider.f=f;self.receipt('evt_'+p,'in_'+p)
                    self.assertEqual(self.process('evt_'+p),'done')
                else:self.assertEqual(self.process(),'done')
                self.assertEqual(self.grants()[-1]['allowance'],limit)
        self.assertEqual(len(self.grants()),3)
        self.assertTrue(all(g['period_start']==NOW and g['period_end']==END for g in self.grants()))
    def test_untrusted_redirect_and_client_flags_never_grant(self):
        with self.assertRaises(ReviewRequired):self.process('client_success')
        self.provider.f={'verified':True,'success':True};self.assertEqual(self.process(),'review');self.assertEqual(self.grants(),[])
    def test_binding_amount_currency_period_and_payment_mismatches(self):
        changes={'account':'acct_wrong','customer':'cus_wrong','checkout':'cs_wrong','subscription':'sub_wrong','invoice':'in_wrong','price':'price_wrong','currency':'cad','unit_amount':1,'amount_paid':1,'amount_remaining':1,'quantity':2,'adjustments':1,'livemode':True,'reversed':True,'billing_reason':'subscription_cycle','period_end':NOW+100,'anchor':NOW+1}
        for k,v in changes.items():
            with self.subTest(field=k):
                self.provider.f=replace(self.facts('basic'),**{k:v});self.assertEqual(self.process(),'review');self.assertEqual(self.grants(),[])
    def test_unpaid_failed_authentication_recover_without_new_payment(self):
        for state in ['pending','failed','requires_action']:
            self.provider.f=replace(self.facts('basic'),payment_status=state,invoice_status='open',subscription_status='incomplete')
            self.assertEqual(self.process(),'pending');self.assertEqual(self.grants(),[])
        self.provider.f=self.facts('basic');self.worker=self.new_worker();self.assertEqual(self.worker.recover(),['done']);self.assertEqual(len(self.grants()),1)
    def test_same_and_distinct_event_concurrent_duplicates_grant_once(self):
        for i in range(5):self.receipt('evt_dup_'+str(i))
        with ThreadPoolExecutor(max_workers=8) as pool:
            out=list(pool.map(self.process,['evt_one']*3+['evt_dup_'+str(i) for i in range(5)]))
        self.assertEqual(out,['done']*8);self.assertEqual(len(self.grants()),1)
        self.assertEqual(self.sql('SELECT lookups,estimates FROM account_subscription_usage'),[{'lookups':0,'estimates':0}])
    def test_database_failure_rolls_back_and_recovers(self):
        self.mode['fail']=True;self.assertEqual(self.process(),'pending');self.assertEqual(self.grants(),[])
        self.assertEqual(self.sql('SELECT plan_code FROM dealers')[0]['plan_code'],'trial')
        self.assertEqual(self.sql('SELECT * FROM account_billing_periods'),[])
        self.worker=self.new_worker();self.assertEqual(self.worker.recover(),['done']);self.assertEqual(len(self.grants()),1)
    def test_commit_unknown_recovery_does_not_reset_usage(self):
        self.mode['unknown']=True;self.assertEqual(self.process(),'pending');self.assertEqual(len(self.grants()),1)
        self.sql('UPDATE account_subscription_usage SET lookups=4,estimates=2')
        self.assertEqual(self.process(),'done');self.assertEqual(len(self.grants()),1)
        self.assertEqual(self.sql('SELECT lookups,estimates FROM account_subscription_usage'),[{'lookups':4,'estimates':2}])
    def test_provider_outage_and_missing_binding_recover(self):
        self.provider.fail=True;self.assertEqual(self.process(),'pending');self.provider.fail=False
        self.worker=self.new_worker();self.assertEqual(self.worker.recover(),['done']);self.assertEqual(len(self.grants()),1)
    def test_complimentary_legacy_and_disabled_are_protected(self):
        for q in ["UPDATE account_allowances SET complimentary=1","UPDATE dealers SET plan_code='pro'","UPDATE dealers SET status='disabled'"]:
            self.sql(q);self.assertEqual(self.process(),'review');self.assertEqual(self.grants(),[])
            self.sql("UPDATE account_allowances SET complimentary=0");self.sql("UPDATE dealers SET plan_code='trial',status='active'")
    def test_existing_billing_and_usage_basis_protected(self):
        self.sql("INSERT INTO account_billing_periods VALUES('qa-fictional-business','legacy','legacy','provisional')")
        self.assertEqual(self.process(),'review');self.assertEqual(self.grants(),[])
    def test_delayed_expired_or_newer_payment_cannot_replace_paid_plan(self):
        old=self.worker.clock;self.worker.clock=lambda:END+1;self.assertEqual(self.process(),'review');self.assertEqual(self.grants(),[]);self.worker.clock=old
        self.assertEqual(self.process(),'done');self.sql("UPDATE dealers SET plan_code='business'")
        self.receipt('evt_delayed');self.assertEqual(self.process('evt_delayed'),'done')
        self.assertEqual(self.sql('SELECT plan_code FROM dealers')[0]['plan_code'],'business');self.assertEqual(len(self.grants()),1)
    def test_mapping_changed_during_provider_lookup_is_rejected(self):
        self.provider.hook=lambda:self.sql("UPDATE initial_subscription_bindings SET customer_id='cus_newer'")
        self.assertEqual(self.process(),'review');self.assertEqual(self.grants(),[])
    def test_inbox_batch_recovers_unstarted_processing(self):
        self.assertEqual(self.worker.recover(),['done']);self.assertEqual(self.worker.recover(),[])
        self.receipt('evt_checkout','cs_fictional','checkout.session.completed')
        self.assertEqual(self.worker.recover(),['done']);self.assertEqual(len(self.grants()),1)

    def test_missing_server_binding_can_be_completed_without_payment(self):
        self.sql("UPDATE initial_subscription_bindings SET invoice_id='in_waiting'")
        self.assertEqual(self.process(),'pending');self.assertEqual(self.grants(),[])
        self.sql("UPDATE initial_subscription_bindings SET invoice_id='in_fictional'")
        self.assertEqual(self.worker.recover(),['done']);self.assertEqual(len(self.grants()),1)

    def test_maintenance_writer_fence_blocks_grant_and_allows_recovery(self):
        self.sql("UPDATE allowance_writer_control SET mode='paused' WHERE id=1")
        self.assertEqual(self.process(),'pending');self.assertEqual(self.grants(),[])
        self.sql("UPDATE allowance_writer_control SET mode='legacy' WHERE id=1")
        self.assertEqual(self.worker.recover(),['done'])

    def test_existing_consumption_uses_paid_period_and_retry_preserves_it(self):
        from datetime import datetime,timezone
        self.assertEqual(self.process(),'done')
        con=self.factory()
        try:
            con.execute('BEGIN');account_credits.lock_account(con,'qa-fictional-business')
            now=datetime.fromtimestamp(NOW+60,timezone.utc)
            paid=account_credits.paid_usage(con,'qa-fictional-business',now=now)
            self.assertEqual(paid['limit'],25);self.assertEqual(paid['basis'],'stripe_verified_initial')
            allowed,used,limit=account_credits.consume(con,'qa-fictional-business','lookups',0,25,now=now)
            self.assertEqual((allowed,used,limit),(True,1,25));con.commit()
        finally:con.close()
        self.assertEqual(self.process(),'done')
        self.assertEqual(self.sql('SELECT lookups,estimates FROM account_subscription_usage'),[{'lookups':1,'estimates':0}])

if __name__=='__main__':
    started=False
    try:
        assert subprocess.run(['pgrep','-x','postgres'],capture_output=True).returncode!=0
        run([PG/'pg_ctl','-D',DATA,'-l',ROOT/'postgres.log','-o',f'-c ssl=on -c port={PN} -c listen_addresses=127.0.0.1','-w','start']);started=True
        result=unittest.TextTestRunner(verbosity=2).run((unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:],module=sys.modules[__name__]) if len(sys.argv)>1 else unittest.defaultTestLoader.loadTestsFromTestCase(Tests)))
        (ROOT/'results.json').write_text(json.dumps({'success':result.wasSuccessful(),'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'database':'actual PostgreSQL16.15 over TLS','provider':'fictional injected canonical reader; not Stripe verification'},indent=2))
    finally:
        if started:run([PG/'pg_ctl','-D',DATA,'-m','fast','-w','stop'])
    sys.exit(0 if result.wasSuccessful() else 1)
