// Mark capable same-origin estimate/draft requests, including the recovery module.
const roofingOptionsFetch=window.fetch.bind(window);
window.fetch=function(input,init){
 const url=new URL(input instanceof Request?input.url:input,location.href);
 if(url.origin===location.origin&&/^\/api\/(estimates|workspace-drafts)(?:\/|$)/.test(url.pathname)){
  const headers=new Headers(init?.headers||(input instanceof Request?input.headers:undefined));headers.set('X-AeriQuote-Roofing-Options','1');return roofingOptionsFetch(input,{...init,headers});
 }
 return roofingOptionsFetch(input,init);
};
// Roofing alternatives share one measurement. No customer selection or payments.
let roofingOptionsState=null;
function roofingOptionsActive(){return currentBusinessType()==='roofing';}
function roofingOptionsEnsure(){
 if(!roofingOptionsState)roofingOptionsState=[{id:'default',name:'Roofing service',description:'Service for the measured roof.',rate:null}];
 return roofingOptionsState;
}
function roofingOptionPricing(rate){
 // Run the existing exact-decimal pricing path at this rate, without events or
 // changing dealer defaults, geometry, saved estimates or visible work.
 const field=el('jobPrice'),old=field.value;
 try{field.value=rate;return priceCalc();}finally{field.value=old;}
}
function roofingOptionsSnapshot(){
 if(!roofingOptionsActive())return null;
 return roofingOptionsEnsure().map((o,i)=>({id:o.id,name:o.name,description:o.description,rate:i===0?el('jobPrice').value:o.rate,
   pricing:roofingOptionPricing(i===0?el('jobPrice').value:o.rate)}));
}
function roofingOptionsError(){
 if(!roofingOptionsActive())return '';
 const options=roofingOptionsEnsure();
 if(options.length<1||options.length>3)return 'Use one to three roofing options.';
 for(let i=0;i<options.length;i++){
  const o=options[i],rate=i===0?el('jobPrice').value:o.rate;
  if(!o.name.trim()||o.name.length>120||!o.description.trim()||o.description.length>4000)return 'Enter a name and description for every roofing option (name up to 120 characters, description up to 4,000).';
  if(rate===null||String(rate).trim()===''||!Number.isFinite(Number(rate))||Number(rate)<0)return 'Enter a price per sq. ft. for every roofing option, or remove the unfinished option.';
 }
 return '';
}
function roofingOptionRows(options){
 const row=(label,value)=>`<div class="line"><span>${label}</span><b>${money(value)}</b></div>`;
 const multiple=options.length>1;
 return (multiple?'<p><b>Roofing alternatives — choose one</b><br>All options use the same roof measurement. Prices are alternatives and are not added together.</p>':'')+options.map((o,i)=>{
  const p=o.pricing,heading=`Option ${i+1}: ${escapeHistory(o.name)}`;
  return (multiple?`<section class="roofing-option-report" style="border:1px solid #b4c5c0;padding:12px;margin:12px 0;break-inside:avoid"><h3>${heading}</h3><p style="white-space:pre-wrap;overflow-wrap:anywhere">${escapeHistory(o.description)}</p>`:`<section class="roofing-option-report"><div><b>${escapeHistory(o.name)}</b></div><div style="white-space:pre-wrap;overflow-wrap:anywhere">${escapeHistory(o.description)}</div>`)+
   `<div class="line"><span>${Number(p.area).toLocaleString(undefined,{maximumFractionDigits:2})} ft² × ${money(p.price)} / sq. ft.</span><b>${money(p.subtotal)}</b></div>`+
   (p.extraAmount?row(escapeHistory(p.extraDescription||'Additional services — included in every option'),p.extraAmount):'')+
   (p.discount?row('Promotion discount',-p.discount):'')+row('Subtotal before tax',p.taxBase)+
   row(`Sales tax (${p.gst}%)`,p.gstAmt)+(p.pst?row(`Additional tax (${p.pst}%)`,p.pstAmt):'')+
   (p.mode==='included'?'<div>Taxes included</div>':'')+
   `<div class="line grand"><span>Option total (${escapeHistory(currencyCode())})</span><b>${money(p.total)}</b></div></section>`;
 }).join('');
}
function renderRoofingOptions(){
 let host=el('roofingOptionsEditor');
 if(!host){host=document.createElement('section');host.id='roofingOptionsEditor';host.className='stepcard';el('jobPriceCard').after(host);}
 host.hidden=!roofingOptionsActive();
 if(!roofingOptionsActive()){if(el('roofingCreateBlocker'))el('roofingCreateBlocker').hidden=true;return;}
 let blocker=el('roofingCreateBlocker');
 if(!blocker){blocker=document.createElement('div');blocker.id='roofingCreateBlocker';blocker.className='warning';blocker.setAttribute('role','status');blocker.setAttribute('aria-live','polite');el('createEstimateBtn').after(blocker);}
 blocker.hidden=!(manualRoofQa()&&traceMode);
 blocker.textContent=blocker.hidden?'':'Finish the roof edit before creating the estimate. Use SAVE SECTION CHANGES (or save the roof section), or CANCEL SECTION above the map. Your prices and customer details are kept.';
 const options=roofingOptionsEnsure(),focusId=document.activeElement?.id;
 if(host._optionsState!==options||host.dataset.count!==String(options.length)){
  host.innerHTML='<h2>Roofing options</h2><p>All options use the same roof measurement.</p>'+options.map((o,i)=>
   `<fieldset style="margin:10px 0;padding:12px;border:1px solid #cbd5ce;border-radius:8px"><legend>Option ${i+1}${i===0?' — Default':''}</legend>`+
   `<label for="roofOptionName${i}">Option name</label><input id="roofOptionName${i}" data-index="${i}" data-field="name" maxlength="120" value="${escapeHistory(o.name)}">`+
   `<label for="roofOptionDescription${i}">Description</label><textarea id="roofOptionDescription${i}" data-index="${i}" data-field="description" maxlength="4000" style="width:100%;box-sizing:border-box">${escapeHistory(o.description)}</textarea>`+
   (i?`<label for="roofOptionRate${i}">Price / sq. ft.</label><input id="roofOptionRate${i}" data-index="${i}" data-field="rate" type="number" min="0" step="0.01" value="${escapeHistory(o.rate??'')}">`:'<p>Price / sq. ft.: uses <b>Price for this job</b> above.</p>')+
   `<div id="roofOptionTotal${i}" aria-live="polite"></div>`+(i?`<button type="button" data-remove="${i}" class="ghost">Remove option ${i+1}</button>`:'')+'</fieldset>').join('')+
   (options.length<3?'<button type="button" id="addRoofingOption">Add another option</button>':'<p>Maximum of 3 options</p>')+
   '<p>Additional services and tax/promotion settings apply to every option.</p>';
  host._optionsState=options;host.dataset.count=String(options.length);if(focusId)el(focusId)?.focus();
 }
 options.forEach((o,i)=>{const rate=i===0?el('jobPrice').value:o.rate,p=roofingOptionPricing(rate);el('roofOptionTotal'+i).textContent=rate===null||String(rate).trim()===''?'Enter a price to calculate this option.':`Subtotal ${money(p.subtotal)} · Tax ${money(decimalCurrency('sum',[p.gstAmt,p.pstAmt]))} · Option total ${money(p.total)}`;});
}
document.addEventListener('input',e=>{
 const n=e.target;if(!n.closest('#roofingOptionsEditor')||!n.dataset.field)return;
 roofingOptionsEnsure()[Number(n.dataset.index)][n.dataset.field]=n.value;
 renderSummary();
});
document.addEventListener('click',e=>{
 if(e.target.id==='addRoofingOption'){
  const a=roofingOptionsEnsure();if(a.length>=3)return;
  a.push({id:crypto.randomUUID(),name:'Option '+(a.length+1),description:'',rate:''});renderSummary();el('roofOptionName'+(a.length-1)).focus();
 }
 if(e.target.dataset.remove!==undefined&&e.target.closest('#roofingOptionsEditor')){
  const i=Number(e.target.dataset.remove);if(i>0&&confirm('Remove this roofing option? The other options and roof measurement will be kept.')){roofingOptionsEnsure().splice(i,1);renderSummary();el('addRoofingOption')?.focus();}
 }
});
renderRoofingOptions();

// Offer a deliberate image-free view after aerial failure; never resave or remeasure.
const roofingImageryMessage=estimateImageryMessage;
estimateImageryMessage=function(text,retry=false){
 roofingImageryMessage(text,retry);
 let button=el('useSavedRoofDiagram');if(!button){button=document.createElement('button');button.type='button';button.id='useSavedRoofDiagram';button.textContent='CONTINUE WITHOUT PROPERTY PHOTOS';button.onclick=()=>showEstimateWithoutPropertyImages();el('estimateImageryStatus').appendChild(button);}
 button.hidden=!retry;
};
