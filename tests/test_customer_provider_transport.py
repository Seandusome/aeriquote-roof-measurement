import sys,json,unittest,tempfile,sqlite3,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import stripe
from stripe_initial_provider import StripeSdkTransport,StripeInitialProvider,StripeCreationGuard,MOCK_KEY,AccessPaused,ReviewRequired,API_VERSION
class MockHTTP(stripe.HTTPClient):
    mock_transport=True;name='fictional-local'
    def __init__(self):super().__init__();self.calls=[]
    def request(self,method,url,headers,post_data=None,**kwargs):
        self.calls.append((method,url,dict(headers),post_data))
        data={'object':'account','id':'acct_fictional'} if url.endswith('/account') else {'object':'customer','id':'cus_fictional','livemode':False,'metadata':{'aq_business':'fictional-owner','aq_request':'aq_customer_fictional-owner'}}
        return json.dumps(data),200,{'stripe-version':API_VERSION}
class ProviderTransport(unittest.TestCase):
    def test_pinned_sdk_customer_metadata_and_idempotency(self):
        h=MockHTTP();t=StripeSdkTransport(MOCK_KEY,http_client=h,allow_customer_creation=True)
        class Guard:
            def reserve(self,key,fingerprint):self.key=key;self.fingerprint=fingerprint
        guard=Guard();p=StripeInitialProvider(t,account_scope='acct_fictional',catalog={x:'price_'+x for x in ('basic','pro','business')},intent_lookup=lambda _:None,creation_guard=guard,success_url='https://example.invalid/subscription/return',cancel_url='https://example.invalid/cancel')
        self.assertEqual(p.create_customer('fictional-owner',idempotency_key='aq_customer_fictional-owner')['id'],'cus_fictional')
        method,url,headers,body=h.calls[-1];self.assertEqual(method,'post');self.assertEqual(headers['Idempotency-Key'],'aq_customer_fictional-owner')
        from urllib.parse import parse_qs
        self.assertEqual(parse_qs(body)['metadata[aq_business]'],['fictional-owner']);self.assertEqual(headers['Stripe-Version'],API_VERSION)
    def test_customer_writes_off_by_default_and_payment_unsupported(self):
        t=StripeSdkTransport(MOCK_KEY,http_client=MockHTTP())
        with self.assertRaises(AccessPaused):t.request('post','/v1/customers',{})
        with self.assertRaises(AccessPaused):t.request('post','/v1/invoices/in_fictional/pay',{})
    def test_durable_guard_blocks_old_or_changed_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            class C:
                def __init__(self):self.raw=sqlite3.connect(tmp+'/guard.db');self.raw.row_factory=sqlite3.Row
                def execute(self,*a):return self.raw.execute(*a)
                def commit(self):self.raw.commit()
                def rollback(self):self.raw.rollback()
                def close(self):self.raw.close()
            c=C();StripeCreationGuard.initialize(c);c.commit();c.close()
            now=[100000];g=StripeCreationGuard(C,clock=lambda:now[0]);g.reserve('aq_customer_fictional-owner','same');g.reserve('aq_customer_fictional-owner','same')
            with self.assertRaises(ValueError):g.reserve('aq_customer_fictional-owner','different')
            now[0]+=23*3600
            with self.assertRaises(ValueError):g.reserve('aq_customer_fictional-owner','same')
if __name__=='__main__':unittest.main(verbosity=2)
