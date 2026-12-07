"""Default-OFF local QA application integration. Provider transport is explicitly gated."""
import hmac,secrets,json,uuid
from dataclasses import asdict
from flask import request,session,jsonify
from account_credits import lock_account,settings
from payment_free_orders import owner as verify_active_owner
from initial_subscription_reconciliation import Reconciler,PaidFacts,PRICE_CENTS,ReviewRequired,PaymentPending
from subscription_webhook_inbox import Inbox,register_test_intake
from stripe_fixture_boundary import listed,number,require

HOOK='/qa/initial-subscription/webhook'
BASE='/api/subscriptions/initial'


def initialize(con):
    con.execute('''CREATE TABLE IF NOT EXISTS initial_checkout_customers (
        business_id TEXT PRIMARY KEY,account_scope TEXT NOT NULL,customer_id TEXT NOT NULL,
        UNIQUE(account_scope,customer_id))''')
    con.execute('''CREATE TABLE IF NOT EXISTS initial_checkout_intents (
        business_id TEXT PRIMARY KEY,intent_id TEXT UNIQUE NOT NULL,account_scope TEXT NOT NULL,
        customer_id TEXT NOT NULL,plan_code TEXT NOT NULL,price_id TEXT NOT NULL,
        approved_total INTEGER NOT NULL,checkout_id TEXT UNIQUE,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0)''')


class CanonicalVerifier:
    """Verify retrieved fixture-contract objects, never request or webhook bodies.

    Generic validators reused from the earlier recorded-object boundary; its old
    pinned normalize() is NOT called or relabelled as a newer Stripe contract.
    Real Stripe retrieval is separate; actual account verification remains pending.
    """
    def __init__(self,provider):self.provider=provider
    def retrieve_initial_payment(self,binding,receipt):
        x=self.provider.retrieve_canonical(binding['checkout_id'])
        try:
            if x.get('canonical_contract') is not None:
                require(x['canonical_contract']=='initial-payment-v1' and x['stripe_api_version']=='2026-11-18.endive','Pinned canonical contract required')
            else:
                require(self.provider.fixture_only is True and x['fixture_contract']=='initial-canonical-v1','Explicit fixture contract required')
            c,s,i,p,pay,charge=x['checkout'],x['subscription'],x['invoice'],x['price'],x['payment'],x['charge']
            require(x['account_scope']==binding['account_scope'],'Account context mismatch')
            require(all(o['livemode'] is False for o in [c,s,i,p,pay]),'Test objects required')
            require(c['object']=='checkout.session' and c['id']==binding['checkout_id'] and c['mode']=='subscription','Checkout mismatch')
            require(c['customer']==s['customer']==i['customer']==pay['customer']==binding['customer_id'],'Customer mismatch')
            require(c['subscription']==s['id']==i['subscription']==binding['subscription_id'] and c['invoice']==i['id']==binding['invoice_id'],'Invoice/subscription mismatch')
            require(p['object']=='price' and p['id']==binding['price_id'] and p['currency']=='usd' and p['unit_amount']==binding['approved_total'] and p['recurring']=={'interval':'month','interval_count':1},'USD recurring price mismatch')
            items=listed(s['items']);lines=listed(i['lines']);payments=listed(i['payments'])
            require(len(items)==len(lines)==len(payments)==1,'Complete single-item invoice required')
            item,line,allocation=items[0],lines[0],payments[0]
            require(s['object']=='subscription' and i['object']=='invoice' and s['pending_update'] is None and item['price']==p['id'] and type(item['quantity']) is int and item['quantity']==1,'Subscription price mismatch')
            require(line['price']==p['id'] and line['subscription']==s['id'] and line['invoice']==i['id'] and line['currency']=='usd' and type(line['quantity']) is int and line['quantity']==1 and line['proration'] is False,'Invoice line mismatch')
            require(line['period']=={'start':s['period_start'],'end':s['period_end']} and line['amount']==p['unit_amount'],'Line period/amount mismatch')
            require(not line['taxes'] and not line['discounts'] and not i['taxes'] and not i['discounts'] and number(i['credits'])==0,'Adjusted invoice blocked')
            require(all(number(i[k])==p['unit_amount'] for k in ['subtotal','total','amount_due']),'Invoice total mismatch')
            require(all(o['currency']=='usd' for o in [i,pay,allocation]) and pay['object']=='payment_intent' and allocation['invoice']==i['id'] and allocation['payment_intent']==pay['id'] and allocation['amount_requested']==i['total'] and pay['amount']==i['total'],'Payment allocation mismatch')
            succeeded=pay['status']=='succeeded'
            if succeeded:
                require(c['status']=='complete' and c['payment_status']=='paid','Checkout not paid')
                require(i['status']=='paid' and i['amount_paid']==i['total'] and i['amount_remaining']==0 and pay['amount_received']==i['total'] and allocation['status']=='paid' and allocation['amount_paid']==i['total'],'Payment not settled')
                require(charge is not None and charge['object']=='charge' and charge['livemode'] is False and charge['id']==pay['latest_charge'] and charge['payment_intent']==pay['id'] and charge['customer']==binding['customer_id'] and charge['currency']=='usd' and number(charge['amount_captured'])==i['total'] and charge['amount']==i['total'] and charge['captured'] is True and charge['paid'] is True and charge['refunded'] is False and charge['amount_refunded']==0 and charge['disputed'] is False,'Charge not safely settled')
            else:
                require(pay['status'] in ['processing','requires_action','requires_payment_method'] and i['status']=='open' and i['amount_paid']==0 and pay['amount_received']==0 and charge is None,'Conflicting unpaid facts')
            if not succeeded:raise PaymentPending()
            return PaidFacts(x['account_scope'],c['customer'],c['id'],s['id'],i['id'],p['id'],'usd',number(p['unit_amount']),number(i['amount_paid']),number(i['amount_remaining']),number(s['period_start']),number(s['period_end']),number(s['anchor']),i['status'],s['status'],'succeeded' if succeeded else 'pending',i['billing_reason'],False)
        except (KeyError,TypeError,ValueError,IndexError) as e:raise ReviewRequired('Canonical objects need review') from e


class ApplicationService:
    def __init__(self,db,provider,catalog,scope,clock):
        self.db,self.provider,self.catalog,self.scope=db,provider,dict(catalog),scope
        self.worker=Reconciler(db,CanonicalVerifier(provider),catalog,clock=clock)
    def create(self,business,plan):
        if plan not in PRICE_CENTS:raise ReviewRequired('Approved plan required')
        con=self.db()
        try:
            lock_account(con,business);verify_active_owner(con,business,business)
            owner=con.execute('SELECT plan_code FROM dealers WHERE id=?',(business,)).fetchone()
            if owner['plan_code'] not in ('trial','free') or settings(con,business)['complimentary']:
                raise ReviewRequired('New subscription only; upgrades unavailable')
            customer=con.execute('SELECT * FROM initial_checkout_customers WHERE business_id=? AND account_scope=?',(business,self.scope)).fetchone()
            if not customer:raise ReviewRequired('Server-owned customer mapping required')
            old=con.execute('SELECT * FROM initial_checkout_intents WHERE business_id=?',(business,)).fetchone()
            if old and old['plan_code']!=plan:raise ReviewRequired('Existing checkout must be reconciled first')
            if not old:
                con.execute('''INSERT INTO initial_checkout_intents(business_id,intent_id,account_scope,customer_id,plan_code,price_id,approved_total,checkout_id,status) VALUES(?,?,?,?,?,?,?,NULL,'pending')''',(business,'aqi_'+uuid.uuid4().hex,self.scope,customer['customer_id'],plan,self.catalog[plan],PRICE_CENTS[plan]))
            con.commit()
        except Exception:
            con.rollback();raise
        finally:con.close()
        return self._run_provider(business,lambda:self.ensure_checkout(business))
    def _run_provider(self,business,operation):
        snapshot=self.intent(business)
        try:return operation()
        except PaymentPending:raise
        except Exception as error:
            from stripe_initial_provider import TransientProviderError
            transient=isinstance(error,(TransientProviderError,TimeoutError,ConnectionError))
            con=self.db()
            try:
                lock_account(con,business)
                current=con.execute('SELECT * FROM initial_checkout_intents WHERE business_id=?',(business,)).fetchone()
                if current and snapshot and self.same_purchase(current,snapshot) and current['checkout_id']==snapshot['checkout_id']:
                    attempts=current['attempts']+1 if transient else current['attempts']
                    review=not transient or attempts>=5 or current['status']=='review'
                    con.execute('UPDATE initial_checkout_intents SET attempts=?,status=? WHERE business_id=?',(attempts,'review' if review else current['status'],business));con.commit()
                else:review=False
            except Exception:
                con.rollback();raise
            finally:con.close()
            if review:raise ReviewRequired('Provider processing requires review') from error
            raise

    def intent(self,business):
        con=self.db()
        try:
            row=con.execute('SELECT * FROM initial_checkout_intents WHERE business_id=?',(business,)).fetchone()
            return dict(row) if row else None
        finally:con.close()
    def status(self,business):
        intent=self.intent(business)
        if not intent:return 'not_started'
        con=self.db()
        try:
            grant=con.execute('SELECT price_id FROM initial_subscription_grants WHERE business_id=?',(business,)).fetchone()
            return 'active' if grant and grant['price_id']==intent['price_id'] else intent['status']
        finally:con.close()

    @staticmethod
    def same_purchase(left,right):
        fields=('business_id','intent_id','account_scope','customer_id','plan_code','price_id','approved_total')
        return all(left[key]==right[key] for key in fields)

    def ensure_checkout(self,business):
        intent=self.intent(business)
        if intent['status']=='review':raise ReviewRequired('Checkout requires review')
        if intent['checkout_id']:return intent
        # Persist intent first; use its stable key for ALL provider retries.
        checkout=self.provider.create_checkout(intent,idempotency_key=intent['intent_id'])
        self._check_checkout(intent,checkout)
        con=self.db()
        try:
            lock_account(con,business)
            row=con.execute('SELECT * FROM initial_checkout_intents WHERE business_id=? FOR UPDATE',(business,)).fetchone()
            if not self.same_purchase(row,intent) or row['checkout_id'] not in (None,checkout['id']):raise ReviewRequired('Intent changed')
            con.execute("UPDATE initial_checkout_intents SET checkout_id=?,status='waiting' WHERE business_id=?",(checkout['id'],business));con.commit()
        finally:con.close()
        return self.intent(business)
    def _check_checkout(self,intent,c):
        require(c['object']=='checkout.session' and c['livemode'] is False and c['account_scope']==intent['account_scope'] and c['customer']==intent['customer_id'] and c['client_reference_id']==intent['intent_id'] and c['mode']=='subscription' and c['price']==intent['price_id'] and c['currency']=='usd' and c['amount_total']==intent['approved_total'],'Checkout binding mismatch')
    def bind(self,business):
        intent=self.ensure_checkout(business);c=self.provider.retrieve_checkout(intent['checkout_id']);self._check_checkout(intent,c)
        if not c.get('subscription') or not c.get('invoice'):raise PaymentPending()
        # Verify every canonical object BEFORE persisting a payment binding.
        binding=dict(business_id=business,account_scope=self.scope,customer_id=intent['customer_id'],checkout_id=c['id'],subscription_id=c['subscription'],invoice_id=c['invoice'],price_id=intent['price_id'],plan_code=intent['plan_code'],approved_total=intent['approved_total'])
        receipt={'object_id':c['invoice'],'event_type':'invoice.paid'}
        facts=self.worker.provider.retrieve_initial_payment(binding,receipt)
        try:self.worker._validate(binding,receipt,facts)
        except Exception as e:
            if not isinstance(e,PaymentPending):raise
        con=self.db()
        try:
            lock_account(con,business)
            current=con.execute('SELECT * FROM initial_checkout_intents WHERE business_id=? FOR UPDATE',(business,)).fetchone()
            if not self.same_purchase(current,intent) or current['checkout_id']!=intent['checkout_id'] or current['status']=='review':raise ReviewRequired('Checkout intent changed')
            existing=con.execute('SELECT * FROM initial_subscription_bindings WHERE business_id=?',(business,)).fetchone()
            if existing and dict(existing)!=binding:raise ReviewRequired('Existing binding protected')
            if not existing:con.execute('INSERT INTO initial_subscription_bindings VALUES(?,?,?,?,?,?,?,?,?)',tuple(binding.values()))
            con.commit()
        finally:con.close()
        return 'bound'
    def pending_business_for_invoice(self,event):
        """Find a server-owned intent from a retrieved invoice, not its snapshot.

        Used only to schedule the existing bind/canonical-verification path.
        No Checkout creation, binding or allowance change occurs here.
        """
        if not hasattr(self.provider,'retrieve_invoice_identity'):return None
        con=self.db()
        try:
            r=con.execute('SELECT * FROM initial_subscription_inbox WHERE account_scope=? AND event_id=?',(self.scope,event)).fetchone()
            if not r or r['event_type']!='invoice.paid':return None
            invoice=r['object_id']
        finally:con.close()
        identity=self.provider.retrieve_invoice_identity(invoice)
        require(identity['account_scope']==self.scope,'Invoice account mismatch')
        con=self.db()
        try:
            rows=con.execute("SELECT * FROM initial_checkout_intents WHERE account_scope=? AND customer_id=? AND checkout_id IS NOT NULL AND status<>'review' LIMIT 2",(self.scope,identity['customer_id'])).fetchall()
            if len(rows)>1:raise ReviewRequired('Ambiguous customer mapping')
            if not rows:return None
            intent=dict(rows[0])
        finally:con.close()
        checkout=self.provider.retrieve_checkout(intent['checkout_id']);self._check_checkout(intent,checkout)
        if not checkout.get('invoice'):raise PaymentPending()
        if checkout['invoice']!=invoice:raise ReviewRequired('Paid receipt does not match the server Checkout')
        return intent['business_id']

    def recover(self):
        con=self.db()
        try:rows=con.execute('''SELECT i.business_id FROM initial_checkout_intents i
            LEFT JOIN initial_subscription_grants g ON g.business_id=i.business_id
            WHERE g.business_id IS NULL AND i.status<>'review'
            ORDER BY i.attempts,i.business_id LIMIT 50''').fetchall()
        finally:con.close()
        outcomes=[]
        for row in rows:
            try:outcomes.append(self._run_provider(row['business_id'],lambda:self.bind(row['business_id'])))
            except (ReviewRequired,ValueError):outcomes.append('review')
            except Exception:outcomes.append('pending')
        return {'checkouts':outcomes,'events':self.worker.recover()}


def is_public_hook(app,path):return bool(app.extensions.get('initial_subscription_qa') and path==HOOK)


def install(app,db,owner_context,provider,catalog,scope,secret,clock,*,allow_sandbox=False,customer_setup=None,checkout_handoff=False,register_hook=True,expected_origin=None):
    if provider.fixture_only is not True:
        from stripe_initial_provider import StripeInitialProvider
        if not (allow_sandbox is True and isinstance(provider,StripeInitialProvider) and provider.transport.allow_network is True and provider.scope==scope):
            raise ValueError('Actual sandbox provider remains disabled')
    service=ApplicationService(db,provider,catalog,scope,clock)
    app.extensions['initial_subscription_qa']=service
    if customer_setup is not None:app.extensions['initial_subscription_customer']=service
    if register_hook:
        register_test_intake(app,Inbox(db),scope=scope,signing_secret=secret,enabled=True,path=HOOK)
    def owner():
        did=owner_context()
        return str(did) if did else None
    def reply(body,code=200):
        out=jsonify(body);out.status_code=code;out.headers['Cache-Control']='no-store';return out
    @app.get(BASE)
    def subscription_initial_get():
        did=owner()
        if not did:return reply({'error':'Owner access required'},403)
        token=session.setdefault('initial_subscription_csrf',secrets.token_urlsafe(32))
        current=service.intent(did)
        body={'csrf':token,'intent':current['intent_id'] if current else None,'status':service.status(did)}
        if customer_setup is not None:
            body.update(new_subscription_available=customer_setup.eligible(did),selected_plan=current['plan_code'] if current else None,sandbox_only=True)
        return reply(body)
    @app.post(BASE)
    def subscription_initial_post():
        did=owner()
        if not did:return reply({'error':'Owner access required'},403)
        origin=request.headers.get('Origin','').rstrip('/')
        if not session.get('initial_subscription_csrf') or origin!=(expected_origin or request.host_url.rstrip('/')) or not hmac.compare_digest(request.headers.get('X-CSRF-Token',''),session['initial_subscription_csrf']):
            return reply({'error':'Reload this page before continuing'},403)
        payload=request.get_json(silent=True)
        if not isinstance(payload,dict) or set(payload)!={'plan'}:return reply({'error':'Only an approved plan may be submitted'},400)
        try:
            if payload['plan'] not in PRICE_CENTS:raise ReviewRequired('Approved plan required')
            if customer_setup is not None:customer_setup.ensure(did)
            current=service.create(did,payload['plan'])
            body={'intent':current['intent_id'],'status':service.status(did),'fixture_only':provider.fixture_only}
            if checkout_handoff and body['status']!='active':
                checkout=provider.retrieve_checkout(current['checkout_id'])
                service._check_checkout(current,checkout)
                if checkout.get('status')=='open':
                    from urllib.parse import urlsplit
                    url=checkout.get('url') or '';parts=urlsplit(url)
                    if parts.scheme!='https' or parts.hostname!='checkout.stripe.com' or parts.username or parts.password or parts.port not in (None,443):
                        raise ReviewRequired('Trusted Checkout handoff unavailable')
                    body['checkout_url']=url
            return reply(body,202)
        except (ReviewRequired,ValueError,KeyError):return reply({'error':'Checkout requires review; upgrades unavailable'},409)
        except Exception:return reply({'status':'pending','message':'Saved. Retry this checkout; do not pay again.'},202)
    @app.get('/subscription/return')
    def subscription_return():
        did=owner()
        if not did:return reply({'error':'Owner access required'},403)
        intent=service.intent(did)
        if not intent or request.args.get('intent')!=intent['intent_id']:return reply({'error':'Checkout not found'},404)
        # Browser returns only to the real app; never binds or grants.
        if checkout_handoff and request.accept_mimetypes.best!='application/json':
            from flask import redirect
            return redirect('/?subscription=return')
        # Read-only, regardless of success/session/invoice flags in the URL.
        return reply({'status':service.status(did),'message':'Only server verification can activate a plan.'})

    return service
