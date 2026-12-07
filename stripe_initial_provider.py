"""Stripe17.1.0/API2026-11-18.endive initial-subscription adapter.

No environment credential discovery. Network AND writes default OFF. Tests inject
SDK HTTP responses; no real Stripe result or account compatibility is implied.
"""
from copy import deepcopy
from urllib.parse import quote,urlsplit,urlunsplit,parse_qsl,urlencode
import re,time,json,hashlib
from initial_subscription_reconciliation import PRICE_CENTS,ReviewRequired,PaymentPending
from stripe_fixture_boundary import require,number

API_VERSION='2026-11-18.endive'
SDK_VERSION='17.1.0'
MOCK_KEY='sk_test_AERIQUOTE_MOCK_NOT_VALID'

class AccessPaused(RuntimeError):pass
class TransientProviderError(RuntimeError):pass


def ref(value,prefix=None):
    value=value['id'] if isinstance(value,dict) else value
    require(isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_]{2,200}',value),'Invalid provider reference')
    if prefix:require(value.startswith(prefix),'Wrong provider reference type')
    return value


def obj(value,kind,identifier=None,*,test_parent=None):
    require(isinstance(value,dict) and value['object']==kind,'Wrong canonical object')
    if kind=='subscription_item':
        require(test_parent is not None and test_parent['object']=='subscription' and test_parent['livemode'] is False and ref(value['subscription'])==test_parent['id'],'Test subscription parent required')
        require(value.get('livemode',False) is False,'Live objects forbidden')
    elif kind!='account':require(value['livemode'] is False,'Live objects forbidden')
    if identifier is not None:require(value['id']==identifier,'Canonical identifier mismatch')
    return value


class StripeSdkTransport:
    """Public StripeClient.raw_request with pinned serialization/error handling.

    A mock HTTP client must explicitly identify itself and use an invalid sentinel
    key. Real transport cannot perform even reads unless allow_network is approved.
    No method exists here to pay/confirm/update a subscription or invoice.
    """
    def __init__(self,api_key,*,http_client=None,allow_network=False,allow_writes=False,allow_customer_creation=False):
        import stripe
        if stripe.VERSION!=SDK_VERSION:raise ValueError('Pinned SDK required')
        if not isinstance(api_key,str) or not api_key.startswith(('sk_test_','rk_test_')):raise ValueError('Sandbox key required')
        self.mock_only=bool(http_client is not None and getattr(http_client,'mock_transport',False) is True)
        if self.mock_only and api_key!=MOCK_KEY:raise ValueError('Mock transport requires invalid sentinel key')
        self.allow_network,self.allow_writes=allow_network,allow_writes
        self.allow_customer_creation=allow_customer_creation
        self.client=stripe.StripeClient(api_key,stripe_version=API_VERSION,http_client=http_client,
            verify_ssl_certs=True,max_network_retries=0)
    def request(self,method,path,params=None,*,idempotency_key=None):
        method=method.lower()
        if not self.mock_only and self.allow_network is not True:raise AccessPaused('Stripe access remains paused')
        allowed_posts={'/v1/checkout/sessions'}
        if self.allow_customer_creation is True:allowed_posts.add('/v1/customers')
        if method not in ('get','post') or (method=='post' and path not in allowed_posts):raise AccessPaused('Unsupported Stripe operation')
        if method=='post' and not self.mock_only and self.allow_writes is not True:raise AccessPaused('Stripe writes remain paused')
        args=dict(params or {})
        if idempotency_key:args['idempotency_key']=idempotency_key
        import stripe
        try:response=self.client.raw_request(method,path,**args)
        except stripe.StripeError as e:
            if isinstance(e,stripe.APIConnectionError) or getattr(e,'http_status',None) in (409,429) or (getattr(e,'http_status',0) or 0)>=500:
                raise TransientProviderError('Temporary provider failure') from e
            raise ReviewRequired('Provider configuration requires review') from e
        version=response.headers.get('stripe-version',response.headers.get('Stripe-Version'))
        if version is not None and version!=API_VERSION:raise ReviewRequired('Provider version mismatch')
        return deepcopy(response.data)


class StripeCreationGuard:
    """Durable unchanged request/age guard around Stripe's expiring idempotency."""
    def __init__(self,db,*,clock=time.time):self.db,self.clock=db,clock
    @staticmethod
    def initialize(con):
        con.execute('CREATE TABLE IF NOT EXISTS stripe_initial_creation_requests (\n            intent_id TEXT PRIMARY KEY,request_hash TEXT NOT NULL,first_attempt BIGINT NOT NULL)')
    def reserve(self,intent_id,request_hash):
        con=self.db();now=int(self.clock())
        try:
            con.execute('INSERT INTO stripe_initial_creation_requests VALUES(?,?,?) ON CONFLICT(intent_id) DO NOTHING',(intent_id,request_hash,now))
            row=con.execute('SELECT request_hash,first_attempt FROM stripe_initial_creation_requests WHERE intent_id=?',(intent_id,)).fetchone()
            require(row['request_hash']==request_hash,'Creation request changed')
            require(0<=now-row['first_attempt']<23*3600,'Uncertain checkout is too old for automatic POST retry')
            con.commit()
        except Exception:
            con.rollback();raise
        finally:con.close()


class StripeInitialProvider:
    """Real API retrieval/mapping logic, with a replaceable network boundary."""
    def __init__(self,transport,*,account_scope,catalog,intent_lookup,creation_guard,success_url,cancel_url):
        self.transport=transport;self.fixture_only=transport.mock_only
        self.creation_guard=creation_guard
        self.scope=ref(account_scope,'acct_');self.catalog=dict(catalog);self.lookup=intent_lookup
        require(set(self.catalog)==set(PRICE_CENTS) and len(set(self.catalog.values()))==3,'Server catalog required')
        for value in self.catalog.values():ref(value,'price_')
        for url in (success_url,cancel_url):
            parts=urlsplit(url);require(parts.scheme=='https' and bool(parts.hostname) and not parts.username and not parts.password,'Trusted HTTPS return URL required')
        self.success_url,self.cancel_url=success_url,cancel_url
    def _get(self,path,params=None):return self.transport.request('get',path,params)
    def _account(self):
        x=obj(self._get('/v1/account'),'account',self.scope)
        return x['id']
    def _list(self,path,params=None):
        args=dict(params or {},limit=100);rows=[];seen=set()
        for _ in range(20):
            page=self._get(path,args)
            require(page['object']=='list' and type(page['has_more']) is bool and isinstance(page['data'],list),'Malformed canonical pagination')
            for row in page['data']:
                key=ref(row);require(key not in seen,'Duplicate canonical list entry');seen.add(key);rows.append(row)
            if page['has_more'] is False:return rows
            require(bool(page['data']),'Incomplete empty provider page')
            args['starting_after']=ref(page['data'][-1])
        raise ReviewRequired('Provider pagination exceeds supported bound')
    def _customer(self,identifier):
        c=obj(self._get('/v1/customers/'+quote(ref(identifier,'cus_'),safe='')),'customer',identifier)
        require(c.get('deleted',False) is False and number(c['balance'])==0 and c['currency'] in (None,'usd'),'Customer balance/currency requires review')
        return c
    def _price(self,plan):
        p=obj(self._get('/v1/prices/'+self.catalog[plan]),'price',self.catalog[plan])
        require(p['active'] is True and p['currency']=='usd' and number(p['unit_amount'])==PRICE_CENTS[plan] and p['type']=='recurring' and p['billing_scheme']=='per_unit','Approved price mismatch')
        require(p['recurring']['interval']=='month' and p['recurring']['interval_count']==1 and p['recurring']['usage_type']=='licensed' and p['transform_quantity'] is None and p['tiers_mode'] is None,'Unsupported price contract')
        ref(p['product'],'prod_');return p
    def _intent(self,checkout):
        intent=self.lookup(checkout)
        require(isinstance(intent,dict) and intent['checkout_id']==checkout,'Server-owned intent required')
        require(intent['account_scope']==self.scope and intent['plan_code'] in self.catalog and intent['price_id']==self.catalog[intent['plan_code']] and number(intent['approved_total'])==PRICE_CENTS[intent['plan_code']],'Intent catalog/account mismatch')
        return intent
    def _session(self,c,intent,price):
        obj(c,'checkout.session')
        require(c['mode']=='subscription' and ref(c['customer'],'cus_')==intent['customer_id'] and c['client_reference_id']==intent['intent_id'],'Checkout owner/customer mismatch')
        require(c['metadata'].get('aq_intent')==intent['intent_id'] and c['metadata'].get('aq_business')==intent['business_id'],'Checkout metadata conflict')
        require(c['currency']=='usd' and number(c['amount_subtotal'])==number(c['amount_total'])==intent['approved_total'],'Checkout amount mismatch')
        require(c['automatic_tax']['enabled'] is False and c['allow_promotion_codes'] is not True and all(number(c['total_details'][k])==0 for k in ['amount_discount','amount_tax','amount_shipping']),'Checkout adjustments blocked')
        lines=self._list('/v1/checkout/sessions/'+ref(c['id'],'cs_')+'/line_items')
        require(len(lines)==1,'One Checkout item required');line=lines[0]
        require(ref(line['price'])==price['id'] and type(line['quantity']) is int and line['quantity']==1 and line['currency']=='usd' and all(number(line[k])==price['unit_amount'] for k in ['amount_subtotal','amount_total']) and number(line['amount_tax'])==number(line['amount_discount'])==0,'Checkout item mismatch')
        return dict(object='checkout.session',id=c['id'],livemode=False,account_scope=self.scope,customer=intent['customer_id'],client_reference_id=intent['intent_id'],mode='subscription',price=price['id'],currency='usd',amount_total=c['amount_total'],status=c['status'],payment_status=c['payment_status'],subscription=ref(c['subscription'],'sub_') if c['subscription'] else None,invoice=ref(c['invoice'],'in_') if c['invoice'] else None,url=c.get('url'))
    def create_customer(self,business,*,idempotency_key):
        require(isinstance(business,str) and 0<len(business)<=200,'Business reference required')
        require(idempotency_key=='aq_customer_'+business,'Stable customer request required')
        self._account()
        params={'metadata':{'aq_business':business,'aq_request':idempotency_key}}
        fingerprint=hashlib.sha256(json.dumps([self.scope,params],sort_keys=True,separators=(',',':')).encode()).hexdigest()
        self.creation_guard.reserve(idempotency_key,fingerprint)
        c=obj(self.transport.request('post','/v1/customers',params,idempotency_key=idempotency_key),'customer')
        ref(c['id'],'cus_')
        require(c.get('deleted',False) is False and c.get('metadata')==params['metadata'],'Customer creation binding mismatch')
        return {'id':c['id'],'account_scope':self.scope,'business_id':business,'livemode':False}

    def create_checkout(self,intent,*,idempotency_key):
        try:
            require(idempotency_key==intent['intent_id'] and intent['account_scope']==self.scope and self.catalog[intent['plan_code']]==intent['price_id'] and number(intent['approved_total'])==PRICE_CENTS[intent['plan_code']],'Server checkout intent mismatch')
            self._account();self._customer(intent['customer_id']);p=self._price(intent['plan_code'])
            parts=urlsplit(self.success_url)
            query=[(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True) if k!='intent']
            success_url=urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(query+[('intent',intent['intent_id'])]),parts.fragment))
            params=dict(mode='subscription',customer=intent['customer_id'],client_reference_id=intent['intent_id'],line_items=[{'price':p['id'],'quantity':1}],currency='usd',allowed_payment_method_types=['card'],managed_payments={'enabled':False},allow_promotion_codes=False,adaptive_pricing={'enabled':False},automatic_tax={'enabled':False},subscription_data={'metadata':{'aq_intent':intent['intent_id'],'aq_business':intent['business_id']},'default_tax_rates':[]},metadata={'aq_intent':intent['intent_id'],'aq_business':intent['business_id']},success_url=success_url,cancel_url=self.cancel_url)
            # Recover a previously created Session before any POST retry, even
            # after Stripe can prune its idempotency key (24h documented minimum).
            sessions=self._list('/v1/checkout/sessions',{'customer':intent['customer_id']})
            matches=[row for row in sessions if row.get('client_reference_id')==intent['intent_id']]
            require(len(matches)<=1,'Multiple Sessions for one server intent')
            if matches:return self._session(matches[0],intent,p)
            fingerprint=hashlib.sha256(json.dumps([self.scope,params],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            self.creation_guard.reserve(intent['intent_id'],fingerprint)
            c=self.transport.request('post','/v1/checkout/sessions',params,idempotency_key=idempotency_key)
            return self._session(c,intent,p)
        except (KeyError,ValueError,TypeError,IndexError) as e:raise ReviewRequired('Checkout provider facts require review') from e
    def retrieve_invoice_identity(self,invoice):
        """Read-only index lookup; never sufficient evidence for a grant."""
        try:
            self._account();identifier=ref(invoice,'in_')
            i=obj(self._get('/v1/invoices/'+identifier),'invoice',identifier)
            require(i['currency']=='usd' and i['billing_reason']=='subscription_create','Initial invoice identity required')
            if i['status'] in ('draft','open'):raise PaymentPending()
            require(i['status']=='paid','Initial paid invoice identity required')
            return {'customer_id':ref(i['customer'],'cus_'),'account_scope':self.scope}
        except (KeyError,ValueError,TypeError,IndexError) as e:
            raise ReviewRequired('Invoice identity requires review') from e

    def retrieve_checkout(self,checkout):
        try:
            intent=self._intent(checkout);self._account();self._customer(intent['customer_id']);p=self._price(intent['plan_code'])
            c=obj(self._get('/v1/checkout/sessions/'+ref(checkout,'cs_')),'checkout.session',checkout)
            return self._session(c,intent,p)
        except (KeyError,ValueError,TypeError,IndexError) as e:raise ReviewRequired('Checkout provider facts require review') from e
    def retrieve_canonical(self,checkout):
        try:return self._canonical(checkout)
        except PaymentPending:raise
        except (KeyError,ValueError,TypeError,IndexError) as e:raise ReviewRequired('Authoritative Stripe facts require review') from e
    def _canonical(self,checkout):
        intent=self._intent(checkout);c=self.retrieve_checkout(checkout)
        if not c['subscription'] or not c['invoice']:raise PaymentPending()
        p=self._price(intent['plan_code']);subid=c['subscription'];invoiceid=c['invoice'];amount=p['unit_amount']
        s=obj(self._get('/v1/subscriptions/'+subid),'subscription',subid)
        require(ref(s['customer'])==intent['customer_id'] and s['currency']=='usd' and s['collection_method']=='charge_automatically' and s['pending_update'] is None and ref(s['latest_invoice'])==invoiceid and s['trial_end'] is None and not s['discounts'] and not s['default_tax_rates'],'Subscription mismatch/adjustment')
        items=self._list('/v1/subscription_items',{'subscription':subid});require(len(items)==1,'One subscription item required');item=obj(items[0],'subscription_item',test_parent=s)
        require(ref(item['subscription'])==subid and ref(item['price'])==p['id'] and type(item['quantity']) is int and item['quantity']==1 and not item['discounts'] and not item['tax_rates'],'Subscription item mismatch')
        start,end=number(item['current_period_start']),number(item['current_period_end']);require(0<start<end and number(s['billing_cycle_anchor'])==start,'Initial period/anchor mismatch')
        i=obj(self._get('/v1/invoices/'+invoiceid),'invoice',invoiceid)
        require(ref(i['customer'])==intent['customer_id'] and i['parent']['type']=='subscription_details' and ref(i['parent']['subscription_details']['subscription'])==subid and i['currency']=='usd' and i['collection_method']=='charge_automatically' and i['billing_reason']=='subscription_create','Initial invoice binding mismatch')
        require(all(number(i[k])==amount for k in ['subtotal','total','amount_due']) and all(number(i[k])==0 for k in ['starting_balance','pre_payment_credit_notes_amount','post_payment_credit_notes_amount','amount_overpaid','amount_shipping']) and not i['discounts'] and not i['total_taxes'] and i['on_behalf_of'] is None,'Adjusted invoice unsupported')
        lines=self._list('/v1/invoices/'+invoiceid+'/lines');require(len(lines)==1,'Single initial invoice line required');line=obj(lines[0],'line_item')
        details=line['parent']['subscription_item_details']
        require(line['parent']['type']=='subscription_item_details' and ref(details['subscription'])==subid and ref(details['subscription_item'])==item['id'] and details['proration'] is False,'Initial invoice line parent mismatch')
        require(line['pricing']['type']=='price_details' and ref(line['pricing']['price_details']['price'])==p['id'] and ref(line['pricing']['price_details']['product'])==ref(p['product']) and line['currency']=='usd' and number(line['quantity'])==1 and number(line['amount'])==amount and line['period']=={'start':start,'end':end} and not line['discount_amounts'] and not line['taxes'] and not line['pretax_credit_amounts'],'Invoice line amount/period/adjustment mismatch')
        payments=self._list('/v1/invoice_payments',{'invoice':invoiceid});require(len(payments)==1,'Single complete payment allocation required');ip=obj(payments[0],'invoice_payment')
        require(ref(ip['invoice'])==invoiceid and ip['currency']=='usd' and number(ip['amount_requested'])==amount and ip['payment']['type']=='payment_intent','Invoice payment allocation mismatch')
        piid=ref(ip['payment']['payment_intent'],'pi_');pi=obj(self._get('/v1/payment_intents/'+piid),'payment_intent',piid)
        require(ref(pi['customer'])==intent['customer_id'] and pi['currency']=='usd' and number(pi['amount'])==amount,'PaymentIntent mismatch')
        if pi['status']!='succeeded':
            require(pi['status'] in ['requires_action','requires_payment_method','requires_confirmation','processing'] and i['status']=='open' and ip['status']=='open' and number(i['amount_paid'])==number(pi['amount_received'])==0 and number(i['amount_remaining'])==amount and ip['amount_paid'] in (None,0),'Conflicting unpaid payment')
            raise PaymentPending()
        require(s['status']=='active' and c['status']=='complete' and c['payment_status']=='paid' and i['status']=='paid' and ip['status']=='paid' and number(i['amount_paid'])==number(ip['amount_paid'])==number(pi['amount_received'])==amount and number(i['amount_remaining'])==0,'Payment not fully settled')
        require(0<number(i['status_transitions']['paid_at']) and i['status_transitions']['paid_at']==ip['status_transitions']['paid_at'],'Paid timestamp mismatch')
        chargeid=ref(pi['latest_charge'],'ch_');ch=obj(self._get('/v1/charges/'+chargeid),'charge',chargeid)
        require(ref(ch['payment_intent'])==piid and ref(ch['customer'])==intent['customer_id'] and ch['currency']=='usd' and number(ch['amount'])==number(ch['amount_captured'])==amount and ch['paid'] is True and ch['captured'] is True and ch['refunded'] is False and number(ch['amount_refunded'])==0 and ch['disputed'] is False,'Charge/refund/dispute requires review')
        listing=lambda a:{'object':'list','has_more':False,'data':a}
        return dict(canonical_contract='initial-payment-v1',stripe_api_version=API_VERSION,account_scope=self.scope,checkout=c,
            subscription=dict(object='subscription',id=subid,customer=intent['customer_id'],livemode=False,pending_update=None,items=listing([{'id':item['id'],'price':p['id'],'quantity':1}]),period_start=start,period_end=end,anchor=s['billing_cycle_anchor'],status=s['status']),
            invoice=dict(object='invoice',id=invoiceid,customer=intent['customer_id'],subscription=subid,livemode=False,currency='usd',billing_reason=i['billing_reason'],lines=listing([{'id':line['id'],'price':p['id'],'subscription':subid,'invoice':invoiceid,'currency':'usd','quantity':1,'proration':False,'period':line['period'],'amount':amount,'taxes':[],'discounts':[]}]),payments=listing([{'id':ip['id'],'invoice':invoiceid,'payment_intent':piid,'currency':'usd','amount_requested':amount,'amount_paid':amount,'status':'paid'}]),taxes=[],discounts=[],credits=0,subtotal=amount,total=amount,amount_due=amount,amount_paid=amount,amount_remaining=0,status='paid'),
            price=dict(object='price',id=p['id'],livemode=False,currency='usd',unit_amount=amount,recurring={'interval':'month','interval_count':1}),payment=pi,charge=ch)
