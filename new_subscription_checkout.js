/* Sandbox new subscriptions only, on the existing AeriQuote plan page. */
(()=>{'use strict';
const action=document.querySelector('a.action'),notice=document.querySelector('.notice');
if(!action||!notice)return;
let csrf='',busy=false,available=false;
const buttons=[...document.querySelectorAll('button[data-plan]')];
function message(value){notice.textContent=value;notice.setAttribute('role','status');}
async function read(response){const body=await response.json();if(!response.ok)throw Error(body.error||'Checkout is unavailable. Your work is unchanged.');return body;}
async function load(){try{
 const state=await read(await fetch('/api/subscriptions/initial',{credentials:'same-origin',cache:'no-store'}));
 if(state.sandbox_only!==true)return;
 csrf=state.csrf;available=state.new_subscription_available===true&&state.status!=='review';
 document.title='New sandbox subscription · AeriQuote';
 document.querySelector('main h1').textContent='Choose a monthly sandbox subscription';
 const summary=document.querySelector('.summary p');if(summary)summary.textContent='Sandbox testing only. Benefits activate after server verification. New subscriptions only; upgrades remain unavailable.';
 const lead=document.querySelector('main h1 + p');if(lead)lead.textContent='Use your current AeriQuote account. Your saved estimates, measurements and extra credits are kept.';
 if(!available){message(state.status==='active'?'Your subscription is active. Continue measuring in AeriQuote.':'Plan changes are unavailable. Your existing access and saved work are unchanged.');action.textContent='RETURN TO ESTIMATING';action.href='/';return;}
 if(state.selected_plan){buttons.forEach(b=>{b.disabled=b.dataset.plan!==state.selected_plan;if(!b.disabled)b.click();});}
 action.textContent=state.intent?'RESUME THE SAME SANDBOX CHECKOUT':'CONTINUE TO SANDBOX CHECKOUT';action.href='#';
 message('Fictional sandbox subscription only. Review the USD total in Checkout. Payment confirmation comes from the server; returning here does not activate a plan.');
}catch(e){message(e.message);}}
action.addEventListener('click',async e=>{
 if(!available)return;e.preventDefault();if(busy)return;busy=true;action.setAttribute('aria-disabled','true');
 const plan=buttons.find(b=>b.classList.contains('selected'))?.dataset.plan;
 try{
  const body=await read(await fetch('/api/subscriptions/initial',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({plan})}));
  if(body.checkout_url){const url=new URL(body.checkout_url);if(url.protocol!=='https:'||url.hostname!=='checkout.stripe.com'||url.username||url.password)throw Error('Checkout requires review.');location.assign(url.href);return;}
  message(body.status==='active'?'Your plan is active. Return to AeriQuote to measure and save estimates.':'Verification pending. Resume this checkout if needed; do not make another payment.');
 }catch(e){message(e.message);}finally{busy=false;action.removeAttribute('aria-disabled');}
});load();
})();
