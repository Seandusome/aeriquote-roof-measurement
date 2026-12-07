"""Fictional provider/imagery boundaries only. Real app, SDK and worker stay intact."""
import hashlib,json,struct,zlib,time
from stripe_sdk_mock import DatabaseStripeHTTP,synthetic_records,legacy_fixture
from stripe_initial_provider import StripeInitialProvider,StripeSdkTransport,StripeCreationGuard,MOCK_KEY
from sandbox_billing_service import ACCOUNT
class JourneyStripeHTTP(DatabaseStripeHTTP):
    def __init__(self,db):super().__init__(db);self.customer_creations=0
    @staticmethod
    def initialize(con):
        con.execute('CREATE TABLE fixture_customer_records(request_key TEXT PRIMARY KEY,business_id TEXT UNIQUE,customer_id TEXT UNIQUE,payload TEXT NOT NULL)')
    def handle(self,method,path,params,headers):
        if path=='/v1/account':return dict(object='account',id=ACCOUNT)
        if method=='post' and path=='/v1/customers':
            request_key=next(v for k,v in headers.items() if k.lower()=='idempotency-key')
            business=params['metadata[aq_business]'][0]
            assert params['metadata[aq_request]']==[request_key] and request_key=='aq_customer_'+business
            con=self.db()
            try:
                row=con.execute('SELECT payload FROM fixture_customer_records WHERE request_key=?',(request_key,)).fetchone()
                if row:return json.loads(row['payload'])
                self.customer_creations+=1
                c=dict(object='customer',id='cus_fictional'+hashlib.sha256(request_key.encode()).hexdigest()[:24],livemode=False,deleted=False,balance=0,currency=None,metadata=dict(aq_business=business,aq_request=request_key))
                con.execute('INSERT INTO fixture_customer_records VALUES(?,?,?,?)',(request_key,business,c['id'],json.dumps(c)));con.commit();return c
            finally:con.close()
        if method=='get' and path.startswith('/v1/customers/'):
            con=self.db()
            try:
                row=con.execute('SELECT payload FROM fixture_customer_records WHERE customer_id=?',(path.rsplit('/',1)[1],)).fetchone()
                if row:return json.loads(row['payload'])
            finally:con.close()
        result=super().handle(method,path,params,headers)
        if isinstance(result,dict) and result.get('object')=='checkout.session':
            result['url']='https://checkout.stripe.com/c/pay/FICTIONAL_NOT_VALID_'+result['id'] if result['status']=='open' else None
        return result
    def settle(self,business):
        """Only change this new local mock record; no payment or external call."""
        con=self.db()
        try:
            intent=dict(con.execute('SELECT * FROM initial_checkout_intents WHERE business_id=?',(business,)).fetchone())
            record=legacy_fixture(intent,paid=True);record['checkout']['id']=intent['checkout_id']
            con.execute('UPDATE fixture_provider_records SET payload=? WHERE checkout_id=?',(json.dumps(record),intent['checkout_id']));con.commit()
            return record['invoice']['id']
        finally:con.close()

def provider(db,http,catalog,*,writes):
    def lookup(checkout):
        con=db()
        try:
            r=con.execute('SELECT * FROM initial_checkout_intents WHERE checkout_id=?',(checkout,)).fetchone();return dict(r) if r else None
        finally:con.close()
    transport=StripeSdkTransport(MOCK_KEY,http_client=http,allow_customer_creation=writes)
    if not writes:
        original=transport.request
        def read_only(method,path,*args,**kwargs):
            assert method.lower()=='get','Worker provider writes forbidden'
            return original(method,path,*args,**kwargs)
        transport.request=read_only
    return StripeInitialProvider(transport,account_scope=ACCOUNT,catalog=catalog,intent_lookup=lookup,creation_guard=StripeCreationGuard(db) if writes else None,success_url='https://qa.example.invalid/subscription/return',cancel_url='https://qa.example.invalid/site/upgrade')

def grid_png(size=640):
    def chunk(k,b):return struct.pack('!I',len(b))+k+b+struct.pack('!I',zlib.crc32(k+b)&0xffffffff)
    rows=[]
    for y in range(size):
        row=bytearray()
        for x in range(size):
            c=(100,120,135) if x%80<2 or y%80<2 else ((225,235,225) if 160<x<480 and 160<y<480 else (245,245,235))
            row.extend(c)
        rows.append(b'\0'+bytes(row))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!IIBBBBB',size,size,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(rows)))+chunk(b'IEND',b'')

def install_imagery_fixture(customer):
    from flask import jsonify,session
    image=grid_png()
    customer.GOOGLE_MAPS_API_KEY='FICTIONAL_LOCAL_NOT_VALID'
    def lookup(data):
        address=data.get('address') or 'Fictional QA property'
        if not address.startswith('Fictional'):return jsonify(error='Only fictional local addresses allowed'),400
        if 'FAIL' in address:return jsonify(error='Fictional provider unavailable'),503
        token=customer.create_session('FICTIONAL_LOCAL_NOT_VALID',10,10,mode='manual_roof_static' if data.get('industry')=='roofing' else 'surface_static',formatted_address=address)
        customer.SESSIONS[token]['fallback_cache']=('image/png',image)
        return jsonify(token=token,manual_roof_only=data.get('industry')=='roofing',fallback=True,fallback_aerial='static',center={'latitude':10,'longitude':10},formatted_address=address,parts={},street_date=None)
    customer.perform_property_lookup=lookup
    def geocode(key,address,**kwargs):
        if not address.startswith('Fictional'):raise AssertionError('Fictional geocoding only')
        components=[{'long_name':address.split(',')[0],'short_name':address.split(',')[0],'types':['route']}, {'long_name':'Test City','short_name':'Test City','types':['locality']}, {'long_name':'Saskatchewan','short_name':'SK','types':['administrative_area_level_1']}, {'long_name':'Canada','short_name':'CA','types':['country']}, {'long_name':'S0S 0S0','short_name':'S0S 0S0','types':['postal_code']}]
        return 200,{'status':'OK','results':[{'formatted_address':address,'geometry':{'location':{'lat':10,'lng':10}},'address_components':components}]},address
    customer.google_geocode_first=geocode
    # Saved-edit sessions are still created by the real application. Supply their
    # image bytes at the external HTTP boundary without altering auth/charging.
    original=customer.urllib.request.urlopen
    class ImageResponse:
        status=200
        headers=__import__('email.message',fromlist=['Message']).Message()
        headers['Content-Type']='image/png'
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,*args):return image
        def getcode(self):return 200
    def no_network(url,*args,**kwargs):
        text=url.full_url if hasattr(url,'full_url') else str(url)
        if text.startswith('https://maps.googleapis.com/maps/api/staticmap?'):return ImageResponse()
        raise AssertionError('External network forbidden in estimating subscription QA')
    customer.urllib.request.urlopen=no_network
    return image
