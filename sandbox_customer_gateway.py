"""Prepared sandbox pilot entrypoint. No network or DB work at module import.

Only signup/login, new-subscription Checkout and read-only balance are exposed.
Existing commercial application deployment and database stay separate.
"""
import os,time,hmac,base64
from flask import Flask,Response
from sandbox_billing_service import ACCOUNT,configuration,database_factory,receiver,ConfigurationError
from sandbox_customer_journey import CustomerSetup

PAGE='''<!doctype html><meta name="viewport" content="width=device-width"><title>AeriQuote sandbox account</title>
<h1>AeriQuote sandbox account</h1><p>Fictional testing only. New subscriptions; upgrades unavailable.</p>
<p><a href="/dealer-login">Log in</a> · <a href="/logout">Log out</a></p>
<form id="signup"><input name="name" placeholder="Your name" required><input name="company" placeholder="Business" required>
<input name="email" type="email" placeholder="Email" required><input name="password" type="password" minlength="8" placeholder="Password" required><button>Create sandbox account</button></form>
<p><button data-plan="basic">Basic — USD $29/month</button> <button data-plan="pro">Pro — USD $59/month</button> <button data-plan="business">Business — USD $99/month</button></p>
<button id="refresh">Refresh account status</button><pre id="status" aria-live="polite"></pre>
<script>
const status=document.querySelector('#status');
async function read(r){const x=await r.json();if(!r.ok)throw Error(x.error||'Please retry');return x;}
async function refresh(){const r=await fetch('/api/account/profile',{cache:'no-store'});const x=await read(r);status.textContent=JSON.stringify({plan:x.plan_code,balances:x.balance_summary},null,2);}
document.querySelector('#signup').onsubmit=async e=>{e.preventDefault();try{await read(await fetch('/api/public/signup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.fromEntries(new FormData(e.target)))}));status.textContent='Account created. Choose a plan.';}catch(e){status.textContent=e.message;}};
document.querySelectorAll('[data-plan]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{const t=await read(await fetch('/api/subscriptions/initial',{cache:'no-store'}));const x=await read(await fetch('/api/subscriptions/initial',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':t.csrf},body:JSON.stringify({plan:b.dataset.plan})}));if(x.checkout_url){const u=new URL(x.checkout_url);if(u.protocol!=='https:'||u.hostname!=='checkout.stripe.com')throw Error('Checkout requires review');location.assign(u.href);}else status.textContent=x.status==='active'?'Plan active. Refresh account status.':'Verification pending. Retry this checkout; do not pay again.';}catch(e){status.textContent=e.message;}finally{b.disabled=false;}});
document.querySelector('#refresh').onclick=()=>refresh().catch(e=>status.textContent=e.message);
</script>'''


def dispatch(customer_app,receiver_app,*,pilot_token=None):
    ui=Flask('sandbox_customer_ui',static_folder=None)
    @ui.get('/sandbox/customer')
    def page():
        out=Response(PAGE,mimetype='text/html');out.headers['Cache-Control']='no-store';out.headers['X-Content-Type-Options']='nosniff';return out
    allowed={'/api/public/signup','/dealer-login','/logout','/api/account/profile','/api/subscriptions/initial','/subscription/return'}
    def application(environ,start_response):
        path=environ.get('PATH_INFO','')
        if path in {'/healthz','/readyz','/stripe/initial-subscription'}:return receiver_app(environ,start_response)
        if pilot_token is not None:
            expected='Basic '+base64.b64encode(('qa:'+pilot_token).encode()).decode()
            if not hmac.compare_digest(environ.get('HTTP_AUTHORIZATION',''),expected):
                return Response('Authorized fictional sandbox pilot only.',401,{'WWW-Authenticate':'Basic realm="AeriQuote sandbox pilot"','Cache-Control':'no-store'})(environ,start_response)
        if path=='/sandbox/customer':return ui(environ,start_response)
        if path in allowed:
            # Pilot does not expose profile editing or unrelated app operations.
            if path=='/api/account/profile' and environ.get('REQUEST_METHOD')!='GET':return Response(status=404)(environ,start_response)
            def pilot_response(status,headers,exc_info=None):
                headers=[(k,'/sandbox/customer' if k.lower()=='location' and v=='/' else v) for k,v in headers]
                return start_response(status,headers,exc_info)
            return customer_app(environ,pilot_response)
        return Response(status=404)(environ,start_response)
    return application


def create_app():
    if os.environ.get('AERIQUOTE_SANDBOX_CUSTOMER_APP')!='true' or os.environ.get('AERIQUOTE_SANDBOX_CHECKOUT_ENABLED')!='true':
        raise ConfigurationError('Customer pilot remains disabled')
    if not os.environ.get('FLASK_SECRET_KEY'):raise ConfigurationError('Stable customer session secret required')
    pilot_token=os.environ.get('AERIQUOTE_SANDBOX_CUSTOMER_PILOT_TOKEN','')
    if len(pilot_token)<32:raise ConfigurationError('Private pilot access required')
    import app as customer
    if customer._MANAGED_CUSTOMER_DB is None:raise ConfigurationError('Shared sandbox authority required')
    import stripe
    from stripe_initial_provider import StripeSdkTransport,StripeInitialProvider,StripeCreationGuard
    from initial_subscription_application import install
    cfg=configuration();db=customer.estimate_db
    origin='https://aeriquote-sandbox-billing-receiver.onrender.com'
    transport=StripeSdkTransport(os.environ['AERIQUOTE_SANDBOX_CUSTOMER_API_KEY'],http_client=stripe.RequestsClient(timeout=10),allow_network=True,allow_writes=True,allow_customer_creation=True)
    def lookup(checkout):
        con=db()
        try:
            row=con.execute('SELECT * FROM initial_checkout_intents WHERE checkout_id=? AND account_scope=?',(checkout,ACCOUNT)).fetchone()
            return dict(row) if row else None
        finally:con.close()
    provider=StripeInitialProvider(transport,account_scope=ACCOUNT,catalog=cfg['catalog'],intent_lookup=lookup,creation_guard=StripeCreationGuard(db),success_url=origin+'/subscription/return',cancel_url=origin+'/sandbox/customer')
    customer.app.config.update(SESSION_COOKIE_SECURE=True,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax')
    install(customer.app,db,lambda:customer.session.get('dealer_id') if customer.is_dealer_owner() else None,provider,cfg['catalog'],ACCOUNT,'',time.time,allow_sandbox=True,customer_setup=CustomerSetup(db,provider,ACCOUNT),checkout_handoff=True,register_hook=False)
    intake=receiver(database_factory(cfg),lambda:os.environ['AERIQUOTE_STRIPE_SANDBOX_WEBHOOK_SECRET'])
    return dispatch(customer.app,intake,pilot_token=pilot_token)
