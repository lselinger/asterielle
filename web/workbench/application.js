// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {pictureFrame,libraryFrame} from '/picture-frame.js';
import {boundPicture,parsePictureSource} from '/picture-sources.js';
import {pictureSourcePicker} from '/picture-source-picker.js';
import {instrumentIcon} from '/instrument.js';
import {circularControl} from '/circular-control.js';
import {newBrowserId} from '/browser-id.js';
import {DESTINATIONS,cameraLabel,installSourceContext,installTransientMenus,telescopeStatus,pinDetails} from '/observatory-preferences.js';
import {formatDuration} from '/planner-model.js';
import {captureHref} from '/planner-model.js';
import {rememberMode,preferredMode} from '/observatory-preferences.js';
/* Production presentation adapter. The existing backend owns every device operation. */
import {sessionFetch,sessionExpired} from '/browser-session.js';
import {weatherModel as baseWeatherModel} from './weather-data.js';
const weatherModel=(data,options)=>({...baseWeatherModel(data,{...options,demo:/synthetic/i.test(data?.source||'')}),live:true});
import {createStore,validateLibraryManifest,newId,STORAGE_KEY} from '/planner-model.js';
import {saveTargetTime} from '/first-light-experience.js';
import {installTargetDiscovery} from '/target-discovery.js';
import {installTargetPictures} from '/target-pictures.js';
import {savedPreviewBlob} from '/image-library.js';
import {installPlannerPresence} from '/session-presence.js';
import {nativeArmControl} from '/native-arm.js';
import {nativeFilterControl} from '/native-filter.js';

export const templates=Object.fromEntries(['telescope','weather','targets','preview','plan','notes','remote','catalogue','equipment'].map(id=>[id,'<div class="wb-content"></div>']));
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const link=(text,href)=>{const a=el('a',text,'wb-link');a.href=href;return a;};
const button=(text,fn)=>{const b=el('button',text);b.type='button';b.onclick=fn;return b;};
let initialized=false,config=null,csrf=null,tel=null,snapshotAt=0,store=null,manifest=null,callbacks=null,refreshing=false,weatherPending=false,weatherDue=0;
let inventoryAt=0;
let captures=[],sessions=[],notesId=null;
let recordedObservation=null,observingLibrary=null;
let weatherPrefs={schema_version:1,enabled:false,bortle:{}};
try{const saved=JSON.parse(localStorage.getItem('openseestar.environment'));if(saved?.schema_version===1&&typeof saved.enabled==='boolean'&&saved.bortle&&typeof saved.bortle==='object')weatherPrefs=saved;}catch{}
const targetNames=new Map(),nameAttempts=new Set();
const contents=new Map(),paints=new Map(),liveViewPaints=new Set();
// The existing capture store permits one bounded local image preparation at a time.
// Restoring multiple viewers queues reads; it never retries acquisition or device commands.
let previewQueue=Promise.resolve();
function readSavedPreview(path){const read=previewQueue.then(()=>savedPreviewBlob(path));previewQueue=read.catch(()=>{});return read;}
const profile=()=>tel?.devices?.find(p=>p.id===tel.selected_id)||null;
const source=p=>p?.source==='simulated'?'SIMULATED DEVICE':p?.source==='alpaca'?'Real telescope':'Unverified device';
const fresh=p=>p&&['available','cached'].includes(p.state)&&p.value!==null&&Number.isFinite(p.age_seconds)&&p.age_seconds+(Date.now()-snapshotAt)/1000<(p.fresh_for_seconds??30);
function sample(p){return fresh(p)?String(p.value)+(p.unit?' '+p.unit:'')+((p.source==='synthetic_fixture'||p.evidence==='synthetic_fixture')?' · SIMULATED':''):p?.state==='unsupported'?'Unsupported':p?.state==='disconnected'?'Disconnected':p?.state==='stale'||p?.last_success?'Stale':'Unavailable';}
async function api(url,value){
 const response=await sessionFetch(url,{cache:'no-store',signal:AbortSignal.timeout(value?30000:10000),...(value?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},body:JSON.stringify(value)}:{})});
 const data=await response.json();if(!response.ok){const e=new Error(data.error||'Application request failed');e.status=response.status;throw e;}return data;
}
function report(message){const n=document.getElementById('save-status');if(n)n.textContent=message;}
function accept(data){tel=data;const p=profile();document.dispatchEvent(new CustomEvent('openseestar:source',{detail:{simulation:p?p.source==='simulated':preferredMode()==='simulator',name:p?.source==='alpaca'?p.name:null,state:telescopeStatus(p,tel?.live_view)}}));snapshotAt=Date.now();paintTelescope();callbacks?.showActivePreview(tel?.live_view);for(const paint of liveViewPaints)paint();callbacks?.refreshHeader();}
function navigation(){
 const nav=el('nav',undefined,'wb-destinations');nav.setAttribute('aria-label','Full observatory workspaces');
 installTransientMenus();
 const header=document.querySelector('header.topbar');
 const destinations=[...DESTINATIONS,['pocket','Pocket Observatory','/pocket','camera']];
 const groups=[['Observe & plan',['observatory','observe','explore','plan']],
  ['Instruments',['equipment','capture','control','images','pulse','pocket']],
  ['Setup & tools',['setup','settings','diagnostics']]];
 const query=new URLSearchParams(location.search);
 const current=query.get('standalone')==='1'?'control':query.get('tool')==='pulse'?'pulse':'observatory';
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
 menu.append(summary,nav);header.append(menu);
 pinDetails(menu,nav);
 nav.addEventListener('click',event=>{
  if(event.target.closest('a.wb-destination'))menu.open=false;
 });
 installSourceContext(nav);
 const first=el('section',undefined,'wb-first-run');first.id='wb-first-run';first.hidden=true;
 first.append(el('strong','Start observing'),link('Find my telescope','/welcome?connect=1'));
 const simulator=link('Try Simulator','/observe?source=simulator');simulator.onclick=()=>rememberMode('simulator');first.append(simulator);
 const dismiss=el('button','Dismiss');dismiss.type='button';dismiss.onclick=()=>{first.hidden=true;try{sessionStorage.setItem('asterielle.first-run-dismissed','1');}catch{}};
 first.append(dismiss);document.querySelector('.workbench-heading').after(first);
 import('/mobile-login.js').then(m=>m.installPhoneLogin({host:header})).catch(()=>{});
 import('/guided-workflows.js').then(m=>m.installGuides({host:nav,invitation:()=>document.getElementById('wb-first-run')?.hidden===false})).catch(()=>{});

}
function paintTelescope(){
 const p=profile(),fields=p?.device_telemetry?.fields||{};
 const native=p?.native_arm;
 const stateLabel=telescopeStatus(p,tel?.live_view);
 window.OpenSeestarWorkbenchStatus={title:p?.name||'No telescope selected',detail:stateLabel,readings:[['Battery',fields.battery],['Tracking',fields['telescope:0/tracking']],['Pointing',fields['telescope:0/azimuth']]].filter(([,value])=>fresh(value)).map(([label,value])=>({label,value:sample(value)}))};
 for (const kind of ['telescope','equipment']) {
 const root=contents.get(kind);
 if(!root)continue;
 const title=root.querySelector('[data-device-name]'),state=root.querySelector('[data-device-state]'),facts=root.querySelector('dl');
 title.textContent=p?.name||'No telescope selected';state.textContent=stateLabel;
 facts.replaceChildren();
 const mount=kind==='telescope';
 const keys=mount?['telescope:0/altitude','telescope:0/azimuth','telescope:0/tracking','telescope:0/atpark','telescope:0/slewing']:
  ['camera:0/camerastate','camera:0/ccdtemperature','filter','focuser:0/position','battery','storage_free','storage_total'];
 const labels={'telescope:0/atpark':'Park state','camera:0/camerastate':'Camera state','camera:0/ccdtemperature':'Camera temperature','focuser:0/position':'Focus position'};
 const values={'telescope:0/atpark':['Unparked','Parked'],'telescope:0/tracking':['Off','On'],'telescope:0/slewing':['Stationary','Moving'],
  'camera:0/camerastate':['Idle','Waiting','Exposing','Reading','Downloading','Needs attention']};
 for(const key of keys){const field=fields[key];if(fresh(field)){
  const value=el('dd',values[key]?.[Number(field.value)]??sample(field));
  value.title=[field.source,field.received_at].filter(Boolean).join(' · ');facts.append(el('dt',labels[key]||field.label),value);
 }}
 const owner=tel?.observe_control?.profile_id===p?.id?tel?.observe_control:null;
 const encoder=owner?.encoder;
 if(mount&&Date.now()-Date.parse(encoder?.read_at)<30000&&typeof encoder.athome==='boolean')
  facts.append(el('dt','Arm'),el('dd',encoder.athome?'At home':'Away from home'));
 else if(mount&&Date.now()-Date.parse(native?.observed_at)<30000&&typeof native.native_state?.close==='boolean')
  facts.append(el('dt','Arm'),el('dd',native.native_state.close?'At home':'Open'));
 if(!mount&&owner?.controls_ready){
  if(!fresh(fields.filter)&&owner.filterwheel?.name)facts.append(el('dt','Last checked filter'),el('dd',owner.filterwheel.name));
  if(!fresh(fields['focuser:0/position'])&&Number.isInteger(owner.focuser?.position))
   facts.append(el('dt','Last checked focus'),el('dd',String(owner.focuser.position)));
 }
 const img=root.querySelector('img');const known=['s30','s30-pro','s50','s50-pro'].includes(p?.model_key);img.hidden=!known;if(known){const src='/visual/'+p.model_key+'.webp';if(img.getAttribute('src')!==src)img.src=src;img.alt=p.model_name+' illustration · not measured pose';}
 }
}
function telescope(root,kind){
 const name=el('h3','Loading telescope…');name.dataset.deviceName='';const state=el('p','No command issued');state.dataset.deviceState='';
 const image=el('img');image.hidden=true;image.className='operational-media wb-telescope-art';const facts=el('dl');facts.className='wb-facts';
 const actions=el('div',undefined,'wb-actions');
 if(kind==='telescope')actions.append(link('Connect telescope','/observe'),link('Arm and movement controls','/?view=remote&standalone=1'));
 else actions.append(link('Equipment readings','/?classic=1#equipment'),link('Camera, filter and focus controls','/?view=remote&standalone=1#independent-camera-controls'));
 const diagnostics=el('details');diagnostics.append(el('summary','Technical diagnostics'),button('Refresh backend state',()=>refresh()));
 root.append(name,state,image,facts,actions,diagnostics);
 paintTelescope();
}
function plan(){return store?.state.plans.find(p=>p.id===store.state.selected_plan_id)||null;}
function paintPlan(){
 const root=contents.get('plan');if(!root)return;root.replaceChildren();const selected=plan();
 root.append(el('p',store?.problem||'Browser-local plan · no hardware execution'),link('Full Night Planner · sites, visibility, import/export','/planner'));
 if(!store)return;const select=el('select');select.setAttribute('aria-label','Selected observing plan');select.append(new Option('Choose a plan',''));
 for(const p of store.state.plans)select.append(new Option(p.name,p.id));select.value=selected?.id||'';select.onchange=()=>{try{const next=store.state;next.selected_plan_id=select.value||null;store.save(next);paintPlan();paintNotes();}catch(e){report(e.message);}};root.append(select);
 if(!selected){root.append(el('p','Discover a target to create your first plan.'));return;}
 const missing=selected.items.map(i=>i.target_id).filter(id=>!nameAttempts.has(id)).slice(0,50);if(missing.length){missing.forEach(id=>nameAttempts.add(id));api('/api/catalogue/v1/objects?ids='+encodeURIComponent(missing.join(','))).then(data=>{for(const t of data.targets||[])targetNames.set(t.id,t.name);paintPlan();}).catch(()=>{});}
 const list=el('ol');for(const item of selected.items){const row=el('li',(targetNames.get(item.target_id)||item.target_id)+' · '+formatDuration(item.duration_minutes*60));row.append(link('Configure Capture',captureHref(selected,item)));list.append(row);}root.append(list);
}
function paintNotes(){
 const root=contents.get('notes');if(!root)return;const selected=plan();root.replaceChildren(el('p','Notes belong to your selected observing-plan entry.'));
 const choose=el('select');choose.setAttribute('aria-label','Plan entry for notes');for(const item of selected?.items||[])choose.append(new Option(item.target_id,item.id));if(!(selected?.items||[]).some(i=>i.id===notesId))notesId=selected?.items[0]?.id||null;choose.value=notesId||'';
 const text=el('textarea');text.maxLength=2000;text.setAttribute('aria-label','Existing plan entry notes');const item=selected?.items.find(i=>i.id===notesId);text.value=item?.notes||'';text.disabled=!item||!store?.writable;
 choose.onchange=()=>{notesId=choose.value;paintNotes();};text.onchange=()=>{try{const next=store.state,p=next.plans.find(p=>p.id===selected.id),i=p?.items.find(i=>i.id===notesId);if(!i||i.notes!==item.notes)throw Error('Plan-entry notes changed elsewhere; your draft is retained. Reload before saving.');i.notes=text.value;store.save(next);report('Plan-entry notes saved.');}catch(e){report(e.message);}};root.append(choose,text,link('Open complete plan','/planner'));
}
function catalogue(root){
 root.innerHTML='<label for="catalogue-search">Search the offline sky catalogue</label><input id="catalogue-search" data-identity="target-search" type="search" placeholder="Rosette, M31, NGC 6543…"><div data-identity="identity-suggestions" role="listbox" hidden></div><p data-identity="identity-message" role="status"></p><section data-identity="identity-review" hidden></section>';
 installTargetDiscovery({scope:root,typeLabel:t=>String(t).replaceAll('_',' '),canAdd:()=>!!store?.writable,onAdd:t=>{
  try{const selected=plan();if(store.state.plans.length&&!selected)throw Error('Choose a destination plan in Tonight’s Plan first.');
   saveTargetTime(store,{action:selected?'add_target':'create_plan',planId:selected?.id||null,targetId:t.id,minutes:60});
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
 installTargetDiscovery({scope:root,canAdd:()=>!!store?.writable,typeLabel:t=>String(t).replaceAll('_',' '),onAdd:t=>{try{const p=plan();if(store.state.plans.length&&!p)throw Error('Choose a destination plan in Tonight’s Plan first');targetNames.set(t.id,t.name);saveTargetTime(store,{action:p?'add_target':'create_plan',planId:p?.id||null,targetId:t.id,minutes:Number(duration.value)});paintPlan();paintNotes();report(t.name+' explicitly added to your plan. No telescope command sent.');}catch(e){report(e.message);}}});
 const pictures=installTargetPictures();root.addEventListener('openseestar:target-reviewed',event=>{const host=el('div'),favourite=button('Toggle favourite',()=>{try{if(!store?.writable)throw Error('Planner storage unavailable');const next=store.state;next.favourites=next.favourites.includes(event.detail.id)?next.favourites.filter(id=>id!==event.detail.id):[...next.favourites,event.detail.id];store.save(next);report('Favourite preference saved for '+event.detail.name);}catch(e){report(e.message);}});root.querySelector('#identity-review').append(favourite,host);pictures.present(event.detail,host).catch(()=>host.textContent='Reference image unavailable');});
 import('/personal-targets.js').then(({installPersonalTargets})=>installPersonalTargets({host:root,onSaved:async t=>{
  const updated=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));manifest.splice(0,manifest.length,...updated);targetNames.set(t.id,t.name);
  const input=root.querySelector('#target-search');input.value=t.name;input.dispatchEvent(new Event('input',{bubbles:true}));report(t.name+' saved locally. Review it in Discover to add it to your plan.');
 }})).catch(()=>report('Personal target tools unavailable; existing catalogue remains usable.'));
 root.append(link('All filters, favourites & visibility tools','/planner'));
}
function liveView(root){
 const panel=el('section'),controls=el('div',undefined,'wb-actions'),choose=el('select');
 choose.setAttribute('aria-label','Live View camera');
 choose.append(new Option('Wide Angle','1'),new Option('Telephoto','0'));
 const status=el('p','','small'),image=el('img');
 status.setAttribute('role','status');image.className='scientific-media';image.hidden=true;
 const connectionStatus=el('p','','small'),details=el('details'),diagnostics=el('p','','small'),sampleStatus=el('p','','small');
 connectionStatus.setAttribute('role','status');sampleStatus.setAttribute('role','status');
 details.append(el('summary','Technical diagnostics'),diagnostics,sampleStatus);
 const mountControls=el('div',undefined,'wb-actions'),mountStatus=el('p','','small');
 const focusStatus=el('p','','small');
 focusStatus.setAttribute('role','status');
 focusStatus.dataset.liveFocusStatus='';
 const photoStatus=el('p','','small'),photoReview=el('section'),photoImage=el('img');
 photoStatus.setAttribute('role','status');photoStatus.dataset.livePhotoStatus='';
 photoReview.hidden=true;photoImage.className='scientific-media';
 const stillControls=el('div',undefined,'wb-actions'),exposureLabel=el('label','Still exposure '),exposure=el('select');
 exposure.setAttribute('aria-label','Still exposure');
 exposureLabel.append(exposure);
 const modeStatus=el('p','','small');
 const skyPanel=el('details'),skyStatus=el('p','','small'),skyDiagnostics=el('p','','small');
 skyStatus.setAttribute('role','status');
 skyStatus.dataset.stargazingStatus='';
 const stepSize=el('select');
 stepSize.setAttribute('aria-label','Precision step size');
 stepSize.append(new Option('0.25°','medium'),new Option('1°','wide'));
 mountStatus.setAttribute('role','status');mountStatus.dataset.sceneryMountStatus='';
 const viewer=newBrowserId();
 let attaching=false,viewerSuspended=false,ownPhoto=false,watchGeneration=0;
 let presentationTime=null,backendFrameAge=null;
 let checkingSkySetup=false,skyStage=null,stackURL=null,stackAttempt=0,stackReading=false;
 let url=null,pending=false,request=null,currentProfile=null,liveId=null,sequence=0,lastFrame=0,stopping=false,explicitLiveStop=false;
 let canJog=false,jog=null,jogRequest=false,jogError='',jogRequestTime=null,jogCount=0;
 let steering=null,steeringOwner=null,steeringRequestId=null,canArmSteering=false,armingSteering=false;
 let steeringIntent=null,releasedSteeringRequest=null,steeringHeartbeat=null,steeringSequence=0,steeringSending=false,steeringError='';
 let liveCamera=null,canFocus=false,focus=null,focusPending=false,focusError='';
 let canPhoto=false,photoPending=false,photoUrl=null;
 let exposureSeconds=.05,mountMode=null,imagingMode=null;
 let canCancelPhoto=false,stillLimits=null;
 let skySession=false;
 let connectionRequest=null,connectionFeedback='',technical='',trackingFaults=0;
 let terminal=null,handoff=false,filterHandoff=false,frameDeliveryAge=null;
 let recoveryRequest=false,recoveryNote='',automaticRecovery=null;
 let movementIntent=null,stopRequested=false,connectionAwaiting=false,switchingCamera=null;
 function startProblem(message){
  if(message?.startsWith('Open the telescope arm'))return message;
  if(message?.includes('without current local ownership')||message?.includes('connected elsewhere'))
   return 'A connection is open elsewhere. Close the other controller, then try Live View again.';
  if(message?.includes('must be Idle'))return 'Wait for the camera to finish its current operation, then try Live View again.';
  if(message?.includes('video decoder'))return 'Live View needs the optional video decoder. See Technical diagnostics.';
  if(message?.includes('state check is still running')||message?.startsWith('Finish the current')||message?.startsWith('Review telescope recovery'))return message;
  if(message?.includes('requires disconnected Alpaca'))return 'Make sure the telescope is idle and close any other controller before starting Live View.';
  if(message?.includes('native_pose_activity_or_mode_mismatch'))return 'Check that the arm is open, the telescope is in Alt/Az mode and tracking is off.';
  return 'Could not start Live View. Check that the telescope is idle or open Technical diagnostics.';
 }
 function clear(){
  if(url)URL.revokeObjectURL(url);
  url=null;image.hidden=true;image.removeAttribute('src');
 }
 function paint(){
  const p=profile(),id=p?.source==='alpaca'&&p?.model_key==='s30-pro'?p.id:null;
  if(currentProfile!==id){
   if(liveId)detachViewer();
   currentProfile=id;request?.abort();clear();
   setupReport.textContent='';setupReadings.replaceChildren();clearStack();
   stillLimits=null;connectionFeedback='';
   status.textContent='';recoveryNote='';automaticRecovery=null;
  }
  const session=p?.observatory,view=tel?.live_view?.profile_id===id?tel.live_view:null;
  const observeOwns=Boolean(id&&tel?.observe_control?.profile_id===id);
  const streaming=!!liveId||view?.requested===true||['starting','live','stopping','capturing','reconnecting'].includes(view?.phase);
  if(liveId&&!root.isConnected)detachViewer();
  if(id&&view&&streaming&&!liveId&&!pending&&!attaching&&!handoff&&!viewerSuspended&&csrf&&root.isConnected&&!document.hidden)void attachViewer(id);
  const owned=!!session?.owned_interfaces?.length,connected=streaming||view?.attached||owned;
  const job=session?.job;
  const arm=p?.native_arm;
  const armGuard=!!arm?.unsafe&&!arm?.busy,afGuard=!!p?.native_autofocus?.unsafe&&!p.native_autofocus.busy;
  const filterGuard=!!p?.native_filter?.unsafe&&!p.native_filter.busy;
  const recovering=armGuard||afGuard||filterGuard||view?.phase==='uncertain'||!!session?.safety_stop;
  const background=job?.state==='running'&&['session_poll','session_observe_poll','session_refresh','session_read_state'].includes(job.action);
  const inspecting=arm?.busy&&arm.operation==='inspect'&&arm.phase!=='uncertain';
  const equipmentBusy=!!arm?.busy&&!inspecting||!!p?.native_filter?.busy||!!p?.native_autofocus?.busy||filterHandoff||job?.state==='running'&&!background;
  const armAge=arm?.observed_at?(Date.now()-Date.parse(arm.observed_at))/1000:Infinity;
  const freshArm=armAge>=0&&armAge<30&&typeof arm?.native_state?.close==='boolean';
  const stowed=freshArm?arm.native_state.close:terminal?.profile_id===id&&terminal.error?.startsWith('Open the telescope arm');
  const recoveryAction=armGuard?'native_arm_inspect':afGuard?'native_autofocus_check':filterGuard?'native_filter_read':
   session?.safety_stop?'session_review':view?.phase==='uncertain'&&!view.stargazing&&!view.photo_recovery?'check_idle':null;
  checkRecovery.hidden=!recoveryAction||!recovering;
  checkRecovery.disabled=recoveryRequest||!!view?.recovering||equipmentBusy||!csrf;
  checkRecovery.dataset.actionType=recoveryAction||'';
  checkRecovery.textContent=recoveryAction==='session_review'?'Review telescope safety':'Check telescope state';
  const armRecoveryKey=armGuard&&arm?.operation_id?`${id}:${arm.operation_id}`:null;
  const recoveryKey=armRecoveryKey||(recoveryAction==='check_idle'&&!view?.recovery_attempted?`preview:${id}`:null);
  if(recoveryKey&&recoveryKey!==automaticRecovery?.key&&!checkRecovery.disabled&&document.visibilityState==='visible'){
   automaticRecovery={key:recoveryKey,action:recoveryAction};
   queueMicrotask(()=>{if(checkRecovery.dataset.actionType===recoveryAction&&!checkRecovery.disabled)checkRecovery.click();});
  }
  if(!arm?.unsafe&&view?.phase!=='uncertain')automaticRecovery=null;
  if(streaming&&!liveId)connectionStatus.textContent=view?.phase==='reconnecting'?'Reconnecting Live View…':'Joining shared Live View…';
  else if(streaming)connectionStatus.textContent='';
  const coordinates=profile()?.device_telemetry?.fields||{};
  position.textContent=['altitude','azimuth'].map((k,i)=>fresh(coordinates['telescope:0/'+k])
   ?`${['Alt','Az'][i]} ${coordinates['telescope:0/'+k].value.toFixed(3)}°`:'').filter(Boolean).join(' · ');
  position.hidden=!position.textContent;
  armControls.paint();filterControls.paint();
  paintIndependentControls(p, streaming||equipmentBusy||recovering);
  if(!connectionRequest&&!streaming){
   connectionStatus.textContent=recovering?(recoveryRequest||view?.recovering?'Checking whether the telescope is idle…':
    recoveryNote||(view?.recovery_error?'Idle could not be verified. Check that the scope is stationary and close any other controller, then check again.':
     armGuard?'Confirm current arm state before continuing.':'Telescope state needs to be checked before continuing.')):
    equipmentBusy?'Telescope operation in progress.':
    observeOwns?telescopeStatus(p,view)+' · managed in Observe.':
    connectionFeedback|| (connected?telescopeStatus(p,view)+'.':
    id?'Connect Telescope to get started.':'Select a telescope in Equipment.');
  }
  if(connectionRequest&&!connectionAwaiting&&!streaming&&job?.state!=='running'){
   const disconnecting=connectionRequest==='session_disconnect';
   if(disconnecting&&!connected)connectionFeedback='Telescope disconnected.';
   else if(!disconnecting&&owned&&!job?.error)connectionFeedback=telescopeStatus(p,view)+'.';
   else connectionFeedback='Open Equipment to check for another controller or recover the telescope connection.';
   connectionStatus.textContent=connectionFeedback;
   connectionRequest=null;
  }
  connection.hidden=!id;
  chooseTelescope.hidden=!!id;
  connection.textContent=observeOwns?'Manage in Observe':connected?'Disconnect Telescope':'Connect Telescope';
  connection.disabled=!observeOwns&&(!csrf||!!connectionRequest||view?.phase==='uncertain'||(!streaming&&(equipmentBusy||recovering&&!connected)));
  refreshFrame.disabled=!currentProfile||!csrf||pending||!!liveId;
  startScenery.disabled=refreshFrame.disabled||choose.value!=='1';
  const independent=!independentControls.hidden;
  const startBlocked=refreshFrame.disabled||streaming||!!connectionRequest||recovering||equipmentBusy||stowed||handoff;
  startWide.disabled=startTele.disabled=startSkyButton.disabled=startBlocked||independent;
  independentView.hidden=!independent;
  skyPanel.hidden=independent;
  checkSkySetup.disabled=!id||!csrf||checkingSkySetup;
  paintLevel(id,arm,streaming||equipmentBusy||recovering);
  const motion=tel?.motion,qualified=tel?.live_view;
  const outdoorEnabled=motion?.pointing_enabled===true&&p?.preview?.acquisition?.mount_requirement==='connected_tracking_on';
  const short=p?.preview?.acquisition?.report;
  const acquired=motion?.profile_id===id&&motion?.phase==='complete'&&motion?.command==='native_initialization'
   &&motion?.physically_confirmed===true;
  const shortSaved=acquired&&short?.state==='complete'&&short?.final_state_verified===true&&short?.original_preserved===true;
  skyFollow.hidden=!outdoorEnabled;
  startSkyButton.hidden=outdoorEnabled;
  indoorSkyNote.hidden=outdoorEnabled;
  const unlocked=qualified?.imaging_unlocked===true;
  skyFollowHint.textContent=unlocked?'Target qualified. Choose a subexposure and integration goal, or image until stopped.':
   shortSaved?'Target acquired and short exposure saved. Qualify a 10-second sub and stack on this target.':
   acquired?'Save one tracked short exposure in Capture & Control.':'Choose an outdoor target, initialize and confirm tracking in Capture & Control.';
  const canStage=outdoorEnabled&&shortSaved&&!streaming&&!pending&&!equipmentBusy&&!recovering;
  skyFocusButton.disabled=skySubButton.disabled=!canStage;
  skySubButton.hidden=qualifyStackButton.hidden=unlocked;
  qualifyStackButton.disabled=!canStage||qualified?.first_sub_verified!==true;
  verifySkyButton.hidden=unlocked||qualified?.short_stack_verified!==true;
  verifySkyButton.disabled=!canStage;
  normalSky.hidden=!unlocked;
  qualificationNote.hidden=unlocked;
  const timed=integrationMode.value==='timed';
  integrationLabel.hidden=!timed;
  stackExposure.disabled=integrationMode.disabled=integrationMinutes.disabled=!canStage;
  skyStackButton.disabled=!canStage||!unlocked||(timed&&!integrationMinutes.checkValidity());
  startOptions.hidden=independent||streaming||pending||stowed||recovering;
  // Only the explicit arm action can move a stowed telescope.
  viewportAction.hidden=streaming||pending||!stowed||recovering;
  viewportOpen.disabled=equipmentBusy||!arm?.enabled||handoff;
  if(!independentControls.hidden)viewportAction.hidden=true;
  viewControls.hidden=!liveId||skySession;
  emptyView.hidden=!image.hidden;
  viewport.dataset.streaming=String(!image.hidden);
  stopSkyButton.disabled=!liveId||!skySession||stopping;
  stopSkyButton.textContent=skyStage==='focus'?'Stop Autofocus':'Stop Imaging';
  stopLiveButton.disabled=!liveId||skySession||explicitLiveStop;
  choose.disabled=pending||stopping||handoff||filterHandoff||skySession||photoPending||focusPending||!!liveId&&image.hidden||['queued','checking','dispatching','moving'].includes(jog?.phase);
  mountControls.hidden=independent||skySession;
  mountStatus.hidden=independent||skySession&&!jog;
  autoFocus.hidden=!liveId||liveCamera!==0;
  autoFocus.disabled=!canFocus||image.hidden||stopping||focusPending;
  stillControls.hidden=!liveId||liveCamera!==0||skySession;
  capturePhoto.disabled=!canPhoto||image.hidden||stopping||photoPending||focusPending;
  cancelPhoto.hidden=!canCancelPhoto;
  exposure.disabled=capturePhoto.disabled;
  modeStatus.textContent=liveId&&!image.hidden&&mountMode==='altaz'&&imagingMode==='scenery'?
   'Scenery live view · Alt/Az · tracking off':'';
  focusStatus.hidden=autoFocus.hidden&&!focus;
  focusStatus.textContent=focusError||({
   COMPLETE:'Focus Complete · telescope confirmed.',
   FAILED:'Focus Failed · telescope could not find focus.',
   CANCELLED:'Focus cancelled.',
   BLOCKED:'Focus could not start. See Technical diagnostics.',
   UNKNOWN:'Focus outcome could not be verified. Use Check telescope state before continuing.'
  })[focus?.outcome]||(focus?'Focusing…':!autoFocus.hidden&&!image.hidden&&!canFocus?
   'Restart Live View to focus again.':'');
  const busy=['queued','checking','dispatching','moving'].includes(jog?.phase);
  const steeringActive=armingSteering||['preparing','ready','moving','stopping'].includes(steering?.phase);
  steerPanel.hidden=!liveId||skySession;
  const joystickOwned=steeringOwner===viewer&&['preparing','ready','moving'].includes(steering?.phase);
  stick.setEnabled(!!liveId&&!image.hidden&&!stopping&&!handoff&&!busy&&!jogRequest&&
   !releasedCurrentGesture()&&(canArmSteering||armingSteering||joystickOwned));
  steeringStatus.textContent=steering?.reason==='position_delayed'?'Position reply was delayed. Telescope stopped and verified.':steering?.reason==='travel_limit'?'Steering limit reached. Release, then steer back.':steeringError||(armingSteering||steering?.phase==='preparing'?'Checking telescope…':
   steering?.phase==='ready'?(steeringOwner===viewer?'Release to stop':'Joystick ready in another view'):
   steering?.phase==='moving'?'Steering · release to stop':
   steering?.phase==='stopping'?'Stopping and checking position…':
   steering?.phase==='stopped'?'Telescope stationary · hold to steer':
   'Hold to steer. Inner band is slow, outer band is fast. Arrows step.');
  for(const control of [...precisionButtons,stepSize])control.disabled=!liveId||stopping||jogRequest||!canJog||image.hidden||steeringActive;
  autoFocus.disabled ||= steeringActive||busy||jogRequest;
  capturePhoto.disabled ||= steeringActive||busy||jogRequest;
  exposure.disabled=capturePhoto.disabled;
  stopMount.disabled=!liveId||(!steeringActive&&(stopping||!busy&&!jogRequest));
  stopMount.setAttribute('aria-busy',String(stopRequested&&(busy||jogRequest)));
  const sign=value=>`${value>0?'+':''}${value.toFixed(3)}°`;
  mountStatus.textContent=jogError||(stopRequested&&(busy||jogRequest)?'Stop requested · checking position…':jogRequest?'Requesting movement…':busy?
   (jog.phase==='moving'?'Movement accepted · checking position…':jog.phase==='dispatching'?'Sending movement…':'Preparing movement…'):
   jog?.reason==='travel_limit'?`The ${jog.direction} step would cross a movement limit. Try a smaller step or move the other way.`:
   jog?.stationary_verified?(Number.isFinite(jog.azimuth_delta)?
    (['up','down'].includes(jog.direction)?
     `Moved ${sign(jog.altitude_delta)} in altitude · telescope stationary`:
     `Moved ${sign(jog.azimuth_delta)} in azimuth · telescope stationary`):
    'Step cancelled · telescope stationary'):
   jog?.phase==='cancelled'?'Step cancelled before dispatch':
   jog?.phase==='failed'?'Movement could not be verified. Check the Live View status.':
   '');
  if(jogCount>=40&&!busy)mountStatus.textContent='Step limit reached. Restart Live View to continue moving.';
  diagnostics.textContent=['Camera '+choose.value,'Scenery · RTSP',
   choose.value==='0'&&stillLimits?`Still driver range ${stillLimits.exposuremin}–${stillLimits.exposuremax} s · step ${stillLimits.exposureresolution} s`:'',
   focus?[focus.phase,focus.firmware_code!=null?'AF code '+focus.firmware_code:'',focus.error,
    Number.isInteger(focus.final_position)?'Focus position '+focus.final_position:''].filter(Boolean).join(' · '):'',
   steering?.dispatch_ms!=null?`Steering receipt to native dispatch ${steering.dispatch_ms} ms`:'',
   jogRequestTime!=null?`Move request accepted in ${jogRequestTime} ms`:'',
   jog?.backend_received_at&&jog?.timestamps?.dispatched?`Server receipt to native dispatch ${Math.round((jog.timestamps.dispatched-jog.backend_received_at)*1000)} ms`:'',
   jog?.timing?Object.entries(jog.timing).map(([key,value])=>`${key} ${value} s`).join(' · '):'',
   backendFrameAge!=null?`Server received frame ${backendFrameAge} ms before delivery`:'',
   presentationTime!=null?`Browser decode and presentation ~${presentationTime} ms`:'',
   frameDeliveryAge!=null?`Last frame received by browser ${frameDeliveryAge} ms after Asterielle received it`:'',
   trackingFaults?'Recorded tracking-off ScopeTrack 207':'',technical].filter(Boolean).join(' · ');
 }
 async function startFocus(){
  if(autoFocus.disabled||!liveId||liveCamera!==0)return;
  const session=liveId;
  focusPending=true;focusError='';paint();
  try{
   const state=await (await liveRequest({action:'focus',session})).json();
   if(liveId===session){focus=state.focus;canFocus=state.can_focus;}
  }catch(error){if(liveId===session)focusError=error.message||'Focus request unavailable';}
  finally{focusPending=false;paint();}
 }
 async function takePhoto(){
  if(capturePhoto.disabled||!liveId)return;
  const duration=Number(exposure.value);
  photoPending=true;ownPhoto=true;canPhoto=false;photoStatus.textContent=`Preparing a ${duration} s photo…`;paint();
  try{
   const state=await (await liveRequest({action:'photo',session:liveId,duration_seconds:duration})).json();
   if(state.photo){stopping=true;canCancelPhoto=state.photo.state==='closing_live_view';clear();}
  }catch(error){
   ownPhoto=false;
   photoStatus.textContent=error.message||'Photo request unavailable.';
  }finally{photoPending=false;paint();}
 }
 async function cancelPendingPhoto(){
  if(!canCancelPhoto||!liveId)return;
  canCancelPhoto=false;paint();
  try{await liveRequest({action:'cancel_photo',session:liveId});}
  catch(error){photoStatus.textContent=error.message||'Cancellation could not be verified.';}
 }
 async function reviewPhoto(photo){
  const id=photo.capture_id;
  if(!id)return;
  const original=photo.original;
  const details=original?.capture||{};
  const stamp=details.captured_at||details.received_at;
  const actual=details.actual_exposure_seconds!=null?`${details.actual_exposure_seconds} s reported`:'Actual duration unavailable';
  const facts=el('p',`Telephoto · ${original.width} × ${original.height} · ${details.requested_exposure_seconds} s requested · ${actual} · ${details.captured_at?'captured':'received'} ${new Date(stamp).toLocaleString()}`,'small');
  const files=el('div',undefined,'wb-actions');
  files.append(link('Download Original','/api/captures/v1/'+id+'/original'),link('Download FITS','/api/captures/v1/'+id+'/fits'));
  photoImage.hidden=true;
  photoReview.replaceChildren(el('h4','Latest photo'),facts,files,photoImage);
  photoReview.hidden=false;
  try{
   const blob=await readSavedPreview('/api/captures/v1/'+id+'/preview');
   if(photoUrl)URL.revokeObjectURL(photoUrl);
   photoUrl=URL.createObjectURL(blob);photoImage.src=photoUrl;
   photoImage.alt='Telephoto captured photo · display preview';
   await photoImage.decode();
   photoImage.hidden=false;
  }catch{photoStatus.textContent='Original saved. The display preview could not be opened.';}
 }
 async function connectOrDisconnect(){
  if(connection.disabled||!currentProfile)return;
  if(tel?.observe_control?.profile_id===currentProfile){location.assign('/observe');return;}
  const disconnecting=connection.textContent==='Disconnect Telescope';
  const action=disconnecting?'session_disconnect':'session_guided_connect';
  connectionFeedback='';connectionRequest=action;connectionStatus.textContent=disconnecting?'Stopping and disconnecting…':'Connecting telescope…';
  connection.disabled=true;connectionAwaiting=true;
  try{const data=await api('/api/telescopes/v1',{action,id:currentProfile});if(!disconnecting)rememberMode('live');connectionAwaiting=false;accept(data);}
  catch(error){
   connectionAwaiting=false;connectionRequest=null;technical=error.message;
   connectionFeedback='Connection change could not be verified. Check Equipment for details.';paint();
  }
 }
 async function recoverTelescope(){
  if(!currentProfile||checkRecovery.disabled)return;
  const action=checkRecovery.dataset.actionType,id=currentProfile;
  if(action==='session_review'&&!window.confirm('Is the telescope stationary, with no active exposure or warning?'))return;
  recoveryRequest=true;recoveryNote='';paint();
  try{
   if(action==='check_idle'){
    await liveRequest({action,id});
    await refresh();
   }else{
    accept(await api('/api/telescopes/v1',{action,id,...(action==='session_review'?{confirmed_idle:true}:{})}));
    if(action==='native_arm_inspect'){
     await waitFor(()=>profile()?.id!==id||!profile()?.native_arm?.busy,'Arm state is still being checked.');
     const state=profile()?.id===id&&profile()?.native_arm;
     if(state?.unsafe&&state.reported_pose_recovery&&state.native_state?.close===true&&state.native_state?.tracking===false){
      accept(await api('/api/telescopes/v1',{action:'native_arm_reconcile',id,operation_id:state.operation_id,observation:'reported_stowed_stationary'}));
     }
    }
   }
  }catch(error){recoveryNote=error.message;}
  finally{recoveryRequest=false;paint();}
 }
 function applySteeringState(state){
  steering=state.steering;steeringOwner=state.steering_owner;canArmSteering=state.can_arm_steering;
 }
 async function prepareJoystick(){
  if(!canArmSteering||!liveId||armingSteering)return;
  const session=liveId;
  steeringRequestId=newBrowserId();armingSteering=true;steeringError='';steering=null;paint();
  try{
   const state=await (await liveRequest({action:'steering_arm',session,viewer,request_id:steeringRequestId})).json();
   if(liveId===session&&!['ready','moving','stopping','stopped'].includes(steering?.phase))applySteeringState(state);
  }catch(error){releaseJoystick();steeringError=error.message;}
  finally{armingSteering=false;paint();}
 }
 function stopSteeringInput(){
  const active=steeringIntent!==null;
  steeringIntent=null;clearInterval(steeringHeartbeat);steeringHeartbeat=null;
  return active;
 }
 function releasedCurrentGesture(){
  return releasedSteeringRequest===steeringRequestId&&!!steeringRequestId&&(armingSteering||steeringOwner===viewer);
 }
 function releaseJoystick(){
  if(stopSteeringInput()&&liveId){
   releasedSteeringRequest=steeringRequestId;
   void liveRequest({action:'steering_release',session:liveId,viewer,request_id:steeringRequestId},true).catch(()=>{
    steeringError='Release was not acknowledged. Use Stop Motion if the telescope is still moving.';paint();
   });
  }
 }
 async function sendSteering(){
  if(!steeringIntent||!liveId||steeringSending||steeringOwner!==viewer||
   !['ready','moving'].includes(steering?.phase))return;
  if(performance.now()-lastFrame>=650){releaseJoystick();steeringError='Live image is delayed. Stop requested.';paint();return;}
  const session=liveId,sequence=++steeringSequence;
  steeringSending=true;
  try{await liveRequest({action:'steer',session,viewer,sequence,request_id:steeringRequestId,...steeringIntent});}
  catch{
   if(liveId===session&&steeringIntent){
    releaseJoystick();steeringError='Steering input was interrupted. Wait for the telescope to stop.';paint();
   }
  }finally{steeringSending=false;}
 }
 function steerJoystick({detail:{x,y,strength,engaged}}){
  if(!engaged||!strength){releaseJoystick();return;}
  if(!liveId||releasedCurrentGesture()||(!canArmSteering&&!armingSteering&&steeringOwner!==viewer))return;
  const angle=Math.abs(x)>=Math.abs(y)?(x>0?0:180):(y<0?90:270);
  const speed=liveCamera===1?(strength>=.55?480:120):(strength>=.55?240:60);
  const changed=angle!==steeringIntent?.angle||speed!==steeringIntent?.speed;
  steeringIntent={angle,speed};
  if(steeringOwner!==viewer&&!armingSteering)void prepareJoystick();
  if(!steeringHeartbeat)steeringHeartbeat=setInterval(sendSteering,90);
  if(changed)void sendSteering();
 }
 async function moveMount(action,direction){
  if(action==='stop_jog'&&liveId&&(armingSteering||['preparing','ready','moving','stopping'].includes(steering?.phase))){
   releasedSteeringRequest=steeringRequestId;stopSteeringInput();stick.reset();paint();
   try{applySteeringState(await (await liveRequest({action:'steering_stop',session:liveId,...(steeringRequestId?{request_id:steeringRequestId}:{})},true)).json());}
   catch(error){steeringError=error.message;}
   paint();return;
  }
  if(!liveId||stopping||(action==='jog'&&(!canJog||jogRequest)))return;
  const session=liveId,clicked=performance.now();
  if(action==='jog'){
   movementIntent=newBrowserId();stopRequested=false;
   jogRequest=true;jogRequestTime=null;
  }else stopRequested=true;
  const requestId=action==='jog'||jogRequest?movementIntent:jog?.request_id;
  jogError='';paint();
  try{
   const result=await (await liveRequest({action,session,...(requestId?{request_id:requestId}:{}),
    ...(direction?{direction,step:stepSize.value}:{})})).json();
   if(liveId===session&&action==='jog'){
    canJog=result.can_jog;jog=result.jog;jogCount=result.jog_count??jogCount;
    jogRequestTime=Math.round(performance.now()-clicked);
   }
  }catch(error){
   if(liveId===session){jogError=error.message||'Precision movement request failed';if(action==='stop_jog')stopRequested=false;}
  }finally{
   if(action==='jog')jogRequest=false;
   paint();
  }
 }
 async function fetchFrame(startSceneryView){
  const id=currentProfile,camera=Number(choose.value);
  if(!id||pending)return;
  const controller=new AbortController();request=controller;pending=true;choose.disabled=true;clear();paint();
  sampleStatus.textContent=startSceneryView?'Starting Camera 1 Scenery, sampling one frame and stopping…':'Reading one frame from the telescope…';
  try{
   const response=await sessionFetch('/api/preview/v1/native-sample',{
    method:'POST',cache:'no-store',
    headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},
    body:JSON.stringify({id,camera,...(startSceneryView?{start_scenery:true}:{})}),signal:AbortSignal.any([controller.signal,AbortSignal.timeout(startSceneryView?60000:20000)])
   });
   if(!response.ok)throw Error((await response.json()).error||'Preview unavailable');
   if(response.headers.get('Content-Type')!=='image/png')throw Error('Unexpected preview response');
   const blob=await response.blob();
   if(controller.signal.aborted||currentProfile!==id)return;
   url=URL.createObjectURL(blob);image.src=url;
   image.alt=`S30 Pro ${camera===1?'Wide Angle':'Telephoto'} preview sample`;
   await image.decode();
   if(controller.signal.aborted||currentProfile!==id)return;
   image.hidden=false;
   const size=response.headers.get('X-OpenSeestar-Image-Size');
   const source=response.headers.get('X-OpenSeestar-Preview-Source')==='scenery-rtsp'?
    'Scenery RTSP frame · view closed and idle verified':'native intensity preview · capture time unknown';
   sampleStatus.textContent=`Camera ${camera} · ${size?.replace('x',' × ')||'native frame'} · ${source}`;
   status.textContent=`Preview sample · received ${new Date().toLocaleTimeString()} · no photo saved`;
  }catch(error){
   if(!controller.signal.aborted&&currentProfile===id){clear();sampleStatus.textContent=error.message||'Preview unavailable';}
  }finally{request=null;pending=false;choose.disabled=false;paint();}
 }
 async function liveRequest(body,keepalive=false,timeout=4000){
  const response=await sessionFetch('/api/preview/v1/live',{
   method:'POST',cache:'no-store',keepalive,signal:keepalive?undefined:AbortSignal.timeout(timeout),
   headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},body:JSON.stringify(body)
  });
  if(!response.ok)throw Error((await response.json()).error||'Live preview unavailable');
  return response;
 }
 function useSession(state){
  stopSteeringInput();steeringError='';applySteeringState(state);
  liveId=state.session;sequence=0;lastFrame=0;frameDeliveryAge=null;presentationTime=null;backendFrameAge=null;
  stopping=state.phase==='stopping';explicitLiveStop=false;skySession=state.stargazing===true;skyStage=state.sky_stage||null;
  liveCamera=state.camera;choose.value=String(liveCamera);
  focus=state.focus;canFocus=state.can_focus;focusError='';
  mountMode=null;imagingMode=null;
  exposure.replaceChildren(...(state.still_exposures||[]).map(s=>new Option(`${s} s`,String(s))));
  exposure.value=String(exposureSeconds);
  canJog=state.can_jog;jog=state.jog;jogError='';jogCount=state.jog_count??0;
  watchLive(liveId,++watchGeneration);
 }
 async function attachViewer(id){
  attaching=true;
  try{
   const state=await (await liveRequest({action:'attach',id,viewer})).json();
   if(currentProfile===id&&!viewerSuspended&&!document.hidden&&root.isConnected&&!liveId){
    status.textContent='Joining shared Live View…';
    useSession(state);
   }else void liveRequest({action:'detach',session:state.session,viewer},true).catch(()=>{});
  }catch(error){technical=error.message;}
  finally{attaching=false;}
 }
 function detachViewer(){
  const session=liveId;
  releaseJoystick();
  liveId=null;stopping=false;explicitLiveStop=false;skySession=false;watchGeneration++;
  clear();
  if(session)void liveRequest({action:'detach',session,viewer},true).catch(()=>{});
 }
 async function startLive(sky=false,verifiedHandoff=false){
  if(verifiedHandoff){
   if(!currentProfile||!csrf||liveId||pending||document.hidden||terminal?.profile_id!==currentProfile||!terminal.idle_verified)return;
  }else if((sky?startSkyButton:startWide).disabled)return;
  const camera=Number(choose.value);
  pending=true;terminal=null;clear();technical='';trackingFaults=0;paint();
  if(sky){skyStatus.textContent='Checking mount and preparing 10 s…';skyDiagnostics.textContent='';}
  else status.textContent=`Preparing ${cameraLabel(camera)} Live View…`;
  try{
   const id=currentProfile,state=await (await liveRequest(sky?{action:'stargazing',id,viewer}:{action:'start',id,camera,viewer})).json();
   rememberMode('live');
   if(id===currentProfile&&!viewerSuspended&&!document.hidden&&root.isConnected)useSession(state);
   else void liveRequest({action:'detach',session:state.session,viewer},true).catch(()=>{});
  }catch(error){technical=error.message;if(sky)skyStatus.textContent=error.message;else status.textContent=startProblem(error.message);}
  finally{pending=false;paint();}
 }
 function clearStack(){
  if(stackURL)URL.revokeObjectURL(stackURL);
  stackURL=null;stackAttempt=0;stackImage.hidden=true;stackImage.removeAttribute('src');stackCaption.textContent='';
 }
 async function readStack(session,accepted){
  if(!accepted||stackReading||stackAttempt===accepted)return;
  stackReading=true;
  try{
   const response=await liveRequest({action:'sky_frame',session},false,17000);
   if(session!==liveId)return;
   if(response.headers.get('Content-Type')==='image/jpeg'){
    const next=URL.createObjectURL(await response.blob()),candidate=new Image();
    candidate.src=next;
    try{await candidate.decode();}catch{URL.revokeObjectURL(next);throw Error('Stack image could not be opened');}
    if(session!==liveId){URL.revokeObjectURL(next);return;}
    if(stackURL)URL.revokeObjectURL(stackURL);
    stackURL=next;stackAttempt=accepted;stackImage.src=next;stackImage.hidden=false;
    stackCaption.textContent='Telescope stack preview received '+new Date().toLocaleTimeString()+'. Originals are saved separately.';
   }else{
    const report=await response.json();
    if(session!==liveId)return;
    stackCaption.textContent=report.preview_status;
    if(!['Waiting for the first accepted frame','Reading stack preview'].includes(report.preview_status))stackAttempt=accepted;
   }
  }catch(error){if(session===liveId){stackAttempt=accepted;stackCaption.textContent=error.message;}}
  finally{stackReading=false;}
 }
 async function startSkyStage(stage,seconds){
  if(pending||liveId||!currentProfile)return;
  const minutes=stage==='observe'&&integrationMode.value==='timed'?Number(integrationMinutes.value):null;
  if(stage!=='observe'&&!window.confirm(stage==='focus'?
   'Run native autofocus, including its working exposures, on the target currently tracking outdoors?':
   'Stay with the telescope while it qualifies this stage on the tracked target. Continue?'))return;
  const id=currentProfile;
  pending=true;clearStack();skyStatus.textContent='Checking the tracked target…';paint();
  try{
   const state=await(await liveRequest({action:'sky_stage',id,stage,seconds,attended:true,viewer,
                                      ...(stage==='observe'?{minutes}:{})})).json();
   if(id===currentProfile&&!viewerSuspended&&!document.hidden&&root.isConnected)useSession(state);
   else void liveRequest({action:'detach',session:state.session,viewer},true).catch(()=>{});
  }catch(error){skyStatus.textContent=error.message;}
  finally{pending=false;paint();}
 }
 async function verifySky(){
  if(pending||liveId||!currentProfile||!window.confirm(
   'Confirm that you saw the 10 s stack preview and found a new original FITS on the telescope.'))return;
  const id=currentProfile;
  pending=true;paint();
  try{
   const state=await(await liveRequest({action:'sky_verify',id,verified:true})).json();
   if(id===currentProfile){
    if(tel)tel.live_view=state;
    skyStatus.textContent='Target qualified. You can start normal imaging.';
   }
  }catch(error){skyStatus.textContent=error.message;}
  finally{pending=false;paint();}
 }
 async function stopLive(){
  if(!liveId||explicitLiveStop)return;
  releaseJoystick();stopping=true;explicitLiveStop=true;clear();paint();
  (skySession?skyStatus:status).textContent=switchingCamera===null?'Stopping and checking telescope idle state…':`Switching to ${cameraLabel(switchingCamera)}…`;
  try{await liveRequest({action:'stop',session:liveId},true);}
  catch{
   explicitLiveStop=false;stopping=false;paint();
   (skySession?skyStatus:status).textContent='Stop was not acknowledged. Check the telescope state and try Stop again.';
  }
 }
 async function waitFor(predicate, message){
  for(let i=0;i<80;i++){
   if(predicate())return;
   await new Promise(resolve=>setTimeout(resolve,250));
  }
  throw new Error(message);
 }
 async function stopForHandoff({refreshSnapshot=true}={}){
  if(!liveId)return;
  await stopLive();
  await waitFor(()=>!liveId,'Still checking telescope idle. Try again after Live View stops.');
  if(!terminal?.idle_verified)throw new Error('Unable to verify idle. Check telescope recovery.');
  if(refreshSnapshot)await refresh();
 }
 async function prepareHardware(key){
  if(handoff||skySession||photoPending||focusPending)throw new Error('Finish the current telescope operation first.');
  handoff=true;paint();
  try{
   await stopForHandoff();
   const ready=()=>profile()?.id!==key||profile()?.observatory?.job?.state!=='running'&&!profile()?.native_arm?.busy;
   await waitFor(ready,'The telescope is still checking its state.');
   if(profile()?.id!==key)throw new Error('The selected telescope changed.');
   if(profile()?.observatory?.owned_interfaces?.includes('telescope:0'))return;
   const data=await api('/api/telescopes/v1',{action:'session_connect',id:key,mount_only:true});
   accept(data);
   await waitFor(()=>profile()?.id===key&&profile()?.observatory?.job?.state!=='running','Telescope connection is still being checked.');
   if(profile()?.id!==key||!profile()?.observatory?.owned_interfaces?.includes('telescope:0'))
    throw new Error('Connect Telescope or check for another controller.');
   await waitFor(()=>profile()?.id===key&&!profile()?.native_arm?.busy,'The telescope state check is still running.');
  }finally{handoff=false;paint();}
 }
 async function watchLive(session,generation){
  const watching=()=>liveId===session&&watchGeneration===generation&&!viewerSuspended;
  if(!session||!watching())return;
  try{
   const response=await liveRequest(stopping?{action:'status',session}:{action:'frame',session,after:sequence,viewer});
   if(!watching())return;
   if(response.headers.get('Content-Type')==='image/png'){
    if(response.headers.get('X-OpenSeestar-Frame-Camera')!==String(liveCamera))throw Error('Frame camera could not be verified');
    sequence=Number(response.headers.get('X-OpenSeestar-Frame'));
    const blob=await response.blob();
    if(!watching()||stopping)return;
    const next=URL.createObjectURL(blob),candidate=new Image();
    const receivedByBrowser=performance.now();
    candidate.src=next;
    try{await candidate.decode();}catch(error){URL.revokeObjectURL(next);throw error;}
    if(!watching()||stopping){URL.revokeObjectURL(next);return;}
    const old=url;
    url=next;image.src=url;image.alt=`${cameraLabel(liveCamera)} live telescope view`;image.hidden=false;
    if(old)URL.revokeObjectURL(old);
    lastFrame=performance.now();
    mountMode=response.headers.get('X-OpenSeestar-Mount-Mode');
    imagingMode=response.headers.get('X-OpenSeestar-Imaging-Mode');
    applySteeringState({
     can_arm_steering:response.headers.get('X-OpenSeestar-Can-Arm-Steering')==='1',
     steering:JSON.parse(response.headers.get('X-OpenSeestar-Steering')||'null'),
     steering_owner:response.headers.get('X-OpenSeestar-Steering-Owner')
    });
    canJog=response.headers.get('X-OpenSeestar-Can-Jog')==='1';
    jog=JSON.parse(response.headers.get('X-OpenSeestar-Jog')||'null');
    canFocus=response.headers.get('X-OpenSeestar-Can-Focus')==='1';
    canPhoto=response.headers.get('X-OpenSeestar-Can-Photo')==='1';
    focus=JSON.parse(response.headers.get('X-OpenSeestar-Focus')||'null');
    paint();
    const received=Number(response.headers.get('X-OpenSeestar-Frame-Time'))*1000;
    if(received>0){frameDeliveryAge=Math.max(0,Math.round(Date.now()-received));image.title=`Received by Asterielle at ${new Date(received).toLocaleTimeString()}`;}
    const age=response.headers.get('X-OpenSeestar-Frame-Queue-Ms');
    backendFrameAge=age?Number(age):null;
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
     if(watching()&&url===next)presentationTime=Math.round(performance.now()-receivedByBrowser);
    }));
    const label=`${cameraLabel(liveCamera)} Live View`;
    if(status.textContent!==label)status.textContent=label;
   }else{
    const state=await response.json();
    if(!watching())return;
    applySteeringState(state);
    canJog=state.can_jog;jog=state.jog;jogCount=state.jog_count??jogCount;
    canFocus=state.can_focus;focus=state.focus;
    canPhoto=state.can_photo;
    if(skySession){
     const result=state.sky_result;
     if(skyStage||state.sky_stage){
      const counts=result?.stats||state.sky?.stats;
      const sample=result||state.sky;
      const integrated=Number.isFinite(sample?.integration_seconds)?
       `${(sample.integration_seconds/60).toFixed(1)} min estimated integration${sample.goal_seconds?' / '+(sample.goal_seconds/60)+' min':''}`:'';
      const stats=[
       Number.isInteger(counts?.accepted)?counts.accepted+' accepted':'',
       Number.isInteger(counts?.rejected)?counts.rejected+' rejected':'',
       integrated
      ].filter(Boolean).join(' · ');
      if(['stopped','uncertain'].includes(state.phase)){
       if(tel?.live_view?.profile_id===state.profile_id)tel.live_view={...tel.live_view,phase:state.phase,attached:state.attached};
       liveId=null;skySession=false;skyStage=null;stopping=false;
       const reason=result?.error;
       const resolution={
        sky_matching_star_view_required:'The centred Star view is unavailable. Check the current target and tracking.',
        sky_enable_accepted_frame_retention_and_stacking:'Enable saving accepted frames and native stacking in telescope settings.',
        sky_stack_counter_changed:'The accepted-frame counter changed unexpectedly. Check the archive before retrying.',
        sky_integration_counts_unavailable:'The telescope did not supply counts for an integration goal. Check the run before retrying.',
        sky_capture_settings_readback_mismatch:'The firmware did not retain the selected imaging settings. Check the exposure and try again.'
       }[reason];
       skyStatus.textContent=state.phase==='uncertain'?'Imaging state needs attention. Review the Stop receipt before sending another command.':
        state.error?.startsWith('The target')?state.error:
        result?.outcome==='CHECKED'?(result.stage==='focus'?'Focus complete · telescope confirmed.':
         `${result.stop_reason==='integration_goal'?'Integration goal reached':'Imaging stopped'} · ${stats||'frame counts unavailable'} · tracking retained. Check the onboard FITS files.`):
        resolution||(result?.focus?.terminal==='fail'?'Focus failed · mount is still tracking.':
        result?.stage==='single'?'The first accepted sub was not confirmed. You can retry this stage after checking the result.':
        result?.tracking_retained?'The stage stopped with a fault. Tracking was verified. You can retry this stage.':'The requested stage did not complete.');
       skyDiagnostics.textContent=[result?.error,result?.cleanup_error,state.error].filter(Boolean).join(' · ');
       paint();refresh();return;
      }
      if(state.phase==='stopping')stopping=true;
      skyStatus.textContent=stopping?'Stopping this stage and checking the telescope…':
       state.sky?.phase==='sky_focusing'?'Focusing…':
       state.sky?.phase==='sky_stacking'?`Imaging · ${state.sky.seconds} s subs${stats?' · '+stats:''}`:
       'Checking target, tracking, camera and settings…';
      if(!stopping&&state.sky?.phase==='sky_stacking')void readStack(session,counts?.accepted);
      paint();return;
     }
     if(['stopped','uncertain'].includes(state.phase)){
      if(tel?.live_view?.profile_id===state.profile_id)tel.live_view={...tel.live_view,phase:state.phase,attached:state.attached};
      liveId=null;skySession=false;stopping=false;clear();paint();
      const active=result?.notifications?.some(n=>n.event==='ContinuousExposure'&&n.state==='working');
      const facts=[result?.mount_mode==='altaz'?'Alt/Az':'',result?.configuration_verified?'10 s setting read back':'',
       result?.start_acknowledged?'Stargazing acknowledged':'',active?'Continuous exposure reported':'',
       result?.tracking_on_seen?'Tracking started':'',
       state.idle_verified?'Stopped · telescope idle verified':''].filter(Boolean);
      skyStatus.textContent=state.phase==='uncertain'?'Stargazing shutdown needs a telescope state check. See Equipment.':
       facts.join(' · ')||'Stargazing did not start.';
      skyDiagnostics.textContent=[result?.error,result?.cleanup_error,state.error,
       result?.settings_restored?'Original settings restored':''].filter(Boolean).join(' · ');
      refresh();return;
     }
     if(state.phase==='stopping')stopping=true;
     skyStatus.textContent=state.sky?.tracking===true?'Tracking started · stopping the check…':
      state.phase==='live'?'Telescope reported Stargazing view active…':
      stopping?'Stopping and checking telescope idle state…':'Preparing Stargazing check…';
     paint();return;
    }
    canCancelPhoto=state.phase==='stopping'&&state.photo?.state==='closing_live_view';
    if(state.requested&&!explicitLiveStop&&['reconnecting','uncertain','action_required'].includes(state.phase)){
     steeringError='';stopping=false;releaseJoystick();clear();
     if(tel?.live_view?.profile_id===state.profile_id)tel.live_view={...tel.live_view,...state};
     technical=state.error||'';
     status.textContent=state.phase==='reconnecting'?'Reconnecting Live View… Steering paused.':
      state.phase==='uncertain'&&!state.recovery_error?'Recovering Live View. Checking whether the telescope is idle…':
      'Live View needs attention. Stop and start again when the telescope is ready.';
     paint();return;
    }
    if(state.requested&&state.phase==='live'&&!explicitLiveStop)stopping=false;
    if(['stopped','uncertain'].includes(state.phase)){
     technical=state.error||'';trackingFaults=state.tracking_faults||0;
     terminal=state;
     if(tel?.live_view?.profile_id===state.profile_id)tel.live_view={...tel.live_view,phase:state.phase,attached:state.attached};
     liveId=null;stopping=false;explicitLiveStop=false;clear();paint();
     status.textContent=state.phase==='uncertain'?'Could not verify that the telescope is idle. Use Check telescope state before continuing.':
      state.idle_verified?(state.disconnect_requested?'Telescope disconnected · idle verified.':
       state.error?'Live View ended early · telescope idle verified.':'Live View stopped · telescope idle verified.'):
      state.error?startProblem(state.error):
       'Live View stopped before it opened.';
     refresh();
     if(state.photo){
      photoStatus.textContent=state.photo.state==='cancelled'?'Photo cancelled before exposure.':state.photo.state==='complete'?
       (state.idle_verified?'Photo saved.':'Photo saved. Check telescope state before continuing.'):
       state.photo.original_preserved?'Original saved. Check the capture result in Technical diagnostics.':'Photo could not be verified.';
      stillLimits=state.photo.exposure_capabilities||stillLimits;
      technical=[technical,state.photo.error,state.photo.cleanup_error,state.photo.warning,
       ...(state.photo.settings_errors||[])].filter(Boolean).join(' · ');
      paint();
      if(state.photo.capture_id)await reviewPhoto(state.photo);
      const resumePhoto=ownPhoto;ownPhoto=false;
      if(resumePhoto&&state.photo.ready_to_resume&&currentProfile===state.profile_id&&!document.hidden&&Number(choose.value)===0){
       // An explicit photo request can restore its prior view once.
       // The capture itself is never retried by this transition.
       if(tel?.live_view?.profile_id===state.profile_id)tel.live_view={...tel.live_view,phase:'stopped'};
       paint();await startLive();
      }
     }
     return;
    }
    if(state.phase==='capturing'){
     releaseJoystick();stopping=true;clear();paint();
     status.textContent='Live View paused for the still exposure.';
     photoStatus.textContent=({
      preserving_existing:'Saving the previous camera buffer…',exposing:'Exposing…',
      transferring:'Transferring the full-resolution image…',saving:'Saving original pixels…',
      verifying:'Verifying the telescope state…',validating:'Preparing the display preview…'
     })[state.photo?.state]||'Taking photo…';
    }
    if(state.phase==='stopping'){stopping=true;clear();paint();status.textContent=switchingCamera===null?'Stopping and checking telescope idle state…':`Switching to ${cameraLabel(switchingCamera)}…`;}
    else if(state.phase!=='capturing'&&sequence>0&&!state.fresh){clear();status.textContent='Live View is waiting for fresh video. Steering paused.';}
    paint();
   }
  }catch(error){
   if(!watching())return;
   const feedback=skySession?skyStatus:status;
   feedback.textContent='Viewer interrupted · reconnecting to shared Live View…';
   technical=error.message;
   detachViewer();
   paint();void refresh();
  }finally{
   if(watching())setTimeout(()=>watchLive(session,generation),stopping?100:skySession?700:image.hidden?220:18);
  }
 }
 setInterval(()=>{
  if(liveId&&!stopping&&!image.hidden&&performance.now()-lastFrame>=3000){
   clear();paint();status.textContent='Video is stale · waiting for a fresh frame';
  }
 },500);
 const refreshFrame=button('Read preview frame',()=>fetchFrame(false));
 const startScenery=button('Start Scenery & read frame',()=>fetchFrame(true));
 const startCamera=camera=>{choose.value=String(camera);startLive();};
 const startWide=button('Start Wide Angle',()=>startCamera(1)),startTele=button('Start Telephoto',()=>startCamera(0));
 const stopLiveButton=button('Stop Live View',stopLive);
 const levelPanel=el('details',undefined,'wb-level'),levelDial=el('div',undefined,'wb-level-dial');
 const levelBubble=el('span',undefined,'wb-level-bubble'),levelStatus=el('p',undefined,'small');
 levelPanel.dataset.telescopeLevel='';
 levelDial.setAttribute('aria-hidden','true');
 levelDial.append(levelBubble);
 levelStatus.setAttribute('role','status');
 let levelReading=false,levelError='',levelProfile=null;
 const readLevel=button('Refresh level',async()=>{
  const id=currentProfile;
  levelReading=true;levelError='';paint();
  try{
   accept(await api('/api/telescopes/v1',{action:'native_arm_inspect',id}));
   await waitFor(()=>profile()?.id!==id||!profile()?.native_arm?.busy,'The telescope is still checking its level.');
  }catch(error){if(profile()?.id===id)levelError=error.message;}
  finally{levelReading=false;paint();}
 });
 levelPanel.append(el('summary','Telescope Level'),levelDial,levelStatus,readLevel,
  el('p','Adjust the tripod and refresh to centre the bubble. For EQ setup and polar alignment, use the Seestar app.','small'));
 function paintLevel(id,arm,blocked){
  if(levelProfile!==id){levelProfile=id;levelError='';}
  readLevel.disabled=!id||!csrf||!arm?.status_read_enabled||arm?.busy||blocked||levelReading;
  const age=Date.now()-Date.parse(arm?.observed_at),mode=arm?.native_state?.equ_mode;
  const sensor=arm?.result?.attitude?.balance_sensor;
  const {x,y,angle}=sensor?.values||{};
  const fresh=Number.isFinite(age)&&age>=0&&age<30000&&arm?.result?.outcome==='OBSERVED';
  const available=fresh&&sensor?.source_path==='balance_sensor.data'&&Number.isFinite(x)&&Number.isFinite(y);
  levelBubble.hidden=!available;
  if(available){
   // Use a fixed relative scale with ALP's axis mapping. The sensor scale is
   // not a calibrated angle, so no degrees or level tolerance are inferred.
   const scale=42/Math.max(.1,Math.hypot(x,y));
   levelBubble.style.left=`${50+y*scale}%`;
   levelBubble.style.top=`${50+x*scale}%`;
  }
  const details=[fresh&&typeof mode==='boolean'&&(mode?'EQ reported':'Alt/Az reported'),
   available&&`Sensor X ${x.toFixed(3)} · Y ${y.toFixed(3)}`,
   available&&Number.isFinite(angle)&&`Sensor tilt reading ${Number(angle.toFixed(2))}`].filter(Boolean);
  levelStatus.textContent=levelError||(levelReading?'Reading level…':!id?'Select a telescope to read its level.':
   available?details.join(' · '):[...details,blocked?'Finish the current telescope operation to refresh.':'No current level reading.'].join(' · '));
 }
 const setupReport=el('output','','small'),setupReadings=el('ul');
 setupReport.setAttribute('role','status');
 const checkSkySetup=button('Check setup and storage',async()=>{
  const id=profile()?.id;
  if(!id){setupReport.textContent='Choose a telescope to check its setup.';return;}
  checkingSkySetup=true;checkSkySetup.disabled=true;
  setupReadings.replaceChildren();
  setupReport.textContent='Reading telescope settings…';
  try{
   const response=await liveRequest({action:'sky_readiness',id},false,28000);
   const info=await response.json();
   if(profile()?.id!==id){setupReport.textContent='Telescope selection changed. Check the new telescope.';return;}
   const reading=(known,yes,no)=>known===true?yes:known===false?no:'Unavailable';
   const rows=[
    info.mount_mode&&`Mount mode · ${info.mount_mode}`,
    `Device · ${info.mount_stationary&&info.tracking_off&&info.camera_idle?'stationary, tracking off, camera idle':'check whether any telescope operation is active'}`,
    `Location · ${info.site}`,
    `Clock · ${Number.isFinite(info.clock_offset_s)?Math.abs(info.clock_offset_s)+' s difference from Asterielle host':'Unavailable'}`,
    `Stack subexposure · ${Number.isFinite(info.subexposure_seconds)?info.subexposure_seconds+' s':'Unavailable'}`,
    `Capture without stacking · ${reading(info.continuous_capture,'On','Off')}`,
    `Start stacking after Go to Target · ${reading(info.stack_after_goto,'On','Off')}`,
    `Reported image volume · ${Number.isFinite(info.free_mb)?info.free_mb+' MiB free of '+info.total_mb+' MiB (firmware)':'Unavailable'}`,
    `Save accepted stack frames · ${reading(info.save_accepted_frames,'On','Off')}`,
    info.volume&&`Selected volume · ${info.volume==='emmc'?'eMMC':info.volume} · ${info.volume_state==='mounted'?'Mounted':info.volume_state==='connected'?'Connected, mount unconfirmed':'Mount state unavailable'}`,
    Number.isInteger(info.album_entries)&&`Onboard album entries · ${info.album_entries}`,
    info.archive_path&&Number.isInteger(info.archive_pages)&&`Archive · ${info.archive_path} · ${info.archive_pages} pages reported`,
    `Save every individual frame · ${reading(info.save_discrete_frames,'On','Off')}`,
    info.usb_mode&&`USB-C mode · ${info.usb_mode==='file'?'File transfer':'Network'}`
   ];
   setupReadings.replaceChildren(...rows.filter(Boolean).map(text=>el('li',text)));
   setupReport.textContent='Readback at '+new Date().toLocaleTimeString()+'.';
  }catch(error){setupReport.textContent=error.message;}
  finally{checkingSkySetup=false;paint();}
 });
 const startSkyButton=button('Start Stargazing Check',()=>startLive(true)),stopSkyButton=button('Stop Imaging',stopLive);
 const skyFollow=el('section'),skyFollowHint=el('p',undefined,'small');
 const skyFocusButton=button('Auto Focus on Target',()=>startSkyStage('focus',10));
 const skySubButton=button('Qualify One 10 s Sub',()=>startSkyStage('single',10));
 const qualifyStackButton=button('Qualify 10 s Stack',()=>startSkyStage('stack',10));
 const verifySkyButton=button('Confirm Preview and FITS',verifySky);
 const skyStackButton=button('Start Imaging',()=>startSkyStage('observe',Number(stackExposure.value)));
 const exposureLabelSky=el('label','Stack subexposure ');
 const stackExposure=el('select');
 stackExposure.append(...[10,20,30].map(seconds=>new Option(seconds+' s',String(seconds))));
 exposureLabelSky.append(stackExposure);
 const goalLabel=el('label','End imaging ');
 const integrationMode=el('select');
 integrationMode.append(new Option('Until stopped','continuous'),new Option('At integration goal','timed'));
 goalLabel.append(integrationMode);
 const integrationLabel=el('label','Goal (min of accepted exposure) ');
 const integrationMinutes=el('input');
 integrationMinutes.type='number';integrationMinutes.min='1';integrationMinutes.max='1440';integrationMinutes.step='1';
 integrationMinutes.required=true;integrationMinutes.value='20';
 integrationLabel.append(integrationMinutes);
 integrationMode.onchange=integrationMinutes.oninput=paint;
 const normalSky=el('div',undefined,'wb-actions');
 normalSky.append(exposureLabelSky,goalLabel,integrationLabel,skyStackButton);
 normalSky.setAttribute('aria-label','Qualified single-target imaging');
 const qualificationNote=el('p','Stay with the telescope. The qualification stack lasts up to three minutes.','small');
 const stackImage=el('img'),stackCaption=el('p',undefined,'small');
 stackImage.className='scientific-media';
 stackImage.alt='Live stack preview from the telescope';stackImage.hidden=true;
 const stages=el('div',undefined,'wb-actions');
 stages.append(skyFocusButton,skySubButton,qualifyStackButton,verifySkyButton);
 skyFollow.append(el('h3','Single-target imaging'),skyFollowHint,stages,qualificationNote,normalSky,stackImage,stackCaption);
 const skyActions=el('div',undefined,'wb-actions'),skyDetails=el('details');
 skyActions.append(startSkyButton,stopSkyButton);skyDetails.append(el('summary','Technical diagnostics'),skyDiagnostics);
 skyPanel.dataset.astronomicalImaging='';
 const indoorSkyNote=el('p','Indoor check · verifies the 10 s setting and opens a brief view without a target. If tracking starts, the check stops the view and turns tracking off. Tracked sky capture is awaiting qualification.','small');
 const skyLinks=el('div',undefined,'wb-actions');
 skyLinks.append(link('Open Observe','/observe'),link('Plan a night','/planner#plan'));
 skyPanel.append(el('summary','Astronomical Imaging'),skyLinks,levelPanel,
  el('p','Check the telescope clock, selected site and space for onboard images before first light. Confirm level, orientation and a clear target outdoors.','small'),
  checkSkySetup,setupReport,setupReadings,
  el('p','With Save accepted stack frames enabled, look for the target’s _sub folder under MyWorks on the telescope. Copy originals after imaging by USB or from the telescope’s Station Mode file share (look for EMMC Images).','small'),
  indoorSkyNote,skyFollow,skyActions,skyStatus,skyDetails);
 const autoFocus=button('Auto Focus',startFocus);
 const capturePhoto=button('Capture Photo',takePhoto);
 const cancelPhoto=button('Cancel Photo',cancelPendingPhoto);
 exposure.onchange=()=>{exposureSeconds=Number(exposure.value);};
 stillControls.append(exposureLabel,capturePhoto);
 const stopMount=button('Stop Motion',()=>moveMount('stop_jog'));
 const steerPanel=el('section',undefined,'operational-steering'),steerPad=el('div',undefined,'operational-steering-pad');
 const steeringStatus=el('p','','small');
 steeringStatus.setAttribute('role','status');
 const precisionButtons=[['N','Up','↑'],['E','Right','→'],['S','Down','↓'],['W','Left','←']].map(([point,side,arrow])=>{
  const step=button(arrow,()=>moveMount('jog',side.toLowerCase()));
  step.dataset.direction=point;
  step.setAttribute('aria-label','Move '+side);
  step.title='Precision step '+side.toLowerCase();
  steerPad.append(step);
  return step;
 });
 const stick=circularControl(steerPad,{live:true});
 steerPad.addEventListener('openseestar:joystick-intent',steerJoystick);
 steerPanel.append(steerPad,steeringStatus);
 const connection=button('Connect Telescope',connectOrDisconnect),chooseTelescope=link('Choose Telescope','/?classic=1#equipment');
 const position=el('p','','small operational-position');
 const armHost=el('div'),filterHost=el('div'),armAnchor=el('div',undefined,'remote-controls'),filterAnchor=el('div',undefined,'remote-controls');
 armHost.append(armAnchor);filterHost.append(filterAnchor);
 const armControls=nativeArmControl({host:armHost,api,profile,simulation:()=>profile()?.source!=='alpaca',accept,operational:true,prepare:prepareHardware,technicalHost:details});
 const filterControls=nativeFilterControl({host:filterHost,api,context:()=>({profile:profile(),simulation:profile()?.source!=='alpaca',fresh:Date.now()-snapshotAt<15000,operation:tel?.observatory_operation||tel?.live_operation}),accept,operational:true,prepare:prepareHardware,technicalHost:details,beginHandoff(){
  const resume=liveId&&!skySession?{id:currentProfile,camera:liveCamera}:null;
  filterHandoff=true;paint();
  return async verified=>{
   filterHandoff=false;paint();
   if(!verified||!resume||document.hidden||profile()?.id!==resume.id||liveId)return;
   choose.value=String(resume.camera);
   await refresh();
   paint();await startLive();
  };
 }});
 const independentControls=el('section',undefined,'remote-native');
 independentControls.hidden=true;
 independentControls.setAttribute('aria-label','Independent telescope controls');
 const independentStatus=el('p','','small');
 independentStatus.setAttribute('role','status');
 let independentPending=false, independentStopPending=false, independentArmRequest='', independentError='';
 async function independentAction(action,extra={}){
  const id=profile()?.id;
  if(!id||independentPending)return;
  independentPending=true;
  independentArmRequest=action==='session_open_arm'?'Checking the folded arm':action==='session_close_arm'?'Checking mount before stow':'';
  independentError='';paint();
  try{
   if(tel?.observe_control?.profile_id!==id){
    await api('/api/observe/v1',{action:'connect',source:'alpaca',profile_id:id});
    await refresh();
    await waitFor(()=>tel?.observe_control?.profile_id===id&&!tel.observe_control.busy,
     'The independent connection is still being checked. Open Observe to check its state.');
   }
   if(profile()?.id!==id)throw new Error('The selected telescope changed.');
   accept(await api('/api/telescopes/v1',{action,id,...extra}));
  }catch(error){independentError=error.message;}
  finally{independentPending=false;independentArmRequest='';paint();}
 }
 const openIndependent=button('Open Arm',()=>independentAction('session_open_arm',{attended:true}));
 const closeIndependent=button('Close Arm',()=>independentAction('session_close_arm',{attended:true}));
 const stopIndependent=button('Stop Arm',async()=>{
  const id=profile()?.id;
  if(!id||independentStopPending||!tel?.observe_control?.arm_moving||tel.observe_control.profile_id!==id)return;
  independentStopPending=true;independentError='';paint();
  try{accept(await api('/api/telescopes/v1',{action:'session_stop_arm',id}));}
  catch(error){independentError=error.message;}
  finally{independentStopPending=false;paint();}
 });
 const readAccessory=(kind,selection=null)=>independentAction('session_accessory',{kind,selection});
 const readFocus=button('Read focus position',()=>readAccessory('focuser'));
 const focusMinus=button('Focus −10',()=>readAccessory('focuser',-10));
 const focusPlus=button('Focus +10',()=>readAccessory('focuser',10));
 const readFilter=button('Read current filter',()=>readAccessory('filterwheel'));
 const filterChoices=el('select');
 filterChoices.setAttribute('aria-label','Telephoto filter');
 const applyFilter=button('Apply filter',()=>readAccessory('filterwheel',filterChoices.value));
 const accessoryActions=el('div',undefined,'remote-actions');
 accessoryActions.append(readFocus,focusMinus,focusPlus,readFilter,filterChoices,applyFilter);
 accessoryActions.id='independent-camera-controls';
 const directionPad=el('section',undefined,'operational-steering');
 directionPad.setAttribute('aria-label','Directional movement');
 const joystickPad=el('div',undefined,'operational-steering-pad');
 const independentStick=circularControl(joystickPad,{live:true});
 const joystickPosition=el('p','','small');
 const directionNote=el('p','Hold the joystick to steer. Release to stop.','small');
 const steeringAvailability=el('p','','small');
 const directionStop=button('Stop Motion',async()=>{
  const owner=tel?.observe_control;
  if(gesture){independentStick.reset();return;}
  if(!owner?.directional_moving||owner.profile_id!==profile()?.id)return;
  try{accept(await api('/api/telescopes/v1',{action:'session_stop_nudge',id:owner.profile_id}));}
  catch(error){independentError=error.message;paint();}
 });
 let gesture=null, joystickInput=null, joystickTimer=null;
 const sendDirection=(action,session,extra={})=>api('/api/telescopes/v1',{
  action:'session_steering_'+action,id:session.profile,gesture:session.id,...extra
 });
 function endDirection(){
  const session=gesture;
  if(!session)return;
  gesture=null;
  clearInterval(joystickTimer);
  joystickTimer=null;
  if(session.started)sendDirection('stop',session).catch(()=>{});
 }
 async function updateDirection(){
  const session=gesture;
  if(!session?.started||session.pending)return;
  session.pending=true;
  try{
   const receipt=await sendDirection('update',session,{sequence:session.sequence++,x:joystickInput.x,y:joystickInput.y});
   if(gesture!==session)return;
   if(!receipt.active){independentStick.reset();return;}
   const pose=receipt.position;
   if(pose)joystickPosition.textContent='Alt '+pose.altitude.toFixed(2)+'° · Az '+pose.azimuth.toFixed(2)+'°';
  }catch(error){
   if(gesture===session){independentError=error.message;independentStick.reset();paint();}
  }finally{session.pending=false;}
 }
 joystickPad.addEventListener('openseestar:joystick-intent',async({detail})=>{
  joystickInput=detail;
  if(!detail.engaged){endDirection();return;}
  if(gesture||!detail.strength)return;
  independentError='';
  const session={profile:profile()?.id,id:crypto.randomUUID().replaceAll('-',''),sequence:0,started:false,pending:false};
  if(!session.profile)return;
  gesture=session;
  try{
   const receipt=await sendDirection('start',session);
   if(!receipt.active)throw new Error('Steering has stopped. Release the joystick before trying again.');
   if(gesture!==session){await sendDirection('stop',session);return;}
   session.started=true;
   await updateDirection();
   if(gesture===session)joystickTimer=setInterval(updateDirection,140);
  }catch(error){
   if(gesture===session){independentError=error.message;independentStick.reset();paint();}
  }
 });
 const checkStop=button('Check mount position',async()=>{
  const id=profile()?.id;
  if(!id||independentPending)return;
  independentPending=true;
  independentError='';paint();
  try{accept(await api('/api/telescopes/v1',{action:'session_check_stop',id}));}
  catch(error){independentError=error.message;}
  finally{independentPending=false;paint();}
 });
 directionPad.append(joystickPad,directionStop,directionNote,steeringAvailability,joystickPosition);
 const armActions=el('div',undefined,'remote-actions');
 armActions.append(openIndependent,closeIndependent,stopIndependent,checkStop);
 const armNote=el('p','Use Open Arm in upright Alt/Az, away from direct sunlight. Keep the arm’s path clear while opening or closing.','small');
 const eqMotionNote=el('p','In EQ mode, use the Seestar app to deploy the arm and complete polar alignment before connecting here.','small');
 independentControls.append(armActions,armNote,eqMotionNote,accessoryActions,independentStatus);
 let filterOptions='';
 function paintIndependentControls(p,blocked){
  const enabled=p?.source==='alpaca'&&p.model_key==='s30-pro'&&!p.native_arm?.enabled;
  independentControls.hidden=!enabled;
  armHost.hidden=filterHost.hidden=enabled;
  optics.hidden=enabled;
  directionPad.hidden=!enabled;
  if(!enabled){independentStick.setEnabled(false);return;}
  const owner=tel?.observe_control;
  const here=owner?.profile_id===p.id&&owner.source==='alpaca';
  const unavailable=blocked||independentPending||owner?.busy||Boolean(owner&&!here)||p.observatory?.control_state==='attention';
  const pose=owner?.encoder;
  const altAz=pose?.alignmentmode===0,eq=[1,2].includes(pose?.alignmentmode);
  directionPad.hidden=Boolean(pose&&!altAz);
  steeringAvailability.textContent=p.native_arm?.status_refresh?.credential_configured
   ?'Timed steering checks your native authorization before moving.'
   :'Standard steering uses limited speeds. Timed steering and native power readings require a compatible telescope authorization.';
  const holding=gesture?.profile===p.id;
  independentStick.setEnabled(Boolean(here&&altAz&&pose.athome===false&&pose.tracking===false&&
   (holding?(!owner.busy||owner.directional_moving):(!unavailable&&owner.controls_ready))));
  directionStop.disabled=!holding&&!(here&&owner.directional_moving);
  if(!holding&&pose&&Number.isFinite(pose.altitude)&&Number.isFinite(pose.azimuth)){
   joystickPosition.textContent='Alt '+pose.altitude.toFixed(2)+'° · Az '+pose.azimuth.toFixed(2)+'°';
  }
  checkStop.hidden=tel?.motion_stop_check!==p.id;
  checkStop.disabled=independentPending;
  openIndependent.hidden=closeIndependent.hidden=Boolean(pose&&!altAz);
  armNote.hidden=Boolean(pose&&!altAz);
  eqMotionNote.hidden=!eq;
  const focuser=here&&owner.focuser;
  const filter=here&&owner.filterwheel;
  const signature=JSON.stringify(filter||null);
  if(signature!==filterOptions){
   filterOptions=signature;
   filterChoices.replaceChildren(...(filter?.names||[]).map(name=>{const option=el('option',name);option.value=name;return option;}));
   if(filter)filterChoices.value=filter.name;
  }
  openIndependent.disabled=unavailable||Boolean(here&&owner.encoder&&
   (owner.encoder.alignmentmode!==0||owner.encoder.athome===false));
  stopIndependent.hidden=!(here&&owner.arm_moving);
  stopIndependent.disabled=independentStopPending;
  closeIndependent.disabled=readFocus.disabled=readFilter.disabled=unavailable;
  focusMinus.disabled=focusPlus.disabled=unavailable||!focuser;
  filterChoices.hidden=applyFilter.hidden=!filter;
  filterChoices.disabled=applyFilter.disabled=unavailable;
  independentStatus.textContent=independentError||(independentStopPending?'Stopping arm':independentArmRequest)||(here?owner.error:null)||
   (unavailable?(p.observatory?.control_state==='attention'?(tel?.motion_stop_check===p.id?
     'Check the mount position to restore controls after the interrupted movement.':
     'If another observatory is connected, disconnect it there first. Then choose Check telescope state.'):here&&owner.status||'Telescope operation in progress.'):
    [here&&owner.arm_evidence,here&&owner.stow_evidence&&'Last arm close: '+owner.stow_evidence,focuser&&'Focus position '+focuser.position,filter&&'Filter '+filter.name].filter(Boolean).join(' · '));
 }
 const checkRecovery=button('Check telescope state',recoverTelescope);
 const viewportOpen=button('Open Arm',()=>armHost.querySelector('[data-native-arm] [data-open-arm]')?.click());
 const viewportAction=el('div',undefined,'operational-start');
 viewportAction.append(el('span','The arm is closed.'),viewportOpen);
 const startOptions=el('div',undefined,'operational-start');
 startOptions.append(startWide,startTele);
 const independentView=el('div',undefined,'operational-start');
 independentView.hidden=true;
 independentView.append(el('span','Use Observe to capture an image with this connection.'),link('Open Observe','/observe'));
 const viewControls=controls;
 mountControls.classList.add('operational-motion');mountControls.append(stopMount,stepSize);
 stopMount.classList.add('operational-stop');
 choose.onchange=async()=>{
  const camera=Number(choose.value),previous=liveId;
  if(!previous){status.textContent=`${cameraLabel(camera)} selected.`;paint();return;}
  handoff=true;switchingCamera=camera;paint();
  try{
   await stopLive();
   await waitFor(()=>!liveId,'Still checking the previous camera.');
   if(!terminal?.idle_verified&&terminal?.phase==='uncertain'){
    status.textContent=`Checking telescope idle before starting ${cameraLabel(camera)}…`;
    // The existing read-only recovery runs from the shared state. Wait on
    // the previous session's verified result, never on a cached UI flag.
    for(let attempt=0;attempt<40&&!terminal?.idle_verified;attempt++){
     const state=await (await liveRequest({action:'status',session:previous})).json();
     if(state.idle_verified){terminal=state;await refresh();break;}
     if(state.recovery_error)throw new Error('Idle could not be verified. Check telescope state.');
     await new Promise(resolve=>setTimeout(resolve,400));
    }
   }
   if(!terminal?.idle_verified)throw new Error('Unable to verify idle. Check the telescope state.');
   choose.value=String(camera);
   await startLive(false,true);
  }catch(error){
   status.textContent=error.message;choose.value=String(liveCamera);return;
  }finally{handoff=false;switchingCamera=null;paint();}
 };
 controls.append(choose,stopLiveButton);
 details.append(modeStatus,refreshFrame,startScenery,link('Equipment details','/?classic=1#equipment'));
 panel.dataset.liveControls='';panel.className='operational-remote';
 const top=el('div',undefined,'operational-top');top.append(connection,chooseTelescope,position,connectionStatus,checkRecovery);
 const grid=el('div',undefined,'operational-grid'),visual=el('div',undefined,'operational-visual'),actions=el('div',undefined,'operational-actions');
 const viewport=el('div',undefined,'operational-viewport'),emptyView=el('div',undefined,'operational-empty');
 emptyView.append(startOptions,viewportAction,independentView);
 viewport.append(image,emptyView);
 visual.append(status,viewport);
 const optics=el('details');optics.append(el('summary','Telephoto filter'),filterHost);
 actions.append(el('h3','Motion'),directionPad,mountControls,steerPanel,mountStatus,controls,autoFocus,focusStatus,stillControls,cancelPhoto,photoStatus,optics);
 grid.append(visual,actions);
 panel.append(top,armHost,independentControls,grid,photoReview,details,skyPanel);
 if(!document.body.classList.contains('standalone-remote'))details.before(link('Open full Remote Control','/?view=remote&standalone=1'));
 root.append(panel);paint();
 liveViewPaints.add(paint);
 document.addEventListener('visibilitychange',()=>{
  if(document.hidden)detachViewer();else paint();
 });
 window.addEventListener('pagehide',()=>{
  viewerSuspended=true;detachViewer();request?.abort();
  if(photoUrl){URL.revokeObjectURL(photoUrl);photoUrl=null;photoReview.hidden=true;}
 });
 window.addEventListener('pageshow',event=>{
  if(event.persisted){viewerSuspended=false;paint();}
 });
 return paint;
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
function weatherControls(root){
 const tools=el('div',undefined,'wb-actions'),consent=el('input');consent.type='checkbox';consent.dataset.workbenchWeatherConsent='';consent.checked=weatherPrefs.enabled;consent.onchange=()=>{weatherPrefs.enabled=consent.checked;try{localStorage.setItem('openseestar.environment',JSON.stringify(weatherPrefs));}catch{report('Weather consent could not be saved.');}if(consent.checked)loadWeather();else{weatherDue=0;callbacks.setWeather(weatherModel({state:'unavailable',values:{},source:'Weather disabled'}));}};const label=el('label');label.append(consent,document.createTextNode(' Share this configured site with Open-Meteo'));const refreshButton=button('Load / refresh weather',()=>{if(consent.checked)loadWeather();else report('Confirm optional site sharing first.');});
 tools.append(label,refreshButton,link('Site & weather settings','/?classic=1#equipment'));const details=el('details');details.append(el('summary','Weather source & site sharing'),tools);root.after(details);root.parentElement.classList.add('wb-weather-body');
}
async function loadWeather(){
 if(weatherPending||!config||!weatherPrefs.enabled)return;
 const site=config.sites?.find(s=>s.id===config.active_site_id);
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
  if(!weatherPrefs.enabled)return;
  callbacks.setWeather(model);
  weatherDue=Date.now()+(model.providerUnavailable||!['available','stale'].includes(model.state)?120000:1200000);
 }catch{
  if(!weatherPrefs.enabled)return;
  callbacks.setWeather(weatherModel({state:'unavailable',values:{},source:'Forecast request failed'},{site:site.name,zone:site.timezone}));
  weatherDue=Date.now()+120000;
 }finally{weatherPending=false;}
}
async function refresh(){
 if(refreshing||document.hidden||sessionExpired())return;refreshing=true;
 try{
  const watchRecorded=document.querySelector('[data-recorded-stack]');
  const [deviceState,observe]=await Promise.all([
   api('/api/telescopes/v1'),watchRecorded?api('/api/observe/v1').catch(()=>null):null,
  ]);
  accept(deviceState);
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
  for(const paint of paints.values())paint();
 }catch(e){

  snapshotAt=0;window.OpenSeestarWorkbenchStatus={title:'Backend state unavailable',detail:'No command replayed · refresh or sign in again'};report(e.message);callbacks?.refreshHeader();}
 finally{refreshing=false;}
}
export function mount(context){
 callbacks=context;
 for(const host of document.querySelectorAll('[data-kind]')){const id=host.dataset.kind,type=id.startsWith('preview-')?'preview':id;
  if(id==='pulse')continue;
  if(id==='weather'){if(!host.parentElement.querySelector('.wb-actions'))weatherControls(host);continue;}
  if(contents.has(id)){host.replaceChildren(contents.get(id));continue;}
  const root=el('div',undefined,'wb-content');contents.set(id,root);host.replaceChildren(root);
  if(id==='remote')liveView(root);
  if(['telescope','equipment'].includes(id))telescope(root,id);if(id==='targets')discovery(root);if(id==='catalogue')catalogue(root);if(type==='preview')preview(root,id);if(id==='plan')paintPlan();if(id==='notes')paintNotes();
 }
 if(initialized)return;initialized=true;navigation();
 const requested=new URLSearchParams(location.search).get('view');
 if(['live','stargazing','remote'].includes(requested)){
  const view=document.querySelector('[data-live-controls]');
  if(view){if(requested==='stargazing')view.querySelector('[data-astronomical-imaging]').open=true;
   view.scrollIntoView({block:'nearest'});
  }else report('Add Remote Control from the Workbench rail.');
 }
 (async()=>{try{const settings=await api('/api/settings/v1');config=settings.config;csrf=settings.csrf_token;document.getElementById('wb-first-run').hidden=!!config?.completed||sessionStorage.getItem('asterielle.first-run-dismissed')==='1';if(!config?.completed)report('Welcome · connect a telescope or try the simulator above.');manifest=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));store=createStore(localStorage,manifest);paintPlan();paintNotes();}catch(e){report(e.message);}await refresh();installPlannerPresence(config,csrf,{cachedSnapshot:()=>tel});if(weatherPrefs.enabled)loadWeather();})();
 // Backend snapshot only; never a telescope transport, connection or inspector.
 const timer=setInterval(()=>{if(!document.hidden){refresh();if(weatherPrefs.enabled&&Date.now()>=weatherDue)loadWeather();}},2000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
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
  if(e.key===STORAGE_KEY&&manifest){store=createStore(localStorage,manifest);paintPlan();if(!contents.get('notes')?.contains(document.activeElement))paintNotes();else report('Planner changed in another tab. Your note draft is retained; save checks for conflicting edits.');}});
}
