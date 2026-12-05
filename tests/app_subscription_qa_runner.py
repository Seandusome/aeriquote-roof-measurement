"""Local-only full AeriQuote app fixture runner. No public bind or real provider."""
import os,sys,json
from pathlib import Path
sys.path[:0]=['/tmp/aq-stripe-sdk-dec5',str(Path(__file__).resolve().parents[1])]
import app as a
from initial_subscription_application import initialize
from initial_subscription_reconciliation import initialize as init_reconciliation
from subscription_webhook_inbox import Inbox
from initial_subscription_fixture_provider import FixtureProvider
c=a.estimate_db()
try:
    initialize(c);init_reconciliation(c);FixtureProvider.initialize(c);c.commit()
finally:c.close()
Inbox(a.estimate_db).initialize()
provider=FixtureProvider(a.estimate_db)
# Test-only deterministic interleaving: another worker advances retry metadata.
if os.environ.get('QA_ADVANCE_RETRY_METADATA')=='1':
    original=provider.retrieve_canonical
    def advanced(checkout):
        value=original(checkout);con=a.estimate_db()
        try:
            con.execute('UPDATE initial_checkout_intents SET attempts=attempts+1 WHERE checkout_id=?',(checkout,));con.commit()
        finally:con.close()
        return value
    provider.retrieve_canonical=advanced
service=a.configure_initial_subscription_qa(provider,{p:'price_fixture_'+p for p in ['basic','pro','business']},'acct_fictional',lambda:'whsec_FICTIONAL_APP_QA',lambda:1796472060)
if '--consume-fixture' in sys.argv:
    did=sys.argv[-1]
    assert did.startswith('qa-fictional-')
    with a.app.test_request_context('/'):
        a.session['dealer_id']=did;a.session['account_type']='owner'
        print(json.dumps([a.consume_property_lookup(did) for _ in range(4)]))
elif '--drain' in sys.argv:print(json.dumps(service.recover()))
else:
    from werkzeug.serving import make_server,WSGIRequestHandler
    class Quiet(WSGIRequestHandler):
        def log(self,*a,**k):pass
    server=make_server('127.0.0.1',int(os.environ['QA_HTTP_PORT']),a.app,threaded=True,request_handler=Quiet)
    print('QA_HTTP_READY',flush=True);server.serve_forever()
