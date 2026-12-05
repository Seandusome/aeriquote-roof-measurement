import sys,unittest,tempfile,sqlite3,socket
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path[:0]=['/tmp/aq-stripe-sdk-dec5','/tmp/aq-standard-billing-dec5','/tmp/aq-standard-billing-dec5/tests']
from stripe_initial_provider import *
from stripe_sdk_mock import MockStripeHTTP
from initial_subscription_application import ApplicationService,initialize
from test_stripe_initial_provider import Tests as AdapterChecks
class NewAdapterChecks(AdapterChecks):
 def test_request_managed_payments_disabled(self):
  self.adapter.create_checkout(self.intent,idempotency_key=self.intent['intent_id']);post=next(x for x in self.http.calls if x['method']=='post');self.assertEqual(post['params']['managed_payments[enabled]'],['false']);self.assertEqual(post['params']['allowed_payment_method_types[0]'],['card'])
class RetryChecks(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=str(Path(self.tmp.name)/'retry.sqlite');self.lock=patch('initial_subscription_application.lock_account');self.lock.start();self.addCleanup(self.lock.stop)
  def db():
   c=sqlite3.connect(self.path);c.row_factory=sqlite3.Row;return c
  self.db=db;c=db();initialize(c);c.execute('CREATE TABLE initial_subscription_grants(business_id TEXT,price_id TEXT)');c.execute("INSERT INTO initial_checkout_intents VALUES('b','aqi_retry','acct_test','cus_test','basic','price_basic',2900,NULL,'pending',0)");c.commit();c.close();self.s=ApplicationService.__new__(ApplicationService);self.s.db=db;self.s.worker=SimpleNamespace(recover=lambda:[]);self.calls=0
 def fail(self,error):
  def op(business):self.calls+=1;raise error
  self.s.bind=op
 def test_permanent_error_stops_and_remains_visible(self):
  self.fail(ReviewRequired('configuration'));self.s.recover();self.assertEqual(self.s.status('b'),'review');self.s.recover();self.assertEqual(self.calls,1);self.assertEqual(self.s.intent('b')['attempts'],0)
 def test_transient_failures_bounded_across_service_restart(self):
  self.fail(TransientProviderError('temporary'))
  for n in range(1,6):
   self.s.recover();self.assertEqual(self.s.intent('b')['attempts'],n)
  self.assertEqual(self.s.status('b'),'review');self.s.recover();self.assertEqual(self.calls,5);replacement=ApplicationService.__new__(ApplicationService);replacement.db=self.db;replacement.worker=self.s.worker;replacement.bind=self.s.bind;replacement.recover();self.assertEqual(self.calls,5)
 def test_payment_pending_is_not_a_provider_failure(self):
  self.fail(PaymentPending())
  for _ in range(6):self.s.recover()
  self.assertEqual(self.s.intent('b')['attempts'],0);self.assertEqual(self.s.status('b'),'pending')
 def test_stale_failure_does_not_overwrite_new_checkout(self):
  def advanced(b):
   c=self.db();c.execute("UPDATE initial_checkout_intents SET checkout_id='cs_new',status='waiting' WHERE business_id='b'");c.commit();c.close();raise ReviewRequired('stale')
  self.s.bind=advanced;self.s.recover();self.assertEqual(self.s.intent('b')['checkout_id'],'cs_new');self.assertEqual(self.s.intent('b')['status'],'waiting')
 def test_http_error_classification(self):
  with patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')):
   for status in [400,401,403,404,409,429,500,503]:
    h=MockStripeHTTP(lambda *args:({'error':{'type':'invalid_request_error' if status<500 else 'api_error','message':'SYNTHETIC'}},status));t=StripeSdkTransport(MOCK_KEY,http_client=h)
    with self.subTest(status=status),self.assertRaises(TransientProviderError if status in [409,429,500,503] else ReviewRequired):t.request('get','/v1/account')
if __name__=='__main__':
 suite=unittest.TestSuite([NewAdapterChecks('test_request_managed_payments_disabled')]+[RetryChecks(n) for n in unittest.defaultTestLoader.getTestCaseNames(RetryChecks)]);r=unittest.TextTestRunner(verbosity=2).run(suite);sys.exit(0 if r.wasSuccessful() else 1)
