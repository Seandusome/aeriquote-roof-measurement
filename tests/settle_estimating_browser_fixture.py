"""Settle ONE known fictional local mock Checkout, then signed local intake.
This is never an actual Stripe payment and cannot address a hosted database.
"""
import sys,os,json,pathlib,time,hmac,hashlib,http.client,getpass
p=pathlib.Path(__file__).resolve().parents[1];sys.path[:0]=[str(p/'tests'),str(p)]
root=pathlib.Path((p/'BROWSER_RUNTIME_PATH').read_text());state=json.loads((root/'runtime.json').read_text())
assert state['database']=='aq_estimating_dec6' and root.is_relative_to('/tmp') and state['scope'].startswith('local mock-only')
from sandbox_billing_service import database_factory
from estimating_customer_fixture import JourneyStripeHTTP
url='postgresql://'+getpass.getuser()+'@127.0.0.1:55489/aq_estimating_dec6'
db=database_factory(dict(url=url,schema='aq_sandbox_billing',sslmode='require'))
email=sys.argv[1];assert email.startswith('fictional-browser-') and email.endswith('@example.invalid')
con=db()
try:
 rows=con.execute('SELECT id FROM dealers WHERE email=?',(email,)).fetchall();assert len(rows)==1
 did=rows[0]['id'];row=con.execute('SELECT checkout_id FROM initial_checkout_intents WHERE business_id=?',(did,)).fetchone();assert row and row['checkout_id']
finally:con.close()
if (root/'mock-settlement.json').exists():
 prior=json.loads((root/'mock-settlement.json').read_text());assert prior['business']==did
 print('EXISTING_FICTIONAL_MOCK_SETTLEMENT_REUSED_NO_NEW_PAYMENT_OR_DELIVERY');sys.exit(0)
invoice=JourneyStripeHTTP(db).settle(did)
secret='whsec_FICTIONAL_ESTIMATING_NOT_VALID';ts=int(time.time());event='evt_browser_fictional_'+hashlib.sha256(invoice.encode()).hexdigest()[:24]
body=json.dumps(dict(id=event,object='event',livemode=False,api_version='2026-11-18.endive',created=ts,type='invoice.paid',data={'object':{'id':invoice,'object':'invoice','livemode':False}}),separators=(',',':')).encode()
signature=hmac.new(secret.encode(),str(ts).encode()+b'.'+body,hashlib.sha256).hexdigest()
conn=http.client.HTTPConnection('127.0.0.1',5009,timeout=10);conn.request('POST','/stripe/initial-subscription',body,{'Content-Type':'application/json','Stripe-Signature':f't={ts},v1={signature}'})
r=conn.getresponse();assert r.status==200,(r.status,r.read());conn.close()
(root/'mock-settlement.json').write_text(json.dumps({'fictional_only':True,'actual_Stripe_payment':False,'event':event,'business':did},indent=2))
print('FICTIONAL_MOCK_SETTLEMENT_DELIVERED_NOT_A_STRIPE_PAYMENT')
