"""Production composition/import with only DB/SDK HTTP boundaries injected locally.
Not hosted configuration, network, or actual Stripe compatibility evidence.
Run against the NEW retained estimating QA cluster; no runtime schema initialization.
"""
import os,sys,json,uuid,base64
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from psycopg.conninfo import conninfo_to_dict,make_conninfo
from sandbox_billing_service import database_factory,ACCOUNT
from stripe_initial_provider import MOCK_KEY
url=os.environ['AQ_ESTIMATING_QA_PG_URL'];options=conninfo_to_dict(url)
assert options.get('host')=='127.0.0.1' and options.get('port')=='55489' and options.get('dbname')=='aq_estimating_dec6'
admin=database_factory(dict(url=url,schema='aq_sandbox_billing',sslmode='require'))
options['user']='aq_sandbox_customer_web';web=database_factory(dict(url=make_conninfo(**options),schema='aq_sandbox_billing',sslmode='require'))
for name in ('DATABASE_URL','GOOGLE_API_KEY','GOOGLE_MAPS_API_KEY','RESEND_API_KEY','MAPBOX_ACCESS_TOKEN'):os.environ.pop(name,None)
empty=Path('/tmp/aq-estimating-startup-'+uuid.uuid4().hex+'.sqlite')
os.environ.update(AERIQUOTE_SANDBOX_CUSTOMER_APP='true',AERIQUOTE_SANDBOX_CHECKOUT_ENABLED='true',AERIQUOTE_SANDBOX_BILLING_ENABLED='true',AERIQUOTE_STRIPE_SANDBOX_ACCOUNT=ACCOUNT,AERIQUOTE_SANDBOX_SCHEMA='aq_sandbox_billing',AERIQUOTE_SANDBOX_PRICE_CATALOG=json.dumps({p:'price_fictional'+p for p in ('basic','pro','business')}),AERIQUOTE_SANDBOX_DATABASE_URL='postgresql://receiver:fictional@dpg-dcasjne7bikc73dkim3g-a/aeriquote_sandbox_billing_db',AERIQUOTE_SANDBOX_WEB_DATABASE_URL='postgresql://aq_sandbox_customer_web:fictional@dpg-dcasjne7bikc73dkim3g-a/aeriquote_sandbox_billing_db',FLASK_SECRET_KEY='FICTIONAL_LOCAL_SESSION_NOT_VALID',AERIQUOTE_SANDBOX_CUSTOMER_PILOT_TOKEN='FICTIONAL_LOCAL_ONLY_PILOT_TOKEN_12345678',AERIQUOTE_SANDBOX_CUSTOMER_API_KEY=MOCK_KEY,AERIQUOTE_STRIPE_SANDBOX_WEBHOOK_SECRET='whsec_FICTIONAL_NOT_VALID',ESTIMATE_DB_PATH=str(empty))
from estimating_customer_fixture import JourneyStripeHTTP
http=JourneyStripeHTTP(admin)
with patch('sandbox_customer_journey.database_factory',return_value=web),patch('sandbox_customer_gateway.database_factory',return_value=admin),patch('stripe.RequestsClient',return_value=http):
    from sandbox_customer_gateway import create_app
    application=create_app()
from werkzeug.test import Client
from werkzeug.wrappers import Response
client=Client(application,Response);origin='https://aeriquote-sandbox-billing-receiver.onrender.com'
assert client.get('/',base_url=origin).status_code==401
assert client.get('/healthz',base_url=origin).status_code==200
headers={'Authorization':'Basic '+base64.b64encode(('qa:'+os.environ['AERIQUOTE_SANDBOX_CUSTOMER_PILOT_TOKEN']).encode()).decode()}
response=client.post('/api/public/signup',base_url=origin,headers=headers,json={'name':'Fictional Startup Owner','company':'Fictional Startup Roofing','email':'fictional-startup-'+uuid.uuid4().hex+'@example.invalid','password':'FICTIONAL-LOCAL-ONLY','industry':'roofing'})
assert response.status_code==200,response.status_code
assert 'id="traceBtn"' in client.get('/',base_url=origin,headers=headers).text
assert 'new_subscription_checkout.js' in client.get('/site/upgrade',base_url=origin,headers=headers).text
assert client.get('/api/account/profile',base_url=origin,headers=headers).json['balance_summary']['measurements_remaining']==3
assert not empty.exists() and not http.calls
print(json.dumps(dict(production_entrypoint_import=True,restricted_web_role=True,private_gate=True,original_receiver_health=True,normal_signup_and_estimating_page=True,trial_balance=3,no_runtime_ddl=True,no_sqlite_fallback=True,provider_requests=0,limits='Database/SDK HTTP boundaries injected; local PostgreSQL TLS only. No hosted compatibility or payment result.')))
