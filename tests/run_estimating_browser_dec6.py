"""Private Codespace browser QA. New local PG/TLS + mock-only provider/imagery.
No hosted database/service or actual Stripe access. Stop with SIGTERM to its PID.
"""
import os,sys,pathlib,tempfile,subprocess,getpass,json,threading,time,signal
p=pathlib.Path(__file__).resolve().parents[1]
reuse=os.environ.get('AQ_ESTIMATING_QA_EXISTING_ROOT')
root=pathlib.Path(reuse) if reuse else pathlib.Path(tempfile.mkdtemp(prefix='aq-estimating-browser-dec6-',dir='/tmp'))
if reuse:
 assert str(root).startswith('/tmp/aq-estimating-browser-dec6-') and json.loads((root/'runtime.json').read_text())['scope'].startswith('local mock-only')
bin=pathlib.Path('/usr/lib/postgresql/16/bin');data=root/'data'
def run(args,**kwargs):return subprocess.run([str(x) for x in args],check=True,**kwargs)
if not reuse:
 run([bin/'initdb','-D',data,'-A','trust','--no-locale','-E','UTF8'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 run(['openssl','req','-new','-x509','-nodes','-days','1','-subj','/CN=localhost','-keyout',root/'server.key','-out',root/'server.crt'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);os.chmod(root/'server.key',0o600)
 with (data/'postgresql.conf').open('a') as f:f.write(f"\nlisten_addresses='127.0.0.1'\nport=55489\nunix_socket_directories='{root}'\nssl=on\nssl_cert_file='{root}/server.crt'\nssl_key_file='{root}/server.key'\n")
run([bin/'pg_ctl','-D',data,'-l',root/'postgres.log','-w','start'],stdout=subprocess.DEVNULL)
stop=threading.Event()
try:
 if not reuse:run([bin/'createdb','-h','127.0.0.1','-p','55489','aq_estimating_dec6'])
 name=os.environ.get('CODESPACE_NAME');domain=os.environ.get('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN','app.github.dev')
 assert name=='musical-doodle-5vx5xwgr6rg5hvq97' and domain=='app.github.dev'
 origin=os.environ.get('AQ_ESTIMATING_BROWSER_ORIGIN',f'https://{name}-5009.{domain}')
 assert origin in ('https://qa.example.invalid','http://127.0.0.1:5009',f'https://{name}-5009.{domain}')
 os.environ.update(AQ_ESTIMATING_REALTIME='1',AQ_ESTIMATING_QA_PG_URL='postgresql://'+getpass.getuser()+'@127.0.0.1:55489/aq_estimating_dec6',AQ_ESTIMATING_ORIGIN=origin)
 sys.path[:0]=[str(p/'tests'),str(p)]
 from test_estimating_subscription_journey import Journey,customer
 Journey.attach() if reuse else Journey.setUpClass()
 customer.HTML=customer.HTML.replace('<body>','<body><p role="status" style="margin:0;padding:10px;background:#fff1bd;text-align:center;font-weight:bold">LOCAL FICTIONAL QA — Stripe and imagery mocked; no actual payment</p>',1)
 safe=dict(pid=os.getpid(),origin=origin,root=str(root),database='aq_estimating_dec6',scope='local mock-only actual app browser QA',private_forwarding_required=True)
 (root/'runtime.json').write_text(json.dumps(safe,indent=2));os.chmod(root/'runtime.json',0o600)
 pointer=p/'BROWSER_RUNTIME_PATH';pointer.write_text(str(root));os.chmod(pointer,0o600)
 def worker():
  while not stop.is_set():
   try:Journey.worker.seed();Journey.worker.run_one()
   except Exception as e:(root/'worker-error-type.txt').write_text(type(e).__name__)
   stop.wait(.5)
 thread=threading.Thread(target=worker,daemon=True);thread.start()
 from werkzeug.serving import make_server,WSGIRequestHandler
 class Quiet(WSGIRequestHandler):
  def log(self,*args,**kwargs):pass
 server=make_server('127.0.0.1',5009,Journey.application,threaded=True,request_handler=Quiet)
 def terminate(*args):raise KeyboardInterrupt()
 signal.signal(signal.SIGTERM,terminate)
 print('LOCAL_BROWSER_QA_READY',json.dumps(safe),flush=True)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close();stop.set();thread.join(timeout=5)
finally:
 run([bin/'pg_ctl','-D',data,'-w','stop','-m','fast'],stdout=subprocess.DEVNULL)
 (root/'stopped.json').write_text(json.dumps({'server_stopped':True,'no_actual_payment':True}))
