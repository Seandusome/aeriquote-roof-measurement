/* Server-owned balances only. Never grants access or stores account data locally. */
(()=>{'use strict';
 const box=document.getElementById('aqBalanceContent'), button=document.getElementById('aqBalanceRefresh');
 if(!box||!button)return;
 let sequence=0;
 function line(label,value){const p=document.createElement('p');p.style.margin='6px 0';const b=document.createElement('strong');b.textContent=label+': ';p.append(b,document.createTextNode(String(value)));return p;}
 async function refresh(){
  const request=++sequence;box.replaceChildren(document.createTextNode('Checking account balances…'));
  try{
   const response=await fetch('/api/account/profile',{credentials:'same-origin',cache:'no-store'});
   if(!response.ok)throw new Error('unavailable');
   const account=await response.json(),v=account.balance_summary;
   if(request!==sequence)return;
   if(!v||!['measurements_remaining','estimates_remaining','extra_measurements_remaining','extra_estimates_remaining'].every(k=>Number.isInteger(v[k])&&v[k]>=0))throw new Error('unavailable');
   const heading=document.createElement('strong');heading.textContent=v.title;
   const message=document.createElement('p');message.textContent=v.message;
   box.replaceChildren(heading,message,line(v.allowance_label+' property measurements remaining',v.measurements_remaining),line(v.allowance_label+' saved estimates remaining',v.estimates_remaining),line('Extra property measurements remaining',v.extra_measurements_remaining),line('Extra saved estimates remaining',v.extra_estimates_remaining));
   if(v.period){const p=document.createElement('p');p.textContent='Current billing period: '+v.period.start.slice(0,10)+' to '+v.period.end.slice(0,10)+'.';box.append(p);}
   const help=document.createElement('p');help.textContent='Extra credits carry forward until used. They do not renew monthly and are used after the included allowance.';box.append(help);
  }catch(e){if(request===sequence)box.replaceChildren(document.createTextNode('Account balances are unavailable. Sign in if needed, then select Refresh balances.'));}
 }
 button.addEventListener('click',refresh);window.addEventListener('aq:allowance-changed',refresh);window.addEventListener('pageshow',refresh);window.addEventListener('focus',refresh);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});refresh();
})();
