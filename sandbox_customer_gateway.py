"""Prepared sandbox pilot entrypoint. No network or DB work at module import.

The real estimating app and permanent receiver share one PostgreSQL schema.
Existing commercial application deployment and database stay separate.
"""
import os,time,hmac,base64
from flask import Flask,Response
from sandbox_billing_service import ACCOUNT,configuration,database_factory,receiver,ConfigurationError
from sandbox_customer_journey import CustomerSetup

def dispatch(customer_app,receiver_app,*,pilot_token=None):
    """Mount the actual app. No separate signup/balance application."""
    from pathlib import PurePosixPath
    blocked=('/head-office','/api/admin','/setup-dealer','/qa/','/qa-','/dealer-employees','/api/public/support','/api/support','/forgot-password','/reset-password')
    def application(environ,start_response):
        path=environ.get('PATH_INFO','')
        if path in {'/healthz','/readyz','/stripe/initial-subscription'}:return receiver_app(environ,start_response)
        if pilot_token is not None:
            expected='Basic '+base64.b64encode(('qa:'+pilot_token).encode()).decode()
            if not hmac.compare_digest(environ.get('HTTP_AUTHORIZATION',''),expected):
                return Response('Authorized fictional sandbox application only.',401,{'WWW-Authenticate':'Basic realm="AeriQuote sandbox application"','Cache-Control':'no-store'})(environ,start_response)
        # These operations are outside the sandbox customer journey. Existing
        # customer authentication/business scoping still runs inside the app.
        if path.startswith(blocked):return Response(status=404)(environ,start_response)
        if path=='/sandbox/customer':return Response(status=404)(environ,start_response)
        if path.startswith('/static/'):
            file=PurePosixPath(path)
            if any(x.startswith('.') for x in file.parts[2:]) or file.suffix.lower() not in {'.js','.css','.png','.jpg','.jpeg','.webp','.svg','.gif','.ico','.woff','.woff2','.ttf'}:
                return Response(status=404)(environ,start_response)
        return customer_app(environ,start_response)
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
    cfg=configuration();db=customer._MANAGED_CUSTOMER_DB
    origin='https://aeriquote-sandbox-billing-receiver.onrender.com'
    transport=StripeSdkTransport(os.environ['AERIQUOTE_SANDBOX_CUSTOMER_API_KEY'],http_client=stripe.RequestsClient(timeout=10),allow_network=True,allow_writes=True,allow_customer_creation=True)
    def lookup(checkout):
        con=db()
        try:
            row=con.execute('SELECT * FROM initial_checkout_intents WHERE checkout_id=? AND account_scope=?',(checkout,ACCOUNT)).fetchone()
            return dict(row) if row else None
        finally:con.close()
    provider=StripeInitialProvider(transport,account_scope=ACCOUNT,catalog=cfg['catalog'],intent_lookup=lookup,creation_guard=StripeCreationGuard(db),success_url=origin+'/subscription/return',cancel_url=origin+'/site/upgrade')
    return assemble(customer,db,provider,cfg['catalog'],database_factory(cfg),lambda:os.environ['AERIQUOTE_STRIPE_SANDBOX_WEBHOOK_SECRET'],time.time,origin=origin,pilot_token=pilot_token)


def assemble(customer,db,provider,catalog,intake_db,signing_secret,clock,*,origin,pilot_token):
    """Same composition for production and isolated provider-injected QA.

    Factories are selected/identity-checked before this function in create_app.
    No schema initialization or copying here.
    """
    from initial_subscription_application import install
    customer._MANAGED_CUSTOMER_DB=db
    customer.app.config.update(SESSION_COOKIE_SECURE=origin.startswith('https://'),SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',INITIAL_SUBSCRIPTION_ORIGIN=origin)
    install(customer.app,db,lambda:customer.session.get('dealer_id') if customer.is_dealer_owner() else None,provider,catalog,ACCOUNT,'',clock,allow_sandbox=True,customer_setup=CustomerSetup(db,provider,ACCOUNT),checkout_handoff=True,register_hook=False,expected_origin=origin)
    intake=receiver(intake_db,signing_secret)
    return dispatch(customer.app,intake,pilot_token=pilot_token)
