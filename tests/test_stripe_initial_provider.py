"""Official SDK serialization + mocked Stripe HTTP. No actual Stripe results."""
from copy import deepcopy
from unittest.mock import patch
import unittest,socket,json
from stripe_initial_provider import *
from stripe_sdk_mock import MockStripeHTTP,synthetic_records,legacy_fixture,NOW
from initial_subscription_application import CanonicalVerifier

class MemoryGuard:
    def __init__(self):self.items={};self.now=NOW
    def reserve(self,key,fingerprint):
        if key not in self.items:self.items[key]=(fingerprint,self.now)
        old,at=self.items[key];require(old==fingerprint and 0<=self.now-at<23*3600,'Creation guard review')

class Tests(unittest.TestCase):
    def setUp(self):
        self.block=patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden in mocked adapter test'));self.block.start();self.addCleanup(self.block.stop)
        self.intent=dict(business_id='qa-fictional-owner',intent_id='aqi_adapter',account_scope='acct_fictional',customer_id='cus_fictional',plan_code='basic',price_id='price_basic',approved_total=2900,checkout_id='cs_aqi_adapter')
        self.catalog={p:'price_'+p for p in PRICE_CENTS};self.raw=synthetic_records(self.intent,legacy_fixture(self.intent));self.created=False;self.pages={};self.fail_path=None;self.guard=MemoryGuard()
        self.http=MockStripeHTTP(self.handle);self.transport=StripeSdkTransport(MOCK_KEY,http_client=self.http)
        self.adapter=self.make();self.binding=dict(business_id=self.intent['business_id'],account_scope='acct_fictional',customer_id='cus_fictional',checkout_id='cs_aqi_adapter',subscription_id='sub_aqi_adapter',invoice_id='in_aqi_adapter',price_id='price_basic',plan_code='basic',approved_total=2900)
    def make(self):return StripeInitialProvider(self.transport,account_scope='acct_fictional',catalog=self.catalog,intent_lookup=lambda key:dict(self.intent) if key==self.intent['checkout_id'] else None,creation_guard=self.guard,success_url='https://qa.example.invalid/subscription/return',cancel_url='https://qa.example.invalid/cancel')
    def handle(self,method,path,params,headers):
        if path==self.fail_path:return {'error':{'type':'api_error','message':'SYNTHETIC provider failure'}},503
        if method=='post':self.created=True;return self.raw['/v1/checkout/sessions/cs_aqi_adapter']
        if path=='/v1/checkout/sessions':return {'object':'list','has_more':False,'data':[self.raw['/v1/checkout/sessions/cs_aqi_adapter']] if self.created else []}
        if path in self.pages:return self.pages[path][1 if 'starting_after' in params else 0]
        return deepcopy(self.raw[path])
    def facts(self):return CanonicalVerifier(self.adapter).retrieve_initial_payment(self.binding,{'event_type':'invoice.paid','object_id':'in_aqi_adapter'})
    def test_pinned_sdk_and_initial_facts(self):
        f=self.facts();self.assertEqual((f.invoice,f.price,f.amount_paid,f.period_start),('in_aqi_adapter','price_basic',2900,NOW))
        for call in self.http.calls:self.assertEqual(next(v for k,v in call['headers'].items() if k.lower()=='stripe-version'),API_VERSION)
        self.assertTrue(all(c['method']=='get' for c in self.http.calls))
    def test_checkout_request_supported_params_stable_key_and_no_recreate(self):
        first=self.adapter.create_checkout(self.intent,idempotency_key='aqi_adapter');second=self.adapter.create_checkout(self.intent,idempotency_key='aqi_adapter')
        self.assertEqual(first['id'],second['id']);posts=[x for x in self.http.calls if x['method']=='post'];self.assertEqual(len(posts),1)
        post=posts[0];self.assertEqual(post['params']['allowed_payment_method_types[0]'],['card']);self.assertEqual(post['params']['adaptive_pricing[enabled]'],['false']);self.assertEqual(post['params']['automatic_tax[enabled]'],['false'])
        self.assertEqual(next(v for k,v in post['headers'].items() if k.lower()=='idempotency-key'),'aqi_adapter')
        import stripe
        self.assertTrue({'mode','customer','client_reference_id','line_items','allowed_payment_method_types','adaptive_pricing','automatic_tax','subscription_data','success_url'}<=set(stripe.params.checkout.SessionCreateParams.__annotations__))
    def test_paused_network_and_writes_are_distinct(self):
        paused=StripeSdkTransport('sk_test_INVALID_UNUSED')
        with self.assertRaises(AccessPaused):paused.request('get','/v1/account')
        read_only=StripeSdkTransport('sk_test_INVALID_UNUSED',allow_network=True)
        with self.assertRaises(AccessPaused):read_only.request('post','/v1/checkout/sessions')
        with self.assertRaises(ValueError):StripeSdkTransport('sk_live_INVALID')
        with self.assertRaises(AccessPaused):self.transport.request('post','/v1/invoices/in_fake/pay')
    def test_creation_age_and_request_drift_fail_closed(self):
        self.adapter.create_checkout(self.intent,idempotency_key='aqi_adapter');self.created=False;self.guard.now+=24*3600
        with self.assertRaises(ReviewRequired):self.adapter.create_checkout(self.intent,idempotency_key='aqi_adapter')
        self.assertEqual(len([x for x in self.http.calls if x['method']=='post']),1)
        self.guard.now=NOW;self.adapter.success_url='https://qa.example.invalid/different'
        with self.assertRaises(ReviewRequired):self.adapter.create_checkout(self.intent,idempotency_key='aqi_adapter')
    def test_customer_account_and_canonical_mismatch_matrix(self):
        cases=[('/v1/account',['id'],'acct_wrong'),('/v1/customers/cus_fictional',['deleted'],True),('/v1/customers/cus_fictional',['balance'],1),('/v1/customers/cus_fictional',['currency'],'cad'),('/v1/prices/price_basic',['unit_amount'],5900),('/v1/prices/price_basic',['recurring','interval'],'year'),('/v1/checkout/sessions/cs_aqi_adapter',['metadata','aq_business'],'other'),('/v1/subscriptions/sub_aqi_adapter',['customer'],'cus_other'),('/v1/subscriptions/sub_aqi_adapter',['pending_update'],{}),('/v1/invoices/in_aqi_adapter',['parent','subscription_details','subscription'],'sub_other'),('/v1/invoices/in_aqi_adapter',['billing_reason'],'subscription_update'),('/v1/invoices/in_aqi_adapter',['starting_balance'],1),('/v1/invoices/in_aqi_adapter',['total_taxes'],[{'amount':1}]),('/v1/payment_intents/pi_aqi_adapter',['customer'],'cus_other'),('/v1/payment_intents/pi_aqi_adapter',['amount_received'],1),('/v1/charges/ch_aqi_adapter',['refunded'],True),('/v1/charges/ch_aqi_adapter',['disputed'],True),('/v1/charges/ch_aqi_adapter',['amount_captured'],1)]
        original=deepcopy(self.raw)
        for path,keys,value in cases:
            with self.subTest(path=path,field=keys):
                self.raw=deepcopy(original);target=self.raw[path]
                for key in keys[:-1]:target=target[key]
                target[keys[-1]]=value
                with self.assertRaises(ReviewRequired):self.facts()
    def test_invoice_line_and_allocation_mismatch_matrix(self):
        original=deepcopy(self.raw)
        for path,keys,value in [('/v1/invoices/in_aqi_adapter/lines',['pricing','price_details','price'],'price_pro'),('/v1/invoices/in_aqi_adapter/lines',['period','end'],NOW+1),('/v1/invoices/in_aqi_adapter/lines',['parent','subscription_item_details','proration'],True),('/v1/invoice_payments',['payment','type'],'payment_record'),('/v1/invoice_payments',['amount_paid'],1)]:
            self.raw=deepcopy(original);target=self.raw[path]['data'][0]
            for key in keys[:-1]:target=target[key]
            target[keys[-1]]=value
            with self.subTest(field=keys),self.assertRaises(ReviewRequired):self.facts()
    def test_complete_pagination_and_duplicate_empty_pages(self):
        path='/v1/invoice_payments';row=self.raw[path]['data'][0]
        self.pages[path]=[{'object':'list','has_more':True,'data':[row]},{'object':'list','has_more':False,'data':[]}]
        self.assertEqual(self.facts().amount_paid,2900);self.assertTrue(any(x['params'].get('starting_after')==[row['id']] for x in self.http.calls))
        self.pages[path][1]['data']=[row]
        with self.assertRaises(ReviewRequired):self.facts()
        self.pages[path][0]['data']=[]
        with self.assertRaises(ReviewRequired):self.facts()
    def test_unpaid_authentication_and_session_success_are_not_payment(self):
        self.raw=synthetic_records(self.intent,legacy_fixture(self.intent,paid=False));self.raw['/v1/checkout/sessions/cs_aqi_adapter']['payment_status']='paid'
        with self.assertRaises(PaymentPending):self.facts()
    def test_provider_error_propagates_for_durable_retry(self):
        self.fail_path='/v1/invoices/in_aqi_adapter'
        import stripe
        with self.assertRaises(TransientProviderError):self.facts()
        self.fail_path=None;self.assertEqual(self.facts().amount_paid,2900)
    def test_missing_fields_live_objects_and_latest_price_rejected(self):
        original=deepcopy(self.raw)
        del self.raw['/v1/subscriptions/sub_aqi_adapter']['pending_update']
        with self.assertRaises(ReviewRequired):self.facts()
        self.raw=deepcopy(original);self.raw['/v1/invoices/in_aqi_adapter']['livemode']=True
        with self.assertRaises(ReviewRequired):self.facts()
        self.raw=deepcopy(original);self.raw['/v1/subscription_items']['data'][0]['price']={'id':'price_pro'}
        with self.assertRaises(ReviewRequired):self.facts()
if __name__=='__main__':unittest.main(verbosity=2)
