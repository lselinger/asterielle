// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {installPlannerPresence} from '/session-presence.js';
import {cameraLabel,telescopeStatus} from '/observatory-preferences.js';
import {guideState} from '/observatory-preferences.js';
import {formatDuration} from '/planner-model.js';
import {loadPlanContext,windowSummary} from '/planner-model.js';
import {rememberMode} from '/observatory-preferences.js';
import {imageGallery,savedPreviewBlob} from '/image-library.js';
import {captureObservationDome} from '/planner-horizon.js';
import {installFirstLight} from '/first-light-experience.js';
import {installTaskWorkspace} from '/task-workspace.js';
import {remoteControl} from '/remote-control.js';
import {preferredMode} from '/observatory-preferences.js';
import {installScientificDisplay} from '/scientific-display.js';
import {newBrowserId} from '/browser-id.js';
import {downloadCaptureFile as downloadCapture,captureStatus,withSavedImageRead} from '/existing-preview.js';
import {STORAGE_KEY,migrateState,validateLibraryManifest} from '/planner-model.js';
import {sampleAge} from '/sample-age.js';
import {imagingSessions} from '/imaging-sessions.js';
installTaskWorkspace();
installFirstLight();
const $=id=>document.getElementById(id),node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
const put=(id,text)=>{if($(id).textContent!==text)$(id).textContent=text;};
let snapshot=null,profiles=[],csrf=null,pending=false,startUncertain=false,sessionFresh=false,sessionGeneration=0,reviewed=null,reviewGeneration=0,searchGeneration=0,chosenTarget=null,sessionPaint='',history=[],openGeneration=0,profileSignature='',cameraSignature='',refreshing=false,equipmentRefreshing=false;
let pointingMotion=null,pointingLoading=false,pointingPending=false;
const pointingLocked=()=>pointingMotion?.kind==='pointing'&&!['idle','complete','preflight_failed','reconciled','pointing_prepared'].includes(pointingMotion.phase);
const pointing={paint(){
 if(pointingLoading||!pointingMotion?.pointing_enabled)return;pointingLoading=true;
 import('/pointing-control.js').then(({pointingControl})=>{
  const controls=pointingControl({api,onPending:value=>{pointingPending=value;updateButtons();},context:()=>({motion:pointingMotion,profile:profile(),target:chosenTarget,simulation:simulation(),fresh:hardwareFresh,operation:hardwareOperation}),accept:data=>{hardwareLiveView=data.live_view;profiles=data.devices.filter(p=>p.source==='alpaca');pointingMotion=data.motion;hardwareOperation=data.observatory_operation||data.live_operation;hardwareFresh=true;paintState();}});
  pointing.paint=controls.paint;controls.paint();
 }).catch(()=>error('Attended pointing controls could not load. No command was sent.','refresh'));
}};
let hardwareLiveView=null,hardwareOperation=null,hardwareFresh=false,captureUncertain=false,hardwareHistory='',draftContext=null,errorKind='',surveySnapshot=null,surveyLoading=false,surveyCount=0;
const survey={paint(){
 if(surveyLoading||!surveySnapshot||surveySnapshot.manual_control){document.getElementById('survey-controls').hidden=!!surveySnapshot?.manual_control;return;}surveyLoading=true;
 import('/survey.js').then(({surveyControl})=>{
  const controls=surveyControl({api,profile:()=>profile(),state:()=>surveySnapshot,accept:data=>{hardwareLiveView=data.live_view;profiles=data.devices.filter(p=>p.source==='alpaca');pointingMotion=data.motion;surveySnapshot=data.survey;hardwareOperation=data.observatory_operation||data.live_operation;hardwareFresh=true;paintState();}});
  survey.paint=controls.paint;controls.paint();
 }).catch(()=>{put('observation-status','Survey controls could not load; saved photographs remain available. No command was sent.');});
}};
let guideOrigin=null;
const cameraDrafts=new Map();
try{const raw=sessionStorage.getItem('openseestar.capture-drafts.v1');const saved=raw?.length<=65536?JSON.parse(raw):null;if(saved?.version===1&&Array.isArray(saved.entries)&&saved.entries.length<=30)for(const [key,value]of saved.entries)if(typeof key==='string'&&value&&typeof value==='object')cameraDrafts.set(key,value);}catch{}

let snapshotReceivedAt=0;
const requestedSource=new URLSearchParams(location.search).get('source');
$('imaging-source').value=['simulation','hardware'].includes(requestedSource)?requestedSource:preferredMode()==='simulator'?'simulation':'hardware';
const remote=remoteControl({api,context:()=>({snapshot,profile:profile(),simulation:simulation(),fresh:sessionFresh&&Date.now()-snapshotReceivedAt<10000,hardwareFresh,manual:surveySnapshot,pointingArmed:!!pointingMotion?.pointing_enabled}),acceptHardware:data=>{hardwareLiveView=data.live_view;profiles=data.devices.filter(p=>p.source==='alpaca');pointingMotion=data.motion;surveySnapshot=data.survey;hardwareOperation=data.observatory_operation||data.live_operation;hardwareFresh=true;paintState();},accept:data=>{snapshot=data;snapshotReceivedAt=Date.now();sessionFresh=true;paintState();}});
let nativeFilterLoading=false;
const nativeFilter={paint(){
 if(nativeFilterLoading||!profiles.some(p=>p.native_filter))return;
 nativeFilterLoading=true;
 import('/native-filter.js').then(({nativeFilterControl})=>{
  const controls=nativeFilterControl({api,context:()=>({profile:profile(),simulation:simulation(),fresh:hardwareFresh,operation:hardwareOperation}),accept:data=>{hardwareLiveView=data.live_view;profiles=data.devices.filter(p=>p.source==='alpaca');hardwareOperation=data.live_operation;hardwareFresh=true;paintState();}});
  nativeFilter.paint=controls.paint;controls.paint();
 }).catch(()=>error('Filter controls need the updated backend at the next coordinated restart. No command was sent.','refresh'));
}};
let nativeArmLoading=false;
const nativeArm={paint(){
 if(nativeArmLoading||!profiles.some(p=>p.native_arm))return;
 nativeArmLoading=true;
 import('/native-arm.js').then(({nativeArmControl})=>{
  const control=nativeArmControl({api,profile:()=>profile(),simulation:()=>simulation(),accept:data=>{hardwareLiveView=data.live_view;profiles=data.devices.filter(p=>p.source==='alpaca');hardwareFresh=true;paintState();}});
  nativeArm.paint=control.paint;control.paint();
 }).catch(()=>{error('Native arm controls could not load. Other workspaces remain available; no command was sent.','refresh');});
}};
const active=s=>s&&['running','pause_pending','paused','stopping'].includes(s.state);
const simulation=()=>$('imaging-source').value==='simulation';
const profile=()=>profiles.find(p=>p.id===$('imaging-profile').value);
const devices=()=>simulation()?snapshot?.capabilities.devices||[]:profile()?.hardware_capabilities.devices.filter(d=>d.device_type==='camera'&&[0,1].includes(d.number))||[];
const device=()=>devices().find(d=>d.number===Number($('imaging-camera').value));
const prop=name=>device()?.properties[name];
const good=p=>p?.state==='supported';
const acquisition=()=>profile()?.preview?.acquisition;
function singleExposureDuration(){
 const {exposuremin:minimum,exposuremax:maximum,exposureresolution:resolution}=device()?.properties||{};
 if(![minimum,maximum,resolution].every(good))return null;
 const limit=Math.min(maximum.value,acquisition()?.max_duration_seconds);
 if(!Number.isFinite(limit)||!Number.isFinite(minimum.value)||minimum.value<=0||minimum.value>limit)return null;
 const current=Number($('imaging-duration').value);
 const valid=value=>{
  if(!Number.isFinite(value)||value<minimum.value||value>limit)return false;
  const ticks=resolution.value?value/resolution.value:0;
  return Math.abs(ticks-Math.round(ticks))<1e-8;
 };
 const choices=[minimum.value,...(device()?.exposure_presets_seconds||[])]
  .filter(valid);
 if(valid(current))return current;
 return choices.length?Math.max(...choices):null;
}
const contextKey=()=>JSON.stringify([simulation()?'simulation':'hardware',simulation()?null:$('imaging-profile').value,$('imaging-camera').value]);
const draftFields=['imaging-duration','imaging-gain-kind','imaging-gain','imaging-pattern','imaging-count','imaging-run-kind'];
function rememberDraft(){if(draftContext){cameraDrafts.set(draftContext,Object.fromEntries(draftFields.map(id=>[id,$(id).value])));try{sessionStorage.setItem('openseestar.capture-drafts.v1',JSON.stringify({version:1,entries:[...cameraDrafts].slice(-30)}));}catch{}}}
function restoreDraft(){
 const key=contextKey();if(key===draftContext)return;
 const saved=cameraDrafts.get(key);for(const id of draftFields)$(id).value=saved?.[id]??({'imaging-duration':'','imaging-gain-kind':'unchanged','imaging-gain':'','imaging-pattern':'single','imaging-count':'3','imaging-run-kind':'camera_only'}[id]);
 draftContext=key;
}
function captureSelection(){
 const d=device(),p=d?.properties||{},plan=selection(),result={camera:plan.camera,duration_seconds:plan.duration_seconds,gain:plan.gain,offset:null,readout_mode:null};
 for(const [field,member] of Object.entries({bin_x:'binx',bin_y:'biny',start_x:'startx',start_y:'starty',num_x:'numx',num_y:'numy'}))result[field]=good(p[member])?p[member].value:null;
 return result;
}
function requestedDuration(){
 if($('imaging-mode').value!=='deep_sky'||!$('imaging-use-duration').checked)return null;
 const minutes=Number($('imaging-total-minutes').value);return Number.isFinite(minutes)&&minutes>0&&minutes<=1440?minutes*60:null;
}
function paintIntent(apply=false){
 const deep=$('imaging-mode').value==='deep_sky';$('imaging-duration-intent').hidden=!deep;
 const requested=requestedDuration(),exposure=['exposuremin','exposuremax','exposureresolution'].every(key=>good(prop(key)))?Number($('imaging-duration').value):null,count=requested!==null&&exposure>0?Math.floor((requested+1e-9)/exposure):null;
 if(apply&&deep&&$('imaging-use-duration').checked){$('imaging-pattern').value=count===1?'single':'repeated';$('imaging-count').value=String(count??0);}
 $('imaging-count').max=deep&&$('imaging-use-duration').checked?'8640':'20';
 $('imaging-count').disabled=pending||$('imaging-pattern').value==='single';
 const integration=count!==null?count*exposure:null;
 put('imaging-intent-estimate',requested!==null&&count!==null?`${formatDuration(requested)} target integration requested · ${count} whole exposures × ${exposure} s = ${formatDuration(integration)} exposure-only integration. Overhead extra.`:(requested===null&&!$('imaging-use-duration').checked?`Manual count: ${selection().count} × ${Number($('imaging-duration').value)||'unavailable'} s; target integration goal remains ${formatDuration(Number($('imaging-total-minutes').value)*60)}. Requested duration is not applied.`:'Exposure count awaits a current camera exposure setting. Your target and requested time can still be saved to a plan.'));
 put('imaging-intent-limit',count!==null&&(count<1||count>20)?'Planning intent can be reviewed; current local rehearsals support 1–20 frames. Shorten the duration for a rehearsal. Hardware sequences remain disabled.':$('imaging-use-duration').checked?'This estimate configures a bounded rehearsal or dry-run plan, never hardware permission.':'Manual exposure count is active; requested duration is not applied.');
 return !deep||!$('imaging-use-duration').checked||count!==null&&count>=1&&count<=8640;
}
const selection=()=>({camera:Number($('imaging-camera').value),duration_seconds:$('imaging-duration').value===''?null:Number($('imaging-duration').value),gain:$('imaging-gain-kind').value==='unchanged'?null:$('imaging-gain').value===''?null:Number($('imaging-gain').value),count:$('imaging-pattern').value==='single'?1:Number($('imaging-count').value),mode:$('imaging-mode').value,target_id:$('imaging-mode').value==='deep_sky'?chosenTarget?.id||null:null,...(requestedDuration()!==null?{requested_duration_seconds:requestedDuration()}:{} )});
const signature=()=>JSON.stringify([simulation(),$('imaging-profile').value,selection(),$('imaging-run-kind').value,device()?.connection_generation,device()?.owned,device()?.driver_version,Object.entries(device()?.properties||{}).map(([k,p])=>[k,p.state,p.value,p.received_at])]);
function error(message='',kind='action'){errorKind=kind;$('imaging-error').hidden=!message;put('imaging-error',message);}
async function api(path,body){
 const options={cache:'no-store',signal:AbortSignal.timeout(10000)};
 if(body){if(!csrf){const response=await api('/api/settings/v1');csrf=response.csrf_token;}options.method='POST';options.headers={'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf};options.body=JSON.stringify(body);}
 const response=await fetch(path,options);
 if(response.status===401){location.href='/access?return=%2Fimaging';throw new Error('Sign in to continue.');}
 if(response.status===404)throw new Error('This workspace requires the updated backend at the next coordinated restart. The running telescope has not been changed.');
 const result=await response.json();if(!response.ok){const e=new Error(result.error||'The local request did not complete.');e.status=response.status;throw e;}return result;
}
function invalidate(message='Settings or readings changed. Review the plan again.'){
 reviewGeneration++;reviewed=null;put('imaging-review-result',message);put('imaging-pointing-result','');$('imaging-confirm-simulation').checked=false;updateButtons();
}
function expireReadings(){
 for(const profile of profiles)for(const d of profile.hardware_capabilities.devices){
  for(const [key,p] of Object.entries(d.properties)){
   const age=sampleAge(`${profile.id}/${d.device_type}:${d.number}/${key}`,p.received_at,p.age_seconds);
   if(p.state==='supported'&&age!==null&&age>=(p.fresh_for_seconds??(p.static?600:30))){p.state='stale';p.value=null;}
  }
  if(d.properties.connected?.state==='stale'){d.connected=false;d.connection_state='stale';for(const [key,p] of Object.entries(d.properties))if(p.state==='supported'&&!['connected','driverversion','interfaceversion','name','supportedactions'].includes(key)){p.state='stale';p.value=null;}}
  if(['exposuremin','exposuremax','exposureresolution'].some(k=>d.properties[k]?.state!=='supported'))d.exposure_presets_seconds=[];
 }
}
const publishGuide=guideState('capture',()=>({target:$('imaging-mode').value==='deep_sky'?chosenTarget:null,mode:$('imaging-mode').value,count:selection().count,durationApplied:$('imaging-use-duration').checked,origin:guideOrigin,minutes:Number($('imaging-total-minutes').value),exposure:Number($('imaging-duration').value)||null,source:simulation()?'simulation':'hardware',sourceName:simulation()?'Simulator · synthetic only':profile()?.name||'No telescope selected',camera:Number($('imaging-camera').value),limitsAvailable:['exposuremin','exposuremax','exposureresolution'].every(k=>good(prop(k))),review:{valid:!!reviewed?.valid&&reviewed.signature===signature(),available:!!reviewed&&reviewed.signature===signature()},reviewAvailable:!$('imaging-review').disabled}));
function updateButtons(){
 const s=snapshot?.session,allowed=simulation()&&reviewed?.valid&&reviewed.signature===signature()&&$('imaging-confirm-simulation').checked&&selection().count<=20;
 $('imaging-start').disabled=pending||!sessionFresh||startUncertain||!allowed||active(s);$('imaging-review').disabled=pending||!device()||!paintIntent();
 $('imaging-review-pointing').disabled=pending||simulation()||!chosenTarget||$('imaging-mode').value!=='deep_sky'||!profile();
 for(const id of ['imaging-pause','imaging-stop'])$(id).disabled=pending||!sessionFresh||!active(s)||s.state==='stopping';
 const a=acquisition(),d=device(),plan=selection(),armed=!simulation()&&a?.enabled&&a.camera===d?.number,changingGain=plan.gain!==null&&(!good(prop('gain'))||prop('gain').value!==plan.gain);
 const mount=profile()?.hardware_capabilities.devices.find(x=>x.device_type==='telescope'&&x.number===0),tracked=a?.mount_requirement==='connected_tracking_on';
 const mountReady=!tracked||mount?.owned&&mount.connected&&good(mount.properties.tracking)&&mount.properties.tracking.value===true&&good(mount.properties.slewing)&&mount.properties.slewing.value===false;
 const connect=$('imaging-connect-camera'),equipment=profile();
 connect.hidden=simulation()||!hardwareFresh||equipment?.model_key!=='s30-pro'||d?.number!==0||d.connection_state!=='disconnected'||!mount?.owned;
 connect.disabled=pending||pointingPending||pointingLocked()||captureUncertain||!!a?.running||hardwareOperation?.state==='running'||!!equipment?.observatory?.safety_stop||
  [equipment?.native_arm,equipment?.native_autofocus,equipment?.native_filter].some(control=>control?.busy||control?.unsafe);
 $('imaging-hardware-controls').hidden=!armed||!hardwareFresh;
 const prepare=$('imaging-prepare-single'),duration=armed?singleExposureDuration():null;
 prepare.hidden=duration===null||!(plan.count!==1||requestedDuration()!==null||plan.gain!==null||plan.duration_seconds!==duration);
 prepare.disabled=pending||!!a?.running||hardwareOperation?.state==='running';
 $('imaging-preserve-buffer').closest('label').hidden=a?.existing_buffer_preservation_supported!==true;
 $('imaging-preserve-buffer-hint').hidden=a?.existing_buffer_preservation_supported!==true;
 $('imaging-preserve-buffer').disabled=pending||!!a?.running||hardwareOperation?.state==='running';
 $('imaging-capture').disabled=pending||!hardwareFresh||captureUncertain||!armed||!d?.owned||!mountReady||!reviewed?.valid||reviewed.signature!==signature()||plan.count!==1||!Number.isFinite(plan.duration_seconds)||plan.duration_seconds<=0||plan.duration_seconds>a?.max_duration_seconds||changingGain||hardwareOperation?.state==='running'||a?.existing_buffer_review_required&&!$('imaging-preserve-buffer').checked;
 put('imaging-hardware-authorization',armed?`${cameraLabel(a.camera)} is armed for ${a.indoor_rehearsal?'an indoor rehearsal · '+a.attempts_remaining+' single-frame attempts remaining':'exactly one supervised exposure'}, up to ${a.max_duration_seconds} s. Gain, binning, ROI and readout remain unchanged. Each exposure requires a separate action; no automatic sequence.${a.indoor_rehearsal?' Celestial acquisition is NOT performed.':''}${tracked?' This gate requires an already tracking, stationary, backend-owned mount. It never enables tracking or sends GoTo.':''}`:'');
 const reason=!hardwareFresh?'Current backend state is unavailable.':captureUncertain?'The previous response was lost. Read current backend state before another attempt.':pending||hardwareOperation?.state==='running'?'Another backend operation is running.':a?.existing_buffer_review_required&&!$('imaging-preserve-buffer').checked?'The previous image is still in the camera. Select Preserve any existing camera image before taking this photograph.':!d?.owned?'This backend has no current camera ownership. Review the connection in Observatory.':plan.count!==1?'Choose Single exposure; live sequences are not enabled.':changingGain?'Choose Leave unchanged for gain; this supervised test does not change camera settings.':!Number.isFinite(plan.duration_seconds)||plan.duration_seconds<=0||plan.duration_seconds>a?.max_duration_seconds?`Choose a positive exposure up to the armed ${a?.max_duration_seconds} s limit.`:!reviewed?.valid||reviewed.signature!==signature()?'Review the current camera settings first.':'';
 put('imaging-capture-reason',tracked&&!mountReady?'Tracked First Light needs fresh connected, tracking-on, non-slewing readings and current mount ownership. No tracking command will be sent.':reason);$('imaging-capture-reason').hidden=!armed||!reason&&mountReady;
 $('imaging-inspect-camera').hidden=simulation();$('imaging-inspect-camera').disabled=pending||!d||hardwareOperation?.state==='running';
 $('imaging-cancel-wait').hidden=!a?.running;$('imaging-cancel-wait').disabled=pending;
 for(const id of ['imaging-source','imaging-profile','imaging-camera'])$(id).disabled=pending||pointingPending||pointingLocked()&&!simulation()||profiles.some(p=>p.native_filter?.busy||p.native_filter?.unsafe)||captureUncertain||!!a?.running;
 put('imaging-start',$('imaging-run-kind').value==='deep_sky'?'Start observing simulation':'Start simulation');publishGuide();
}
function paintCamera(){
 const d=device(),props=d?.properties||{},current=props.connected;
 const state=!hardwareFresh&&!simulation()?'Backend state unavailable':d?.connection_state==='connected'?'Connected':d?.connection_state==='disconnected'?'Disconnected':d?.connection_state==='stale'?'Connection reading stale':current?.state==='unsupported'?'Connection status unsupported':'Connection status unavailable';
 put('imaging-camera-state',d?simulation()?'Synthetic camera · no hardware connection':`${props.connected?.provenance==='simulated'?'Synthetic peer · ':''}${state} · ${d.owned?'owned by this backend':'no local capture ownership'}${good(props.camerastate)?' · '+['Idle','Waiting','Exposing','Reading','Downloading','Camera error'][props.camerastate.value]:''}`:'No camera interface advertised. Saved captures remain available.');
 const lo=props.exposuremin,hi=props.exposuremax,res=props.exposureresolution,validLimits=good(lo)&&good(hi)&&good(res);
 const duration=$('imaging-duration');duration.disabled=!validLimits||pending;
 // HTML step is based at min; Alpaca validation uses multiples of resolution.
 // Keep the actual minimum and let the shared validator check that grid.
 if(validLimits){duration.min=String(lo.value);duration.max=String(Math.min(30,hi.value));duration.step='any';}
 else{duration.removeAttribute('min');duration.removeAttribute('max');duration.step='any';}
 put('imaging-limits',validLimits?`${simulation()?'Synthetic':'Driver-reported'} range ${lo.value}–${hi.value} s; resolution ${res.value} s. Planning cap: 30 s. Live acquisition is separately gated.`:'Current exposure limits are unavailable, stale or unsupported. Read device state in Observatory when appropriate; this page does not read the telescope.');
 const presets=(d?.exposure_presets_seconds||[]).filter(v=>$('imaging-mode').value!=='deep_sky'||v>=10),key=JSON.stringify([simulation(),d?.number,presets]);
 if($('imaging-presets').dataset.key!==key){$('imaging-presets').dataset.key=key;$('imaging-presets').replaceChildren(...presets.map(value=>{const b=node('button',value<1?`${value*1000} ms`:`${value} s`);b.type='button';b.dataset.exposureSeconds=String(value);b.onclick=()=>{duration.value=String(value);paintIntent(true);invalidate();};return b;}));}
 $('imaging-presets').hidden=!validLimits||!presets.length;
 for(const b of $('imaging-presets').children)b.disabled=pending;
 const named=good(props.gains)&&props.gains.value.length>0,range=good(props.gainmin)&&good(props.gainmax);
 const gain=$('imaging-gain');gain.hidden=$('imaging-gain-kind').value==='unchanged';gain.disabled=pending||!(named||range);gain.required=!gain.hidden;
 $('imaging-gain-kind').querySelector('[value=value]').disabled=!(named||range);$('imaging-gain-kind').disabled=pending;
 if(named||range){gain.min=String(named?0:props.gainmin.value);gain.max=String(named?props.gains.value.length-1:props.gainmax.value);}
 else{gain.removeAttribute('min');gain.removeAttribute('max');}
 const list=$('imaging-gain-options');if(named){gain.setAttribute('list',list.id);list.replaceChildren(...props.gains.value.map((name,index)=>new Option(name,index)));}else{gain.removeAttribute('list');list.replaceChildren();}
 put('imaging-gain-note',`${good(props.gain)?'Current gain '+props.gain.value+'. ':''}${named?`${props.gains.value.length} driver choices; proposed values are indices.`:range?`Driver range ${props.gainmin.value}–${props.gainmax.value}.`:'Gain changes unavailable; leave the current setting unchanged.'}`);
 const mount=profile()?.hardware_capabilities.devices.find(d=>d.device_type==='telescope'&&d.number===0);
 $('imaging-mount').hidden=simulation();
 $('imaging-exposure-policy').hidden=simulation()||$('imaging-mode').value!=='deep_sky';
 const arm=profile()?.native_arm, mode=arm?.native_state?.equ_mode, age=Date.now()-Date.parse(arm?.observed_at);
 put('imaging-exposure-mount',Number.isFinite(age)&&age>=0&&age<30000&&typeof mode==='boolean'?
  (mode?'Telescope reports EQ mode.':'Telescope reports Alt/Az mode.'):'');

 $('imaging-mount-facts').replaceChildren(...[['Logical park state','atpark',v=>v?'Parked (driver)':'Not parked (driver)'],['Tracking','tracking',v=>v?'Tracking reported':'Not tracking'],['Mount activity','slewing',v=>v?'Moving reported':'Stationary reported'],['Async GoTo capability','canslewasync',v=>v?'Advertised · unqualified':'Unsupported'],['Driver frame','equatorialsystem',v=>['Unknown/custom','Topocentric of date','J2000 / ICRS','J2050','B1950'][v]]].flatMap(([label,key,format])=>{const p=mount?.properties[key];if(!p||p.state==='untested')return [];const row=node('div');row.append(node('dt',label),node('dd',good(p)?format(p.value):p.state));return [row];}));
 updateButtons();
}
function paintChoices(){
 const ps=JSON.stringify(profiles.map(p=>[p.id,p.name]));if(ps!==profileSignature){const old=$('imaging-profile').value;profileSignature=ps;$('imaging-profile').replaceChildren(...profiles.map(p=>new Option(p.name,p.id)));if(profiles.some(p=>p.id===old))$('imaging-profile').value=old;}
 if(!simulation()&&pointingLocked()&&profiles.some(p=>p.id===pointingMotion.profile_id))$('imaging-profile').value=pointingMotion.profile_id;
 const ds=devices(),cs=JSON.stringify([simulation(),$('imaging-profile').value,ds.map(d=>[d.number,d.role])]);
 if(cs!==cameraSignature){const old=$('imaging-camera').value;cameraSignature=cs;$('imaging-camera').replaceChildren(...ds.map(d=>new Option(`${['wide_angle','telephoto'].includes(d.role)?cameraLabel(d.number):'Unidentified camera'}`,d.number)));if(ds.some(d=>String(d.number)===old))$('imaging-camera').value=old;}
 restoreDraft();const d=device();if($('imaging-duration').value===''&&d?.exposure_presets_seconds?.length)$('imaging-duration').value=String(d.exposure_presets_seconds.find(v=>v>=($('imaging-mode').value==='deep_sky'?10:.05))??d.exposure_presets_seconds[0]);
 $('imaging-run-kind-label').hidden=!simulation()||$('imaging-mode').value!=='deep_sky';
 if($('imaging-mode').value!=='deep_sky')$('imaging-run-kind').value='camera_only';
 if($('imaging-gain').value===''&&good(d?.properties.gain))$('imaging-gain').value=String(d.properties.gain.value);
 $('imaging-count-label').hidden=$('imaging-pattern').value==='single';$('imaging-count').required=$('imaging-pattern').value==='repeated';
 put('imaging-pattern-note',$('imaging-pattern').value==='single'?'One original image. Combining needs at least two accepted frames in the session engine.':'Each exposure keeps its original and FITS export. Use Deep-sky imaging sessions for offline registration and stacking. Hardware sequences are disabled.');
 paintIntent(true);paintCamera();
}
function setTarget(target){
 chosenTarget=target;$('imaging-observatory-pointing').href='/?pointing='+encodeURIComponent(target.id);$('imaging-observatory-pointing').hidden=false;put('imaging-target-note',`${target.name} · RA ${target.ra_hours.toFixed(6)} h · Dec ${target.dec_degrees.toFixed(6)}° · ${target.frame}. No conversion or GoTo.`);$('imaging-target-results').replaceChildren();invalidate();document.dispatchEvent(new CustomEvent('openseestar:capture-target',{detail:target}));
}
function targetButtons(targets,id){$(id).replaceChildren(...targets.map(target=>{const b=node('button',`${target.name} · ${target.identifiers?.[0]||target.id}`);b.type='button';b.dataset.guideId='capture.choose-target';b.dataset.guideTarget=target.id;b.onclick=()=>setTarget(target);return b;}));}
async function search(){
 const generation=++searchGeneration,q=$('imaging-target-search').value.trim();if(!q){$('imaging-target-results').replaceChildren();return;}
 try{const data=await api('/api/catalogue/v1/search?q='+encodeURIComponent(q)+'&page_size=8');if(generation!==searchGeneration)return;targetButtons(data.targets,'imaging-target-results');if(!data.targets.length)put('imaging-target-results','No catalogue matches.');}catch(e){if(generation===searchGeneration)error(e.message);}
}
let searchTimer;
$('imaging-target-search').oninput=()=>{searchGeneration++;clearTimeout(searchTimer);searchTimer=setTimeout(search,250);};
$('imaging-planner-targets').onclick=async()=>{
 try{const manifest=validateLibraryManifest(await api('/api/catalogue/v1/manifest')),raw=localStorage.getItem(STORAGE_KEY),state=raw?migrateState(JSON.parse(raw),manifest):null,plan=state?.plans.find(p=>p.id===state.selected_plan_id),ids=[...new Set((plan?.items||[]).map(i=>i.target_id))].slice(0,20);
 if(!ids.length){put('imaging-target-note','No targets in the selected Night Plan. Add targets in Night Planner first.');return;}
 const data=await api('/api/catalogue/v1/objects?ids='+encodeURIComponent(ids.join(',')));targetButtons(data.targets,'imaging-plan-targets');put('imaging-target-note',`Choose a target from ${plan.name}. The Night Plan is unchanged.`);
 }catch{error('The selected Night Plan could not be read. Your saved plan was not changed.');}
};
function paintSourceBadge(){
 document.dispatchEvent(new CustomEvent('openseestar:source',{detail:{simulation:simulation(),name:profile()?.name,state:hardwareFresh?telescopeStatus(profile(),hardwareLiveView):'Checking telescope state'}}));
 put('imaging-source-badge',document.body.dataset.task==='images'?'SAVED LOCAL DATA · PER-IMAGE SOURCES':simulation()?'SYNTHETIC SIMULATION · NO TELESCOPE':pointingMotion?.pointing_enabled?'ATTENDED CONTROL QUALIFICATION · HARDWARE UNVERIFIED':acquisition()?.enabled?'SINGLE EXPOSURE ARMED · SEPARATE APPROVAL REQUIRED':'LIVE PLANNING · NO ACQUISITION');
}
function changeMode(){
 const deep=$('imaging-mode').value==='deep_sky';$('imaging-target-panel').hidden=!deep;put('imaging-mode-note',deep?'Deep Sky keeps the intended catalogue coordinates; camera planning is separate from pointing and tracking.':'Terrestrial / Wildlife uses the same cameras and original-file pipeline without an astronomical tracking assumption.');
 $('imaging-count-label').hidden=$('imaging-pattern').value==='single';$('imaging-count').required=$('imaging-pattern').value==='repeated';
 put('imaging-pattern-note',$('imaging-pattern').value==='single'?'One original image. Combining needs at least two accepted frames in the session engine.':'Each exposure keeps its original and FITS export. Use Deep-sky imaging sessions for offline registration and stacking. Hardware sequences are disabled.');
 $('imaging-profile-label').hidden=simulation();$('imaging-simulation-controls').hidden=!simulation();
 paintSourceBadge();
 put('imaging-source-note',document.body.dataset.task==='images'?'Source selection applies only to new session setup. Each saved image keeps its own measured / simulated provenance.':simulation()?'Synthetic monochrome images with accelerated timing. Originals are saved locally; these are simulator limits.':'Shared-backend readings. Existing observation settings control refresh; no connection or acquisition starts here.');paintChoices();document.dispatchEvent(new Event('openseestar:imaging-mode'));
}
for(const id of ['imaging-source','imaging-profile','imaging-camera','imaging-mode','imaging-pattern','imaging-gain-kind','imaging-run-kind'])$(id).onchange=()=>{if(id==='imaging-pattern')$('imaging-use-duration').checked=false;if(id==='imaging-mode'&&$('imaging-mode').value==='terrestrial'&&$('imaging-use-duration').checked){$('imaging-pattern').value='single';$('imaging-count').value='3';}rememberDraft();invalidate();changeMode();if(id==='imaging-source'){rememberMode(simulation()?'simulator':'live');refresh();}};
for(const id of ['imaging-duration','imaging-gain','imaging-count'])$(id).oninput=()=>{if(id==='imaging-count')$('imaging-use-duration').checked=false;paintIntent(id==='imaging-duration');rememberDraft();invalidate();};
for(const id of ['imaging-total-minutes','imaging-use-duration'])$(id).addEventListener('input',()=>{paintIntent(true);rememberDraft();invalidate();paintChoices();});
$('imaging-confirm-simulation').onchange=updateButtons;
$('imaging-form').onsubmit=async event=>{
 event.preventDefault();const generation=++reviewGeneration,sig=signature();pending=true;updateButtons();error();
 try{const body=simulation()?{action:'review',plan:selection()}:{action:'review_hardware',profile_id:$('imaging-profile').value,plan:selection()},result=await api('/api/imaging/v1',body);
 if(generation!==reviewGeneration||signature()!==sig)return;if(simulation()){snapshot=result;sessionFresh=true;paintSession();}reviewed={...result.review,signature:sig,createdAt:Date.now()};put('imaging-review-result',result.review.valid?`Plan checked: ${result.review.selected.count} exposure(s), ${formatDuration(result.review.total_exposure_seconds)} exposure-only integration requested. ${result.review.target?'Intended target: '+result.review.target.name+' · J2000.':'No astronomical tracking requirement.'} ${result.review.kind==='repeated'?'Separate originals; offline stacking is available in Deep-sky imaging sessions.':''}`:result.review.errors.join(' · '));
 }catch(e){error(e.message);}finally{pending=false;updateButtons();}
};
async function sessionAction(body){sessionGeneration++;pending=true;updateButtons();error();try{snapshot=await api('/api/imaging/v1',body);snapshotReceivedAt=Date.now();sessionFresh=true;paintState();}catch(e){sessionFresh=false;if(body.action==='start_simulation'&&![400,403,409].includes(e.status)){startUncertain=true;error('The simulation start response was lost. Start is disabled until Session status is read. No automatic replay.');}else error(e.message);}finally{pending=false;updateButtons();}}
$('imaging-start').onclick=()=>{if($('imaging-start').disabled)return;sessionAction({action:'start_simulation',plan:selection(),workflow:$('imaging-run-kind').value,confirmed_simulation:true,request_id:newBrowserId()});};
$('imaging-pause').onclick=()=>{const s=snapshot?.session;if(s)sessionAction({action:['paused','pause_pending'].includes(s.state)?'resume':'pause',session_id:s.id});};
$('imaging-stop').onclick=()=>{const s=snapshot?.session;if(s)sessionAction({action:'stop',session_id:s.id});};
async function hardwareAction(body){
 sessionGeneration++;pending=true;updateButtons();error();
 try{const equipment=await api('/api/telescopes/v1',body);hardwareFresh=true;hardwareLiveView=equipment.live_view;profiles=equipment.devices.filter(p=>p.source==='alpaca');pointingMotion=equipment.motion;hardwareOperation=equipment.observatory_operation||equipment.live_operation;paintChoices();paintHardwareCapture();}
 catch(e){if(body.action==='session_acquire'&&![400,403,409].includes(e.status)){captureUncertain=true;error('The capture response was lost. No retry or camera abort was sent. Read current backend state before any further attempt.');}else error(e.message);}
 finally{pending=false;updateButtons();}
}
$('imaging-inspect-camera').onclick=()=>{if(device())hardwareAction({action:'session_capability_matrix',id:profile().id,device_type:'camera',number:device().number});};
$('imaging-connect-camera').onclick=()=>{
 const button=$('imaging-connect-camera');
 if(!button.hidden&&!button.disabled)hardwareAction({action:'session_camera_connect',id:profile().id});
};
$('imaging-prepare-single').onclick=()=>{
 const button=$('imaging-prepare-single'),duration=singleExposureDuration();
 if(button.hidden||button.disabled||duration===null)return;
 $('imaging-use-duration').checked=false;
 $('imaging-pattern').value='single';
 $('imaging-duration').value=String(duration);
 $('imaging-gain-kind').value='unchanged';
 rememberDraft();
 invalidate('One exposure prepared. Your integration goal is retained.');
 changeMode();
 $('imaging-review').focus();
 $('imaging-form').requestSubmit($('imaging-review'));
};
$('imaging-capture').onclick=()=>{
 if($('imaging-capture').disabled)return;
 const key=profile().id,selected=captureSelection();
 const preserve=acquisition()?.existing_buffer_preservation_supported===true&&$('imaging-preserve-buffer').checked;
 const mount=acquisition()?.mount_requirement==='connected_tracking_on'?'already tracking, non-slewing equipment with current mount ownership':'stationary idle equipment, tracking off';
 if(!window.confirm(`One ${cameraLabel(selected.camera)} exposure of ${selected.duration_seconds} seconds, with unchanged gain, binning, ROI and readout.${preserve?' Preserve an existing ready image first: up to two image transfers, both originals saved.':''} Confirm current supervised approval, ${mount}, and covered optics or a safe view away from the Sun. No mount command, automatic retry or camera abort will be sent.`))return;
 hardwareAction({action:'session_acquire',id:key,selection:selected,confirmed:true,...(preserve?{preserve_existing:true}:{})});
};
$('imaging-preserve-buffer').onchange=updateButtons;
$('imaging-cancel-wait').onclick=()=>{if(acquisition()?.running)hardwareAction({action:'session_stop',id:profile().id});};
function paintHardwareCapture(){
 const a=acquisition(),report=a?.report;const show=!simulation()&&!!report;
 $('imaging-open-capture').hidden=!show||report?.original_preserved!==true||!(/^[a-f0-9]{32}$/).test(report?.capture_id||'');
 $('imaging-native-stack').hidden=!show||report?.mount_requirement!=='connected_tracking_on'||
  report?.state!=='complete'||report?.original_preserved!==true||report?.final_state_verified!==true;
 $('imaging-simulation-session').hidden=show&&!snapshot?.session;
 $('imaging-hardware-session').hidden=!show;if(!show)return;
 $('imaging-hardware-session').closest('.progressive-panel')?.setAttribute('open','');
 const origin=report.source==='synthetic_fixture'?'Synthetic peer acquisition':report.source==='native_alpaca'?'Native Alpaca acquisition':'Acquisition · source unverified';
 put('imaging-hardware-state',`${hardwareFresh?'':'Last-known '}${origin} · ${cameraLabel(report.camera)} · ${captureStatus(report)}`);
 $('imaging-hardware-progress').hidden=!a.running||!hardwareFresh;
 put('imaging-hardware-detail',report.original_preserved?'Original pixels saved. This photograph does not verify the selected target or physical pointing.':a.running?'The existing single-exposure backend is running. Cancelling stops this wait; it does not abort the camera.':report.recovery||'');
 const signature=JSON.stringify([profile()?.id,report.capture_id,report.original_preserved]);
 if(signature!==hardwareHistory){hardwareHistory=signature;if(report.original_preserved)refreshHistory();}
 updateButtons();
}
$('imaging-open-capture').onclick=async()=>{
 const id=acquisition()?.report?.capture_id,button=$('imaging-open-capture');
 if(button.hidden||button.disabled||!(/^[a-f0-9]{32}$/).test(id||''))return;
 button.disabled=true;
 try{await refreshHistory();location.hash='images';await openCapture(id);}
 finally{button.disabled=false;}
};
$('imaging-review-pointing').onclick=async()=>{
 const target=chosenTarget,key=$('imaging-profile').value,generation=reviewGeneration;pending=true;updateButtons();
 try{const data=await api('/api/telescopes/v1',{action:'review_catalogue_pointing',id:key,target_id:target.id});if(generation!==reviewGeneration||key!==$('imaging-profile').value)return;
 const r=data.pointing_review,c=r.conversion,p=c.selection;
 const source=Object.values(r.facts).some(f=>f.provenance==='simulated')?'Synthetic peer · ':'';
 put('imaging-pointing-result',`${source}${r.catalogue_name} · ${r.site_name} · ${c.at_utc}. ${c.method}. Reviewed RA ${p.ra_hours.toFixed(6)} h, Dec ${p.dec_degrees.toFixed(6)}°. ${r.valid?'Coordinate/state review passed; physical pointing remains unqualified.':r.errors.join(' · ')} No movement was sent; this is not GoTo authorization.`);
 }catch(e){error(e.message);}finally{pending=false;updateButtons();}
};
function paintSession(){
 const s=snapshot?.session;if(!s){$('imaging-view-saved').hidden=true;put('imaging-session-state','No imaging session started.');put('imaging-session-detail','');$('imaging-session-progress').hidden=true;$('imaging-pause').hidden=true;$('imaging-stop').hidden=true;$('imaging-workflow').hidden=true;$('imaging-session-captures').replaceChildren();sessionPaint='';updateButtons();return;}
 if(active(s)||['unknown','error'].includes(s.state))$('imaging-session-state').closest('.progressive-panel')?.setAttribute('open','');
 const labels={running:'Running',pause_pending:'Pause requested · finishing this simulated exposure',paused:'Paused between exposures',stopping:'Stopping',stopped:'Stopped',complete:'Complete',error:'Stopped with an error',unknown:'Outcome unknown · no automatic cleanup'};
 put('imaging-session-state',`${sessionFresh?'Synthetic simulation':'Last-known synthetic simulation'} · ${labels[s.state]||s.state} · ${s.completed}/${s.plan.count} originals saved`);
 $('imaging-session-progress').hidden=false;$('imaging-session-progress').max=s.plan.count;$('imaging-session-progress').value=s.completed;
 $('imaging-view-saved').hidden=!s.captures.length;
 put('imaging-session-detail',`${s.plan.mode==='deep_sky'?'Deep Sky':'Terrestrial / Wildlife'} · ${cameraLabel(s.plan.camera)} · ${s.plan.duration_seconds} s requested per exposure · ${s.plan.requested_duration_seconds!=null?'Target integration goal '+formatDuration(s.plan.requested_duration_seconds)+'; ':''}${formatDuration(s.completed*s.plan.duration_seconds)} saved synthetic exposure integration; overhead is not measured. ${s.timing}. ${s.error||''}`);
 $('imaging-pause').hidden=!active(s);$('imaging-stop').hidden=!active(s);put('imaging-pause',['paused','pause_pending'].includes(s.state)?'Resume simulation':'Pause after this exposure');
 const sig=JSON.stringify([s.id,s.captures]);if(sig!==sessionPaint){sessionPaint=sig;$('imaging-session-captures').replaceChildren(...s.captures.map(c=>{const row=node('li'),b=node('button',`Open synthetic exposure ${c.index} · Camera ${c.camera}`);b.type='button';b.onclick=()=>openCapture(c.id);row.append(b);return row;}));if(s.captures.length)refreshHistory();}
 const w=s.workflow;$('imaging-workflow').hidden=!w;
 if(w){
  const display=v=>v===null?'Unknown':v===true?'On':v===false?'Off':String(v);
  $('imaging-workflow-state').replaceChildren(...[['Simulated arm',display(w.arm)],['Simulated tracking',display(w.tracking)],['Simulated logical park',w.logical_parked===null?'Unknown':w.logical_parked?'Parked':'Not parked'],['Saved originals',String(w.frames_saved)]].map(([label,value])=>{const row=node('div');row.append(node('dt',label),node('dd',value));return row;}));
  const events=JSON.stringify(w.events);if($('imaging-workflow-events').dataset.events!==events){$('imaging-workflow-events').dataset.events=events;$('imaging-workflow-events').replaceChildren(...w.events.map(e=>node('li',`Simulated ${e.stage.replaceAll('_',' ')} · ${e.frames_saved} saved`)));}
  put('imaging-workflow-note',w.unknown?'Outcome unknown. No retry or inverse cleanup occurred; explicit stow is blocked.':s.state==='stopped'||s.state==='error'?'The simulation stopped without automatic stowing. Completed originals are preserved.':'The sequence and mount states above are synthetic; physical arm opening and pointing remain unqualified.');
  $('imaging-stow-simulator').hidden=w.arm==='stowed';$('imaging-stow-simulator').disabled=pending||!sessionFresh||active(s)||w.unknown;
 }
 updateButtons();
}
$('imaging-stow-simulator').onclick=()=>{const s=snapshot?.session;if(s)sessionAction({action:'stow_simulator',session_id:s.id});};
$('imaging-export-session').onclick=()=>{
 const s=snapshot?.session;if(!s?.workflow)return;
 const object=URL.createObjectURL(new Blob([JSON.stringify({schema_version:1,source:'synthetic_fixture',hardware_execution_enabled:false,session:s},null,2)],{type:'application/json'}));
 const a=node('a');a.href=object;a.download=`Asterielle-simulation-${s.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(object),1000);
};
function summary(item){return `${item.source==='native_alpaca'?'Real hardware':item.source==='synthetic_fixture'?'Synthetic':'Source not recorded'} · ${item.width} × ${item.height} · ${item.element==='<H'?'unsigned 16-bit':item.element}${item.requested_exposure_seconds!=null?' · requested '+item.requested_exposure_seconds+' s':''}${item.gain!=null?' · gain '+item.gain:''}${item.sequence_index?' · exposure '+item.sequence_index+'/'+item.sequence_count:''}${item.target?' · '+item.target.name:''}${item.display_transform?' · '+item.display_transform:''}`;}
let historyFresh=false,observationSupport=false;
const captureGallery=imageGallery($('imaging-history-list'),{kind:'capture',onOpen:openCapture});
function paintHistory(){
 const camera=$('imaging-history-camera').value,source=$('imaging-history-source').value,items=history.filter(i=>(camera==='all'||String(i.camera)===camera)&&(source==='all'||i.source===source));
 captureGallery.render(items,{current:historyFresh});
 const observations=history.filter(i=>i.state==='available'&&i.observation);
 const invalid=history.filter(i=>i.observation_warning).length;
 put('observation-status',!observationSupport?'Saved observations need the updated backend at the next coordinated reload.':`${historyFresh?'':'Last loaded · '}${observations.length} saved image observation${observations.length===1?'':'s'}${invalid?` · ${invalid} association could not be verified; originals preserved`:''}. Saved observations; this dome is not a live camera feed.`);
 $('observation-dome').replaceChildren(captureObservationDome(observations,id=>{location.hash='images';openCapture(id);}));
}
let historyGeneration=0;
async function refreshHistory(){const generation=++historyGeneration;try{const data=await api('/api/captures/v1');if(generation!==historyGeneration)return;history=data.captures;observationSupport=data.observation_associations_supported===true;historyFresh=true;paintHistory();put('imaging-history-status',`${history.length} local captures${data.truncated?' shown (bounded list)':''}. Files stay available without a telescope connection.`);}catch(e){put('imaging-history-status',e.message+' Last loaded inventory retained.');historyFresh=false;paintHistory();}}
$('imaging-history-refresh').onclick=refreshHistory;for(const id of ['imaging-history-camera','imaging-history-source'])$(id).onchange=paintHistory;
let savedPreviewURL=null;
function openCapture(id){const generation=++openGeneration;return withSavedImageRead(()=>openCaptureNow(id,generation));}
async function openCaptureNow(id,generation){
 if(generation!==openGeneration)return;let objectURL=null;
 try{const item=history.find(i=>i.id===id);if(!item||item.state!=='available')throw new Error('Refresh Saved captures before opening this image.');
 const metadata=await api(`/api/captures/v1/${id}/metadata`);objectURL=URL.createObjectURL(await savedPreviewBlob(`/api/captures/v1/${id}/preview`));const probe=new Image();probe.src=objectURL;await probe.decode();if(generation!==openGeneration)return;
 $('imaging-saved').hidden=false;put('imaging-saved-label',`${item.camera_name} · saved ${item.source==='synthetic_fixture'?'synthetic':'historical'} exposure`);put('imaging-saved-details',summary(item)+` · ${item.captured_at?'Captured '+item.captured_at:item.received_at?'Received '+item.received_at+'; capture time unknown':'Capture time unknown'}`);
 if(savedPreviewURL)URL.revokeObjectURL(savedPreviewURL);savedPreviewURL=objectURL;objectURL=null;$('imaging-preview').src=savedPreviewURL;$('imaging-preview').hidden=false;$('imaging-preview').alt=`Saved ${item.display_transform||'display preview'} · Camera ${item.camera} · ${item.source==='synthetic_fixture'?'synthetic fixture':'historical original'}`;
 $('imaging-preview-watermark').hidden=item.source==='native_alpaca';put('imaging-preview-watermark',item.source==='synthetic_fixture'?'SYNTHETIC · NOT FROM A TELESCOPE':'SOURCE NOT RECORDED');
 $('imaging-analysis').hidden=item.element!=='<H'||item.channels===3;$('imaging-analysis').open=false;$('imaging-analyse').dataset.capture=id;$('imaging-analyse').disabled=false;$('imaging-analysis-result').hidden=true;put('imaging-analysis-status','Measure the verified original raster, independently of the display stretch.');
 $('imaging-downloads').replaceChildren(...[['fits','Lossless FITS',item.fits_available],['original','Original raster',item.original_available],['metadata','Metadata JSON',true],['preview','Display PNG',true]].filter(([, ,available])=>available).map(([kind,label])=>{const a=node('a',label);a.className='button';a.href=`/api/captures/v1/${id}/${kind}`;a.dataset.captureDownload=kind;a.download=`Asterielle-${id}.${kind==='preview'?'preview.png':kind==='original'?'pixels':kind==='metadata'?'json':'fits'}`;a.onclick=event=>{event.preventDefault();downloadCapture(a,message=>put('imaging-history-status',message));};return a;}));
 put('imaging-metadata',JSON.stringify(metadata,null,2));$('imaging-saved-label').focus({preventScroll:true});$('imaging-saved-label').scrollIntoView({block:'start'});
 }catch(e){if(generation===openGeneration)put('imaging-history-status','The saved image could not be verified or opened. Files and the previous valid preview are preserved.');}finally{if(objectURL)URL.revokeObjectURL(objectURL);}
}
$('imaging-analyse').onclick=async()=>{
 const id=$('imaging-analyse').dataset.capture,generation=openGeneration;$('imaging-analyse').disabled=true;$('imaging-analysis-result').hidden=true;put('imaging-analysis-status','Measuring all original samples…');
 try{
  const data=await withSavedImageRead(()=>api(`/api/captures/v1/${id}/analysis`));if(generation!==openGeneration||$('imaging-analyse').dataset.capture!==id)return;
  const s=data.statistics,h=data.histogram;
  if(data.id!==id||data.source!=='verified_original_pixels'||h.counts.length!==64||h.counts.reduce((n,v)=>n+v,0)!==s.pixels)throw new Error('Invalid histogram');
  $('imaging-statistics').replaceChildren(...[['Samples',s.pixels],['Raw minimum / maximum',`${s.minimum} / ${s.maximum}`],['Mean / standard deviation',`${s.mean.toFixed(2)} / ${s.stddev.toFixed(2)}`],['Zero-valued samples',data.zero_value_pixels],['Samples at encoding ceiling (65535)',data.encoding_ceiling_pixels]].map(([label,value])=>{const row=node('div');row.append(node('dt',label),node('dd',String(value)));return row;}));
  const maximum=Math.max(1,...h.counts);$('imaging-histogram').replaceChildren(...h.counts.map((count,index)=>{const rect=document.createElementNS('http://www.w3.org/2000/svg','rect'),height=count/maximum*140;for(const [key,value] of Object.entries({x:index*10,y:145-height,width:9,height}))rect.setAttribute(key,String(value));const title=document.createElementNS('http://www.w3.org/2000/svg','title');title.textContent=`${index*1024}–${index*1024+1023}: ${count} samples`;rect.append(title);return rect;}));
  $('imaging-analysis-result').hidden=false;put('imaging-analysis-status','Measured from integrity-verified original samples. Sensor data is unchanged.');
 }catch{if(generation===openGeneration)put('imaging-analysis-status','The original could not be analysed. Check integrity or local storage; files are unchanged.');}
 finally{if(generation===openGeneration)$('imaging-analyse').disabled=false;}
};
function paintState(){
 expireReadings();paintChoices();paintSourceBadge();remote.paint();nativeArm.paint();nativeFilter.paint();pointing.paint();survey.paint();
 if(surveySnapshot?.positions?.length!==surveyCount){surveyCount=surveySnapshot?.positions?.length||0;if(surveyCount)refreshHistory();}
 if(reviewed&&(reviewed.signature!==signature()||Date.now()-reviewed.createdAt>=30000))invalidate('The readings changed or review expired. Review against current state again.');
 paintSession();paintHardwareCapture();
}
async function refresh(){
 if(document.hidden||pending)return;const generation=sessionGeneration,tasks=[];
 if(!refreshing){
  refreshing=true;tasks.push((async()=>{try{
   const next=await api('/api/imaging/v1');if(generation!==sessionGeneration)return;
   snapshot=next;snapshotReceivedAt=Date.now();sessionFresh=true;startUncertain=false;
   if(errorKind==='refresh'&&(simulation()||hardwareFresh))error();paintState();
  }catch(e){if(generation===sessionGeneration){sessionFresh=false;error(e.message,'refresh');reviewed=null;paintSession();updateButtons();}}
  finally{refreshing=false;}})());
 }
 if(!simulation()&&document.body.dataset.task!=='images'&&!equipmentRefreshing){
  equipmentRefreshing=true;tasks.push((async()=>{try{
   const data=await api('/api/telescopes/v1');if(generation!==sessionGeneration)return;
   hardwareLiveView=data.live_view;profiles=data.devices.filter(p=>p.source==='alpaca');pointingMotion=data.motion;surveySnapshot=data.survey||null;hardwareOperation=data.observatory_operation||data.live_operation;hardwareFresh=true;captureUncertain=false;
   if(errorKind==='refresh'&&sessionFresh)error();paintState();
  }catch(e){if(generation===sessionGeneration){hardwareFresh=false;error('Device inventory is unavailable. Simulation and saved captures remain usable.','refresh');paintState();}}
  finally{equipmentRefreshing=false;}})());
 }
 await Promise.allSettled(tasks);
}
async function start(){
 refresh();changeMode();refreshHistory();api('/api/settings/v1').then(data=>installPlannerPresence(data.config,data.csrf_token)).catch(()=>{});const params=new URLSearchParams(location.search);let id=params.get('target');
 if(params.has('plan')||params.has('entry'))try{
  const context=await loadPlanContext(api,params);id=context.item.target_id;guideOrigin={planId:context.plan.id,entryId:context.item.id,targetId:context.item.target_id};
  const box=node('section');box.id='capture-origin';box.className='banner';box.setAttribute('aria-label','Originating observing plan');
  box.append(node('strong',`From ${context.plan.name} · entry ${context.plan.items.indexOf(context.item)+1}`),node('p',`Saved plan allocation: ${formatDuration(context.item.duration_minutes*60)} target integration. Review or edit the capture goal below. Nothing has been executed.`));
  const window=node('p');window.textContent=windowSummary(context.window,context.item.duration_minutes);box.append(window);
  if(context.allocation){const b=context.allocation,duration=(Date.parse(b.end_utc)-Date.parse(b.start_utc))/60000,allocation=node('p'),zone=context.plan.schedule.context.site?.timezone||'UTC',time=new Intl.DateTimeFormat('en',{timeZone:zone,month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'shortOffset'});allocation.title=`${b.start_utc} → ${b.end_utc}`;allocation.textContent=`Proposed allocated block: ${time.format(new Date(b.start_utc))} → ${time.format(new Date(b.end_utc))} · ${formatDuration(duration*60)} wall time. ${context.item.duration_minutes>duration?'Integration goal exceeds this block; unchanged. ':''}Planning only; current site/date/visibility and execution readiness require review.`;box.append(allocation);}
  const updateWindow=()=>{window.textContent=windowSummary(context.window,Number($('imaging-total-minutes').value));};
  $('imaging-total-minutes').addEventListener('input',updateWindow);
  document.addEventListener('openseestar:capture-target',e=>{if(e.detail.id!==context.item.target_id)window.textContent='Different target selected. The originating plan is retained for return, not proof of this target’s visibility.';else updateWindow();});
  const back=node('a','Return to originating plan');back.href='/planner?plan='+encodeURIComponent(context.plan.id)+'&entry='+encodeURIComponent(context.item.id)+'#plan';back.className='button';back.dataset.guideId='capture.return';box.append(back);
  document.querySelector('.capture-target-context').before(box);
  $('imaging-total-minutes').value=String(context.item.duration_minutes);$('imaging-use-duration').checked=true;$('imaging-total-minutes').dispatchEvent(new Event('input',{bubbles:true}));
  document.dispatchEvent(new CustomEvent('openseestar:plan-context',{detail:context}));
 }catch(e){error('Plan handoff unavailable: '+e.message+'. No plan or camera settings were changed.');id=null;}

 if(id&&id.length<=100)try{const data=await api('/api/catalogue/v1/objects?ids='+encodeURIComponent(id));if(data.targets.length===1)setTarget(data.targets[0]);else error('The requested catalogue target is unavailable.');}catch(e){error(e.message);}
}
window.addEventListener('hashchange',()=>{changeMode();});
setInterval(refresh,2000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});start();
setInterval(()=>{if(document.hidden)return;expireReadings();paintCamera();remote.paint();nativeArm.paint();nativeFilter.paint();pointing.paint();if(reviewed&&(reviewed.signature!==signature()||Date.now()-reviewed.createdAt>=30000))invalidate('The readings changed or review expired. Review against current state again.');},1000);
imagingSessions({api,selection,simulation,onSaved:refreshHistory});

installScientificDisplay();
