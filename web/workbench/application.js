// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {pulseRows} from '/pulse-telemetry.js';
import {installHeaterControl} from '/heater-control.js';
import {rememberFilterChoice} from '/observing-preferences.js';
import {pictureFrame,libraryFrame} from '/picture-frame.js';
import {installImageView} from '/image-view.js';
import {boundPicture,parsePictureSource,imageProvenance} from '/picture-sources.js';
import {pictureSourcePicker} from '/picture-source-picker.js';
import {instrumentIcon} from '/instrument.js';
import {circularControl} from '/circular-control.js';
import {newBrowserId} from '/browser-id.js';
import {DESTINATIONS,cameraLabel,installSourceContext,installTransientMenus,telescopeStatus,pinDetails} from '/observatory-preferences.js';
import {captureHref,observingObjectives} from '/planner-model.js';

/* Production presentation adapter. The existing backend owns every device operation. */
import {createTonightPlan,createTrajectoryWidget} from '/workbench/trajectory.js';
import {sessionFetch,sessionExpired} from '/browser-session.js';
import {demoWeather,weatherModel as baseWeatherModel} from './weather-data.js';
const weatherModel=(data,options)=>({...baseWeatherModel(data,{...options,demo:/synthetic/i.test(data?.source||'')}),live:true});
import {createStore,validateLibraryManifest,newId,STORAGE_KEY,withPlanWrite} from '/planner-model.js';
import {saveTargetTime} from '/first-light-experience.js';
import {installTargetDiscovery} from '/target-discovery.js';
import {installTargetPictures} from '/target-pictures.js';
import {savedPreviewBlob} from '/image-library.js';
import {installPlannerPresence} from '/session-presence.js';
import {paintStorage} from '/observatory-storage.js';

export const templates=Object.fromEntries(['weather','targets','preview','plan','notes','remote','catalogue','equipment','live-camera','photographic-project'].map(id=>[id,'<div class="wb-content"></div>']));
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const link=(text,href)=>{const a=el('a',text,'wb-link');a.href=href;return a;};
const button=(text,fn)=>{const b=el('button',text);b.type='button';b.onclick=fn;return b;};
let initialized=false,config=null,csrf=null,tel=null,snapshotAt=0,store=null,manifest=null,callbacks=null,refreshing=false,weatherPending=false,weatherDue=0;
let inventoryAt=0;
let captures=[],sessions=[],notesId=null;
let updateTrajectory=null, tonightPlan=null, tonightReadback=null, tonightReadAt=0;
let projectWidget;
let recordedObservation=null,observingLibrary=null;
let weatherPrefs={schema_version:1,enabled:false,bortle:{}};
try{const saved=JSON.parse(localStorage.getItem('openseestar.environment'));if(saved?.schema_version===1&&typeof saved.enabled==='boolean'&&saved.bortle&&typeof saved.bortle==='object')weatherPrefs=saved;}catch{}
const targetNames=new Map(),nameAttempts=new Set();
const contents=new Map(),paints=new Map();
let liveControls;
// The existing capture store permits one bounded local image preparation at a time.
// Restoring multiple viewers queues reads; it never retries acquisition or device commands.
let previewQueue=Promise.resolve();
function readSavedPreview(path,native){const read=previewQueue.then(()=>savedPreviewBlob(path,{native}));previewQueue=read.catch(()=>{});return read;}
const operating=()=>tel?.operating_context;
const projectMode=()=>operating()?.mode?(operating().mode==='simulator'?'simulator':'physical'):null;
const profile=()=>{
 const context=operating();
 if(context?.mode==='simulator')return {id:'simulator',source:'simulated',model_key:context.simulator_model,
  name:context.simulator_name,model_name:context.simulator_name,
  observatory:{optional_camera:context.simulator_telemetry?.camera_count>1}};
 return tel?.devices?.find(p=>p.id===(tel.observe_control?.profile_id||tel.selected_id)&&p.source==='alpaca')||null;
};
const source=p=>p?.source==='simulated'?'SIMULATED DEVICE':p?.source==='alpaca'?'Real telescope':'Unverified device';
const fresh=p=>p&&['available','cached'].includes(p.state)&&p.value!==null&&Number.isFinite(p.age_seconds)&&p.age_seconds+(Date.now()-snapshotAt)/1000<(p.fresh_for_seconds??30);
function sample(p){return fresh(p)?String(p.value)+(p.unit?' '+p.unit:'')+((p.source==='synthetic_fixture'||p.evidence==='synthetic_fixture')?' · SIMULATED':''):p?.state==='unsupported'?'Unsupported':p?.state==='disconnected'?'Disconnected':p?.state==='stale'||p?.last_success?'Stale':'Unavailable';}
async function api(url,value){
 const response=await sessionFetch(url,{cache:'no-store',signal:AbortSignal.timeout(value?30000:10000),...(value?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},body:JSON.stringify(value)}:{})});
 const data=await response.json();if(!response.ok){const e=new Error(data.error||'Application request failed');e.status=response.status;throw e;}return data;
}
function report(message){const n=document.getElementById('save-status');if(n)n.textContent=message;}
function accept(data){
 const previous=operating();tel=data;const p=profile(),next=operating();
 if(previous?.mode!==next?.mode||previous?.active_site_id!==next?.active_site_id||previous?.simulator_site!==next?.simulator_site||previous?.simulator_telemetry?.scenario_revision!==next?.simulator_telemetry?.scenario_revision){
  weatherDue=0;
  if(next?.mode==='simulator'||weatherPrefs.enabled)void loadWeather();
  else if(next){
   const site=next.sites.find(entry=>entry.id===next.active_site_id);
   const source=site?'Forecast is off. Enable site sharing below.':'Choose an observing site in the observatory status menu.';
   callbacks?.setWeather(weatherModel({state:'unavailable',values:{},source},{site:site?.name,zone:site?.timezone}));
  }
 }
document.dispatchEvent(new CustomEvent('openseestar:source',{detail:{simulation:operating()?.mode==='simulator',name:p?.source==='alpaca'?p.name:null,state:telescopeStatus(p,tel?.live_view)}}));snapshotAt=Date.now();paintEquipment();callbacks?.showActivePreview(tel?.live_view);liveControls?.paint();callbacks?.refreshHeader();}
function navigation(){
 const nav=el('nav',undefined,'wb-destinations');nav.setAttribute('aria-label','Full observatory workspaces');
 installTransientMenus();
 const header=document.querySelector('header.topbar');
 const destinations=[...DESTINATIONS,['pocket','Pocket Observatory','/pocket','camera']];
 const groups=[['Observe & plan',['observatory','observe','explore','framing','projects','plan']],
  ['Instruments',['equipment','storage','terrestrial','capture','control','images','pulse','pocket']],
  ['Setup & tools',['setup','settings','diagnostics']]];
 const query=new URLSearchParams(location.search);
 const current=query.get('view')==='terrestrial'?'terrestrial':query.get('standalone')==='1'?'control':query.get('tool')==='pulse'?'pulse':'observatory';
 for(const [heading,ids]of groups){
  const group=el('div',undefined,'wb-destination-group');
  group.append(el('span',heading,'wb-destination-heading'));
  for(const [id,name,path,icon]of destinations.filter(entry=>ids.includes(entry[0]))){
   const row=el('a',undefined,'wb-destination');
   row.href=path;row.dataset.guideId='nav.'+id;
   if(id===current)row.setAttribute('aria-current','page');
   row.append(instrumentIcon(icon,{tile:true}),el('span',name));
   group.append(row);
  }
  nav.append(group);
 }
 const menu=el('details',undefined,'wb-navigation');
 const summary=el('summary','Navigate');summary.setAttribute('aria-label','Application navigation');
 nav.prepend(button('Observatory Mode',event=>{menu.open=false;callbacks.openObservatoryMode(event);}));
 menu.append(summary,nav);header.append(menu);
 pinDetails(menu,nav);
 nav.addEventListener('click',event=>{
  if(event.target.closest('a.wb-destination'))menu.open=false;
 });
 installSourceContext(nav);
 const first=el('section',undefined,'wb-first-run');first.id='wb-first-run';first.hidden=true;
 first.append(el('strong','Start observing'),link('Find my telescope','/welcome?connect=1'));
 first.append(link('Open Observatory','/observe'));
 const dismiss=el('button','Dismiss');dismiss.type='button';dismiss.onclick=()=>{first.hidden=true;try{sessionStorage.setItem('asterielle.first-run-dismissed','1');}catch{}};
 first.append(dismiss);document.querySelector('.workbench-heading').after(first);
 import('/mobile-login.js').then(m=>m.installPhoneLogin({host:nav})).catch(()=>{});
 import('/guided-workflows.js').then(m=>m.installGuides({host:nav,invitation:()=>document.getElementById('wb-first-run')?.hidden===false})).catch(()=>{});

}
function paintEquipment(){
 const p=profile(), fields=p?.device_telemetry?.fields||{};
 const owner=tel?.observe_control?.profile_id===p?.id?tel?.observe_control:null;
 const stateLabel=telescopeStatus(p,owner||tel?.live_view);
 window.OpenSeestarWorkbenchStatus={title:p?.name||'No telescope selected',detail:stateLabel,readings:[['Tracking',fields['telescope:0/tracking']],['Pointing',fields['telescope:0/azimuth']]].filter(([,value])=>fresh(value)).map(([label,value])=>({label,value:sample(value)}))};
 const root=contents.get('equipment');
 if(!root)return;
 const state=root.querySelector('[data-device-state]'),facts=root.querySelector('.equipment-summary'),
  readingsTable=root.querySelector('.equipment-readings'),detail=root.querySelector('.equipment-detail'),
  sensors=root.querySelector('.equipment-sensors'),resources=root.querySelector('.equipment-resources');
 root.querySelector('[data-device-name]').textContent=p?.name||'No telescope selected';
 state.textContent=stateLabel;
 state.dataset.connected=String(stateLabel==='Connected');
 for(const group of [facts,sensors,resources,readingsTable])group.replaceChildren();
 const add=(label,value,title,table=facts)=>{
  if(value===null||value===undefined)return;
  const cell=el('dd',value);
  if(title)cell.title=title;
  const row=el('div',undefined,'equipment-fact');
  row.append(el('dt',label),cell);
  table.append(row);
 };
 if(p?.source==='simulated'){
  const readings=operating()?.simulator_telemetry;
  add('Observatory',operating()?.simulated_site.name);
  add('Camera',readings?.camera_count===2?'Telephoto and Wide Angle · simulated':'Telephoto · simulated');
  if(readings?.connected){
   add('Mount',(readings.encoder.alignmentmode===0?'Alt/Az':'EQ')+' · Tracking '+(readings.tracking?'on':'off'));
   add('Arm',readings.arm);
   add('Camera state',readings.camera_state);
  }
  if(Number.isFinite(readings?.battery_percent))add('Battery',readings.battery_percent+'% simulated',null,resources);
  if(Number.isFinite(readings?.storage_free_gb))add('Telescope storage',readings.storage_free_gb+' GB simulated',null,resources);
 }
 if(p)for(const [label,value] of pulseRows(p.id,fields,operating()))add(label,value,null,sensors);
 const encoder=owner?.encoder;
 if(Date.now()-Date.parse(encoder?.read_at)<30000){
  const geometry={0:'Alt/Az',1:'Polar',2:'Equatorial'};
  const tracking=fields['telescope:0/tracking'];
  const mode=geometry[encoder.alignmentmode];
  if(mode)add('Mount',mode+(fresh(tracking)?' · Tracking '+(tracking.value?'on':'off'):''));
  else if(fresh(tracking))add('Tracking',tracking.value?'On':'Off');
  if(typeof encoder.athome==='boolean')add('Arm',encoder.athome?'At home':'Away from home');
 }
 const status={
  'telescope:0/tracking':['Tracking',['Off','On']],
  'telescope:0/atpark':['Park',['Unparked','Parked']],
  'telescope:0/slewing':['Motion',['Stationary','Moving']],
  'telescope:0/altitude':['Altitude'],
  'telescope:0/azimuth':['Azimuth'],
  'camera:0/camerastate':['Camera',['Idle','Waiting','Exposing','Reading','Downloading','Needs attention']],
  'camera:1/camerastate':['Wide Angle camera',['Idle','Waiting','Exposing','Reading','Downloading','Needs attention']],
  'filter':['Filter'],
  'focuser:0/position':['Focus position']
 };
 for(const [key,[label,values]] of Object.entries(status)){
  const field=fields[key];
  if(fresh(field))add(label,values?.[Number(field.value)]??sample(field),[field.source,field.received_at].filter(Boolean).join(' · '),readingsTable);
 }
 if(owner?.controls_ready){
  if(!fresh(fields.filter)&&owner.filterwheel?.name)add('Last checked filter',owner.filterwheel.name,null,readingsTable);
  if(!fresh(fields['focuser:0/position'])&&Number.isInteger(owner.focuser?.position))add('Last checked focus',String(owner.focuser.position),null,readingsTable);
 }
 detail.hidden=!readingsTable.childElementCount;
 const storage=recordedObservation?.storage;
 paintStorage(root.querySelector('[data-observatory-storage]'), p?.source==='simulated'?{observatory:storage?.observatory}:storage,undefined,{compact:true,equipment:true});
 const img=root.querySelector('img'), known=['s30','s30-pro','s50','s50-pro'].includes(p?.model_key);
 img.hidden=!known;
 if(known){
  const src='/visual/'+p.model_key+'.webp';
  if(img.getAttribute('src')!==src)img.src=src;
  img.alt=p.model_name+' illustration';
 }
}
function equipment(root){
 const name=el('h3','Loading telescope…');name.dataset.deviceName='';
 const state=el('p',undefined,'equipment-state');state.dataset.deviceState='';
 const image=el('img',undefined,'operational-media wb-telescope-art');image.hidden=true;
 const facts=el('dl',undefined,'equipment-facts equipment-summary');
 const sensors=el('dl',undefined,'equipment-facts equipment-sensors');
 const resources=el('dl',undefined,'equipment-facts equipment-resources');
 const detail=el('details',undefined,'equipment-detail');
 detail.append(el('summary','Equipment readings'),el('dl',undefined,'equipment-facts equipment-readings'));
 const identity=el('div',undefined,'wb-equipment-identity'), summary=el('div');
 summary.append(name,state);identity.append(image,summary);
 const storage=el('div',undefined,'wb-equipment-storage');storage.dataset.observatoryStorage='';storage.id='observatory-storage';
 const actions=el('div',undefined,'wb-equipment-actions');
 liveControls??=liveView();
 actions.append(liveControls.equipmentConnection,link('Diagnostics','/?classic=1#diagnostics'));
 const feedback=el('p',undefined,'small');feedback.setAttribute('role','status');
 feedback.dataset.equipmentConnectionStatus='';
 root.classList.add('wb-equipment');
 root.append(identity,sensors,facts,resources,storage,actions,detail,feedback);
 paintEquipment();
}
function plan(){return store?.state.plans.find(p=>p.id===store.state.selected_plan_id)||null;}
function paintPlan(){
 if(!tonightPlan)return;
 const {tools,update}=tonightPlan,selected=plan();
 tools.replaceChildren();
 const mission=link('Mission Control ↗',selected?'/planner?plan='+encodeURIComponent(selected.id)+'#plan':'/planner#plan');
 tools.append(mission);
 if(store?.problem)tools.append(el('small',store.problem));
 update(tonightReadback,selected,config,tonightReadAt);
 if(!store)return;const select=el('select');select.setAttribute('aria-label','Selected observing plan');select.append(new Option('Choose a plan',''));
 for(const p of store.state.plans)select.append(new Option(p.name,p.id));select.value=selected?.id||'';select.onchange=async()=>{const original=store;try{const next=original.state;next.selected_plan_id=select.value||null;await withPlanWrite(()=>original.save(next));paintPlan();paintNotes();}catch(e){report(e.message);}};tools.append(select);
 if(!selected){tools.append(el('p','Discover a target to create your first plan.'));return;}
 const missing=selected.items.map(i=>i.target_id).filter(id=>!nameAttempts.has(id)).slice(0,50);if(missing.length){missing.forEach(id=>nameAttempts.add(id));api('/api/catalogue/v1/objects?ids='+encodeURIComponent(missing.join(','))).then(data=>{for(const t of data.targets||[])targetNames.set(t.id,t.name);paintPlan();}).catch(()=>{});}
 const details=el('details'),list=el('ul');
 for(const objective of observingObjectives(selected)){
  const row=el('li',targetNames.get(objective.targetId)||objective.id),visits=el('ul');
  if(objective.id.startsWith('previous:'))row.append(' · Historical centre');
  objective.visits.forEach((item,index)=>{
   const visit=el('li');visit.append(link('Visit '+(index+1)+' · Configure Capture',captureHref(selected,item)));visits.append(visit);
  });
  row.append(visits);list.append(row);
 }
 if(selected.items.length){details.append(el('summary','Capture settings'),list);tools.append(details);}
}
function paintNotes(){
 const root=contents.get('notes');if(!root)return;const selected=plan();root.replaceChildren(el('p','Notes belong to your selected observing-plan entry.'));
 const choose=el('select');choose.setAttribute('aria-label','Plan entry for notes');for(const item of selected?.items||[])choose.append(new Option(item.target_id,item.id));if(!(selected?.items||[]).some(i=>i.id===notesId))notesId=selected?.items[0]?.id||null;choose.value=notesId||'';
 const text=el('textarea');text.maxLength=2000;text.setAttribute('aria-label','Existing plan entry notes');const item=selected?.items.find(i=>i.id===notesId);text.value=item?.notes||'';text.disabled=!item||!store?.writable;
 choose.onchange=()=>{notesId=choose.value;paintNotes();};text.onchange=async()=>{const original=store;try{const next=original.state,p=next.plans.find(p=>p.id===selected.id),i=p?.items.find(i=>i.id===notesId);if(!i||i.notes!==item.notes)throw Error('Plan-entry notes changed elsewhere; your draft is retained. Reload before saving.');i.notes=text.value;await withPlanWrite(()=>original.save(next));report('Plan-entry notes saved.');}catch(e){report(e.message);}};root.append(choose,text,link('Open complete plan','/planner'));
}
function mountPersonalTargets(root){
 let tools;
 import('/personal-targets.js').then(({installPersonalTargets})=>{
  tools=installPersonalTargets({host:root,onSaved:async target=>{
   const updated=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));
   manifest.splice(0,manifest.length,...updated);targetNames.set(target.id,target.name);
   const input=root.querySelector('[type=search]');
   input.value=target.name;input.dispatchEvent(new Event('input',{bubbles:true}));
   report(target.name+' saved locally. Review it before adding it to your plan.');
  }});
 }).catch(()=>report('Personal target tools unavailable; existing catalogue remains usable.'));
 return target=>tools?.frameTarget(target);
}
function catalogue(root){
 root.innerHTML='<label for="catalogue-search">Search the offline sky catalogue</label><input id="catalogue-search" data-identity="target-search" type="search" placeholder="Rosette, M31, NGC 6543…"><div data-identity="identity-suggestions" role="listbox" hidden></div><p data-identity="identity-message" role="status"></p><section data-identity="identity-review" hidden></section>';
 installTargetDiscovery({scope:root,onFrame:mountPersonalTargets(root),typeLabel:t=>String(t).replaceAll('_',' '),canAdd:()=>!!store?.writable,onAdd:async t=>{
  try{const selected=plan();if(store.state.plans.length&&!selected)throw Error('Choose a destination plan in Tonight’s Plan first.');
   const original=store;await withPlanWrite(()=>saveTargetTime(original,{action:selected?'add_target':'create_plan',planId:selected?.id||null,targetId:t.id,minutes:60}));
   paintPlan();report(t.name+' added to the plan for one hour.');
  }catch(error){report(error.message);}
 }});
 const pictures=installTargetPictures();
 root.addEventListener('openseestar:target-reviewed',event=>{
  const context=el('div');root.querySelector('[data-identity=identity-review]').append(context);
  pictures.present(event.detail,context).catch(()=>{context.textContent='Reference image unavailable';});
 });
}
function discovery(root){
 root.innerHTML='<label for="target-search">Search the offline sky catalogue</label><input id="target-search" type="search" placeholder="Rosette, M31, Sh2-129…"><div id="identity-suggestions" role="listbox" hidden></div><p id="identity-message" role="status"></p><section id="identity-review" hidden></section>';
 const duration=el('input');duration.type='number';duration.min='1';duration.max='720';duration.value='60';duration.id='wb-duration';const label=el('label','Planned integration (minutes)');label.htmlFor=duration.id;root.prepend(label,duration);
 installTargetDiscovery({scope:root,onFrame:mountPersonalTargets(root),canAdd:()=>!!store?.writable,typeLabel:t=>String(t).replaceAll('_',' '),onAdd:async t=>{try{const p=plan();if(store.state.plans.length&&!p)throw Error('Choose a destination plan in Tonight’s Plan first');targetNames.set(t.id,t.name);const original=store;await withPlanWrite(()=>saveTargetTime(original,{action:p?'add_target':'create_plan',planId:p?.id||null,targetId:t.id,minutes:Number(duration.value)}));paintPlan();paintNotes();report(t.name+' explicitly added to your plan. No telescope command sent.');}catch(e){report(e.message);}}});
 const pictures=installTargetPictures();root.addEventListener('openseestar:target-reviewed',event=>{const host=el('div'),favourite=button('Toggle favourite',async()=>{try{if(!store?.writable)throw Error('Planner storage unavailable');const original=store,next=original.state;next.favourites=next.favourites.includes(event.detail.id)?next.favourites.filter(id=>id!==event.detail.id):[...next.favourites,event.detail.id];await withPlanWrite(()=>original.save(next));report('Favourite preference saved for '+event.detail.name);}catch(e){report(e.message);}});root.querySelector('#identity-review').append(favourite,host);pictures.present(event.detail,host).catch(()=>host.textContent='Reference image unavailable');});
 root.append(link('All filters, favourites & visibility tools','/planner'));
}
function liveView(){
 const cameraPanel=el('section',undefined,'wb-passive-camera');
 const remotePanel=el('section',undefined,'operational-remote');
 remotePanel.dataset.liveControls='';
 const status=el('p','','small'), position=el('p','','small operational-position');
 status.setAttribute('role','status');
 const owner=()=>{
  const current=tel?.observe_control;
  return current&&current.profile_id===profile()?.id?current:null;
 };
 let connecting=false,controlPending=false,snapshotPending=false, failure='',snapshotError='';

 async function connectOrDisconnect(){
  const p=profile();
  if(!p||connection.disabled)return;
  const disconnecting=Boolean(owner());
  connecting=true;failure='';paint();
  try{
   await api('/api/observe/v1',disconnecting?{action:'disconnect'}:{action:'connect',source:p.source==='simulated'?'simulator':'alpaca',profile_id:p.source==='simulated'?null:p.id});
   for(let i=0;i<100;i++){
    const state=await api('/api/observe/v1');
    if(!state.busy){
     if(state.error)throw new Error(state.error);
     if(disconnecting?state.phase==='disconnected':state.phase==='ready'&&state.mount_link==='verified'&&state.camera_link==='verified'){
      return;
     }
    }
    await new Promise(resolve=>setTimeout(resolve,250));
   }
   throw new Error('The telescope connection is still being checked.');
  }catch(error){failure=error.message;}
  finally{connecting=false;await refresh();paint();}
 }
 const connection=button('Connect Telescope',connectOrDisconnect);
 const equipmentConnection=button('Connect Telescope',connectOrDisconnect);
 const chooseTelescope=link('Choose Telescope','/telescope-setup');

 async function control(action,fields={}){
  const id=profile()?.id;
  if(!id||controlPending)return;
  controlPending=true;failure='';paint();
  try{accept(await api('/api/telescopes/v1',{action,id,...fields}));}
  catch(error){failure=error.message;}
  finally{controlPending=false;paint();}
 }
 const openArm=button('Open Arm',()=>control('session_open_arm',{attended:true}));
 const closeArm=button('Close Arm',()=>{
  if (profile()?.source === 'simulated' || window.confirm('Is the telescope arm clear to fold?')) {
   control('session_close_arm',{attended:true});
  }
 });
 const interruptArm=button('Request arm stop',()=>control('session_stop_arm'));
 interruptArm.title='Use if the arm cannot continue safely.';
 const checkStop=button('Check mount position',()=>control('session_check_stop'));
 const armActions=el('div',undefined,'remote-actions');armActions.append(openArm,closeArm,checkStop);
 const armNote=el('p','Keep the arm’s path clear and the telescope away from direct sunlight.','small arm-safety-note');
 const eqNote=el('p','Prepare and polar-align the telescope in its manufacturer app before using its existing EQ setup.','small');
 const accessory=(kind,selection=null)=>control('session_accessory',{kind,selection});
 const readFocus=button('Read focus',()=>accessory('focuser'));
 const focusMinus=button('Focus −',()=>accessory('focuser',-10));
 const focusPlus=button('Focus +',()=>accessory('focuser',10));
 const readFilter=button('Filter…',()=>accessory('filterwheel'));
 const filters=el('select');filters.setAttribute('aria-label','Telephoto filter');
 const filterLabel=el('label',undefined,'wb-filter-control');filterLabel.append(el('span','Filter'),filters);
 filters.onchange=()=>{rememberFilterChoice(filters.value);accessory('filterwheel',filters.value);};
 const focus=el('p','','small');
 const heater=el('div');const paintHeater=installHeaterControl(heater,selection=>accessory('heater',selection));
 const independent=el('section',undefined,'remote-native');independent.setAttribute('aria-label','Arm and filter');
 armActions.append(readFilter,filterLabel);
 independent.append(armActions,armNote,interruptArm,eqNote,heater);

 const movement=el('section',undefined,'operational-steering');movement.setAttribute('aria-label','Directional movement');
 const pad=el('div',undefined,'operational-steering-pad');
 const stick=circularControl(pad,{live:true,deadZone:.035});
 let gesture=null, input=null, timer=null;
 const steer=(action,session,fields={})=>api('/api/telescopes/v1',{
  action:'session_steering_'+action,id:session.profile,gesture:session.id,...fields
 });
 function stopSteering(){
  const active=gesture;gesture=null;clearInterval(timer);timer=null;
  if(active)void steer('stop',active).catch(error=>{failure=error.message;paint();});
 }
 async function updateSteering(){
  const active=gesture;
  if(!active?.started||active.pending)return;
  active.pending=true;
  try{
   const result=await steer('update',active,{sequence:active.sequence++,x:input.x,y:input.y});
   if(gesture!==active)return;
   if(!result.active){stick.reset();return;}
   if(result.position)showPosition(result.position);
  }catch(error){
   if(gesture===active){failure=error.message;stick.reset();paint();}
  }finally{active.pending=false;}
 }
 pad.addEventListener('openseestar:joystick-intent',async({detail})=>{
  const changed=detail.x!==input?.x||detail.y!==input?.y;
  input=detail;
  if(!detail.engaged){stopSteering();return;}
  if(gesture){if(changed)void updateSteering();return;}
  if(!detail.strength)return;
  const active={profile:profile().id,id:newBrowserId().replaceAll('-',''),sequence:1,pending:false};
  gesture=active;failure='';
  try{
   if(!(await steer('start',active,{x:detail.x,y:detail.y})).active)throw Error('Steering has stopped. Release the joystick before trying again.');
   if(gesture!==active){await steer('stop',active);return;}
   active.started=true;await updateSteering();
   if(gesture===active)timer=setInterval(updateSteering,140);
  }catch(error){if(gesture===active){failure=error.message;stick.reset();paint();}}
 });
 const stopMotion=button('Stop Motion',()=>gesture?stick.reset():control('session_stop_nudge'));
 stopMotion.classList.add('wb-stop-motion');
 movement.append(pad);

 const solar=el('input');solar.type='checkbox';solar.onchange=paint;
 const confirm=el('label');confirm.append(solar,' The telescope is pointed away from the Sun.');
 confirm.className='wb-camera-solar';
 const exposure=el('select');exposure.setAttribute('aria-label','Snapshot exposure');
 exposure.append(...[.05,.2,1].map(seconds=>new Option(`${seconds} s`,seconds)));
 const camera=el('select');camera.setAttribute('aria-label','Preview camera');
 camera.append(new Option('Telephoto','0'),new Option('Wide Angle','1'));
 camera.onchange=paint;
 const cameraSettings=el('details',undefined,'wb-camera-settings');
 const exposureLabel=el('label','Exposure');exposureLabel.append(exposure);
 cameraSettings.append(el('summary','Camera settings'),exposureLabel);
 const take=button('Take Telephoto Snapshot',async()=>{
  if(take.disabled)return;
  snapshotPending=true;snapshotError='';paint();
  try{await api('/api/observe/v1',{action:'field_snapshot',camera:Number(camera.value),seconds:Number(exposure.value),clear_of_sun:solar.checked});await refresh();}
  catch(error){snapshotError=error.message;}
  finally{snapshotPending=false;paint();}
 });
 const stopPhoto=button('Stop Snapshot',async()=>{
  try{await api('/api/observe/v1',{action:'field_abort'});await refresh();}
  catch(error){snapshotError=error.message;paint();}
 });
 const startPreview=button('Start Preview',async()=>{
  if(startPreview.disabled)return;
  snapshotPending=true;snapshotError='';paint();
  try{await api('/api/observe/v1',{action:'field_preview_start',camera:Number(camera.value),seconds:Number(exposure.value),clear_of_sun:solar.checked});await refresh();}
  catch(error){snapshotError=error.message;}
  finally{snapshotPending=false;paint();}
 });
 const stopPreview=button('Stop Preview',async()=>{
  try{await api('/api/observe/v1',{action:'field_preview_stop'});await refresh();}
  catch(error){snapshotError=error.message;paint();}
 });
 cameraSettings.append(take,stopPhoto);
 const cameraAction=el('div',undefined,'wb-camera-actions');
 cameraAction.append(camera,startPreview,stopPreview,cameraSettings);
 const savedLinks=el('div',undefined,'wb-actions');
 let savingPhoto=false;
 function showDownloads(id,source){
  const label=source==='synthetic_fixture'?'Simulated frame':'Camera frame';
  savedLinks.replaceChildren(el('span',label,'small'),link('Download Original',`/api/captures/v1/${id}/original`),
    link('Download FITS',`/api/captures/v1/${id}/fits`),link('Metadata',`/api/captures/v1/${id}/metadata`));
 }
 const savePhoto=button('Save Frame',async()=>{
  const photo=remoteViewer.photo;
  if(savingPhoto||!photo?.transient)return;
  const profileId=selected;
  savingPhoto=true;snapshotError='';paint();
  try{
   const saved=await api('/api/observe/v1',{action:'field_preview_save',frame_id:photo.capture_id});
   if(selected===profileId)showDownloads(saved.capture_id,photo.source);
  }catch(error){snapshotError=error.message;}
  finally{savingPhoto=false;paint();}
 });

 // Each viewer has display-only geometry. Fetch and decode a frame once per
 // requested resolution in this page, then paint all viewers from that result.
 const frames=new Map();
 function viewer(container,passive=false){
  const area=el('section',undefined,'live-camera-result');
  const image=el('img',undefined,'scientific-media');image.hidden=true;
  const empty=el('div','No camera frame yet','wb-camera-empty');
  const message=el('p','','small'),stats=el('p','','small');
  message.dataset.previewStatus='';stats.dataset.previewStats='';
  const receipt=el('div',undefined,'wb-preview-receipt');receipt.append(message,stats);
  area.append(empty,image);container.append(area,receipt);
  const overlay=el('div','','wb-viewfinder-pose');overlay.hidden=true;
  const orientation=button('Orientation',()=>{
   view.orientation=!view.orientation;
   orientation.setAttribute('aria-pressed',String(view.orientation));
   paint();
  });
  orientation.hidden=true;
  orientation.setAttribute('aria-pressed','false');
  const view={container,image,empty,message,stats,photo:null,native:false,orientation:false,overlay,orientationButton:orientation};
  installImageView(image,{scaleModes:true,compact:true,onModeChange(mode){
   view.native=mode==='native';
   paint();
  }});
  area.querySelector('.image-view-viewport').append(overlay);
  receipt.append(orientation);
  if(passive){
   const detach=link('Open in new window','/?view=camera&standalone=1');
   detach.target='_blank';detach.rel='noopener';
   if(new URLSearchParams(location.search).get('view')!=='camera')receipt.append(detach);
  }
  return view;
 }
 const viewfinder=el('section',undefined,'wb-integrated-camera');viewfinder.id='live-camera-terrestrial';
 const remoteViewer=viewer(viewfinder), cameraViewer=viewer(cameraPanel,true);
 const viewers=[remoteViewer,cameraViewer];

 function clearFrames(){
  for(const entry of frames.values())if(entry.priorUrl){URL.revokeObjectURL(entry.priorUrl);entry.priorUrl=null;}
  frames.clear();
  for(const view of viewers){
   view.photo=null;view.image.hidden=true;view.image.removeAttribute('src');
   delete view.image.dataset.frameId;view.empty.hidden=false;
  }
 }
 function paintFrames(photo){
  if(!photo?.capture_id)return;
  for(const view of viewers){
   if(!view.container.isConnected)continue;
   const native=view.native, id=photo.capture_id, query=native?'?resolution=native':'';
   const previous=frames.get(native);
   if(previous?.id===id){
    if(previous.url&&view.image.getAttribute('src')!==previous.url){
     view.photo=photo;view.image.src=previous.url;view.image.dataset.frameId=id;
     view.image.alt=(photo.camera===1?'Wide Angle exposure':'Telephoto exposure')+
       ' · '+imageProvenance(photo).label+(native?' · Full raster':'');
     view.image.hidden=false;view.empty.hidden=true;
    }
    continue;
   }
   if(previous?.pending)continue;
   const entry={id,pending:true,priorUrl:previous?.url||previous?.priorUrl};
   frames.set(native,entry);
   void (async()=>{
    let next;
    try{
     const live=readSavedPreview(`/api/preview/v1/frame/${id}${query}`,native);
     const blob=await (photo.transient?live:live.catch(()=>readSavedPreview(`/api/captures/v1/${id}/preview${query}`,native)));
     next=URL.createObjectURL(blob);
     const loaded=new Image();loaded.src=next;await loaded.decode();
     if(frames.get(native)!==entry)return;
     if(entry.priorUrl){URL.revokeObjectURL(entry.priorUrl);entry.priorUrl=null;}
     entry.url=next;next=null;
     if(!photo.transient)showDownloads(id,photo.source);
    }catch{
     if(frames.get(native)===entry)entry.failed=true;
    }finally{
     if(next)URL.revokeObjectURL(next);
     entry.pending=false;
     paint();
    }
   })();
  }
 }
 function paintPreviewStatus(view,current){
  const preview=current?.camera_preview, photo=current?.terrestrial_snapshot;
  const labels={acquiring:preview?.frame_count?'Acquiring next frame':'Acquiring first frame',
   active:'Preview active',paused:'Preview paused for steering',stopping:'Stopping preview',
   stopped:'Preview stopped',stalled:'Preview stalled'};
  const waiting=preview?.state==='active'&&photo?.capture_id!==view.photo?.capture_id;
  const lostFrame=frames.get(view.native)?.failed;
  const text=(!snapshotAt&&current?'Preview status unavailable':null)||(!view.container.closest('.wb-passive-camera')&&snapshotError)||(
   current?.preview_stowing?'Stopping preview and stowing':preview?[waiting&&lostFrame?'Waiting for the next frame':waiting?'Updating viewfinder':labels[preview.state],preview.message].filter(Boolean).join(' · '):
   current?.phase==='snapshot'?current.status:current?.error||(!current?'Connect from Remote Control to start preview.':'Preview stopped'));
  if(view.message.textContent!==text)view.message.textContent=text;
  const pose=view.photo?.pose;
  view.orientationButton.hidden=!pose;
  view.overlay.hidden=!pose||!view.orientation;
  if(pose&&view.orientation)view.overlay.textContent=
   `Alt ${pose.altitude.toFixed(1)}° · Az ${pose.azimuth.toFixed(1)}° · Modelled horizon ${pose.horizon.toFixed(1)}°`;
  const shownStamp=view.photo?.transient&&view.photo.received_at;
  const age=shownStamp&&snapshotAt&&Number.isFinite(preview?.last_frame_age_seconds)?
   Math.floor(preview.last_frame_age_seconds+Math.max(0,Date.parse(preview.last_frame_at)-Date.parse(shownStamp))/1000):null;
  view.stats.hidden=!preview;
  if(preview)view.stats.textContent=`${preview.frame_count} fresh ${preview.frame_count===1?'frame':'frames'} · ${!shownStamp?'No frame displayed':age===null?'Displayed frame age unavailable':`Displayed frame ${age} s old`}`;
 }
 let selected=null,filterSignature='';
 function showPosition(pose){
  const values=[['Alt',pose?.altitude],['Az',pose?.azimuth]].filter(([,number])=>Number.isFinite(number));
  position.textContent=values.map(([label,number])=>`${label} ${number.toFixed(2)}°`).join(' · ');
  position.hidden=!values.length;
 }
 function paint(){
  const p=profile(), virtual=p?.source==='simulated', available=virtual||p?.source==='alpaca'&&p.model_key==='s30-pro', current=owner(), pose=current?.encoder;
  if(selected!==p?.id){
   selected=p?.id;solar.checked=false;failure='';snapshotError='';
   clearFrames();savedLinks.replaceChildren();
  }
  const altaz=pose?.alignmentmode===0, valid=available&&Boolean(current)&&current.controls_ready&&!current.busy&&!controlPending;
  const steerable=valid&&altaz&&pose.athome===false&&pose.tracking===false;
  const previewing=Boolean(current?.preview_active);
  const canSteerPreview=previewing&&current.camera_preview?.state!=='stopping'&&current.phase==='terrestrial_preview'&&altaz&&pose.athome===false&&pose.tracking===false;
  const holding=Boolean(gesture&&gesture.profile===selected);
  for(const control of [connection,equipmentConnection]){
   control.hidden=!available;
   control.textContent=(current?'Disconnect ':'Connect ')+(virtual?'Simulator':'Telescope');
   control.disabled=!csrf||connecting||controlPending||current?.busy||current?.partial_arm||(!current&&Boolean(tel?.observe_control));
  }
  chooseTelescope.hidden=available||p?.source==='simulated';
  status.textContent=failure||current?.error||current?.status||(connecting?'Checking telescope connection…':
   current?'':available?'Connect to get started.':'Select a telescope in Equipment.');
  const indicator=remotePanel.closest('[data-tool=remote]')?.querySelector('[data-remote-header-status]');
  if(indicator){
   const label=telescopeStatus(p,current);
   indicator.textContent=label==='Connected'?label:'';
   indicator.dataset.connected=String(label==='Connected');
  }
  const connectionFeedback=contents.get('equipment')?.querySelector('[data-equipment-connection-status]');
  if(connectionFeedback)connectionFeedback.textContent=failure||(!remotePanel.isConnected&&connecting?'Checking telescope connection…':'');
  independent.hidden=!available;movement.hidden=!available||Boolean(pose&&!altaz);
  if(!remotePanel.isConnected&&gesture)stick.reset();
  armNote.hidden=virtual||Boolean(pose&&!altaz);eqNote.hidden=!pose||altaz;
  const deploying=current?.phase==='deploying', stoppingArm=current?.phase==='stopping_arm';
  const stowing=current?.phase==='stowing'||Boolean(current?.preview_stowing);
  const armTransition=deploying||stoppingArm||stowing;
  const canClosePartial=current?.partial_arm&&!current.busy&&['verified','stale'].includes(current.mount_link);
  armActions.setAttribute('aria-busy',String(armTransition));
  openArm.textContent=!virtual&&deploying?'Opening arm…':'Open Arm';
  closeArm.textContent=stowing?'Closing arm…':'Close Arm';
  openArm.disabled=armTransition||!valid||!altaz||pose.athome!==true;
  closeArm.disabled=armTransition||!altaz||controlPending||(!valid&&!canClosePartial&&!previewing);
  openArm.hidden=closeArm.hidden=Boolean(pose&&!altaz);
  interruptArm.hidden=!current?.arm_moving||stoppingArm;
  interruptArm.disabled=controlPending;
  checkStop.hidden=tel?.motion_stop_check!==p?.id;checkStop.disabled=controlPending;
  stick.setEnabled(!armTransition&&Boolean(steerable||canSteerPreview||holding&&current?.directional_moving));
  stopMotion.hidden=armTransition;
  stopMotion.disabled=armTransition||(!holding&&!current?.directional_moving);
  if(!holding)showPosition(armTransition?null:pose);
  const fw=current?.filterwheel, fo=current?.focuser, signature=JSON.stringify(fw||null);
  if(signature!==filterSignature){
   filterSignature=signature;filters.replaceChildren(...(fw?.names||[]).map(name=>new Option(name,name)));
   if(fw)filters.value=fw.name;
  }
  const accessoryReady=virtual
    ? valid||previewing&&!current?.preview_stowing&&!controlPending
    : valid&&['verified','stale'].includes(current.camera_link)&&['ready','stopped'].includes(current.phase);
  paintHeater(current?.heater,accessoryReady&&!controlPending,!virtual&&Boolean(current));
  readFocus.disabled=readFilter.disabled=!accessoryReady;
  focusMinus.disabled=!accessoryReady||!virtual&&!fo?.manual_steps?.includes(-10);
  focusPlus.disabled=!accessoryReady||!virtual&&!fo?.manual_steps?.includes(10);
  readFilter.hidden=Boolean(fw);
  readFilter.title=previewing?'Stop preview to check or change the filter.':'Read the available filters from the telescope.';
  focusMinus.title=previewing&&!virtual?'Stop preview to adjust telephoto focus.':'Move telephoto focus −10 steps';
  focusPlus.title=previewing&&!virtual?'Stop preview to adjust telephoto focus.':'Move telephoto focus +10 steps';
  focus.textContent=fo?[`Focus position ${fo.position}`,fo.manual_focus_status].filter(Boolean).join(' · '):'';
  filterLabel.hidden=!fw;filters.disabled=!accessoryReady;
  filterLabel.title=previewing&&!virtual?'Stop preview to change the filter.':'';
  if(!controlPending&&fw)filters.value=fw.name;
  confirm.hidden=virtual||!steerable||solar.checked;
  cameraAction.hidden=!available;
  take.textContent=Number(camera.value)===1?'Take Wide Angle Snapshot':'Take Telephoto Snapshot';
  take.disabled=!steerable||(!virtual&&!solar.checked)||snapshotPending;
  startPreview.hidden=previewing;stopPreview.hidden=!previewing;
  startPreview.disabled=!steerable||(!virtual&&!solar.checked)||snapshotPending;
  camera.disabled=exposure.disabled=previewing||snapshotPending;
  camera.options[1].disabled=!p?.observatory?.optional_camera;
  const preview=current?.camera_preview;
  if(previewing&&preview)camera.value=String(preview.camera);
  else if(camera.options[1].disabled)camera.value='0';
  stopPhoto.hidden=current?.phase!=='snapshot';
  if(previewing&&preview?.frame_count===0&&frames.size)clearFrames();
  if(!previewing||preview?.frame_count>0)paintFrames(current?.terrestrial_snapshot);
  for(const view of viewers)paintPreviewStatus(view,current);
  savePhoto.disabled=savingPhoto||!remoteViewer.photo?.transient;
 }
 const top=el('div',undefined,'operational-top');top.append(connection,chooseTelescope,position,status);
 const focusControls=el('div',undefined,'wb-manual-focus');focusControls.id='independent-camera-controls';
 focusControls.append(readFocus,focusMinus,focusPlus);
 const captureControls=el('div',undefined,'wb-manual-capture');
 captureControls.append(savePhoto,stopMotion);
 const steering=el('div',undefined,'wb-manual-controls');steering.append(focusControls,movement,captureControls);
 const detail=el('details',undefined,'wb-manual-details');detail.append(el('summary','Telephoto focus details'),focus);
 viewfinder.prepend(cameraAction,confirm);
 const controls=el('section',undefined,'wb-remote-operations');
 controls.append(independent,steering,savedLinks,detail);
 remotePanel.append(top,viewfinder,controls);
 window.addEventListener('pagehide',()=>{stick.reset();clearFrames();});
 document.addEventListener('visibilitychange',()=>{if(document.hidden)stick.reset();else paint();});
 return {paint,cameraPanel,remotePanel,equipmentConnection};
}

function preview(root,id){
 inventoryAt=0;
 const saved=callbacks.getViewer(id)||{};
 let binding=saved.binding||(saved.image?'capture:'+saved.image:'follow');
 const host=el('div');host.dataset.recordedStack='';
 const initial=el('section','Choose a saved image or follow Observe.','wb-image-picker');
 const extras=el('details',undefined,'wb-image-picker');
 extras.append(el('summary','Image source'));
 const choose=(label)=>pictureSourcePicker({label,binding:()=>binding,change:value=>{
  if(!parsePictureSource(value))return;
  binding=value;
  callbacks.saveViewer(id,{binding,image:undefined});
  paint();
 }});
 const inner=choose('Saved image'),first=choose('Choose saved image');
 extras.append(inner.root,link('Image Library','/imaging#images'));
 initial.append(first.root,link('Image Library','/imaging#images'));
 const frame=pictureFrame(host,{preview:libraryFrame,menuExtras:extras,binding:()=>binding,initialView:saved,
  saveView:settings=>callbacks.saveViewer(id,settings),
  geometry:(width,height,angle)=>callbacks.pictureGeometry(id,angle%180?height/width:width/height)});
 root.append(host,initial);
 function paint(){
  inner.update(observingLibrary,captures,recordedObservation);
  first.update(observingLibrary,captures,recordedObservation);
  const source=boundPicture(binding,observingLibrary,captures,recordedObservation);
  const visible=Boolean(source)&&(source.source==='recorded'||Boolean(libraryFrame(source,'artistic')));
  host.hidden=!visible;initial.hidden=visible;
  root.classList.toggle('wb-recorded-picture',visible);
  if(!visible)callbacks.pictureGeometry(id,null);
  frame.update(visible?source:{});
 }
 paints.set(id,paint);paint();
}
document.addEventListener('openseestar:settings',event=>{config=event.detail;weatherDue=0;void refresh();});
document.addEventListener('asterielle:operating-context',()=>{void refresh();});
function weatherControls(root){
 const tools=el('div',undefined,'wb-actions'),consent=el('input');consent.type='checkbox';consent.dataset.workbenchWeatherConsent='';consent.checked=weatherPrefs.enabled;consent.onchange=()=>{weatherPrefs.enabled=consent.checked;try{localStorage.setItem('openseestar.environment',JSON.stringify(weatherPrefs));}catch{report('Weather consent could not be saved.');}if(consent.checked)loadWeather();else{weatherDue=0;callbacks.setWeather(weatherModel({state:'unavailable',values:{},source:'Weather disabled'}));}};const label=el('label');label.append(consent,document.createTextNode(' Share this configured site with Open-Meteo'));const refreshButton=button('Load / refresh weather',()=>{if(consent.checked)loadWeather();else report('Confirm optional site sharing first.');});
 tools.append(label,refreshButton,link('Site & weather settings','/?classic=1#equipment'));const details=el('details');details.append(el('summary','Weather source & site sharing'),tools);root.after(details);root.parentElement.classList.add('wb-weather-body');
}
async function loadWeather(){
 if(operating()?.mode==='simulator'){
  callbacks?.setWeather(demoWeather('night',operating().simulated_site,operating().simulator_telemetry));
  weatherDue=Infinity;
  return;
 }
 if(weatherPending||!config||!weatherPrefs.enabled)return;
 const siteId=operating()?.active_site_id??config.active_site_id;
 const site=(operating()?.sites||config.sites)?.find(s=>s.id===siteId);
 if(!site){
  callbacks.setWeather(weatherModel({state:'unavailable',values:{},source:'Choose an observing site in Settings'}));
  weatherDue=Date.now()+120000;
  return;
 }
 weatherPending=true;
 try {
  callbacks.setWeather(weatherModel({state:'checking',values:{},source:'Open-Meteo'},{site:site.name,zone:site.timezone}));
  const data=await api('/api/environment/v1',{action:'weather',site_id:site.id,consent:true});
  const model=weatherModel(data,{site:site.name,zone:site.timezone});
  if(!weatherPrefs.enabled||operating()?.mode==='simulator'||operating()?.active_site_id!==site.id)return;
  callbacks.setWeather(model);
  weatherDue=Date.now()+(model.providerUnavailable||!['available','stale'].includes(model.state)?120000:1200000);
 }catch{
  if(!weatherPrefs.enabled||operating()?.mode==='simulator'||operating()?.active_site_id!==site.id)return;
  callbacks.setWeather(weatherModel({state:'unavailable',values:{},source:'Forecast request failed'},{site:site.name,zone:site.timezone}));
  weatherDue=Date.now()+120000;
 }finally{weatherPending=false;}
}
async function refresh(){
 if(refreshing||document.hidden||sessionExpired())return;refreshing=true;
 try{
  const watchRecorded=document.querySelector('[data-recorded-stack]');
  const [deviceState,observe]=await Promise.all([
   api('/api/telescopes/v1'),(watchRecorded||contents.has('equipment')||contents.get('trajectory')?.isConnected||contents.get('plan')?.isConnected||contents.get('photographic-project')?.isConnected)?api('/api/observe/v1').catch(()=>null):null,
  ]);
  accept(deviceState);
  tonightReadback=observe;tonightReadAt=Date.now();
  tonightPlan?.update(observe,plan(),config,tonightReadAt);
  projectWidget?.update(observe,projectMode());
  if(!observe&&recordedObservation)recordedObservation={...recordedObservation,storage:null};
  if(observe){
   if(recordedObservation?.recorded_outcome!==observe.recorded_outcome)inventoryAt=0;
   recordedObservation=observe;
  }
  if(Date.now()-inventoryAt>15000){
   inventoryAt=Date.now();
   const [captureIndex,sessionIndex,recordedIndex]=await Promise.allSettled([
    api('/api/captures/v1'),api('/api/imaging/sessions/v1'),
    watchRecorded?api('/api/observe/v1/library'):null]);
   if(captureIndex.status==='fulfilled')captures=captureIndex.value.captures||[];
   if(sessionIndex.status==='fulfilled')sessions=sessionIndex.value.sessions||[];
   if(recordedIndex.status==='fulfilled'&&recordedIndex.value)observingLibrary=recordedIndex.value;
  }
  const trajectoryRoot=contents.get('trajectory');
  if(trajectoryRoot?.isConnected)void updateTrajectory?.(observe,plan(),config);
  paintEquipment();
  for(const paint of paints.values())paint();
 }catch(e){

  tonightReadback=null;tonightPlan?.update(null,plan(),config);
  projectWidget?.update(null,null);
  void updateTrajectory?.(null,plan(),config);snapshotAt=0;window.OpenSeestarWorkbenchStatus={title:'Backend state unavailable',detail:'No command replayed · refresh or sign in again'};report(e.message);liveControls?.paint();callbacks?.refreshHeader();}
 finally{refreshing=false;}
}
export function mount(context){
 callbacks=context;
 const requested=new URLSearchParams(location.search).get('view');
 for(const host of document.querySelectorAll('[data-kind]')){const id=host.dataset.kind,type=id.startsWith('preview-')?'preview':id;
  if(id==='pulse')continue;
  if(id==='weather'){if(!host.parentElement.querySelector('.wb-actions'))weatherControls(host);continue;}
  if(contents.has(id)){host.replaceChildren(contents.get(id));if(id==='photographic-project')projectWidget?.update(tonightReadback,projectMode());continue;}
  const root=el('div',undefined,'wb-content');contents.set(id,root);host.replaceChildren(root);
  if(id==='remote'||id==='live-camera'){
   liveControls??=liveView();
   root.append(id==='remote'?liveControls.remotePanel:liveControls.cameraPanel);
  }
  if(id==='trajectory'){updateTrajectory=createTrajectoryWidget(root,api);if(initialized)void refresh();}
  if(id==='photographic-project'){
   void import('./photographic-project.js').then(({createPhotographicProject})=>{
    projectWidget=createPhotographicProject(root,api);
    projectWidget.update(tonightReadback,projectMode());
   }).catch(()=>{root.textContent='Photographic Project widget unavailable. Reload Workbench to retry.';});
  }
  if(id==='equipment')equipment(root);if(id==='targets')discovery(root);if(id==='catalogue')catalogue(root);if(type==='preview')preview(root,id);if(id==='plan'){
   const tools=el('footer',undefined,'tonight-tools');
   tonightPlan={tools,update:createTonightPlan(root,api,installTargetPictures(),targetNames)};root.append(tools);paintPlan();
  }if(id==='notes')paintNotes();
 }
 liveControls?.paint();
 if(initialized)return;initialized=true;navigation();
 if(['live','stargazing','remote','terrestrial'].includes(requested)){
  const view=document.querySelector('[data-live-controls]');
  if(view){view.scrollIntoView({block:'nearest'});
  }else report('Add Remote Control from the Workbench rail.');
 }
 (async()=>{try{const settings=await api('/api/settings/v1');config=settings.config;csrf=settings.csrf_token;document.getElementById('wb-first-run').hidden=!!config?.completed||sessionStorage.getItem('asterielle.first-run-dismissed')==='1';if(!config?.completed)report('Welcome · connect a telescope or try the simulator above.');manifest=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));store=createStore(localStorage,manifest);paintPlan();paintNotes();}catch(e){report(e.message);}await refresh();installPlannerPresence(config,csrf,{cachedSnapshot:()=>tel,connectedWorkbench:()=>Boolean(tel?.observe_control)});if(weatherPrefs.enabled)loadWeather();})();
 // Backend snapshot only; never a telescope transport, connection or inspector.
 let lastSnapshot=Date.now();
 const timer=setInterval(()=>{
  if(document.hidden)return;
  const now=Date.now(), interval=tel?.observe_control?.preview_active?500:2000;
  if(now-lastSnapshot>=interval){lastSnapshot=now;refresh();}
  if(weatherPrefs.enabled&&now>=weatherDue)loadWeather();
 },500);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
 window.addEventListener('pagehide',event=>{if(!event.persisted)clearInterval(timer);});
 window.addEventListener('storage',e=>{
  if(e.key==='openseestar.environment'){
   try {
    const next=JSON.parse(e.newValue);
    weatherPrefs.enabled=next?.schema_version===1&&next.enabled===true;
    const consent=document.querySelector('[data-workbench-weather-consent]');
    if(consent)consent.checked=weatherPrefs.enabled;
    if(weatherPrefs.enabled)loadWeather();
    else callbacks.setWeather(weatherModel({state:'unavailable',values:{},source:'Weather disabled'}));
   } catch {}
  }
  if(e.key===STORAGE_KEY&&manifest)void reloadPlan();
 });
 let planReload=0;
 async function reloadPlan(){
  const generation=++planReload;
  let next=createStore(localStorage,manifest);
  if(!next.writable){
   try{
    const latest=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));
    if(generation!==planReload)return;
    manifest=latest;
    next=createStore(localStorage,manifest);
   }catch{if(generation!==planReload)return;}
  }
  store=next;paintPlan();
  if(!contents.get('notes')?.contains(document.activeElement))paintNotes();
  else report('Planner changed in another tab. Your note draft is retained; save checks for conflicting edits.');
 }
}
