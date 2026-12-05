"""Synthetic Stripe API response shapes. Never actual Stripe account evidence."""
from copy import deepcopy
import json
from urllib.parse import urlsplit,parse_qs
from stripe._http_client import HTTPClient
from stripe import APIConnectionError
from stripe_initial_provider import API_VERSION
NOW=1796472000;END=1799150400

def synthetic_records(intent,legacy):
    amount=intent['approved_total'];price=intent['price_id'];product='prod_'+price
    c=deepcopy(legacy['checkout']);c.update(metadata={'aq_intent':intent['intent_id'],'aq_business':intent['business_id']},amount_subtotal=c['amount_total'],automatic_tax={'enabled':False},allow_promotion_codes=False,total_details={'amount_discount':0,'amount_tax':0,'amount_shipping':0})
    c.pop('account_scope',None);c.pop('price',None)
    listing=lambda a:{'object':'list','data':a,'has_more':False}
    p=dict(object='price',id=price,livemode=False,active=True,product=product,currency='usd',unit_amount=amount,type='recurring',billing_scheme='per_unit',recurring={'interval':'month','interval_count':1,'usage_type':'licensed'},tiers_mode=None,transform_quantity=None)
    customer=dict(object='customer',id=intent['customer_id'],livemode=False,deleted=False,balance=0,currency='usd')
    checkout_line=dict(object='item',id='li_'+intent['intent_id'],price={'id':price},quantity=1,currency='usd',amount_subtotal=amount,amount_total=amount,amount_tax=0,amount_discount=0)
    routes={('/v1/account'):dict(object='account',id=intent['account_scope']),'/v1/customers/'+customer['id']:customer,'/v1/prices/'+price:p,'/v1/checkout/sessions/'+c['id']:c,'/v1/checkout/sessions/'+c['id']+'/line_items':listing([checkout_line])}
    if 'invoice' not in legacy:return routes
    sub,inv,pi,ch=deepcopy(legacy['subscription']),deepcopy(legacy['invoice']),deepcopy(legacy['payment']),deepcopy(legacy['charge'])
    sid,invoiceid=sub['id'],inv['id'];itemid='si_'+intent['intent_id']
    item=dict(object='subscription_item',id=itemid,livemode=False,subscription=sid,price={'id':price},quantity=1,current_period_start=sub['period_start'],current_period_end=sub['period_end'],discounts=[],tax_rates=[])
    s=dict(object='subscription',id=sid,livemode=False,customer=sub['customer'],currency='usd',collection_method='charge_automatically',pending_update=None,latest_invoice=invoiceid,trial_end=None,discounts=None,default_tax_rates=[],billing_cycle_anchor=sub['anchor'],status=sub['status'])
    line=deepcopy(inv['lines']['data'][0]);rawline=dict(object='line_item',id=line['id'],livemode=False,currency=line['currency'],quantity=line['quantity'],amount=line['amount'],period=line['period'],discount_amounts=line['discounts'],taxes=line['taxes'],pretax_credit_amounts=[],parent={'type':'subscription_item_details','subscription_item_details':{'subscription':line['subscription'],'subscription_item':itemid,'proration':line['proration']}},pricing={'type':'price_details','price_details':{'price':line['price'],'product':product}})
    ip=inv['payments']['data'][0];allocation=dict(object='invoice_payment',id=ip['id'],livemode=False,invoice=invoiceid,currency=ip['currency'],amount_requested=ip['amount_requested'],amount_paid=ip['amount_paid'],status=ip['status'],payment={'type':'payment_intent','payment_intent':ip['payment_intent']},status_transitions={'paid_at':NOW if ip['status']=='paid' else None})
    invoice={k:inv[k] for k in ['id','object','livemode','customer','currency','billing_reason','subtotal','total','amount_due','amount_paid','amount_remaining','status','discounts']}
    invoice.update(parent={'type':'subscription_details','subscription_details':{'subscription':sid}},collection_method='charge_automatically',starting_balance=inv['credits'],pre_payment_credit_notes_amount=0,post_payment_credit_notes_amount=0,amount_overpaid=0,amount_shipping=0,total_taxes=inv['taxes'],on_behalf_of=None,status_transitions={'paid_at':NOW if inv['status']=='paid' else None})
    routes.update({'/v1/subscriptions/'+sid:s,'/v1/subscription_items':listing([item]),'/v1/invoices/'+invoiceid:invoice,'/v1/invoices/'+invoiceid+'/lines':listing([rawline]),'/v1/invoice_payments':listing([allocation]),'/v1/payment_intents/'+pi['id']:pi})
    if ch:routes['/v1/charges/'+ch['id']]=ch
    return routes


class MockStripeHTTP(HTTPClient):
    name='aeriquote-synthetic';mock_transport=True
    def __init__(self,handler):super().__init__(verify_ssl_certs=True);self.handler=handler;self.calls=[]
    def request(self,method,url,headers,post_data=None,*,_usage=None):
        parts=urlsplit(url);params=parse_qs(parts.query,keep_blank_values=True)
        if post_data:
            if isinstance(post_data,bytes):post_data=post_data.decode()
            params=parse_qs(post_data,keep_blank_values=True)
        safe_headers={k:v for k,v in (headers or {}).items() if k.lower() in ('stripe-version','idempotency-key')}
        self.calls.append({'method':method.lower(),'path':parts.path,'params':params,'headers':safe_headers})
        response=self.handler(method.lower(),parts.path,params,headers or {})
        if isinstance(response,tuple):data,code=response
        else:data,code=response,200
        return json.dumps(data),code,{'request-id':'req_SYNTHETIC_ONLY','stripe-version':API_VERSION}


def legacy_fixture(intent,*,paid=True):
    """Synthetic normalized records reused as input to current raw API shapes."""
    a=intent['approved_total'];k=intent['intent_id'];sub='sub_'+k;inv='in_'+k;pi='pi_'+k;ch='ch_'+k
    c=dict(object='checkout.session',id='cs_'+k,livemode=False,customer=intent['customer_id'],client_reference_id=k,mode='subscription',currency='usd',amount_total=a,status='complete' if paid else 'open',payment_status='paid' if paid else 'unpaid',subscription=sub,invoice=inv)
    listing=lambda rows:{'object':'list','has_more':False,'data':rows}
    return dict(checkout=c,subscription=dict(id=sub,customer=intent['customer_id'],period_start=NOW,period_end=END,anchor=NOW,status='active' if paid else 'incomplete'),invoice=dict(object='invoice',id=inv,livemode=False,customer=intent['customer_id'],currency='usd',billing_reason='subscription_create',subtotal=a,total=a,amount_due=a,amount_paid=a if paid else 0,amount_remaining=0 if paid else a,status='paid' if paid else 'open',discounts=[],credits=0,taxes=[],lines=listing([dict(id='il_'+k,price=intent['price_id'],subscription=sub,currency='usd',quantity=1,proration=False,period={'start':NOW,'end':END},amount=a,taxes=[],discounts=[])]),payments=listing([dict(id='inpay_'+k,payment_intent=pi,currency='usd',amount_requested=a,amount_paid=a if paid else 0,status='paid' if paid else 'open')])),payment=dict(object='payment_intent',id=pi,livemode=False,customer=intent['customer_id'],currency='usd',amount=a,amount_received=a if paid else 0,status='succeeded' if paid else 'requires_action',latest_charge=ch if paid else None),charge=dict(object='charge',id=ch,livemode=False,payment_intent=pi,customer=intent['customer_id'],currency='usd',amount=a,amount_captured=a,captured=True,paid=True,refunded=False,amount_refunded=0,disputed=False) if paid else None)


class DatabaseStripeHTTP(MockStripeHTTP):
    """Official SDK talks to this mock, which uses retained fictional DB records."""
    def __init__(self,db):
        from initial_subscription_fixture_provider import FixtureProvider
        self.db=db;self.fixture=FixtureProvider(db);super().__init__(self.handle)
    def handle(self,method,path,params,headers):
        if self.fixture._control()['unavailable']:return {'error':{'type':'api_error','message':'SYNTHETIC outage'}},503
        con=self.db()
        try:
            intents=[dict(x) for x in con.execute('SELECT * FROM initial_checkout_intents').fetchall()]
            records=[dict(x) for x in con.execute('SELECT * FROM fixture_provider_records').fetchall()]
        finally:con.close()
        if method=='post':
            key=params['client_reference_id'][0];intent=next(x for x in intents if x['intent_id']==key)
            require_key=next((v for k,v in headers.items() if k.lower()=='idempotency-key'),None)
            if require_key!=key:raise AssertionError('Missing stable SDK idempotency key')
            try:self.fixture.create_checkout(intent,idempotency_key=key)
            except TimeoutError as e:raise APIConnectionError('SYNTHETIC lost response') from e
            return synthetic_records(intent,self.fixture.retrieve_canonical('cs_fixture_'+__import__('hashlib').sha256(key.encode()).hexdigest()[:24]))[path+'/'+self.fixture.retrieve_checkout('cs_fixture_'+__import__('hashlib').sha256(key.encode()).hexdigest()[:24])['id']]
        if path=='/v1/account':return {'object':'account','id':'acct_fictional'}
        if path=='/v1/checkout/sessions':
            data=[]
            for record in records:
                intent=next(x for x in intents if x['intent_id']==record['intent_id'])
                if intent['customer_id']==params['customer'][0]:data.append(synthetic_records(intent,json.loads(record['payload']))['/v1/checkout/sessions/'+record['checkout_id']])
            return {'object':'list','has_more':False,'data':data}
        for intent in intents:
            record=next((x for x in records if x['intent_id']==intent['intent_id']),None)
            if not record:
                # Customer and price must be retrievable before Session creation.
                raw=synthetic_records(intent,{'checkout':legacy_fixture(intent)['checkout']})
            else:raw=synthetic_records(intent,json.loads(record['payload']))
            if path in raw:
                if path=='/v1/subscription_items' and raw[path]['data'][0]['subscription']!=params['subscription'][0]:continue
                if path=='/v1/invoice_payments' and raw[path]['data'][0]['invoice']!=params['invoice'][0]:continue
                return raw[path]
        return {'error':{'type':'invalid_request_error','message':'SYNTHETIC missing object'}},404
