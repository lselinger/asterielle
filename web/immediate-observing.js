// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {openPictureFrame,pictureFrame,observingFrame,imageIdentity} from '/picture-frame.js';
import {acquisitionField,acquisitionTargetId,appendTarget,createStore,formatDuration,visitGoalSeconds,loadPlanContext,observingDesignation,observingObjectives,validateLibraryManifest,withPlanWrite} from '/planner-model.js';
import {installPlannerPresence} from '/session-presence.js';
import {installTargetPictures} from '/target-pictures.js';
import {paintStorage} from '/observatory-storage.js';
import {sessionFetch} from '/browser-session.js';
import {installHeaterControl} from '/heater-control.js';
import {capturePreferencesKey,rememberFilterChoice} from '/observing-preferences.js';
const paintHeater=installHeaterControl(document.getElementById('observe-heater'),selection=>send('field_accessory',{kind:'heater',selection}));


const $ = id => document.getElementById('observe-'+id);
let configuredSite = null;
installFloatingPulse();

function installFloatingPulse(){
  const panel=$('pulse-panel'), trigger=$('pulse'), content=$('pulse-content');
  const move=$('pulse-move'), resize=$('pulse-resize'), close=$('pulse-close');
  const key='asterielle.observe.pulse.v1';
  let preferred=null, open=false, mounting=false, instrument, gesture;
  try{
    const saved=JSON.parse(sessionStorage.getItem(key));
    if(saved){
      open=saved.open===true;
      if(saved.rect?.length===4 && saved.rect.every(Number.isFinite))preferred=saved.rect;
    }
  }catch{/* The overlay works with browser storage disabled. */}
  function persist(){
    try{sessionStorage.setItem(key,JSON.stringify({open:!panel.hidden,rect:preferred}));}catch{}
  }
  function fit(rect){
    const edge=8, vw=document.documentElement.clientWidth, vh=document.documentElement.clientHeight;
    const [x,y,w,h]=rect||[Math.round(vw*.35),92,700,560];
    const width=Math.max(Math.min(290,vw-2*edge),Math.min(w,vw-2*edge));
    const height=Math.max(Math.min(240,vh-2*edge),Math.min(h,vh-2*edge));
    return [Math.max(edge,Math.min(x,vw-edge-width)),Math.max(edge,Math.min(y,vh-edge-height)),width,height];
  }
  function place(rect){
    const [left,top,width,height]=fit(rect);
    Object.assign(panel.style,{left:left+'px',top:top+'px',width:width+'px',height:height+'px'});
  }
  function show(value,focus=true){
    panel.hidden=!value;
    trigger.setAttribute('aria-expanded',String(value));
    persist();
    if(!value){
      if(focus)trigger.focus();
      return;
    }
    place(preferred);
    if(focus)close.focus();
    if(instrument||mounting)return;
    mounting=true;
    content.textContent='Opening Pulse…';
    import('/pulse.js').then(({mountPulse})=>{
      instrument=mountPulse(content,{fromObserve:true});
    }).catch(()=>{
      content.textContent='Pulse is unavailable. Close and reopen to retry.';
    }).finally(()=>{mounting=false;});
  }
  function currentRect(){
    const r=panel.getBoundingClientRect();
    return [r.left,r.top,r.width,r.height];
  }
  function offset(origin,handle,dx,dy){
    const [x,y,w,h]=origin;
    if(handle===move)return fit([x+dx,y+dy,w,h]);
    // Resize within the available room from the grip's drag-start origin.
    const limitW=document.documentElement.clientWidth-x-8;
    const limitH=document.documentElement.clientHeight-y-8;
    return fit([x,y,Math.min(w+dx,limitW),Math.min(h+dy,limitH)]);
  }
  for(const handle of [move,resize]){
    handle.addEventListener('pointerdown',event=>{
      if(event.button!==0||gesture)return;
      gesture={handle,id:event.pointerId,x:event.clientX,y:event.clientY,origin:currentRect()};
      handle.setPointerCapture(event.pointerId);
    });
    handle.addEventListener('pointermove',event=>{
      if(gesture?.handle!==handle||gesture.id!==event.pointerId)return;
      place(offset(gesture.origin,handle,event.clientX-gesture.x,event.clientY-gesture.y));
    });
    handle.addEventListener('lostpointercapture',()=>{
      if(gesture?.handle!==handle)return;
      preferred=currentRect();
      gesture=null;
      persist();
    });
    handle.addEventListener('keydown',event=>{
      const direction={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
      if(!direction)return;
      event.preventDefault();
      preferred=offset(currentRect(),handle,direction[0]*16,direction[1]*16);
      place(preferred);persist();
    });
  }
  trigger.onclick=()=>show(panel.hidden);
  close.onclick=()=>show(false);
  panel.addEventListener('keydown',event=>{if(event.key==='Escape'){event.stopPropagation();show(false);}});
  window.addEventListener('resize',()=>{if(!panel.hidden)place(preferred);});
  window.addEventListener('pagehide',event=>{if(!event.persisted)instrument?.close();});
  if(open)show(true,false);
}

const pictureHost = $('picture');
const targetPictures=installTargetPictures();
let displayedTarget;
const sessionPicture = pictureFrame(pictureHost,{preview:observingFrame,showIdentity:false});
const node = (tag, value) => {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  return element;
};
const phases = {
  disconnected:'Connect and choose a target.', connecting:'Connecting telescope…', ready:'Ready to observe', setup_required:'Verify the telescope mount before observing.',
  preparing:'Preparing the telescope…', acquiring:'Acquiring the target…', acquired:'Target acquired',
  focusing:'Focusing…', imaging:'Imaging', aligning:'Measuring polar alignment…', stopping:'Stopping…', stopped:'Imaging stopped',
  recovering:'Checking the previous telescope connection…',
  disconnecting:'Stowing and disconnecting…', failed:'The operation could not finish',
  action_required:'Check the telescope before continuing',
};
const stoppable = ['preparing','acquiring','focusing','configuring','imaging','aligning','stopping'];
let csrf, state, pending = false, polling = false, searchVersion = 0, networkError = '', lastCapture;
let actionVersion = 0, connectionError = '';
let planManifest, plannedVisit;
const visitParams=new URLSearchParams(location.search);
let visitContextPending=visitParams.has('entry');
let lastSource = null, replayIntent = null;
const checkControls = {'reject_trails':$('reject-trails'),'reject_clouds':$('reject-clouds')};
const exposureChecksKey='asterielle.recorded.exposure-checks.v1';
function exposureChecks(){
  return Object.fromEntries(Object.entries(checkControls).map(([key,control])=>[key,control.checked]));
}
try{
  const saved=JSON.parse(localStorage.getItem(exposureChecksKey));
  for(const [key,control] of Object.entries(checkControls)){
    if(typeof saved?.[key]==='boolean')control.checked=saved[key];
  }
}catch{/* Keep the defaults when browser storage is unavailable. */}
for(const control of Object.values(checkControls)){
  control.addEventListener('change',()=>{
    try{localStorage.setItem(exposureChecksKey,JSON.stringify(exposureChecks()));}catch{}
  });
}
const preferencesKey = capturePreferencesKey;

function retryEquipment(s) {
  return s?.source==='alpaca' && (s.phase==='action_required'||
    s.phase==='failed'&&(['recovery','disconnected'].includes(s.camera_link)||s.mount_link==='recovery'));
}

async function get(path, init = {}) {
  const response = await sessionFetch(path, {cache:'no-store',signal:AbortSignal.timeout(9000),...init});
  if (response.status === 401) throw Error('Sign-in expired. Reload this page to sign in again.');
  const body = await response.json();
  if (!response.ok) throw Error(body.error || 'Observatory unavailable.');
  return body;
}
async function send(action, fields = {}) {
  if (pending || !csrf) return;
  actionVersion++;
  pending = true; networkError = ''; paint();
  try {
    state = await get('/api/observe/v1', {
      method:'POST', headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},
      body:JSON.stringify({action,...fields}),
    });
    if (action === 'goto' || action === 'image') $('setup').open = false;
    if (action === 'target') {
      $('results').replaceChildren();
      $('search').value = '';
      $('search-note').textContent = '';
    }
  } catch (error) {
    networkError = error.message;
  } finally {
    pending = false; paint();
  }
}
function isPhysical() { return !['simulator','recorded'].includes(state?.source || $('source').value); }

const recordedProduct = (session, kind) => '/api/observe/v1/recorded/'+session+'/'+kind;
const productLabels = {actual:'View Actual preview',preview:'View stretched preview',fits:'Download linear integrated FITS',
  report:'Download session report',frames:'Download per-exposure results'};
function productLinks(container, session, kinds) {
  container.replaceChildren(...kinds.map(kind=>{
    const link=node('a', productLabels[kind]);
    link.href=recordedProduct(session,kind);
    const item=node('li');
    item.append(link);
    return item;
  }));
}
function paintRecorded(s, selected, busy) {
  const stats=(s.source==='recorded'||s.independent_stack)?s.stats:null, latest=s.recorded_frame, products=s.recorded_products || [];
  $('recorded').hidden=!selected;
  $('celestial').hidden=selected;
  const recordActive=s.source==='recorded'&&Boolean(busy);
  const blockedByEquipment=Boolean(s.source&&s.source!=='recorded');
  const requested=replayIntent || (recordActive?s.dataset:null);
  if(requested&&$('dataset').value!==requested) $('dataset').value=requested;
  if(recordActive&&$('recorded').dataset.session!==s.id) $('speed').value=String(s.replay_speed);
  $('recorded').dataset.session=s.id||'';
  $('dataset').disabled=Boolean(busy||replayIntent);
  $('speed').disabled=Boolean(busy);
  for(const [key,control] of Object.entries(checkControls)){
    control.disabled=Boolean(busy);
    if(recordActive && typeof s.exposure_checks?.[key]==='boolean')control.checked=s.exposure_checks[key];
  }
  const missing=!$('dataset').value||$('dataset').selectedOptions[0]?.disabled;
  $('start-recorded').disabled=!csrf||Boolean(busy||connectionError||blockedByEquipment||missing);
  $('start-recorded').textContent=recordActive?'Replay running':'Start Replay';
  const name=$('dataset').selectedOptions[0]?.textContent;
  const activeReplay=(s.observing_target?.name||'A replay')+' is running. Use Stop Replay in Session to end it.';
  $('recorded-next').textContent=recordActive?activeReplay:
    busy?'Stop the current observation before starting a replay.':
    blockedByEquipment?s.source==='simulator'?'Disconnect Simulator above to start this replay.':s.source==='alpaca'?'Release the camera above to start this replay.':'Use Stow & Disconnect above to start a replay. Replay itself never controls the telescope.':
    missing?'These originals are unavailable. Return to the Image Library or choose another dataset.':
    name?'Ready to replay '+name+'. Choose a speed, then select Start Replay.':'Choose an available dataset.';
  $('recorded-title').textContent=name&&replayIntent?'Replay '+name:'Recorded Sky';
  const archive=s.recorded_history || [];
  $('recorded-archive').hidden=!archive.length;
  const archiveKey=archive.map(row=>row.id).join(',');
  if ($('recorded-history').dataset.sessions!==archiveKey) {
    $('recorded-history').dataset.sessions=archiveKey;
    $('recorded-history').replaceChildren(...archive.map(row=>{
      const label=row.dataset?.name||row.dataset;
      const summary=node('summary',row.outcome==='interrupted'?label+' · Interrupted':
        label+' · '+new Date(row.ended_at).toLocaleString()+' · '+row.stats.accepted+' accepted');
      const links=node('ul');
      if(row.outcome==='interrupted'){
        const item=node('li'),library=node('a','Review saved originals in Sessions & Images');
        library.href='/imaging';
        item.append(library);links.append(item);
      }else productLinks(links,row.id,[...row.products,'report','frames']);
      const detail=node('details');
      const view=node('button','Open in Picture Frame');
      view.type='button';
      view.onclick=()=>openPictureFrame(row.id);
      detail.append(summary,links);
      if(row.products.includes('preview'))detail.append(view);
      const item=node('li');
      item.append(detail);
      return item;
    }));
  }
  $('recorded-products').hidden=(!s.independent_stack&&s.source!=='recorded')||!s.recorded_outcome;
  if (s.recorded_outcome && $('recorded-downloads').dataset.session!==s.id) {
    $('recorded-downloads').dataset.session=s.id;
    productLinks($('recorded-downloads'),s.id,[...products,'report','frames']);
  }
  $('recorded-details').hidden=!stats || Boolean(connectionError);
  if (!stats) return;
  const remaining=stats.discovered==null?null:Math.max(0,stats.discovered-(stats.processed||0));
  const period=stats.cadence_seconds/s.replay_speed;
  const eta=!s.recorded_outcome&&stats.processing_mean_seconds&&remaining!=null?
    Math.ceil(remaining*Math.max(period,stats.processing_mean_seconds)):null;
  $('recorded-queue').textContent=[
    stats.discovered==null?null:stats.discovered+' discovered',
    stats.delivered+' delivered', (stats.processed||0)+' processed',
    remaining==null?null:remaining+(s.recorded_outcome?' not processed':' remaining'),
    stats.cadence_seconds?stats.cadence_seconds+' s source cadence · '+s.replay_speed+'× replay':null,
    stats.elapsed_seconds==null?null:formatDuration(stats.elapsed_seconds)+' replay elapsed',
    eta==null?null:'about '+formatDuration(eta)+' remaining',
    'Queue '+stats.queue_depth+' / '+stats.queue_limit,
  ].filter(Boolean).join(' · ');
  $('recorded-frame').textContent=latest?[
    latest.accepted?'Last exposure accepted':latest.rejection,
    latest.processing_seconds+' s processing',
    latest.stars==null?null:latest.stars+' measured stars',
    latest.fwhm_px==null?null:'~'+latest.fwhm_px.toFixed(2)+' px FWHM',
    latest.background_adu==null?null:latest.background_adu+' ADU background',
    latest.registration_rms_px==null?null:latest.matches+' matches · '+latest.registration_rms_px.toFixed(2)+' px RMS',
    latest.rotation_deg==null?null:latest.rotation_deg.toFixed(3)+'° rotation',
    latest.trail?latest.trail.length_px+' px linear streak · '+Math.round(latest.trail.support*100)+'% support':null,
    latest.transparency_vs_recent==null?null:'Stellar flux '+Math.round(latest.transparency_vs_recent*100)+'% of recent',
    latest.offset_px?'Shift '+latest.offset_px.map(value=>value.toFixed(1)).join(', ')+' px':null,
  ].filter(Boolean).join(' · '):'';
  const final = {
    'running-mean':'Live preview uses the running mean. Final pixel rejection runs after the last exposure.',
    'processing':'Refining the final integration · running-mean preview remains available',
    'outside-memory-budget':'Running mean saved · frame geometry outside refinement memory budget',
    'complete':'Final integration complete · paired RGB sky offsets · equal exposure weights',
    'insufficient-exposures':'Running mean saved · fewer than eight accepted exposures',
    'cancelled':'Running mean retained · final pixel rejection was stopped',
    'unavailable':'Running mean retained · final pixel rejection was unavailable',
  }[stats.final_integration];
  $('recorded-integration').textContent=[
    final,
    stats.rejected_pixel_samples==null?null:stats.rejected_pixel_samples.toLocaleString()+' pixel samples excluded',
    stats.rejection_fraction==null?null:(100*stats.rejection_fraction).toFixed(3)+'% of registered samples',
    stats.integration_processing_seconds==null?null:formatDuration(stats.integration_processing_seconds)+' final processing',
  ].filter(Boolean).join(' · ');
  const reasons = Object.entries(stats.reasons||{}).map(([reason,count])=>count+' · '+reason);
  const list = $('recorded-rejections');
  if (list.textContent !== reasons.join('')) list.replaceChildren(...reasons.map(reason=>node('li',reason)));
}

function paint() {
  const s = state || {};
  document.dispatchEvent(new CustomEvent('asterielle:observe-phase',{detail:connectionError?'unavailable':s.phase || 'disconnected'}));
  const exposure = Number($(s.settings?.count != null ? 'field-seconds' : 'exposure')?.value);
  paintStorage($('storage'), connectionError ? null : s.storage, Number.isFinite(exposure) ? exposure : undefined);
  const inTerrestrial = s.phase === 'terrestrial';
  const busy = pending || s.busy || inTerrestrial;
  const connected = Boolean(s.source && s.source!=='recorded');
  const datasets=(s.recorded_datasets||[]).filter(entry=>entry.replayable!==false);
  const datasetSignature=JSON.stringify(datasets);
  if(datasets.length&&!$('source').querySelector('[value=recorded]'))$('source').add(new Option('Recorded Sky','recorded'));
  if($('dataset').dataset.signature!==datasetSignature){
    const selected=$('dataset').value;
    $('dataset').dataset.signature=datasetSignature;
    $('dataset').replaceChildren(...datasets.map(entry=>{
      const choice=new Option(entry.name+(entry.available===false?' · source unavailable':''),entry.id);
      choice.disabled=entry.available===false;
      return choice;
    }));
    if(datasets.some(entry=>entry.id===selected))$('dataset').value=selected;
  }
  if (s.indoor_available && !$('source').querySelector('[value=indoor]')) {
    $('source').add(new Option('Indoor Hybrid','indoor'));
    if (!connected && $('source').value === 'telescope') $('source').value = 'indoor';
    $('source').querySelector('[value=telescope]').remove();
  }
  if(!s.source&&$('source').value!=='recorded')
    $('source').value=s.operating_context?.mode==='simulator'?'simulator':'alpaca';
  if (s.source && s.source !== lastSource) {
    $('source').value = s.source;
    $('attended').checked = false;
    $('field-clearance').checked = false;
    if (isPhysical()) $('setup').open = true;
  }
  lastSource = s.source;
  $('source').disabled = Boolean(!csrf || busy || connected || s.source==='recorded');
  $('device').disabled = Boolean(busy || connected);
  $('device-label').hidden = !isPhysical();
  $('add-equipment').hidden = connected || Boolean($('device').value);
  $('connect').textContent = connected ? 'Stow & Disconnect' : 'Connect';
  $('connect').disabled = !csrf || Boolean(busy) || (!connected && isPhysical() && !$('device').value);
  if (!s.source&&s.operating_context?.mode==='simulator') $('connect').textContent='Connect Simulator';
  if (s.source === 'simulator' || s.source === 'alpaca') $('connect').textContent =
    s.motion_stop_check?'Check mount position':s.partial_arm?'Stow & disconnect':retryEquipment(s)?'Retry connection':'Disconnect';
  if (s.source === 'alpaca') {
    const armStatus = {deploying:'Opening arm…', stopping_arm:'Checking stopped arm…', stowing:'Stowing arm…'}[s.phase];
    if (armStatus) $('connect').textContent = armStatus;
  }
  if (inTerrestrial) {
    $('connect').textContent = 'Return to Observe';
    $('connect').disabled = Boolean(!csrf || pending || s.busy);
  }
  const recovery = Boolean(s.recovery_profile && isPhysical());
  $('recovery').hidden = !recovery;
  $('recover').disabled = !csrf || Boolean(busy) || !$('recovery-confirm').checked;
  if (!recovery) $('recovery-confirm').checked = false;
  $('setup').hidden = !connected || !isPhysical();
  $('level').disabled = Boolean(busy || !connected || s.tracking === true);
  const level = s.level;
  const freshLevel = Date.now() - Date.parse(level?.observed_at);
  const hasLevel = Number.isFinite(freshLevel) && freshLevel>=0 && freshLevel<30000;
  $('level-dial').hidden = !hasLevel;
  if (hasLevel) {
    const scale = 42 / Math.max(.1, Math.hypot(level.x,level.y));
    $('level-bubble').style.left = (50+level.y*scale)+'%';
    $('level-bubble').style.top = (50+level.x*scale)+'%';
  }
  $('level-reading').textContent = hasLevel ? 'Relative sensor reading · adjust the tripod and check again.' :
    'Check the current level after adjusting the tripod.';
  const checkingLink=s.source==='telescope'&&s.telescope_link&&s.telescope_link!=='Connected';
  $('connection').textContent = s.phase === 'connecting' ? 'Connecting…' : s.phase === 'disconnecting' ? 'Disconnecting…' :
    recovery ? 'Recovery needed' :
    !connected ? 'Disconnected' :
    s.phase === 'terrestrial' ? 'Using the telescope in Terrestrial' :
    s.phase === 'action_required' ? 'Control needs attention' : s.source === 'simulator' ? (s.camera_link==='verified'?'Simulator connected':'Reconnecting virtual camera') : s.source==='alpaca' ? (s.camera_link==='verified'?(s.mount_link==='verified'?'Connected':s.mount_link==='disconnected'?'Camera only':'Check mount connection'):'Check equipment') :
    s.source==='telescope'&&!s.mount_mode ? 'Mount setup needs a reading' : checkingLink ? s.telescope_link : 'Connected';
  const source = s.source==='recorded' || replayIntent ? 'recorded' : s.source || $('source').value;
  document.body.dataset.observeSource=source;
  const recorded = source==='recorded';
  const recordedSession = s.source==='recorded';
  document.getElementById('equipment-heading').textContent=recorded?'Acquisition source':'Telescope';
  const recordedLeave=recorded && !connected;
  const reserveLeave=recordedLeave && (!recordedSession || Boolean(busy));
  $('connect').classList.toggle('observe-reserved-control',reserveLeave);
  $('connect').disabled ||= reserveLeave;
  $('add-equipment').hidden ||= recorded;
  if (recordedSession || recordedLeave) $('connect').textContent='Leave Recorded Sky';
  if (recorded && (!s.source || recordedSession)) $('connection').textContent='Recorded acquisition · no telescope used';
  paintRecorded(s, recorded, busy);
  const field = source==='alpaca';
  $('field').hidden=!field;
  const astrometry=$('astrometry'), virtualAstrometry=s.source==='simulator';
  astrometry.hidden=!s.can_verify_field && !(virtualAstrometry && (s.field_solution||s.virtual_optics));
  astrometry.querySelector('summary').textContent=virtualAstrometry?'Virtual pointing and focus':'Verify sky pointing';
  for(const element of astrometry.querySelectorAll('[data-physical-verification]'))element.hidden=virtualAstrometry;
  if(virtualAstrometry&&s.virtual_optics&&astrometry.dataset.virtualPhase!==s.phase){
    astrometry.dataset.virtualPhase=s.phase;
    astrometry.open=['acquiring','focusing'].includes(s.phase);
  }
  $('field-verify').disabled=!csrf||busy||!s.can_verify_field;
  const solution=s.field_solution;
  $('field-solution').textContent=solution?.state==='verified'
    ? (source==='simulator'?'Synthetic pointing frame · ':'')+'Measured centre (J2000) · RA '+solution.ra_degrees.toFixed(4)+'° · Dec '+solution.dec_degrees.toFixed(4)+'° · '+
      solution.stars+' matched HYG stars · '+solution.rms_px.toFixed(2)+' px RMS · '+solution.offset_arcmin.toFixed(2)+'′ from '+solution.seed+
      (Number.isFinite(solution.initial_offset_arcmin)?' · Initial error '+solution.initial_offset_arcmin.toFixed(2)+'′':'')
    : solution?.state==='checking'?'Matching catalogue stars…':solution?.reason||'';
  const staleCamera=field && s.source==='alpaca' && s.camera_link!=='verified';
  const cameraStatus=s.partial_arm?'Arm stopped partway · use Stow & disconnect':s.camera_link==='recovery'?'Camera ownership needs review in Equipment':'Waiting for a fresh camera readback';
  if(staleCamera && !busy) $('connection').textContent=cameraStatus;
  if(inTerrestrial) $('connection').textContent=s.busy?'Returning to Observe…':'Telescope in Terrestrial';
  const enc=s.encoder_report||{};
  const lastRead=Date.parse(enc.read_at);
  const encoderFields=[({0:'Alt/Az',1:'Equatorial',2:'German equatorial'})[enc.alignmentmode],
    enc.athome===true?(s.partial_arm?'Home switch on':'At home'):enc.athome===false?'Away from home':null,
    Number.isFinite(enc.altitude)?'altitude encoder '+enc.altitude.toFixed(2)+'°':null,
    enc.tracking===false?'tracking off':enc.tracking===true?'tracking on':null].filter(Boolean);
  $('encoder').hidden=!encoderFields.length||s.source!=='alpaca';
  $('encoder').textContent=(Date.now()-lastRead<30000?'Mount readback':'Previous mount readback')+' · '+encoderFields.join(' · ');
  $('field-check').hidden=s.source!=='alpaca'||busy||s.camera_link==='recovery';
  $('field-check').disabled=!csrf||busy;
  $('field-stow').disabled=!csrf||s.source!=='alpaca'||(busy?!(s.camera_preview&&s.camera_preview.state!=='stopping'&&['terrestrial_preview','nudging'].includes(s.phase)):!(['ready','stopped','failed'].includes(s.phase)||s.pointing_hold_stow));
  $('field-abort').hidden=!field||!busy||!s.independent_stack||!['imaging','preparing'].includes(s.phase);
  $('field-start').disabled=!csrf||staleCamera||!field||s.source!=='alpaca'||Boolean(busy)||!['ready','stopped'].includes(s.phase);
  paintHeater(s.heater,csrf&&!busy&&['ready','stopped'].includes(s.phase)&&s.camera_link==='verified',s.source==='alpaca');
  $('filter').disabled=Boolean(busy);
  const accessoryReady=field&&!staleCamera&&s.source==='alpaca'&&!busy&&['ready','stopped'].includes(s.phase);
  for (const id of ['read-wheel','read-focus']) $(id).disabled=!accessoryReady;
  const wheel=s.filterwheel,signature=JSON.stringify(wheel||null);
  if ($('wheel').dataset.readback!==signature) {
    $('wheel').dataset.readback=signature;
    $('wheel').replaceChildren(...(wheel?.names||[]).map(name=>new Option(name,name)));
    if(wheel) $('wheel').value=wheel.name;
  }
  $('apply-wheel').disabled=$('wheel').disabled=!accessoryReady||!wheel;
  const focus=s.focuser;
  $('focus-position').textContent=focus?['Position '+focus.position,focus.manual_focus_status].filter(Boolean).join(' · '):'';
  $('focus-minus').disabled=!accessoryReady||!focus?.manual_steps?.includes(-10);
  $('focus-plus').disabled=!accessoryReady||!focus?.manual_steps?.includes(10);
  const fieldPointing=field&&s.independent_pointing_available;
  $('virtual-guide').hidden=source!=='simulator';
  $('virtual-equipment').hidden=source!=='simulator'||Boolean(connected);
  $('field-point-controls').hidden=!fieldPointing;
  $('field-dither').closest('label').hidden=!s.dither_available;
  if(!s.dither_available)$('field-dither').checked=false;
  $('native-capture').hidden=field;
  $('native-preferences').hidden=field;
  const siteName=s.field_site_selected||configuredSite;
  $('field-location').hidden=Boolean(siteName);
  $('field-use-location').disabled=Boolean(!csrf||busy||!fieldPointing);
  $('field-location-status').textContent=siteName?'Observing from '+siteName+'.':'';
  $('field-clearance').disabled=!siteName||Boolean(busy);
  const canPoint=fieldPointing&&csrf&&!staleCamera&&!busy&&s.target&&
    siteName&&$('field-clearance').checked&&['ready','stopped'].includes(s.phase);
  $('field-goto').disabled=!canPoint||Boolean(s.tracking);
  $('field-image').disabled=!canPoint||Boolean(s.tracking&&s.verified_field_target?.id!==s.target.id);
  $('field-pointing').hidden=!fieldPointing||!s.commanded_target;
  $('field-pointing').textContent=s.commanded_target?s.commanded_target.name+' · '+s.pointing_evidence:'';
  $('celestial').hidden ||= field&&!fieldPointing;
  if(field&&s.source==='alpaca'&&[1,2].includes(enc.alignmentmode))
    $('connection').textContent='Telescope connected in equatorial mode. Alignment is unchanged. Target imaging in this mode is not qualified for this Alpha.';
  $('setup').hidden ||= field;
  $('field-stow').hidden=!connected;
  $('field-current').open ||= field&&!fieldPointing&&s.source==='alpaca'&&s.phase==='ready';
  $('source-note').textContent = {
    recorded:'Recorded Sky · real images, replayed acquisition',
    alpaca:s.field_simulated?'Qualification fixture · simulated mount':'',
    indoor:'Indoor Hybrid · real telescope, emulated sky',
    simulator:'Simulator · synthetic sky and camera',
    telescope:'Astronomical imaging · real telescope and sky',
  }[source] || '';
  $('source-note').hidden = !$('source-note').textContent || (!connected && !s.indoor_available && !recorded);
  const eq = s.mount_mode==='EQ', rehearsal = s.source==='simulator' || s.source==='indoor';
  const canSetMode = (rehearsal || s.eq_qualification && $('attended').checked) &&
    !busy && ['ready','stopped'].includes(s.phase);
  $('alignment-setup').hidden = !connected || field;
  $('mount-mode').textContent = s.mount_mode ?
    (rehearsal ? 'Rehearsal mount · ' : 'Telescope mount · ')+s.mount_mode+
      (s.source==='indoor' && s.native_mount_mode ? ' · Physical mount '+s.native_mount_mode : '') :
    'Mount mode unavailable. Check level to read the telescope.';
  $('eq-guide').hidden = !eq && !canSetMode && s.source!=='telescope';
  $('eq-guide').textContent = rehearsal ?
    'Rehearse the mount setup and alignment here. Indoor Hybrid keeps the physical mount in its existing mode.' :
    'Secure an EQ wedge on a level tripod, tilt the mount axis to your site latitude, and aim toward the celestial pole. Check the full alignment sweep for clearance.';
  $('use-eq').disabled = !canSetMode || eq;
  $('use-altaz').disabled = !canSetMode || s.mount_mode==='Alt/Az';
  $('measure-alignment').disabled = !canSetMode || !eq;
  const alignment=s.alignment;
  $('virtual-wedge').hidden=s.source!=='simulator'||!eq||!alignment||alignment.ready;
  $('virtual-wedge').disabled=Boolean(busy);
  $('recheck-alignment').disabled = !canSetMode || !eq || !alignment;
  $('alignment-result').hidden = !eq;
  $('alignment-result').textContent = !alignment ? 'Polar alignment has not been measured.' :
    (alignment.source==='emulated'?'Emulated alignment · ':'Firmware measurement · ')+
    (alignment.ready?'Within 1° on both axes.':rehearsal?'Simulate a wedge adjustment and recheck.':'Adjust the wedge and recheck.')+
    ' Azimuth correction '+(-alignment.azimuth).toFixed(2)+'° · Altitude correction '+(-alignment.altitude).toFixed(2)+'°.';
  $('selection').hidden = !s.target;
  if(s.target?.id!==displayedTarget){
    displayedTarget=s.target?.id;
    const host=$('target-picture');host.replaceChildren();
    if(s.target){
      const view=node('div');host.append(view);
      targetPictures.present(s.target,view).catch(()=>view.remove());
    }
  }
  const designation=observingDesignation(s.target);
  $('target-name').textContent=[s.target?.name,designation].filter(Boolean).join(' · ');
  const fieldId=$('field-diagnostic');
  fieldId.hidden=!s.target?.id?.startsWith('FIELD:');
  fieldId.textContent=fieldId.hidden?'':'Saved field identifier · '+s.target.id;
  $('visibility').hidden = !s.visibility;
  if (s.visibility) {
    $('visibility').textContent = 'Calculated at target selection · Alt '+s.visibility.altitude_degrees.toFixed(1)+'° · Az '+s.visibility.azimuth_degrees.toFixed(1)+'°'+(s.visibility.horizon_degrees==null?'':' · Virtual horizon '+s.visibility.horizon_degrees.toFixed(1)+'°');
  }
  const virtualOptics=s.source==='simulator'?s.virtual_optics:null;
  const virtualFigure=$('virtual-optics');
  virtualFigure.hidden=!virtualOptics||Boolean(s.stack_revision);
  virtualFigure.textContent=virtualOptics?'Synthetic · '+virtualOptics.label:'';
  const archiveReference=$('archive-reference');
  archiveReference.hidden=true;
  if(source==='simulator'&&s.target?.id){
    const normalize=value=>value.toLowerCase().replace(/\b(?:nebula|galaxy)\b/g,'').replace(/[^a-z0-9]/g,'');
    const names=[normalize(s.target.name),normalize(s.target.id)].filter(Boolean);
    const reference=s.recorded_datasets?.find(row=>row.available!==false&&row.native_products?.includes('preview')&&
      [row.name.split(' · ')[0],row.native_metadata?.object,row.native_metadata?.target]
        .some(candidate=>typeof candidate==='string'&&names.includes(normalize(candidate))));
    if(reference){
      archiveReference.hidden=false;
      archiveReference.textContent='Open archived '+s.target.name+' observation';
      archiveReference.onclick=()=>openPictureFrame('native:'+reference.id);
    }
  }
  $('results-heading').textContent=source==='simulator'?'Virtual observation results':'Recorded Sky results';
  const eqBlocked = eq && (s.source==='telescope' && !s.eq_qualification || !alignment?.ready);
  const mountMissing=s.source==='telescope'&&!s.mount_mode;
  const ready = !mountMissing && !checkingLink && connected && !busy && !connectionError && !eqBlocked && s.phase !== 'action_required' && (!isPhysical() || $('attended').checked);
  $('goto').hidden = field;
  $('image').hidden = field;
  $('virtual-stow').hidden=s.source!=='simulator' || s.encoder_report?.athome!==false;
  $('virtual-stow').disabled=Boolean(busy);
  $('goto').disabled = !ready || !s.target || visitContextPending;
  $('image').disabled = !ready || !s.target || visitContextPending;
  $('plan').disabled = !s.target;
  $('plan').textContent='Add to plan';
  $('search').disabled = Boolean(busy);
  const filterMatches = s.verified_filter === ($('filter').value==='lp'?'LP':'IR/CUT');
  const outdoorFirst = s.source === 'telescope' && !(s.imaging_unlocked && filterMatches && s.target?.id===s.acquired_target);
  $('action-hint').textContent = field ? (busy||canPoint?'':!siteName?'Choose your observing location above.':'Confirm the outdoor setup before starting.') : !connected ? 'Connect a telescope or Simulator to observe this target.' :
    busy ? '' : s.phase === 'action_required' ? (s.motion_stop_check ?
      'Check the mount position above to restore control after the interrupted movement.' : recovery ? 'Use Recover Control above to check the previous connection.' : 'Open Technical diagnostics to check recovery.') :
    mountMissing ? 'Check level to verify the telescope mount mode.' :
    checkingLink ? 'Waiting for a fresh telescope response. Use Check level if this continues.' :
    isPhysical() && !$('attended').checked ? 'Confirm Physical setup before moving the telescope.' :
    eqBlocked ? (s.source==='telescope'&&!s.eq_qualification?'EQ imaging is available in the isolated qualification profile.':'Measure and recheck alignment first.') :
    outdoorFirst ? 'First outdoor run uses 10-second exposures and up to three minutes of stacking.' : '';
  for (const option of $('exposure').options) option.disabled =
    outdoorFirst && option.value !== '10' || option.value==='60' && !eq;
  if (connected && $('exposure').selectedOptions[0]?.disabled) $('exposure').value = '10';
  for (const option of $('goal').options) option.disabled = outdoorFirst && ['5','30','custom'].includes(option.value);
  if ($('goal').selectedOptions[0]?.disabled) $('goal').value = '';
  $('minutes-label').hidden = $('goal').value !== 'custom';
  $('stop').hidden = !stoppable.includes(s.phase);
  $('stop').disabled = pending || s.phase === 'stopping';
  $('stop').textContent = recordedSession ? 'Stop Replay' : s.phase === 'imaging' ? 'Stop Imaging' : s.phase==='aligning'?'Cancel alignment':'Stop';
  $('phase').textContent = connectionError ? 'Reconnecting…' : s.status || ((phases[s.phase] || phases.disconnected) +
    (s.observing_target && !['ready','disconnected','connecting'].includes(s.phase) ? ' · '+s.observing_target.name : ''));
  $('phase').dataset.phase = s.phase || 'disconnected';
  if (s.phase==='stopped') $('phase').textContent=recordedSession?
    (s.recorded_outcome==='completed'?'Replay complete · saved stack':'Replay stopped · saved session'):
    'Imaging stopped · completed session';
  if(s.source==='simulator'&&s.phase==='stopped'){
    $('phase').textContent=s.recorded_outcome==='completed'?'Virtual observation complete · stack saved':
      s.recorded_outcome==='stopped'?'Virtual observation stopped · completed frames retained':'Virtual observation stopped';
  }
  const stages={filter:'Verify filter',deploy:'Deploy',slew:field?'Deploy & slew':'Slew',centre:'Centre',
    focus:'Focus',capture:'Capture',finish:'Complete',stow:'Stow'};
  const sequence=$('sequence'), steps=Object.entries(s.observing_sequence||{}).filter(([,result])=>result!=='skipped');
  const sequenceSignature=JSON.stringify(steps);
  sequence.hidden=!steps.length;
  if(sequence.dataset.steps!==sequenceSignature){
    sequence.dataset.steps=sequenceSignature;
    sequence.replaceChildren(...steps.map(([step,result])=>{
      const item=node('li',stages[step]), symbol=node('span',{done:'✓',active:'●',interrupted:'!',pending:'○'}[result]);
      symbol.setAttribute('aria-hidden','true');item.prepend(symbol);
      item.dataset.result=result;
      item.setAttribute('aria-label',stages[step]+', '+result);
      if(result==='active')item.setAttribute('aria-current','step');
      return item;
    }));
  }
  const elapsed=s.stats?.elapsed_real_seconds;
  $('session-clock').hidden=s.source!=='simulator'||!s.observing_sequence;
  const simulatedTime=s.stats?.integration_seconds;
  $('session-clock').textContent=[
    simulatedTime>0?formatDuration(simulatedTime)+' simulated integration':null,
    elapsed==null?null:elapsed+' s real capture elapsed',
    'Accelerated simulation',
  ].filter(Boolean).join(' · ');
  if (recorded && !recordedSession && !busy) $('phase').textContent=connected?'An observing connection is still open.':'Ready for replay';
  if (field && s.phase==='ready') $('phase').textContent=staleCamera?cameraStatus:'Camera connected · idle';
  if (field && s.phase==='stopped') $('phase').textContent=s.stats?.accepted?'Field capture ended · saved integration':'Field capture ended · inspect exposure results';
  if (checkingLink && s.phase==='ready') $('phase').textContent='Checking telescope connection…';
  if (!recorded && !s.source && s.phase==='disconnected') $('phase').textContent=s.captures?.length ? 'Disconnected · previous images are available below' : 'Disconnected · connect to begin';
  if(s.phase==='disconnected' && s.stow_evidence) $('phase').textContent='Last equipment release · '+s.stow_evidence;
  const settings = s.settings;
  const hasSettings = settings && ['preparing','acquiring','focusing','imaging','stopping','stopped'].includes(s.phase);
  $('session-settings').hidden = !hasSettings;
  if (hasSettings) $('session-settings').textContent = (s.source==='indoor'?'Emulated ':'')+settings.seconds+' s subexposures requested · '+
    (settings.minutes ? formatDuration(60*settings.minutes)+' goal' : s.source==='telescope'?'Bounded first stack':'Until stopped');
  if (hasSettings && field) $('session-settings').textContent=settings.count===0
    ? settings.seconds+' s exposures until Stop' : settings.count+' requested × '+settings.seconds+' s';
  if(s.requested_filter&&s.observing_sequence){
    const label=s.requested_filter==='lp'?'LP':'IR/CUT';
    const status=s.verified_filter?' · '+s.verified_filter+' verified for the latest exposure':
      ' · '+label+' requested, '+(['failed','stopped','action_required'].includes(s.phase)?'unverified':'awaiting verification');
    $('session-settings').textContent=(hasSettings?$('session-settings').textContent:'Filter')+status;
    $('session-settings').hidden=false;
  }
  const equipmentError = s.error === 'camera_connection_ambiguous'
    ? 'Camera connection unconfirmed. Check live equipment readings and any other controller before using Recover Control.'
    : s.error;
  $('error').textContent = (recordedSession ? '' : connectionError) || networkError || equipmentError || '';
  $('error').hidden = !$('error').textContent;
  const historical = !s.source || Boolean(connectionError) || ['stopped','failed'].includes(s.phase);
  $('evidence').textContent = historical ? '' : [s.acquisition_evidence, s.capture_evidence,
    s.tracking === true ? (s.source === 'simulator' ? 'Simulated tracking on' : 'Tracking on') : null,
    s.mount_mode, typeof s.focus_evidence==='object'&&s.focus_evidence ? 'Virtual focus step '+s.focus_evidence.position : s.focus_evidence,
    s.movement_evidence ? 'Measured indoor turn '+Math.abs(s.movement_evidence.azimuth_delta).toFixed(3)+'°' : null].filter(Boolean).join(' · ');
  $('evidence').hidden = !$('evidence').textContent;
  const keepImage = recordedSession || Boolean(s.independent_stack);
  const preview = !historical || keepImage ? observingFrame(s,'artistic') : null;
  pictureHost.hidden = !keepImage && !preview && !steps.length;
  pictureHost.classList.toggle('observe-sequence-view',Boolean(steps.length));
  $('picture-hint').hidden = !preview;
  sessionPicture.update(historical && !keepImage ? {} : s);
  const identity = historical && !keepImage ? '' : imageIdentity(s);
  $('session-identity').textContent = identity;
  $('session-identity').hidden = !identity;
  const stats = s.stats;
  const pointingOnly = field && s.observing_sequence && !Object.hasOwn(s.observing_sequence,'capture');
  $('stats').hidden = !stats || pointingOnly || (historical && !keepImage) || (!recordedSession && Boolean(connectionError));
  if (stats) {
    const total = stats.accepted != null && stats.rejected != null ? stats.accepted+stats.rejected : null;
    const prefix=s.source==='simulator'?'':keepImage?'Independent ':s.source==='telescope'?'Native ':'';
    const nominal=Number.isFinite(stats.nominal_integration_seconds);
    const rows = [['accepted','Accepted',stats.accepted,prefix],['rejected','Rejected',stats.rejected,prefix],
                  ['nominal',nominal?'Nominal accepted':'Requested integration',nominal?
                      formatDuration(stats.nominal_integration_seconds)+' · '+stats.nominal_accepted+' unique accepted exposures':
                      stats.integration_seconds==null && stats.requested_integration_seconds?
                        formatDuration(stats.requested_integration_seconds)+' requested · shutter time unavailable':null],
                  ['acceptance','Acceptance',total ? Math.round(100*stats.accepted/total)+'%' : null],
                  ['integration',nominal?'Device-timed integration':'Integration',stats.integration_seconds == null ? null : formatDuration(stats.integration_seconds)]];
    for (const [key,label,value,scope=''] of rows) {
      let metric = $('stats').querySelector('[data-metric="'+key+'"]');
      if (!metric) {
        metric=node('div');
        metric.dataset.metric=key;
        metric.append(node('dt'),node('dd'));
        $('stats').append(metric);
      }
      metric.hidden=value==null;
      const term=(stats.emulated?'Simulated ':'')+(scope?scope+label.toLowerCase():label);
      if(metric.firstChild.textContent!==term) metric.firstChild.textContent=term;
      const reading=value==null?'':String(value);
      if(metric.lastChild.textContent!==reading) metric.lastChild.textContent=reading;
    }
  }
  const captures = s.captures || [];
  $('originals').hidden = !captures.length;
  document.getElementById('originals-heading').textContent = historical ? 'Images from previous session' : 'Images';
  $('archive-note').textContent = s.archive_note || '';
  $('archive-note').hidden = !s.archive_note;
  $('verify-stack').hidden = s.source!=='telescope' || s.stack_ready!==true || s.phase!=='stopped';
  $('verify-stack').disabled = Boolean(busy);
  const captureKey = captures.map(c=>c.id).join(',');
  if (lastCapture !== captureKey) {
    lastCapture = captureKey;
    $('captures').replaceChildren(...captures.slice(-4).reverse().map(capture=>{
      const item = node('li');
      const kind = s.source==='simulator'?'simulated':capture.source==='alpaca'?'telescope':capture.source==='physical_indoor'?'indoor':capture.source==='tracked_exposure'?'tracked':'saved';
      const download = node('a', 'Download '+kind+' FITS');
      download.href = capture.file && s.source==='simulator'
        ? recordedProduct(s.id,'original')+'?'+new URLSearchParams({file:capture.file})
        : '/api/captures/v1/'+capture.id+'/fits';
      item.append(download);
      if (capture.width && capture.height) item.append(' · '+capture.width+' × '+capture.height);
      return item;
    }));
  }
}
async function refresh() {
  if (pending || polling) return;
  polling = true;
  const version = actionVersion;
  try {
    const next = await get('/api/observe/v1');
    if (!pending && actionVersion === version) state = next;
    connectionError = '';
  } catch (error) {
    connectionError = 'Reconnecting to Asterielle. '+error.message;
  } finally {
    polling = false; paint();
  }
}
async function search() {
  const query = $('search').value.trim(), generation = ++searchVersion;
  if (!query) {
    $('results').replaceChildren(); $('search-note').textContent = ''; return;
  }
  try {
    const result = await get('/api/catalogue/v1/search?'+new URLSearchParams({q:query,page_size:8}));
    if (generation !== searchVersion) return;
    $('results').replaceChildren(...result.targets.map(target=>{
      const item = node('li'), button = node('button',target.name+' · '+target.id);
      button.type = 'button'; button.onclick = ()=>send('target',{target_id:target.id}); item.append(button); return item;
    }));
    $('search-note').textContent = result.targets.length ? '' : 'No suitable target found in the offline catalogue.';
  } catch (error) {
    if (generation === searchVersion) $('search-note').textContent = error.message;
  }
}
if(location.hash==='#observe-virtual-guide')$('virtual-guide').open=true;
function settings() {
  const goal = $('goal').value;
  return {
    seconds:Number($('exposure').value), minutes:goal==='custom'?Number($('minutes').value):goal?Number(goal):null,
    filter:$('filter').value, focus:$('focus').checked, save_subs:$('subs').checked,
  };
}
function rememberSettings() {
  const value = settings();
  if (!Number.isInteger(value.seconds) ||
      (value.minutes !== null && (!Number.isInteger(value.minutes) || value.minutes<1 || value.minutes>1440))) return;
  try { localStorage.setItem(preferencesKey, JSON.stringify(value)); } catch {}
}
function restoreSettings() {
  let value;
  try { value = JSON.parse(localStorage.getItem(preferencesKey)); } catch {}
  if (!value || ![10,20,30,60].includes(value.seconds) || !['ircut','lp'].includes(value.filter) ||
      typeof value.focus!=='boolean' || typeof value.save_subs!=='boolean' ||
      (value.minutes!==null && (!Number.isInteger(value.minutes) || value.minutes<1 || value.minutes>1440))) return;
  $('exposure').value = String(value.seconds);
  $('filter').value = value.filter;
  $('focus').checked = value.focus;
  $('subs').checked = value.save_subs;
  $('goal').value = value.minutes===null ? '' : [1,5,30].includes(value.minutes) ? String(value.minutes) : 'custom';
  if ($('goal').value==='custom') $('minutes').value = String(value.minutes);
}
async function addToPlan() {
  try {
    planManifest ||= validateLibraryManifest(await get('/api/catalogue/v1/manifest'));
    const store = createStore(localStorage,planManifest), plan = store.state;
    const selected=plan.plans.find(item=>item.id===plan.selected_plan_id);
    if(observingObjectives(selected).some(group=>group.id===state.target.id)){
      const link=node('a','Already in plan · Open objective to add a visit');
      link.href='/planner?plan='+encodeURIComponent(selected.id)+'#plan';
      $('search-note').replaceChildren(link);
      return;
    }
    appendTarget(plan,state.target,planManifest);
    const active=plan.plans.find(row=>row.id===plan.selected_plan_id);
    active.items.at(-1).capture={filter:$('filter').value,seconds:active.items.at(-1).capture?.seconds??null};
    await withPlanWrite(()=>store.save(plan));
    $('search-note').textContent = state.target.name+' added to your plan.';
  } catch (error) {
    $('search-note').textContent = error.message;
  }
}
const accessory=(kind,selection=null)=>send('field_accessory',{kind,selection});
$('read-wheel').onclick=()=>accessory('filterwheel');
$('apply-wheel').onclick=()=>{
  const name=$('wheel').value,filter=({'IR/CUT':'ircut',IR:'ircut',LP:'lp'})[name];
  if(filter){$('filter').value=filter;rememberSettings();}
  accessory('filterwheel',name);
};
$('read-focus').onclick=()=>accessory('focuser');
$('focus-minus').onclick=()=>accessory('focuser',-10);
$('focus-plus').onclick=()=>accessory('focuser',10);
$('field-stow').onclick = () => {
  if(state?.pointing_hold_stow){
    if(window.confirm('Confirm the telescope and its folding path are clear. Recover the mount and stow?'))send('field_stow',{attended:true});
    return;
  }
  const pose=state?.encoder_report;
  const alreadyHome = !state?.partial_arm && pose?.athome===true && pose.tracking===false &&
    pose.slewing===false && pose.altitude>=-90 && pose.altitude<=-89;
  const attended = !alreadyHome && window.confirm('Is the telescope arm clear to fold?');
  if (alreadyHome || attended) send('field_stow',{attended});
};
$('field-use-location').onclick = () => send('field_location',{timezone:Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC'});
$('field-check').onclick = () => send('field_check');
$('field-clearance').onchange = paint;
$('virtual-equipment').onclick=event=>{
  event.stopPropagation();
  const hud=document.querySelector('.observatory-hud');
  if(hud){
    hud.open=true;
    hud.querySelector('.hud-mode-menu').open=true;
    requestAnimationFrame(()=>hud.querySelector('#operating-virtual-model:not([disabled])')?.focus({preventScroll:true}));
  }
};
$('field-goto').onclick = () => send('field_goto',{setup_confirmed:$('field-clearance').checked});
$('field-image').onclick = () => send('field_image',{
  setup_confirmed:$('field-clearance').checked,filter:$('filter').value,seconds:Number($('target-seconds').value),
  count:Number($('target-count').value),autofocus:$('field-autofocus').checked,dither:$('field-dither').checked
});
$('field-abort').onclick = () => send('field_abort');
$('field-start').onclick = () => send('field_capture',{seconds:Number($('field-seconds').value),count:Number($('field-count').value)});
$('start-recorded').onclick = () => send('recorded_start',{dataset:$('dataset').value,speed:Number($('speed').value),...exposureChecks()});
$('connect').onclick = () => state?.phase==='terrestrial' ? send('terrestrial_return') : state?.motion_stop_check ? send('field_check_stop') :
  state?.partial_arm ? $('field-stow').click() :
  retryEquipment(state)
  ? send('connect',{source:'alpaca',profile_id:$('device').value})
  : state?.source ? send('disconnect') :
  send('connect',{source:$('source').value,profile_id:isPhysical()?$('device').value:null});
$('recover').onclick = () => send('recover',{profile_id:state.recovery_profile,source:$('source').value==='alpaca'?'alpaca':'telescope',setup_confirmed:$('recovery-confirm').checked});
$('recovery-confirm').onchange = paint;
$('virtual-stow').onclick = () => send('field_close_arm',{attended:false});
$('goto').onclick = () => send('goto',{settings:settings(),setup_confirmed:$('attended').checked});
$('image').onclick = async () => {
  if(visitContextPending)return;
  const chosen=settings(), payload={settings:chosen,setup_confirmed:$('attended').checked};
  if(plannedVisit&&state.source==='simulator'){
    try{
      if (!navigator.locks) throw Error('Linked acquisition requires browser locking. Use HTTPS or localhost.');
      // Keep plan writers out from the fresh visit read through server admission.
      return await withPlanWrite(async () => {
        const fresh=await loadPlanContext(get,visitParams,{resolveWindow:false});
        const planned=plannedVisit.item,actual=fresh.item;
        const field=acquisitionField(state.target);
        if(acquisitionTargetId(actual)!==state.target?.id||
           planned.duration_minutes!==actual.duration_minutes||
           planned.wall_budget!==actual.wall_budget||
           visitGoalSeconds(planned)!==visitGoalSeconds(actual)||
           planned.visit_revision!==actual.visit_revision||
           JSON.stringify(planned.capture)!==JSON.stringify(actual.capture)||
           JSON.stringify(field)!==JSON.stringify(plannedVisit.field)||
           (actual.capture?.filter&&actual.capture.filter!==chosen.filter)||
           (actual.capture?.seconds&&actual.capture.seconds!==chosen.seconds))
          throw Error('The selected field or settings differ from this visit. Reopen it from Mission Control, or open ordinary Observe to run independently.');
        payload.plan_visit={plan:fresh.plan.id,entry:actual.id,field,revision:actual.visit_revision??null};
        await send('image',payload);
      });
    }catch(error){networkError=error.message;paint();return;}
  }
  await send('image',payload);
};
$('field-verify').onclick = () => send('verify_field',{session_id:state.id,expected_target:$('expected-target').value.trim()});
$('verify-stack').onclick = () => send('verify_stack',{verified:true});
$('stop').onclick = () => send('stop');
$('level').onclick = () => send('level');
$('use-eq').onclick = () => send('mount_mode',{mode:'EQ',setup_confirmed:$('attended').checked});
$('use-altaz').onclick = () => send('mount_mode',{mode:'Alt/Az',setup_confirmed:$('attended').checked});
$('measure-alignment').onclick = () => send('polar_align',{recheck:false,setup_confirmed:$('attended').checked});
$('virtual-wedge').onclick = () => send('simulator_wedge');
$('recheck-alignment').onclick = () => send('polar_align',{recheck:true,setup_confirmed:$('attended').checked});
$('plan').onclick = addToPlan;
$('source').onchange = () => {
  if($('source').value!=='recorded'){
    replayIntent=null;
  }
  paint();
};
$('device').onchange = $('attended').onchange = $('dataset').onchange = paint;
$('recorded-cancel').onclick = () => {
  replayIntent=null;
  history.replaceState(null,'',location.pathname);
  if(!state?.source)$('source').value=state?.operating_context?.mode==='simulator'?'simulator':'alpaca';
  paint();
};
for (const field of ['exposure','filter','focus','subs','goal','minutes']) {
  $(field).onchange = () => { rememberSettings(); paint(); };
}
$('search').oninput = search;

async function start() {
  try {
    const [runtime,settings,inventory] = await Promise.all([
      get('/api/observe/v1'),get('/api/settings/v1'),get('/api/telescopes/v1'),
    ]);
    csrf = settings.csrf_token; state = runtime;
    configuredSite=settings.config.sites.find(site=>site.id===settings.config.active_site_id)?.name||null;
    installPlannerPresence(settings.config,csrf);
    for (const profile of inventory.devices.filter(p=>p.source==='alpaca'&&p.model_key==='s30-pro')) {
      $('device').add(new Option(profile.name,profile.id));
    }
    if (Array.from($('device').options).some(o=>o.value===inventory.selected_id)) $('device').value = inventory.selected_id;
    else if ($('device').options.length === 2) $('device').selectedIndex = 1;
    const params = new URLSearchParams(location.search);
    const dataset = params.get('dataset');
    if(dataset && state.recorded_datasets?.some(entry=>entry.id===dataset)) replayIntent=dataset;
    paint();
    if(replayIntent && !state.source){
      $('source').value='recorded';paint();
      if(!$('start-recorded').disabled)$('start-recorded').focus();
    }
    if(params.get('from')==='explore'){
      const back=node('a','Return to Explore Sky');
      back.href='/planner#explore';back.className='button';
      $('target-name').after(back);
    }
    let target = params.get('target');
    if(params.has('entry')){
      const context=await loadPlanContext(get,params,{resolveWindow:false});
      plannedVisit=context;
      target=acquisitionTargetId(context.item);
      if(context.item.capture?.filter)$('filter').value=context.item.capture.filter;
      if(context.item.capture?.seconds)$('exposure').value=String(context.item.capture.seconds);
      const integration=visitGoalSeconds(context.item);
      // Observe's manual duration input accepts whole minutes. Leave a
      // fractional request for explicit capture review.
      $('goal').value=integration>=60&&integration%60===0?'custom':'';
      if($('goal').value==='custom')$('minutes').value=String(integration/60);
      const back=node('a','Return to Mission Control');back.className='button';
      back.href='/planner?plan='+encodeURIComponent(context.plan.id)+'#plan';
      $('target-name').after(back);
      const summary=node('p',context.plan.name+' · '+formatDuration(integration)+' integration goal'+
        (context.item.wall_budget?' · '+formatDuration(context.item.duration_minutes*60)+' reserved wall time':'')+
        ($('goal').value?'':' · Choose a supported capture duration')+' · Holodeck can verify visit credit');
      $('target-name').after(summary);
    }
    if (target && !state.busy && target !== state.target?.id) await send('target',{target_id:target});
    if(plannedVisit){
      if(state.target?.id!==target)throw Error('Visit target unavailable. Return to Mission Control and reopen the visit.');
      plannedVisit.field=acquisitionField(state.target);
      visitContextPending=false;
      paint();
    }
    if (target && state.target?.id===target && ['goto','image'].includes(params.get('intent'))) {
      const action = state.source==='alpaca'?$(params.get('intent')==='image'?'field-image':'field-goto'):$(params.get('intent'));
      if (!action.disabled) action.focus();
    }
    setInterval(refresh,600);
  } catch (error) {
    networkError = error.message; paint();
  }
}
restoreSettings();
paint();
start();

document.addEventListener('asterielle:operating-context',()=>refresh());
