"""Reuse selected app integration cases; adapter/official SDK HTTP is mocked."""
from pathlib import Path
import sys,unittest,json,subprocess
sys.path[:0]=['/tmp/aq-stripe-sdk-dec5',str(Path(__file__).resolve().parents[1])]
import test_initial_subscription_full_app as prior
prior.ROOT=Path('/workspaces/aq-launch-dec5/stripe-adapter/integration');prior.ROOT.mkdir(parents=True,exist_ok=True)
prior.R=Path('/tmp/aq-stripe-provider-dec5');prior.RUNNER=prior.R/'tests/stripe_provider_app_runner.py'
prior.ENV['ESTIMATE_DB_PATH']=str(prior.ROOT/'never.sqlite')
class AdapterTests(prior.Tests):
    def setUp(self):
        super().setUp();self.customer=self.customer.replace('-','_')
        prior.sql('UPDATE initial_checkout_customers SET customer_id=%s WHERE business_id=%s',(self.customer,self.did))
class GuardTests(unittest.TestCase):
    def test_actual_pg_creation_guard_survives_new_instance_age_and_drift(self):
        out=prior.run(['python3',prior.RUNNER,'--guard-check'],env=prior.ENV,cwd=prior.R)
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]),{'old':True,'drift':True})
        self.assertEqual(prior.sql("SELECT count(*) AS n FROM stripe_initial_creation_requests WHERE intent_id='aqi_durable_age_guard'")[0]['n'],1)
if __name__=='__main__':
    started=False;result=None
    try:
        assert subprocess.run(['pgrep','-x','postgres'],capture_output=True).returncode!=0
        prior.run([prior.PG/'pg_ctl','-D',prior.DATA,'-l',prior.ROOT/'postgres.log','-o',f'-c ssl=on -c port={prior.PN} -c listen_addresses=127.0.0.1','-w','start']);started=True
        import psycopg
        with psycopg.connect(prior.URL,autocommit=True) as c:
            assert c.execute('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()').fetchone()[0];c.execute('CREATE SCHEMA '+prior.SCHEMA)
        prior.drain();prior.start_server()
        names=['test_owner_checkout_webhook_worker_all_three_plans','test_webhook_before_binding_then_duplicate_processing','test_trial_caps_are_replaced_atomically_and_four_lookups_use_no_extras','test_provider_outage_create_retry_and_actual_server_restart','test_unpaid_authentication_then_success_no_new_checkout','test_cross_customer_canonical_payment_is_blocked','test_adjusted_or_cross_customer_canonical_objects_blocked']
        suite=unittest.TestSuite([AdapterTests(name) for name in names]+[GuardTests('test_actual_pg_creation_guard_survives_new_instance_age_and_drift')])
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        (prior.ROOT/'results.json').write_text(json.dumps({'success':result.wasSuccessful(),'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),'scope':'Actual app HTTP/PostgreSQL16.15 TLS; official Stripe17.1 SDK and adapter; all Stripe HTTP responses MOCKED; no actual Stripe verification','schema':prior.SCHEMA},indent=2))
    finally:
        prior.stop_server()
        if started:prior.run([prior.PG/'pg_ctl','-D',prior.DATA,'-m','fast','-w','stop'])
    sys.exit(0 if result and result.wasSuccessful() else 1)
