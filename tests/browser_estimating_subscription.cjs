/* Actual Chromium UI in the Codespace. Provider page/HTTP and imagery are mocks. */
const {chromium,expect}=require('/workspaces/aq-google-runner/node_modules/playwright');
const fs=require('fs'),path=require('path'),cp=require('child_process');
const root=path.resolve(__dirname,'..'),out=process.env.AQ_BROWSER_EVIDENCE;
if(!out||!out.startsWith('/tmp/aq-estimating-browser-'))throw Error('New local QA evidence directory required');
const resume=process.env.AQ_BROWSER_RESUME?JSON.parse(fs.readFileSync(process.env.AQ_BROWSER_RESUME,'utf8')):null;
const origin='http://127.0.0.1:5009', email=resume?.email||('fictional-browser-'+Date.now()+'@example.invalid');
const events=[],checks=[],external=[],errors=[];let browser,page,intent;
const record=(step,result)=>{checks.push({step,result});console.log('BROWSER_STEP',step,result)};
async function screenshot(name){await page.screenshot({path:path.join(out,name+'.png'),fullPage:false});}
(async()=>{
 browser=await chromium.launch({headless:true});const context=await browser.newContext({viewport:{width:1440,height:1100},deviceScaleFactor:1});
 await context.route('https://checkout.stripe.com/**',route=>route.fulfill({status:200,contentType:'text/html',body:'<!doctype html><title>Fictional mocked Checkout</title><h1>FICTIONAL MOCK CHECKOUT</h1><p>No Stripe connection or payment. Basic USD $29/month is represented by local test records only.</p><button>Complete fictional Checkout</button>'}));
 await context.route(/https:\/\/(maps\.googleapis\.com|maps\.gstatic\.com)\//,route=>{external.push({host:new URL(route.request().url()).hostname,blocked:true});return route.abort();});
 page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 if(!resume){await page.goto(origin+'/site/trial-signup?industry=roofing',{waitUntil:'networkidle'});
 await page.locator('#trialName').fill('Fictional Browser Owner');await page.locator('#trialBusiness').fill('Fictional Browser Roofing');await page.locator('#trialEmail').fill(email);await page.locator('#trialPassword').fill('FICTIONAL-LOCAL-ONLY');
 await page.locator('#trialForm button[type=submit]').click();await page.waitForURL(/roofer-setup/,{timeout:20000});record('normal_signup','passed');}
 await page.goto(origin+'/logout');await page.waitForURL(/dealer-login/);
 await page.locator('input[name=email]').fill(email);await page.locator('input[name=password]').fill('FICTIONAL-LOCAL-ONLY');await page.getByRole('button',{name:'Log In',exact:false}).click();await page.waitForURL(origin+'/');
 await page.locator('#aqBalanceContent').waitFor({state:'visible'});record('real_app_signin','passed');await screenshot('browser-01-trial-app');
 const existing=await (await context.request.get(origin+'/api/subscriptions/initial')).json();
 if(resume&&existing.status==='active'){intent=existing.intent;await page.goto(origin+'/subscription/return?intent='+encodeURIComponent(intent));await page.locator('#aqBalanceContent').waitFor({state:'visible',timeout:20000});record('resumed_same_verified_subscription_no_new_payment','passed');}
 else{
 await page.locator('a').filter({hasText:'PLANS / EXTRA MEASUREMENTS'}).click();await page.locator('a[href="/site/upgrade?plan=basic"]').click();await page.locator('a.action').filter({hasText:/SANDBOX CHECKOUT/}).waitFor();
 const started=page.waitForResponse(r=>r.url().endsWith('/api/subscriptions/initial')&&r.request().method()==='POST');
 await page.locator('a.action').click();await started;await page.waitForURL('https://checkout.stripe.com/**');const current=await context.request.get(origin+'/api/subscriptions/initial');const result=await current.json();if(!result.intent||result.status!=='waiting')throw Error('Server-owned Checkout not retained');intent=result.intent;
 record('actual_plan_page_to_mock_checkout','passed');await screenshot('browser-02-mocked-checkout');
 await page.getByRole('button',{name:'Complete fictional Checkout'}).click();
 cp.execFileSync(process.env.AQ_QA_PYTHON||'python3',[path.join(__dirname,'settle_estimating_browser_fixture.py'),email],{env:{...process.env,PYTHONPATH:'/workspaces/aq-launch-dec6/stripe-sdk-17.1.0:'+root},timeout:20000,stdio:'pipe'});
 await page.goto(origin+'/subscription/return?intent='+encodeURIComponent(intent));await page.locator('#aqBalanceContent').waitFor({state:'visible',timeout:20000});
 }
 for(let n=0;n<8;n++){
  await page.locator('#aqBalanceRefresh').click();
  if((await page.locator('#aqBalanceContent').innerText()).includes('Basic — active'))break;
  await page.waitForTimeout(300);
 }
 const keep=page.getByRole('button',{name:/Keep working on this estimate/i});if(await keep.isVisible())await keep.click();let balance=await page.locator('#aqBalanceContent').innerText();if(!balance.includes('Basic — active')||!balance.includes('25'))throw Error('Worker activation not shown: '+balance);record('worker_grant_visible_in_actual_app','passed');await screenshot('browser-03-active-app');
 if(resume){await page.getByRole('button',{name:'Restore',exact:true}).first().waitFor({state:'visible'});await page.getByRole('button',{name:'Restore',exact:true}).first().click();record('restored_preserved_trace_without_new_property_load','passed');}else{ // Normal address fields, property acknowledgement, mouse tracing and estimate save.
 await page.locator('#propertyCountry').selectOption('CA');await page.locator('#streetAddress').fill('Fictional Browser Roof');await page.locator('#cityTown').fill('Test City');await page.locator('#propertyProvince').selectOption('SK');
 await page.locator('#propertyActionBtn').click();await page.locator('#traceBtn').filter({hasText:/CANCEL/}).waitFor({state:'visible',timeout:30000});
 await page.locator('#map').scrollIntoViewIfNeeded();let box=await page.locator('#map').boundingBox();
 for(const [x,y] of [[.33,.34],[.66,.34],[.66,.67],[.33,.67]])await page.mouse.click(box.x+box.width*x,box.y+box.height*y);
 await page.locator('#pitchSel').selectOption('22.62').catch(async()=>{const options=await page.locator('#pitchSel option').allTextContents();record('pitch_options',options);});
 const pitchConfirm=page.locator('#manualRoofPitchConfirmed');if(await pitchConfirm.count())await pitchConfirm.check();
 await page.locator('#finishTrace').click();
 await page.locator('#confirmRoofPitches').click();
 } await page.locator('#customerName').click();await page.locator('#customerName').fill('Fictional Browser Customer');
 await page.locator('#customerPhone').click();await page.locator('#customerPhone').fill('3065550100');await page.locator('#customerEmail').click();await page.locator('#customerEmail').fill('fictional-customer@example.invalid');
 await page.locator('#streetViewChoice').selectOption({label:'Aerial + Property Assessment Placeholder'}).catch(()=>{});
 const saveResponse=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/estimates'&&r.request().method()==='POST');
 await page.locator('#jobPrice').fill('2.00');await page.locator('#createEstimateBtn').click();let saved=await saveResponse;const savedBody=await saved.json();if(saved.status()!==200)throw Error('Normal estimate save failed: '+JSON.stringify(savedBody));
 await page.locator('#reportOverlay').waitFor({state:'visible',timeout:30000});record('mouse_trace_and_normal_estimate_save','passed');await screenshot('browser-04-saved-estimate');
 await page.locator('#backToDealerBtn').click();await page.locator('#aqBalanceRefresh').click();await page.waitForTimeout(400);balance=await page.locator('#aqBalanceContent').innerText();if(!/Monthly property measurements remaining:\s*22/.test(balance)||!/Monthly saved estimates remaining:\s*24/.test(balance))throw Error('Normal operations did not consume allowance: '+balance);
 record('normal_measurement_retries_and_save_balance_22_24','passed');await screenshot('browser-05-used-allowance');
 fs.writeFileSync(path.join(out,'browser-results.json'),JSON.stringify({success:true,email,source:'actual Chromium UI; mock Stripe page/HTTP and imagery',actualStripePayment:false,checks,events,external,errors,finalBalance:balance},null,2));
 console.log('ACTUAL_BROWSER_JOURNEY_PASS',JSON.stringify({checks:checks.length,actualStripePayment:false,finalBalance:balance}));
})().catch(async e=>{console.error('BROWSER_FAILURE',e.stack);try{if(page){await screenshot('browser-failure');fs.writeFileSync(path.join(out,'browser-failure-dom.txt'),await page.locator('body').innerText());}}catch{};fs.writeFileSync(path.join(out,'browser-results.json'),JSON.stringify({success:false,intent,error:String(e),checks,events,external,errors,email,actualStripePayment:false},null,2));process.exitCode=1;}).finally(async()=>{if(browser)await browser.close();});
