"""Focused new service tests. Actual local PostgreSQL/TLS; fake provider/jobs only."""
import hashlib,hmac,json,os,threading,time,unittest,urllib.request,urllib.error
from types import SimpleNamespace
from unittest.mock import patch
from werkzeug.serving import make_server
from sandbox_billing_service import *
from subscription_webhook_inbox import Receipt

class Crash(BaseException): pass

class Focused(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=dict(url=os.environ['QA_LOCAL_PG_URL'],schema='aq_sandbox_worker_wait_fixed_dec6',
                     sslmode='require',catalog={'basic':'price_basic','pro':'price_pro','business':'price_business'})
        import psycopg
        from psycopg import sql
        # The harness may connect ONLY to the explicitly named fictional loopback DB.
        from psycopg.conninfo import conninfo_to_dict
        x=conninfo_to_dict(cls.cfg['url'])
        assert x['host']=='127.0.0.1' and x['port']=='35201' and x['dbname']=='postgres'
        with psycopg.connect(cls.cfg['url'],sslmode='require') as c:
            c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(cls.cfg['schema'])))
        cls.db=staticmethod(database_factory(cls.cfg))
        c=cls.db()
        try:
            c.execute('CREATE TABLE initial_checkout_intents(business_id TEXT PRIMARY KEY,account_scope TEXT,checkout_id TEXT,status TEXT)')
            c.execute('CREATE TABLE initial_subscription_grants(business_id TEXT PRIMARY KEY)')
            c.execute('CREATE TABLE initial_subscription_results(account_scope TEXT,event_id TEXT,status TEXT,attempts INTEGER,PRIMARY KEY(account_scope,event_id))')
            c.commit()
        finally:c.close()
        Inbox(cls.db).initialize();initialize(cls.db)
        cls.now=[time.time()]
        cls.calls=[]
        cls.result='done'
        def process(scope,key):
            cls.calls.append(key)
            if isinstance(cls.result,BaseException):raise cls.result
            return cls.result
        cls.svc=SimpleNamespace(worker=SimpleNamespace(process=process),intent=lambda k:dict(account_scope=ACCOUNT,checkout_id='cs_fake',status='waiting'),
                                bind=lambda k:'bound',_run_provider=lambda k,f:f())
        cls.worker=Worker(cls.db,cls.svc,clock=lambda:cls.now[0])
    def sql(self,s,p=()):
        c=self.db()
        try:
            r=c.execute(s,p)
            out=r.fetchall() if r.description else []
            c.commit();return out
        finally:c.close()
    def seed(self,name):
        Inbox(self.db).record(Receipt(ACCOUNT,'evt_'+name,'invoice.paid','in_'+name,1));self.worker.seed()
    def test_01_tls(self):
        self.assertTrue(self.sql('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()')[0]['ssl'])
    def test_02_seed_done(self):
        self.seed('done');self.assertEqual(self.worker.run_one(),'done')
        self.assertEqual(self.worker.run_one(),'idle');self.assertEqual(self.calls.count('evt_done'),1)
    def test_03_terminal_skip(self):
        self.sql("INSERT INTO sandbox_billing_jobs VALUES(?, 'event','evt_terminal',0,0,'pending')",(ACCOUNT,))
        self.sql("INSERT INTO initial_subscription_results VALUES(?,'evt_terminal','done',1)",(ACCOUNT,))
        self.assertEqual(self.worker.run_one(),'done');self.assertNotIn('evt_terminal',self.calls)
    def test_04_pending_restart_schedule(self):
        type(self).result='pending';self.seed('retry')
        self.assertEqual(self.worker.run_one(),'pending')
        self.assertEqual(Worker(self.db,self.svc,clock=lambda:self.now[0]).run_one(),'idle')
        self.now[0]+=3;type(self).result='done';self.assertEqual(self.worker.run_one(),'done')
    def test_05_crash_recovery(self):
        type(self).result=Crash();self.seed('crash')
        with self.assertRaises(Crash):self.worker.run_one()
        row=self.sql("SELECT * FROM sandbox_billing_jobs WHERE job_key='evt_crash'")[0]
        self.assertEqual(row['state'],'pending');self.assertEqual(row['attempts'],1)
        self.assertEqual(self.worker.run_one(),'idle');self.now[0]+=121
        type(self).result='done';self.assertEqual(self.worker.run_one(),'done')
    def test_06_lock_overlap(self):
        self.seed('concurrent');c=self.db()
        lock=int.from_bytes(hashlib.sha256((ACCOUNT+'event'+'evt_concurrent').encode()).digest()[:8],'big',signed=True)
        try:
            c.execute('SELECT pg_advisory_lock(?)',(lock,));c.commit()
            self.assertEqual(self.worker.run_one(),'idle')
        finally:c.close()
        self.assertEqual(self.worker.run_one(),'done');self.assertEqual(self.calls.count('evt_concurrent'),1)
    def test_07_bounded_failure_review(self):
        self.seed('exhausted');self.sql("UPDATE sandbox_billing_jobs SET attempts=9 WHERE job_key='evt_exhausted'")
        type(self).result='pending';self.assertEqual(self.worker.run_one(),'review')
        self.assertEqual(self.worker.run_one(),'idle');type(self).result='done'
    def test_08_permanent_review(self):
        self.seed('config');type(self).result=ReviewRequired('fictional')
        self.assertEqual(self.worker.run_one(),'review');type(self).result='done'
    def test_09_existing_checkout_only(self):
        self.sql("INSERT INTO initial_checkout_intents VALUES('fictional_bound',?,'cs_fake','waiting'),('fictional_no_checkout',?,NULL,'pending')",(ACCOUNT,ACCOUNT))
        self.worker.seed();self.assertEqual(self.worker.run_one(),'done')
        self.assertEqual(len(self.sql("SELECT * FROM sandbox_billing_jobs WHERE kind='binding'")),1)
    def test_10_freshness(self):
        heartbeat(self.db,'running');self.assertTrue(diagnostics(self.db)['worker_fresh'])
        self.assertFalse(diagnostics(self.db,clock=lambda:time.time()+46)['worker_fresh'])
        heartbeat(self.db,'stopped');self.assertFalse(diagnostics(self.db)['worker_fresh'])
    def test_11_http_receiver(self):
        secret='whsec_FICTIONAL_LOCAL_ONLY_NOT_STRIPE'
        app=receiver(self.db,lambda:secret)
        server=make_server('127.0.0.1',0,app);thread=threading.Thread(target=server.serve_forever);thread.start()
        def req(path,body=None,signature=None):
            headers={'Stripe-Signature':signature} if signature else {}
            r=urllib.request.Request('http://127.0.0.1:'+str(server.server_port)+path,data=body,headers=headers)
            try:
                with urllib.request.urlopen(r) as x:return x.status,json.loads(x.read())
            except urllib.error.HTTPError as x:
                try:return x.code,json.loads(x.read())
                finally:x.close()
        def event(**kw):
            d=dict(object='event',id='evt_http',type='invoice.paid',livemode=False,api_version='2026-11-18.endive',created=1,data={'object':{'object':'invoice','id':'in_http','livemode':False}});d.update(kw)
            b=json.dumps(d).encode();t=str(int(time.time()));sig=hmac.new(secret.encode(),t.encode()+b'.'+b,hashlib.sha256).hexdigest()
            return b,'t='+t+',v1='+sig
        try:
            self.assertEqual(req('/healthz'),(200,{'received':True}))
            self.assertEqual(req('/readyz')[0],503)
            for path in ['/','/admin','/static/app.py','/api/account/profile']:self.assertEqual(req(path)[0],404)
            self.assertEqual(req(HOOK,b'{}')[0],400)
            self.assertEqual(req(HOOK,*event(livemode=True))[0],400)
            self.assertEqual(req(HOOK,*event(account='acct_wrong'))[0],400)
            self.assertEqual(req(HOOK,*event())[0],200);self.assertEqual(req(HOOK,*event())[0],200)
            self.assertEqual(len(self.sql("SELECT * FROM initial_subscription_inbox WHERE event_id='evt_http'")),1)
            self.assertEqual(req(HOOK,*event(type='invoice.payment_failed',id='evt_ignored'))[0],200)
            self.assertEqual(len(self.sql("SELECT * FROM initial_subscription_inbox WHERE event_id='evt_ignored'")),0)
        finally:server.shutdown();thread.join();server.server_close()
    def test_12_tls_config_failclosed(self):
        import psycopg
        cfg=dict(self.cfg,url=self.cfg['url']+'&sslmode=disable',sslmode='verify-full')
        with patch('psycopg.connect',side_effect=RuntimeError('private')) as p:
            with self.assertRaises(ConfigurationError):database_factory(cfg)()
            self.assertEqual(p.call_args.kwargs['sslmode'],'verify-full')
        env=dict(AERIQUOTE_SANDBOX_BILLING_ENABLED='true',AERIQUOTE_STRIPE_SANDBOX_ACCOUNT=ACCOUNT,
                 AERIQUOTE_SANDBOX_DATABASE_URL=self.cfg['url'],AERIQUOTE_SANDBOX_SCHEMA=self.cfg['schema'],
                 AERIQUOTE_SANDBOX_PRICE_CATALOG=json.dumps(self.cfg['catalog']))
        self.assertEqual(configuration(env)['schema'],self.cfg['schema'])
        env['AERIQUOTE_STRIPE_SANDBOX_ACCOUNT']='acct_wrong'
        with self.assertRaises(ConfigurationError):configuration(env)
    def test_13_connection_cleanup(self):
        # Real PostgreSQL sessions from these connection factories close after jobs/HTTP.
        count=self.sql("SELECT count(*) AS n FROM pg_stat_activity WHERE datname=current_database() AND state='idle in transaction'")[0]['n']
        self.assertEqual(count,0)
    def test_14_discovery_advances_past_scheduled_jobs(self):
        for n in range(105):self.seed('batch'+str(n))
        self.assertEqual(self.sql("SELECT count(*) AS n FROM sandbox_billing_jobs WHERE job_key LIKE ?",('evt_batch%',))[0]['n'],105)
    def test_15_missing_secret_readiness(self):
        heartbeat(self.db,'running')
        app=receiver(self.db,lambda: (_ for _ in ()).throw(KeyError('secret')))
        self.assertEqual(app.test_client().get('/healthz').status_code,503)
        self.assertEqual(app.test_client().get('/readyz').status_code,503)
    def test_16_no_grants_from_service_fixtures(self):
        self.assertEqual(self.sql('SELECT count(*) AS n FROM initial_subscription_grants')[0]['n'],0)
        self.assertEqual(set(diagnostics(self.db)),{'worker_fresh','jobs','overdue'})

    def test_17_reused_real_service_adapter_wiring(self):
        from initial_subscription_application import ApplicationService
        class Transport:
            mock_only=False
            def __init__(me,key,**kw):self.assertFalse(kw['allow_writes']);self.assertTrue(kw['allow_network'])
            def request(me,method,path):
                self.assertEqual((method,path),('get','/v1/account'));return {'id':ACCOUNT}
        with patch.dict(os.environ,{'AERIQUOTE_STRIPE_SANDBOX_SECRET_KEY':'sk_test_FICTIONAL_INVALID'}), patch('stripe_initial_provider.StripeSdkTransport',Transport):
            svc=service(self.db,self.cfg)
            self.assertIsInstance(svc,ApplicationService)
            self.assertIs(svc.worker.factory,self.db)

    def test_18_payment_wait_is_not_retry_exhaustion(self):
        from initial_subscription_reconciliation import PaymentPending
        self.sql("INSERT INTO initial_checkout_intents VALUES('fictional_wait',?,'cs_wait','waiting')",(ACCOUNT,))
        self.worker.seed()
        self.sql("UPDATE sandbox_billing_jobs SET attempts=9 WHERE job_key='fictional_wait'")
        with patch.object(self.svc,'bind',side_effect=PaymentPending()):
            self.assertEqual(self.worker.run_one(),'pending')
        row=self.sql("SELECT attempts,state FROM sandbox_billing_jobs WHERE job_key='fictional_wait'")[0]
        self.assertEqual((row['attempts'],row['state']),(0,'pending'))

if __name__=='__main__':unittest.main(verbosity=2)
