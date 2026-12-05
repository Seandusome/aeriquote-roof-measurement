"""Actual app + real Stripe adapter/SDK, entirely mocked HTTP. No Stripe access."""
import os,sys,json
from pathlib import Path
sys.path[:0]=['/tmp/aq-stripe-sdk-dec5',str(Path(__file__).resolve().parents[1])]
import app as a
from initial_subscription_application import initialize
from initial_subscription_reconciliation import initialize as init_reconciliation,ReviewRequired
from subscription_webhook_inbox import Inbox
from initial_subscription_fixture_provider import FixtureProvider
from stripe_initial_provider import StripeInitialProvider,StripeSdkTransport,StripeCreationGuard,MOCK_KEY
from stripe_sdk_mock import DatabaseStripeHTTP
c=a.estimate_db()
try:
    initialize(c);init_reconciliation(c);FixtureProvider.initialize(c);StripeCreationGuard.initialize(c);c.commit()
finally:c.close()
Inbox(a.estimate_db).initialize()
def lookup(checkout):
    c=a.estimate_db()
    try:
        row=c.execute('SELECT * FROM initial_checkout_intents WHERE checkout_id=?',(checkout,)).fetchone()
        return dict(row) if row else None
    finally:c.close()
provider=StripeInitialProvider(StripeSdkTransport(MOCK_KEY,http_client=DatabaseStripeHTTP(a.estimate_db)),account_scope='acct_fictional',catalog={p:'price_fixture_'+p for p in ['basic','pro','business']},intent_lookup=lookup,creation_guard=StripeCreationGuard(a.estimate_db),success_url='https://qa.example.invalid/subscription/return',cancel_url='https://qa.example.invalid/cancel')
service=a.configure_initial_subscription_qa(provider,{p:'price_fixture_'+p for p in ['basic','pro','business']},'acct_fictional',lambda:'whsec_FICTIONAL_APP_QA',lambda:1796472060)
if '--drain' in sys.argv:print(json.dumps(service.recover()))
elif '--guard-check' in sys.argv:
    guard=StripeCreationGuard(a.estimate_db,clock=lambda:1796472000);guard.reserve('aqi_durable_age_guard','same')
    result={}
    for label,g,fingerprint in [('old',StripeCreationGuard(a.estimate_db,clock=lambda:1796472000+24*3600),'same'),('drift',guard,'changed')]:
        try:g.reserve('aqi_durable_age_guard',fingerprint);result[label]=False
        except ReviewRequired:result[label]=True
        except ValueError:result[label]=True
    print(json.dumps(result))
elif '--consume-fixture' in sys.argv:
    did=sys.argv[-1];assert did.startswith('qa-fictional-')
    with a.app.test_request_context('/'):
        a.session['dealer_id']=did;a.session['account_type']='owner'
        print(json.dumps([a.consume_property_lookup(did) for _ in range(4)]))
else:
    from werkzeug.serving import make_server,WSGIRequestHandler
    class Quiet(WSGIRequestHandler):
        def log(self,*args,**kw):pass
    print('MOCKED_STRIPE_HTTP_FULL_APP_READY',flush=True)
    make_server('127.0.0.1',int(os.environ['QA_HTTP_PORT']),a.app,threaded=True,request_handler=Quiet).serve_forever()
