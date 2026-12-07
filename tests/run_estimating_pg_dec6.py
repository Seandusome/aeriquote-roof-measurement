import os,pathlib,subprocess,getpass,json,sys,tempfile
p=pathlib.Path(__file__).resolve().parents[1];root=pathlib.Path(tempfile.mkdtemp(prefix='aq-estimating-pg-dec6-',dir='/tmp'))
bin=pathlib.Path('/usr/lib/postgresql/16/bin');data=root/'data'
def run(args,**kwargs):return subprocess.run([str(x) for x in args],check=True,**kwargs)
run([bin/'initdb','-D',data,'-A','trust','--no-locale','-E','UTF8'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
run(['openssl','req','-new','-x509','-nodes','-days','1','-subj','/CN=localhost','-keyout',root/'server.key','-out',root/'server.crt'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
os.chmod(root/'server.key',0o600)
with (data/'postgresql.conf').open('a') as f:f.write(f"\nlisten_addresses='127.0.0.1'\nport=55489\nunix_socket_directories='{root}'\nssl=on\nssl_cert_file='{root}/server.crt'\nssl_key_file='{root}/server.key'\n")
run([bin/'pg_ctl','-D',data,'-l',root/'server.log','-w','start'],stdout=subprocess.DEVNULL)
try:
 run([bin/'createdb','-h','127.0.0.1','-p','55489','aq_estimating_dec6'])
 env=dict(os.environ,AQ_ESTIMATING_EVIDENCE=str(root/'journey-results.json'),AQ_ESTIMATING_QA_PG_URL='postgresql://'+getpass.getuser()+'@127.0.0.1:55489/aq_estimating_dec6',PYTHONPATH='/workspaces/aq-launch-dec6/stripe-sdk-17.1.0:'+str(p))
 with (root/'tests.log').open('w') as log:r=subprocess.run([sys.executable,'-m','unittest','discover','-s',str(p/'tests'),'-p','test_estimating_subscription_journey.py','-v'],env=env,stdout=log,stderr=subprocess.STDOUT)
 print('PG_EVIDENCE_DIR',str(root))
 print('POSTGRES16_TEST_RESULT',r.returncode);print((root/'tests.log').read_text()[-7000:])
finally:run([bin/'pg_ctl','-D',data,'-w','stop','-m','fast'],stdout=subprocess.DEVNULL)

sys.exit(r.returncode)
