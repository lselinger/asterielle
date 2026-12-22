// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Stage B/C presentation and browser-local intent. No device commands or authority. */
import {rememberDisclosure} from '/observatory-preferences.js';
import {guideState,guidePlan} from '/observatory-preferences.js';
import {formatDuration,visitGoalSeconds,acquisitionTargetId,observingObjectives} from '/planner-model.js';
import {installModelArt} from '/model-artwork.js';
import {createStore,validateLibraryManifest,STORAGE_KEY,newId,withPlanWrite} from '/planner-model.js';
const $=id=>document.getElementById(id);
const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
const anchor=(text,href,cls='button')=>{const e=node('a',cls,text);e.href=href;return e;};
async function localJSON(url){const r=await fetch(url,{signal:AbortSignal.timeout(5000)});if(!r.ok)throw new Error('Local catalogue unavailable. Existing plans are preserved.');return r.json();}

// Update an explicit existing item, never a positional/approximate target match.
export function savePlanTime(store,{planId,itemId,targetId,minutes,selectPlan=false}){
 if(!Number.isInteger(minutes)||minutes<1||minutes>720)throw new Error('Saved plans use 1–720 whole minutes. Choose a whole-minute duration in that range.');
 const next=store.state,plan=next.plans.find(p=>p.id===planId),item=plan?.items.find(i=>i.id===itemId);
 if(!item||item.target_id!==targetId)throw new Error('The selected plan entry does not match this target. Reload before editing.');
 if(item.wall_budget)throw new Error('Review the programme visit’s goal and wall reservation in Mission Control.');
 item.duration_minutes=minutes;if(selectPlan)next.selected_plan_id=plan.id;return store.save(next);
}

// Explicit user intent only. Existing IDs, validation and optimistic saves remain
// authoritative; an ambiguous/stale add never becomes an automatic second entry.
export function saveTargetTime(store,{action,planId=null,itemId=null,targetId,minutes}){
 if(action==='update_time')return savePlanTime(store,{planId,itemId,targetId,minutes,selectPlan:true});
 if(!['create_plan','add_target'].includes(action))throw new Error('Choose an explicit planning action.');
 if(!Number.isInteger(minutes)||minutes<1||minutes>720)throw new Error('Saved plans use 1–720 whole minutes.');
 const next=store.state;let plan;
 if(action==='create_plan'){
  if(next.plans.length||planId!==null||itemId!==null)throw new Error('A plan already exists. Review the destination before saving.');
  plan={id:newId(),name:'My first night',site_id:null,items:[]};next.plans.push(plan);next.selected_plan_id=plan.id;
 }else{
  plan=next.plans.find(p=>p.id===planId);
  if(!plan||itemId!==null)throw new Error('Choose an existing destination plan before adding this target.');
  // Choosing a destination and explicitly saving makes it the selected plan,
  // so Review my plan returns to the plan the user just chose.
  next.selected_plan_id=plan.id;
 }
 const item=store.newItem(targetId,minutes);
 if(observingObjectives(plan).some(group=>group.id===acquisitionTargetId(item)))
  throw new Error('This composition is already in the plan. Open its Mission Control objective to add a visit.');
 plan.items.push(item);
 return store.save(next);
}

export function installFirstLight(){
 if(document.body.dataset.firstLightReady==='true'||!document.body.dataset.tasksReady)return;
 document.body.dataset.firstLightReady='true';
 const path=location.pathname;
 const pictureModule=path==='/'||path==='/imaging'?import('/target-pictures.js').then(m=>m.installTargetPictures()).catch(()=>null):null;
 const pictures={async present(target,host){const renderer=await pictureModule;if(renderer)return renderer.present(target,host);host.replaceChildren(node('p','small muted','Target images unavailable. Existing catalogue and plans remain usable.'));},async choose(target){const renderer=await pictureModule;renderer?.choose(target);}};
 function disclose(element,label,open=false){
  if(!element)return null;const box=node('details','journey-details'),summary=node('summary','',label);element.before(box);box.append(summary,element);rememberDisclosure(box,path+label,open);return box;
 }

 if(path==='/'){
  const now=$('observatory-now'),environment=$('environment-standalone'),overview=node('div','home-overview');overview.dataset.workspace='observatory';now.before(overview);overview.append(now);
  const instrument=node('div','instrument-hero'),figure=node('figure','instrument-figure');figure.id='now-instrument';figure.dataset.model='unknown';
  const modelImage=node('img','operational-media');modelImage.id='now-model-render';modelImage.hidden=true;modelImage.alt='Unidentified telescope project illustration';modelImage.decoding='async';
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),use=document.createElementNS(svg.namespaceURI,'use');svg.setAttribute('viewBox','0 0 500 510');svg.setAttribute('role','img');svg.setAttribute('aria-label','Telescope illustration; pose is not telemetry');use.id='now-model-use';use.setAttribute('href','/seestar-models.svg#unknown');svg.append(use);
  const caption=node('figcaption','','Model illustration · pose is not telemetry');caption.id='now-model-caption';figure.append(modelImage,svg,caption);
  const statusCopy=node('div','instrument-status'),name=node('h2','','Telescope identity unavailable'),model=node('p','small muted');name.id='now-telescope-name';model.id='now-telescope-model';
  while(now.firstChild)statusCopy.append(now.firstChild);statusCopy.querySelector('.eyebrow').after(name,model);instrument.append(figure,statusCopy);now.append(instrument);installModelArt({image:modelImage,figure});
  const actions=now.querySelector('.task-actions');actions.querySelector('a').textContent='Explore the sky';
  // Preserve the status/ownership paragraph and existing control link; avoid a
  // second set of claims about hardware state in the discovery area.
  const discovery=node('section','panel home-discovery');discovery.dataset.frame='feature';discovery.dataset.workspace='observatory';discovery.setAttribute('aria-labelledby','next-discovery-title');
  const copy=node('div','discovery-copy');copy.append(node('p','eyebrow','MAKE THE NIGHT YOURS'),node('h2','','Your next discovery'));
  copy.lastChild.id='next-discovery-title';copy.append(node('p','muted','Choose a target. Give it time. Keep the photons.'));
  const featured=node('div','discovery-feature'),image=node('div','discovery-art'),identity=node('div','discovery-identity');
  identity.append(node('h3','','Andromeda Galaxy'),node('p','small muted','M31 · a catalogue starting point, not a visibility prediction.'),anchor('Explore Andromeda','/planner?q=M31#explore','button primary-button'));
  featured.append(image,identity);copy.append(featured);discovery.append(copy);
  const tasks=node('nav','discovery-tasks');tasks.setAttribute('aria-label','Continue your night');
  for(const [title,detail,href]of [['Plan my night','Arrange targets and time.','/planner#plan'],['Plan a photograph','Choose a target and imaging time.','/imaging#capture'],['My sessions & images','Revisit saved originals and stacks.','/imaging#images']]){const a=anchor('',href,'discovery-task');a.append(node('strong','',title),node('span','muted',detail),node('span','task-arrow','↗'));tasks.append(a);}discovery.append(tasks);const support=node('div','home-support');support.dataset.workspace='observatory';overview.after(support);const conditions=node('div','home-conditions');conditions.id='home-condition-slot';conditions.append(environment);support.append(discovery,conditions);
  const load=async()=>{try{const data=await localJSON('/api/catalogue/v1/objects?ids=NGC0224');if(data.targets.length===1)await pictures.present(data.targets[0],image);}catch{image.replaceChildren(node('p','target-no-photo','Reference unavailable · offline catalogue search remains available.'));}};load();document.addEventListener('openseestar:picture-changed',load);
  const scenario=document.querySelector('.progressive-panel:has(.preview-panel)>summary');if(scenario)scenario.textContent='Saved captures & scenario preview';
  const preview=node('section','home-preview-state');preview.dataset.workspace='observatory';preview.append(node('h2','','Your image belongs here'),node('p','muted','No continuous live camera preview is qualified here. Inspect saved captures and stacks in Sessions & Images.'),anchor('Open saved images','/imaging#images'));support.after(preview);
  // The existing scenario preview is retained; the new primary experience never
  // presents its illustrative Andromeda as telescope evidence.
 }else if(path==='/planner'){
  const catalogue=document.querySelector('.catalogue-panel');
  catalogue.querySelector('.task-intro').textContent='Search a familiar name or browse the offline sky.';
  const tools=node('details','explore-tools');tools.append(node('summary','','Filter & visibility tools'));
  const start=$('favourites-only').closest('label'),end=catalogue.querySelector('.target-ranking');
  start.before(tools);while(tools.nextSibling&&tools.nextSibling!==end)tools.append(tools.nextSibling);tools.append(end);
  // Existing filter state, IDs and event handlers are moved intact, not cloned.
 }else if(path==='/imaging'){
  const settings=document.querySelector('.imaging-settings'),form=$('imaging-form'),targetPanel=$('imaging-target-panel');
  $('imaging-settings-title').textContent='Plan your photograph';
  const context=node('section','capture-target-context');context.setAttribute('aria-labelledby','capture-target-name');context.dataset.guideId='capture.target';
  const art=node('div','capture-target-art'),copy=node('div','capture-target-copy');
  const name=node('h3','','What would you like to photograph?');name.id='capture-target-name';
  const designation=node('p','small muted'),source=node('p','tag','PLANNING ONLY · NO ACQUISITION');
  const change=node('button','','Choose a target');change.type='button';change.id='capture-change-target';
  const imageChoice=node('button','','Change image');imageChoice.type='button';imageChoice.hidden=true;
  copy.append(source,name,designation,change,imageChoice);context.append(art,copy);form.before(context);
  const choose=disclose(targetPanel,'Choose a different target',true);
  const params=new URLSearchParams(location.search);
  if(params.has('target')||params.has('entry'))choose.open=false;
  change.onclick=()=>{choose.open=true;$('imaging-target-search').focus();};
  choose.append(anchor('Browse Explore Sky','/planner#explore'));
  const intent=$('imaging-duration-intent');form.prepend(intent);
  const timePresets=node('div','time-presets');timePresets.setAttribute('role','group');timePresets.setAttribute('aria-label','Requested imaging time');
  for(const [label,minutes]of [['30 min',30],['1 hour',60],['2 hours',120]]){const b=node('button','',label);b.type='button';b.dataset.minutes=minutes;b.setAttribute('aria-pressed','false');b.onclick=()=>{$('imaging-total-minutes').value=minutes;$('imaging-total-minutes').dispatchEvent(new Event('input',{bubbles:true}));};timePresets.append(b);}
  intent.prepend(timePresets);$('imaging-total-minutes').closest('label').firstChild.textContent='Requested imaging time · minutes';
  const explanation=[...intent.querySelectorAll('p')].at(-1);explanation.textContent='Exposure-only time. Readout, settling and rejected frames add wall-clock time; accepted integration is reported separately.';
  const saveArea=node('section','plan-time-save'),entryLabel=node('label','','Plan entry'),entry=node('select');entry.id='capture-plan-entry';entryLabel.append(entry);
  const save=node('button','primary-button','Save time to my plan');save.id='capture-save-time';save.dataset.guideId='capture.save-plan';save.type='button';save.disabled=true;
  const status=node('p','small');status.id='capture-plan-status';status.setAttribute('role','status');status.textContent='Choose a target and the time you want to give it.';
  const planDetails=node('details','plan-destination'),planLabel=node('label','','Save in plan'),planSelect=node('select');planSelect.id='capture-destination-plan';planLabel.append(planSelect);planDetails.append(node('summary','','Change destination plan'),planLabel);
  saveArea.append(entryLabel,save,status,anchor('Review my plan','/planner#plan'),planDetails);intent.after(saveArea);
  const exposurePair=$('imaging-duration').closest('.imaging-pair'),exposure=disclose(exposurePair,'Exposure length & sensor settings');
  exposure.append($('imaging-presets'),$('imaging-limits'),$('imaging-use-duration').closest('label'),$('imaging-intent-limit'),explanation);
  const cameraGroup=node('div','capture-camera-settings');
  form.insertBefore(cameraGroup,exposure);cameraGroup.append($('imaging-profile').closest('.imaging-pair'),$('imaging-camera-state'),$('imaging-inspect-camera'),$('imaging-mode').closest('label'));
  disclose(cameraGroup,'Camera & observing mode');
  // Source selection remains visible in the shared subnavigation for other
  // workspaces. Its explanatory prose is contextual, not another full-width row.
  disclose($('imaging-source-note'),'About this camera source');
  const reviewArea=node('div','capture-review-tools');form.append(reviewArea);
  reviewArea.append($('imaging-review'),$('imaging-review-result'),$('imaging-simulation-controls'),$('imaging-hardware-controls'));
  // Readiness is the next task, not an expert-only capability detail.
  reviewArea.id='capture-readiness';reviewArea.prepend(node('h3','','Review capture & readiness'));
  $('imaging-review').textContent='Review capture · no acquisition';

  // Keep legacy execution gates unmodified and reachable, never the primary CTA.
  let target=null,store=null,storeError='',currentPlan=null,selectionTarget=null,destinationId=null,timeTouched=false,prefilling=false,originEntry=null;
  document.addEventListener('openseestar:plan-context',e=>{destinationId=e.detail.plan.id;originEntry=e.detail.item.id;timeTouched=true;entries();});
  const publishGuide=guideState('planner',()=>({ready:!!store,plan:guidePlan(currentPlan),plans:store?.state.plans.map(p=>({id:p.id,name:p.name}))||[],writable:!!store?.writable}));
  function update(){
   const deep=$('imaging-mode').value==='deep_sky';context.hidden=!deep;choose.hidden=!deep;saveArea.hidden=!deep;
   const minutes=Number($('imaging-total-minutes').value);$('imaging-total-minutes').closest('label').title='Target exposure integration goal; not the observing window';
   const valid=Number.isInteger(minutes)&&minutes>=1&&minutes<=720;
   for(const b of timePresets.children)b.setAttribute('aria-pressed',String(minutes===Number(b.dataset.minutes)));
   const plans=store?.state.plans||[],item=currentPlan?.items.find(i=>i.id===entry.value),matches=currentPlan?.items.filter(i=>i.target_id===(target?.canonical_id??target?.id))||[];
   const create=!plans.length,add=!!currentPlan&&!matches.length;
   save.textContent=create?'Create my plan':add?'Add target to my plan':'Save planned time';
   save.disabled=!target||!store?.writable||!valid||!deep||(!create&&!currentPlan)||(matches.length>0&&!item)||Boolean(item&&(item.wall_budget||item.duration_minutes===minutes));
   status.textContent=storeError||(item?.wall_budget?`${formatDuration(visitGoalSeconds(item))} integration goal · ${formatDuration(item.duration_minutes*60)} reserved wall time. Review programme visits in Mission Control.`:!valid?'Saved plans use 1–720 whole minutes.':!target?'Choose a target and the time you want to give it.':create?`Create “My first night” with ${target.name} for ${minutes} minutes. Planning only.`:!currentPlan?'Choose which plan should receive this target.':add?`Add ${target.name} for ${minutes} minutes to “${currentPlan.name}”. Other targets stay unchanged.`:!item?'This target appears more than once. Choose exactly which entry to update.':minutes===item.duration_minutes?`Saved plan allocation: ${minutes} minutes in “${currentPlan.name}”. No acquisition started.`:`Unsaved time: ${minutes} minutes. Save to update only this entry in “${currentPlan.name}” (currently ${item.duration_minutes} minutes).`);
  }
  function prefillTime(){
   const item=currentPlan?.items.find(i=>i.id===entry.value);
   if(!timeTouched&&item){prefilling=true;try{$('imaging-total-minutes').value=String(visitGoalSeconds(item)/60);$('imaging-total-minutes').dispatchEvent(new Event('input',{bubbles:true}));}finally{prefilling=false;}}
  }
  function entries(){
   const state=store?.state,plans=state?.plans||[];
   if(destinationId===null)destinationId=state?.selected_plan_id||'';
   planSelect.replaceChildren();if(!destinationId)planSelect.append(new Option('Choose a plan',''));
   for(const plan of plans)planSelect.append(new Option(plan.name,plan.id));planSelect.value=destinationId;
   planDetails.hidden=(plans.length<2&&!!destinationId)||!plans.length;
   if(plans.length&&!destinationId)planDetails.open=true;
   currentPlan=plans.find(p=>p.id===destinationId);entry.replaceChildren();
   const matches=currentPlan?.items.filter(i=>i.target_id===(target?.canonical_id??target?.id))||[];
   if(matches.length>1)entry.append(new Option('Choose the occurrence to update',''));
   matches.forEach(item=>entry.append(new Option(`${currentPlan.name} · position ${currentPlan.items.indexOf(item)+1} · ${formatDuration(visitGoalSeconds(item))} goal${item.notes?' · '+item.notes.slice(0,60):''}`,item.id)));
   if(originEntry&&matches.some(i=>i.id===originEntry))entry.value=originEntry;
   entryLabel.hidden=matches.length<2;prefillTime();update();publishGuide();
  }
  const ready=localJSON('/api/catalogue/v1/manifest').then(data=>{try{store=createStore(localStorage,validateLibraryManifest(data));if(!store.writable)storeError=store.problem;}catch(e){storeError=e.message;}entries();}).catch(e=>{storeError=e.message;entries();});
  async function showTarget(next){context.dataset.guideTarget=next.id;target=next;const id=next.id;name.textContent=next.name;designation.textContent=(next.identifiers?.slice(0,2)||[id]).join(' · ')+` · RA ${next.ra_hours.toFixed(6)} h · Dec ${next.dec_degrees.toFixed(6)}° · ${next.frame}`;change.textContent='Change target';imageChoice.hidden=false;choose.open=false;
   selectionTarget=id;await pictures.present({...next,id:next.canonical_id??next.id},art);if(selectionTarget!==id)return;
   await ready;entries();
  }
  document.addEventListener('openseestar:capture-target',e=>showTarget(e.detail));
  document.addEventListener('openseestar:picture-changed',e=>{if(target?.id===e.detail)pictures.present(target,art);});
  imageChoice.onclick=()=>{if(target)pictures.choose({...target,id:target.canonical_id??target.id});};
  entry.onchange=()=>{prefillTime();update();};planSelect.onchange=()=>{destinationId=planSelect.value;entries();};$('imaging-total-minutes').addEventListener('input',()=>{if(!prefilling)timeTouched=true;});for(const id of ['imaging-total-minutes','imaging-mode'])$(id).addEventListener('input',update);$('imaging-mode').addEventListener('change',update);
  save.onclick=async()=>{try{
   const action=!store.state.plans.length?'create_plan':entry.value?'update_time':'add_target';
   const original=store;const saved=await withPlanWrite(()=>saveTargetTime(original,{action,planId:action==='create_plan'?null:currentPlan?.id,itemId:entry.value||null,targetId:target.canonical_id??target.id,minutes:Number($('imaging-total-minutes').value)}));
   destinationId=saved.selected_plan_id;entries();status.textContent=`Saved ${$('imaging-total-minutes').value} minutes for ${target.name} in “${currentPlan.name}”. Planning only; no acquisition started.`;
  }catch(e){storeError=e.message;store=null;update();}};
  $('imaging-total-minutes').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing&&$('imaging-mode').value==='deep_sky'){e.preventDefault();if(!e.repeat&&!save.disabled)save.click();}});
  window.addEventListener('storage',e=>{if(e.key===STORAGE_KEY||e.key===null){storeError='Plan changed in another tab. Reload before editing; no changes were overwritten.';store=null;entries();}});
  // A selected camera's state remains available even when its configuration is
  // folded. Acquisition errors and operation progress retain their original UI.
  const cameraBrief=node('p','small capture-camera-brief');cameraBrief.id='capture-camera-brief';context.after(cameraBrief);
  const observer=new MutationObserver(()=>{cameraBrief.textContent=$('imaging-camera-state').textContent;});observer.observe($('imaging-camera-state'),{childList:true,subtree:true,characterData:true});cameraBrief.textContent=$('imaging-camera-state').textContent;
 }
}
