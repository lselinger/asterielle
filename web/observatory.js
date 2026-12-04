// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {cameraLabel} from '/observatory-preferences.js';
import {identifiedModel,paintModelArt} from '/model-artwork.js';
import {instrumentIcon} from '/instrument.js';
import {STORAGE_KEY,migrateState,validateLibraryManifest} from '/planner-model.js';
import {sampleAge} from '/sample-age.js';
const $=id=>document.getElementById(id),put=(id,value)=>{if($(id).textContent!==value)$(id).textContent=value;};
const systems={0:'Unknown/custom',1:'Topocentric (of date)',2:'J2000',3:'J2050',4:'B1950 (FK4)'};
const cameraStates=['Camera idle','Camera waiting','Camera exposing','Camera reading','Camera downloading','Camera needs attention'];
const node=(tag,text)=>{const e=document.createElement(tag);e.textContent=text;return e;};
let mode='simulator';
function navigate(){
  const view=['equipment','setup','diagnostics'].includes(location.hash.slice(1))?location.hash.slice(1):'observatory';
  document.body.dataset.workspace=view;
  document.querySelectorAll('[data-workspace]').forEach(e=>e.hidden=e.dataset.workspace!==view);
  document.querySelectorAll('.rail nav a[href^="#"]').forEach(e=>{const active=e.hash==='#'+view;e.classList.toggle('selected',active);if(active)e.setAttribute('aria-current','page');else e.removeAttribute('aria-current');});
  put('workspace-title',({observatory:'Observatory',equipment:'Equipment',setup:'Setup & Alignment',diagnostics:'Diagnostics'})[view]);
  put('workspace-eyebrow',view==='observatory'?'YOUR NIGHT, AT A GLANCE':'YOUR OBSERVATORY WORKSPACE');
}
window.addEventListener('hashchange',navigate);navigate();
document.addEventListener('openseestar:settings',event=>{const c=event.detail,site=c?.sites?.find(s=>s.id===c.active_site_id);put('setup-site',site?`${site.name} · ${site.timezone}`:'No observing location selected. Choose a saved site in Settings.');});
let manifest=null;
async function plannerSummary(){
  try{
    if(!manifest){const response=await fetch('/api/catalogue/v1/manifest',{signal:AbortSignal.timeout(5000)});if(!response.ok)throw Error();manifest=validateLibraryManifest(await response.json());}
    const raw=localStorage.getItem(STORAGE_KEY);if(!raw){put('plan-summary','Start your first observing plan');put('plan-detail',`${manifest.total.toLocaleString()} objects · offline catalogue`);return;}
    const state=migrateState(JSON.parse(raw),manifest),plan=state.plans.find(p=>p.id===state.selected_plan_id);
    put('plan-summary',plan?.name||'Choose an observing plan');
    put('plan-detail',plan?`${plan.items.length} targets · ${plan.items.reduce((n,t)=>n+t.duration_minutes,0)} planned minutes`:`${state.plans.length} saved plans · ${state.favourites.length} favourites`);
  }catch{put('plan-summary','Your Night Planner');put('plan-detail','Open Planner to review or recover your saved workspace.');}
}
window.addEventListener('storage',e=>{if(e.key===STORAGE_KEY)plannerSummary();});window.addEventListener('focus',plannerSummary);plannerSummary();
function health(rows){$('health-summary').replaceChildren(...rows.map(([label,value,detail])=>{const row=document.createElement('div'),dt=node('dt',label),dd=node('dd',value);if(label==='Camera sensor')dd.className='temperature';if(detail)dd.append(node('small',detail));row.append(dt,dd);return row;}));}
function equipment(rows){
 const target=$('equipment-overview'),keys=JSON.stringify(rows.map(([label])=>label));
 if(target.dataset.keys!==keys){
  target.dataset.keys=keys;
  const sections=new Map();
  const group=label=>/camera|sensor|temperature|storage/i.test(label)?'Camera & imaging':/mount|coordinates|tracking|position/i.test(label)?'Mount & pointing':'Power & environment';
  for(const [label]of rows){const name=group(label);if(!sections.has(name)){const section=document.createElement('section');section.className='equipment-instrument';section.append(node('h3',name));const cards=document.createElement('div');cards.className='equipment-instrument-cards';section.append(cards);sections.set(name,{section,cards});}
   const card=document.createElement('article');card.className='equipment-tile';card.dataset.equipmentKey=label;
   card.append(instrumentIcon(/sensor|temperature/i.test(label)?'thermal':/camera/i.test(label)?'camera':/mount|coordinates/i.test(label)?'telescope':/filter/i.test(label)?'filter':/storage/i.test(label)?'storage':'power'),node('h4',label),node('strong',''),node('p',''));sections.get(name).cards.append(card);
  }
  target.replaceChildren(...[...sections.values()].map(v=>v.section));
 }
 rows.forEach(([label,value,detail,unavailable])=>{
  const card=[...target.querySelectorAll('[data-equipment-key]')].find(n=>n.dataset.equipmentKey===label),strong=card.querySelector('strong'),description=card.querySelector('p');
  card.classList.toggle('unavailable',Boolean(unavailable));
  if(strong.textContent!==value)strong.textContent=value;
  if(description.textContent!==detail)description.textContent=detail;
 });
}
function instrumentIdentity(name,model,key,synthetic=false){
 const figure=$('now-instrument');if(!figure)return;
 put('now-telescope-name',name);put('now-telescope-model',model);
 paintModelArt({figure,image:$('now-model-render'),use:$('now-model-use'),caption:$('now-model-caption')},key,model,synthetic);
 put('now-model-caption',`${synthetic?'SIMULATED · ':''}Illustration · not arm telemetry`);
}
function nowState(state,source,detail,simulated){
 if(!$('now-state'))return;
 put('now-state',state);put('now-source',source);put('now-detail',detail);
 $('now-controls').href=simulated?'/imaging?source=simulation#control':'/?view=remote&standalone=1';
}
let localActivityPending=false,localActivityDue=0;
function simulatorActivity(){
 if(localActivityPending||Date.now()<localActivityDue||document.hidden||document.body.dataset.workspace!=='observatory')return;
 localActivityPending=true;localActivityDue=Date.now()+5000;
 Promise.all(['/api/imaging/v1','/api/imaging/sessions/v1'].map(async path=>{const response=await fetch(path,{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!response.ok)throw Error();return response.json();})).then(([workspace,saved])=>{
  if(mode!=='simulator'||document.hidden||document.body.dataset.workspace!=='observatory')return;
  const active=new Set(['running','processing','pause_pending','paused','stopping']);
  const session=saved.sessions.find(s=>active.has(s.state)),quick=workspace.session,r=workspace.remote;
  if(session)nowState(session.source==='synthetic_fixture'?'Synthetic imaging session '+session.state:'Saved-frame processing '+session.state,'LOCAL SESSION · NO HARDWARE COMMANDS',`${session.counts.accepted} accepted · ${session.counts.rejected} rejected. Open Sessions & Images for progress and original files.`,true);
  else if(quick&&active.has(quick.state))nowState('Simulated capture '+quick.state,'SIMULATION · NO PHYSICAL TELESCOPE',`${quick.completed}/${quick.plan.count} synthetic originals saved. Open Capture & Control to pause or stop the rehearsal.`,true);
  else if(quick?.state==='unknown'||saved.sessions.some(s=>s.needs_attention)||r?.blockers.length)nowState('Simulator / local session needs attention','SIMULATION · NO PHYSICAL TELESCOPE','Read the control or session state before continuing. Unknown outcomes are never retried automatically.',true);
  else nowState(r?.parked?'Simulator stowed and stationary':r?.tracking?'Simulator tracking':'Simulator deployed and stationary','SIMULATION · NO PHYSICAL TELESCOPE','Explore targets, configure a capture or practice with the virtual remote. No physical telescope is connected by this simulator.',true);
 }).catch(()=>{if(mode==='simulator')nowState('Simulator state unavailable','SIMULATION · NO PHYSICAL TELESCOPE','The local workspace could not be read. No connection or command was attempted.',true);}).finally(()=>{localActivityPending=false;});
}
export function renderSimulator(s){
  instrumentIdentity(s.device.name,s.device.model,({'S30 Pro · simulated':'s30-pro','S50 · simulated':'s50'})[s.device.model]||'unknown',true);
  mode='simulator';document.body.dataset.mode=mode;$('connection-banner').hidden=false;$('connection-recovery').hidden=true;$('device-model').hidden=false;document.querySelector('#preview-empty h3').textContent='Preview unavailable';put('source-chip','Simulator · synthetic');$('source-chip').className='source-chip';
  const available=s.connection==='connected'&&s.telemetry.freshness==='fresh',t=s.telemetry;
  if(localActivityDue===0)nowState(!available?'Simulator state unavailable':s.session.phase==='imaging'?'Simulated capture in progress':t.tracking?'Simulator tracking':'Simulator ready to explore','SIMULATION · NO PHYSICAL TELESCOPE','Explore targets, build a plan, or try the virtual remote. All simulated activity is labelled; it does not qualify hardware.',true);
  health([['Connection',s.connection==='connected'?'Simulated connection':'Disconnected fixture'],['Camera sensor',available&&t.temperature_c!==null?`${t.temperature_c.toFixed(1)} °C`:'Unavailable','Synthetic sensor reading'],['Camera',available?(s.session.phase==='imaging'?'Simulated stacking':'Camera idle'):'Stale / unknown'],['Mount',available?(t.tracking?'Simulated tracking':'Idle'):'Stale / unknown']]);
  put('health-updated',`Synthetic sample · ${t.age_seconds}s old`);
  equipment([['Camera sensor',available&&t.temperature_c!==null?`${t.temperature_c.toFixed(1)} °C`:'Unavailable','Simulator · synthetic sensor',!available],['Camera',available?(s.session.phase==='imaging'?'Simulated stacking':'Idle'):'Unknown','Simulator · synthetic activity',!available],['Mount',available?(t.tracking?'Tracking':'Idle'):'Unknown','Simulator · synthetic mount',!available],['Battery',`${t.battery_percent}%`,'Synthetic fixture only'],['Storage',t.storage_free_gb===null?'Unavailable':`${t.storage_free_gb.toFixed(1)} GB`,'Synthetic fixture only'],['Filter / dew heater','Not simulated','No live hardware operations',true]]);
  put('setup-device','Simulator selected. Live telescope discovery is available in Telescope Setup.');
  if(s.scenario==='idle')put('connection-banner','Explore the simulator, or choose Live Telescope when you are ready.');
  put('next-action','Choose targets from the offline catalogue, check their visibility and shape your next night.');
  navigate();simulatorActivity();
}
function properties(profile){
  const session=profile?.observatory,telemetry=session?.telemetry;
  const groups=structuredClone(telemetry?.groups||[]);
  for(const g of groups)for(const [member,p] of Object.entries(g.properties)){
    p.age_seconds=sampleAge(`${profile.id}/${g.device_type}:${g.number}/${member}`,p.last_success?.received_at||p.last_success_at,p.age_seconds);
    if(p.state==='available'&&p.age_seconds>=30){p.state='stale';p.value=null;}
  }
  for(const g of groups)if(g.properties.connected?.state!=='available'||g.properties.connected?.value!==true)for(const [member,p] of Object.entries(g.properties))if(member!=='connected'&&['available','cached'].includes(p.state)){p.state='connection_required';p.value=null;}
  const group=type=>groups.find(g=>g.device_type===type&&g.number===0)?.properties||{};
  return {session,groups,mount:group('telescope'),camera:group('camera')};
}
export function renderLive(profile,data,busy,uncertain,error){
  const modelKey=identifiedModel(profile);instrumentIdentity(profile?.name||'No telescope selected',profile?(modelKey==='unknown'?'Model not identified':profile.model_name):'Discover a telescope or explore offline',modelKey);
  mode='live';document.body.dataset.mode=mode;document.body.dataset.liveProfile=profile?'yes':'no';
  const {session:s,groups,mount:m,camera:c}=properties(profile),owned=s?.owned_interfaces||[];
  const valid=p=>['available','cached'].includes(p?.state)&&p.value!==null;
  const value=(p,format=String)=>valid(p)?format(p.value):p?.state==='unsupported'?'Not supported':p?.state==='stale'?'Stale · refresh needed':'Unavailable';
  const fixture=profile?.alpaca.provenance==='synthetic_fixture';
  const exposingCamera=groups.find(g=>g.device_type==='camera'&&valid(g.properties.camerastate)&&[2,3,4].includes(g.properties.camerastate.value));
  const stateName=!profile?'No telescope selected':valid(m.slewing)&&m.slewing.value?'Movement reported':exposingCamera?`${cameraLabel(exposingCamera.number)} capture activity reported`:valid(m.tracking)&&m.tracking.value?'Tracking reported':valid(m.atpark)&&m.atpark.value?'Parked (driver state)':valid(m.slewing)&&m.slewing.value===false&&valid(m.tracking)&&m.tracking.value===false?'Stationary readback':'Telescope state needs a check';
  nowState(stateName,fixture?'SYNTHETIC PEER · LIVE WORKFLOW':'LIVE TELESCOPE · CACHED BACKEND READINGS',!profile?'Select or discover a telescope explicitly. Browsing targets and saved images needs no connection.':`${profile.name} · ${profile.model_name}. ${owned.includes('telescope:0')?'Backend owns the mount interface.':'Mount ownership is unknown or not held here.'} Driver flags do not confirm physical arm position.`,false);
  put('source-chip',fixture?'Live workflow · synthetic peer':'Live telescope · native Alpaca');$('source-chip').className='source-chip'+(fixture?'':' live');
  let state=uncertain?'attention':s?.state||'disconnected';
  if(['connected','partial'].includes(state)&&groups.some(g=>owned.includes(`${g.device_type}:${g.number}`)&&g.properties.connected?.state==='stale'))state='stale';
  const recovery=s?.recovery,inspection=s?.safety_stop||recovery?.kind==='safety_stop';
  const needsCheck=uncertain||recovery?.required||state==='attention',hasOwned=owned.length>0;
  document.body.dataset.liveSession=hasOwned?'owned':'unowned';
  const labels={stale:'Connection status stale',connected:'Connected',partial:'Partially connected',attention:'Connection check needed',connecting:'Connecting…',disconnecting:'Disconnecting…',disconnected:'Not connected'};
  const checking=s?.job?.state==='running'&&['session_reconcile','session_review'].includes(s.job.action);
  put('session-state',checking?'Checking connection…':labels[state]||'Connection check needed');
  let action=!profile?'add_telescope':recovery?.other_interfaces?.length?'review_equipment':inspection?'review_connection':uncertain?'session_reconcile':hasOwned?'session_disconnect':needsCheck?'session_reconcile':!profile.alpaca.management_verified?'reverify_alpaca':'session_connect';
  if(action==='review_connection'&&$('recovery-inspected').checked)action='session_review';
  $('session-toggle').dataset.action=action;
  put('session-toggle',({review_equipment:'Review equipment',add_telescope:'Add telescope',review_connection:'Review connection',session_review:'Check after inspection',session_reconcile:'Check connection',session_disconnect:'Disconnect',reverify_alpaca:'Verify telescope',session_connect:'Connect'})[action]);
  $('session-toggle').disabled=busy&&!(hasOwned&&['session_poll','session_refresh'].includes(s?.job?.action));
  put('session-hint',checking?'Reading connection states. No connection changes.':inspection?'Inspect your telescope before checking again.':uncertain||(!hasOwned&&needsCheck)?`${profile?.model_name||'Your telescope'} · check the saved connection.`:owned.includes('telescope:0')&&owned.includes('camera:0')?'Mount & camera connected here':owned.length===1?(owned[0].startsWith('camera')?'Camera connected here · mount needs a check':'Mount connected here · camera needs a check'):!profile?'Add a telescope to begin.':!profile.alpaca.management_verified?'Verify the saved service, then connect.':'Open a new mount and camera session.');
  if(state==='stale')put('session-hint','Last known connection · refresh to check current status.');
  put('session-feedback',error?'The local action did not finish. Check the connection before continuing.':s?.error==='unowned_equipment_requires_attention'?'The mount remains connected while the camera connection needs a check. Asterielle will leave an unowned camera unchanged.':s?.error&&hasOwned?'Some readings are unavailable. See Equipment for details.':'');
  $('session-refresh').hidden=!hasOwned;$('session-refresh').disabled=busy||uncertain||inspection||!hasOwned;
  $('session-check').hidden=!profile||inspection;$('session-check').disabled=busy;
  $('session-stop').hidden=!busy;$('session-stop').disabled=s?.job?.state!=='running';
  $('session-auto').hidden=!s?.active;
  $('session-auto').disabled=busy||!s?.active||inspection;
  const capped=s?.supervised_poll_limit!=null&&s.automatic_cycles>=s.supervised_poll_limit;
  $('session-auto').disabled||=capped;
  put('session-auto',capped?'Update limit reached':s?.automatic&&!s?.paused?'Pause updates':'Resume updates');
  $('connection-recovery').hidden=!profile||!needsCheck;
  $('recovery-inspection').hidden=!inspection;
  if(!inspection)$('recovery-inspected').checked=false;
  if(profile&&needsCheck){
    const unmatched=recovery?.unmatched_record;
    put('recovery-title',inspection?'Inspect before continuing':unmatched?'Recover a saved connection record':'Let’s check your connection');
    const open=(recovery?.interfaces||[]).some(r=>r.ownership==='unknown'&&r.connected===true&&!r.error&&r.age_seconds<30);
    put('recovery-summary',inspection?'Requests stopped for an equipment safety check. Confirm that you are present and the telescope is stationary before reading its connection state.':unmatched?'A saved connection record cannot be matched to this telescope. It has been preserved so another device is not disconnected by mistake.':open?'The telescope reports a connection this Asterielle session did not establish. Physical activity is separate from connection state.':'Asterielle cannot yet confirm its connection to this telescope. A read-only check will establish what the mount and camera report.');
    put('recovery-next',recovery?.other_interfaces?.length?'Open Equipment to review the interface that needs attention. This connection check covers only the mount and Telephoto.':inspection?'Review the steps below, confirm your inspection, then choose Check after inspection.':unmatched?'Select or rediscover the original telescope and check it first.':s?.error?'The last check did not finish. Check the address, power and Wi-Fi, then choose Check connection again.':'Choose Check connection. Closed connections make Connect available. If they remain open, follow the steps below.');
    $('recovery-record-help').hidden=!unmatched;
    const rows=(recovery?.interfaces||[]).map(r=>[r.interface.startsWith('telescope')?'Mount connection':'Camera connection',`${r.connected===true?'Reported connected':r.connected===false?'Reported disconnected':'Not established'} · ${r.ownership==='confirmed_local'?'opened here':r.ownership==='unknown'?'not owned by this session':'no local ownership'} · ${r.observed_at||'not read'}`]);
    rows.push(['Physical activity','Not established by a connection check'],['Service verification',profile.alpaca.management_verified?'Verified this backend run':'Needs verification']);
    $('recovery-facts').replaceChildren(...rows.map(([name,value])=>{const row=document.createElement('div');row.append(node('dt',name),node('dd',value));return row;}));
  }
  put('connection-banner',!profile?'Add a telescope in Telescope Setup, or start with Night Planner.':needsCheck?'Your next step: check the connection. See the recovery card above.':hasOwned&&!s?.active?'Connected through the backend. Observatory telemetry updates have not been started for this session.':state==='partial'?'Available equipment can be monitored independently.':hasOwned?(s?.polling==='paused'?'Updates paused. Your session remains open.':'Your equipment is connected. Choose targets in Night Planner.'):'Ready to open a new connection.');
  $('connection-banner').className='banner';$('connection-banner').hidden=!!profile&&needsCheck;
  if(!profile){
    put('source-chip','Live mode · choose a telescope');
    $('telemetry').replaceChildren();$('events').replaceChildren();
    for(const id of ['backend','camera-profile','telemetry-time','live-link-state','live-action-status','live-diagnostics','session-diagnostics'])put(id,'No live telescope selected.');
    put('telemetry-freshness','NOT READ');put('clock','Not observed');put('elapsed','Elapsed unavailable');put('frames','Frame counts unavailable');
    health([['Live session','Choose a telescope']]);
    equipment([['Your equipment','Add a telescope','Discover or manually verify its native Alpaca service in Telescope Setup.',true]]);
    put('setup-device','No remembered native Alpaca telescope. Discover or manually verify one in Telescope Setup.');
    put('health-updated','No hardware readings');put('target','Prepare your first live session');put('phase','NO ACQUISITION SESSION');
    put('session-description','Add a telescope, review your location and choose tonight’s targets.');
    $('session-progress').hidden=true;$('progress-label').hidden=true;
    put('preview-title','Your sky window');$('preview').hidden=true;$('preview-warning').hidden=true;$('preview-empty').hidden=false;
    $('preview').parentElement.classList.add('unavailable');document.querySelector('.watermark').hidden=true;
    put('preview-provenance','NO LIVE IMAGE');put('preview-reason','Add a telescope in Telescope Setup, or explore tonight’s sky in Night Planner.');
    put('telescope-title','Your telescope');put('device-model','Ready when you are');put('next-action','Discover your telescope, or start with the offline catalogue and plan your next night.');
    navigate();return;
  }
  const sensor=value(c.ccdtemperature,n=>`${n.toFixed(1)} °C`),camera=value(c.camerastate,n=>cameraStates[n]),mount=valid(m.slewing)&&m.slewing.value?'Moving':value(m.tracking,v=>v?'Tracking':'Not tracking');
  const interfaceRows=groups.filter(g=>g.device_type==='telescope'&&g.number===0||g.device_type==='camera'&&[0,1].includes(g.number)).map(g=>{
    const p=g.properties,connection=p.connected,label=g.device_type==='telescope'?'Mount · Telescope 0':`${g.number===0?'Telephoto':'Wide-angle'} camera · Camera ${g.number}`;
    const activity=g.device_type==='telescope'?valid(p.slewing)?(p.slewing.value?'Moving reported':'Stationary reported'):null:valid(p.camerastate)?cameraStates[p.camerastate.value]:null;
    const status=valid(connection)?connection.value?(activity?`Connected · ${activity}`:'Connected · activity unavailable'):'Disconnected':value(connection);
    return [label,status,owned.includes(`${g.device_type}:${g.number}`)?'Owned by this backend':'Read-only state · no local setter ownership'];
  });
  health([...interfaceRows,...(valid(c.ccdtemperature)?[['Camera sensor',sensor,'Camera 0 · sensor temperature, not ambient']]:[])]);
  const dates=groups.flatMap(g=>Object.values(g.properties)).filter(p=>p.state==='available'&&p.age_seconds!==null);
  const age=dates.length?Math.floor(Math.max(...dates.map(p=>p.age_seconds))):null;
  put('health-updated',`${fixture?'Synthetic peer':'Native Alpaca'} · ${!s?.active?'updates not started':s?.polling==='watching'?'automatic updates':s?.polling==='backoff'?'updates slowed':'updates paused'} · ${age===null?'no fresh readings':age+'s since oldest dynamic reading'}`);
  put('target',hasOwned?(valid(c.camerastate)&&c.camerastate.value===0?'Camera idle · ready to plan':'Your equipment session'):'Plan your next night');
  put('phase',hasOwned&&valid(c.camerastate)&&c.camerastate.value===0?'CAMERA IDLE':'PLANNING');
  put('session-description',hasOwned?'Choose your targets in Night Planner. Connecting has not started an imaging session.':'Build a plan offline while you prepare your connection.');
  put('elapsed','Elapsed unavailable');put('frames','Frame counts unavailable');
  $('session-progress').hidden=true;$('progress-label').hidden=true;
  put('next-action',needsCheck?'Keep planning while you check the connection. Your saved targets and observing site remain available offline.':hasOwned?'Your equipment is connected. Pick tonight’s targets in Night Planner, or review your setup. Acquisition is not started by connecting.':'Prepare your observing plan now. Connect your telescope when you are ready to monitor its equipment.');
  equipment([['Camera sensor',sensor,valid(c.ccdtemperature)?`Camera 0 · ${Math.floor(c.ccdtemperature.age_seconds)}s old · ${fixture?'synthetic peer':'native Alpaca'}`:'Connect Camera 0 to read its sensor.',!valid(c.ccdtemperature)],['Camera',camera,'Camera 0 · acquisition status',!valid(c.camerastate)],['Mount',mount,'Telescope 0 · read-only status',!valid(m.tracking)],...Object.entries(profile.device_telemetry?.fields||{}).filter(([key,p])=>['filter','dew_heater','battery','storage_free'].includes(key)&&p.last_success).map(([key,p])=>[p.label,['available','cached'].includes(p.state)&&p.age_seconds< p.fresh_for_seconds?`${p.value}${p.unit?' '+p.unit:''}`:p.state==='stale'?'Stale reading':'Temporarily unavailable',`${p.source} · ${p.received_at} · ${p.age_seconds}s old`,!['available','cached'].includes(p.state)]),['Driver coordinates',valid(m.rightascension)&&valid(m.declination)?`${m.rightascension.value.toFixed(3)} h / ${m.declination.value.toFixed(2)}°`:'Unavailable',`${value(m.equatorialsystem,n=>systems[n])} · physical pointing unverified`,!valid(m.rightascension)]]);
  $('device-model').hidden=profile.name.toLowerCase().includes(profile.model_name.toLowerCase());
  put('preview-title','Live image');put('preview-provenance','NO IMAGE');document.querySelector('#preview-empty h3').textContent='No image yet';
  put('preview-reason','No camera image is available for this session.');
  put('setup-device',`${profile.name} · ${profile.model_name} · ${profile.alpaca.management_verified?'management verified':'verification required'}. Connection and alignment are separate.`);
  put('session-diagnostics',JSON.stringify(s,null,2));
  navigate();
}
