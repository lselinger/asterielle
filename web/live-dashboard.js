// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sessionFetch as fetch,sessionExpired} from '/browser-session.js';
import {newBrowserId} from '/browser-id.js';
import {paintJourney,selectedCandidate,chooseCandidate} from '/connection-journey.js';
import {preferredMode,rememberMode,telescopeStatus} from '/observatory-preferences.js';
import {paintEquipment,describeOwnership} from '/equipment-status.js';
import {renderLive} from '/observatory.js';
import {sampleAge} from '/sample-age.js';
import {renderReady} from '/ready-screen.js';
import {paintConsole,installConsole} from '/equipment-console.js';
import {paintExistingPreview,placeExistingPreview,installCaptureHistory,leaveSavedCapture} from '/existing-preview.js';
// Deliberate connections; view registration only permits the shared backend reader.
const systems = {0:'Unknown/custom',1:'Topocentric (of date)',2:'J2000',3:'J2050',4:'B1950 (FK4)'};
const cameraStates = ['Idle','Waiting','Exposing','Reading','Downloading','Error'];
const $ = id => document.getElementById(id);
const write = (id,value) => {if($(id).textContent!==value)$(id).textContent=value;};
export function createLiveDashboard(modeChanged) {
  let mode='simulator', data=null, selected=null, token=null, pending=false, poll=null,polling=false, request=0,actionError='',uncertainAction=false,fetchedAt=performance.now(),optionsSignature='',readError='';
  const profile=()=>data?.devices.find(d=>d.id===selected&&d.source==='alpaca');
  const active=()=>mode==='live';
  let userConfig=window.OpenSeestarConfig,availabilityStarted=false;
  function paintConsumer(p){
    const beginner=userConfig?.welcome_mode==='live'&&userConfig.experience_level==='beginner';
    $('consumer-ready').hidden=!beginner||!active();$('consumer-help').hidden=true;
    if(!beginner||!active())return;
    const s=p?.observatory;renderReady($('consumer-ready'),p,(performance.now()-fetchedAt)/1000);
    if(s?.owned_interfaces?.length&&s.error&&!s.safety_stop&&s.polling==='paused'){
      let resume=$('consumer-resume');if(!resume){resume=document.createElement('button');resume.type='button';resume.id='consumer-resume';resume.textContent='Resume equipment updates';resume.addEventListener('click',()=>sendAction({action:'session_auto',id:p.id,enabled:true}));$('consumer-ready').append(resume);}resume.disabled=busy();
    }else $('consumer-resume')?.remove();
    const recovery=s?.recovery?.required||s?.guided?.phase==='assistance';
    $('consumer-help').hidden=!recovery;
    if(recovery){$('connection-recovery').hidden=true;$('journey-panel').hidden=true;
      if(!s?.owned_interfaces?.length&&!s?.safety_stop){$('session-toggle').dataset.action='guided_help';write('session-toggle','Help me connect');$('session-toggle').disabled=busy();}}
    const availability=data?.connection_journey?.availability?.[p?.id];
    if(!s?.owned_interfaces?.length&&availability)write('session-hint',availability.state==='checking'?'Checking availability…':availability.state==='available'?'Telescope found. Connect when you’re ready.':'We can’t reach your telescope. Check power and Wi-Fi.');
  }
  async function restoreExperience(){
    if(!data||!userConfig?.completed)return;
    if(preferredMode(userConfig.welcome_mode||'simulator')==='live')enterLive();
    if(active()&&userConfig.check_availability&&userConfig.welcome_mode==='live'&&!availabilityStarted&&profile()&&!profile()?.observatory?.active&&!busy()){
      availabilityStarted=true;await sendAction({action:'availability_observatory',id:selected});
    }
    paint();
  }
  document.addEventListener('openseestar:settings',event=>{userConfig=event.detail;restoreExperience();});
  const profileLocked=()=>data?.devices.some(d=>d.observatory?.owned_interfaces?.length||d.observatory?.safety_stop);
  const busy=()=>document.body.dataset.versionMismatch==='true'||pending||data?.observe_control?.busy||data?.observatory_operation?.state==='running'||data?.live_operation?.state==='running'||['running','cancelling'].includes(data?.alpaca_setup?.state);
  function readingText(p) {
    if(!p)return 'Unavailable · not read';
    if(p.state!=='available')return ({stale:'Stale · refresh required',unsupported:'Unsupported by this interface',connection_required:'Unavailable · interface not connected',unverified:'Unverified · reverify profile'})[p.state]||'Unavailable · not read';
    const source=p.source==='synthetic_fixture'?'SIMULATED FIXTURE':'native Alpaca';
    let value=p.value;
    if(typeof value==='boolean')value=value?'Yes':'No';
    return `${value}${p.unit?' '+p.unit:''} · ${source} · ${p.age_seconds}s ago`;
  }
  function paint() {
    const current=profile();document.dispatchEvent(new CustomEvent('openseestar:source',{detail:{simulation:!active(),name:current?.name,state:telescopeStatus(current,data?.live_view)}}));
    if(sessionExpired()){write('connection-banner','Browser sign-in is no longer accepted. Sign in again; no operation will be replayed.');$('connection-banner').hidden=false;return;}
    if(!active()){placeExistingPreview(false);$('preview-tools').hidden=true;paintJourney(data,profile(),busy(),false);paintConsumer(profile());paintConsole(profile(),data,busy(),0,sendAction,false);return;}
    write('workspace-mode-caption','Live Telescope · v0.1');
    const p=profile(),b=p?.dashboard?structuredClone(p.dashboard):null,link=b?.link;
    const elapsed=Math.max(0,(performance.now()-fetchedAt)/1000);
    const authority=describeOwnership(b,elapsed);
    if(b){
      if(uncertainAction)Object.assign(link,{phase:'unknown',intent:'uncertain',connected:null,age_seconds:null,error:'Local action outcome unknown'});
      link.age_seconds=link.age_seconds===null?null:link.age_seconds+elapsed;
      link.stale=link.age_seconds===null||link.age_seconds>=30;
      for(const g of b.telemetry.groups){
        if(uncertainAction&&g.device_type==='telescope')for(const prop of Object.values(g.properties)){prop.state='unavailable';prop.value=null;}
        for(const prop of Object.values(g.properties))if(prop.last_success){
          prop.age_seconds=Math.floor(sampleAge(`${p.id}/${g.key}/${prop.path}`,prop.last_success.received_at,prop.age_seconds)||0);
          if(prop.state==='available'&&prop.age_seconds>=30){prop.state='stale';prop.value=null;}
        }
        if(g.properties.connected?.state!=='available')for(const [name,prop] of Object.entries(g.properties))if(name!=='connected'&&prop.state==='available'){prop.state='stale';prop.value=null;}
        if(g.age_seconds!==null)g.age_seconds=Math.floor(g.age_seconds+elapsed);
        if(g.age_seconds>=30)g.freshness='stale';
      }
    }
    const choices=(data?.devices||[]).filter(d=>d.source==='alpaca'),signature=JSON.stringify(choices.map(d=>[d.id,d.name,d.alpaca.management_verified]));
    if(signature!==optionsSignature){
      $('live-device-selector').replaceChildren(...choices.map(d=>new Option(d.name,d.id)));
      optionsSignature=signature;
    }
    if(selected)$('live-device-selector').value=selected;
    $('live-device-selector').disabled=busy()||profileLocked();
    $('live-connect').disabled=busy()||uncertainAction||!p?.alpaca.management_verified||!!data?.live_reset_blocked;
    $('live-disconnect').disabled=busy()||uncertainAction||!authority.local||link?.phase==='safety_stop';
    $('live-check').disabled=busy()||!p||link?.phase==='safety_stop';
    $('live-refresh').disabled=busy()||!p?.alpaca.management_verified||['unknown','safety_stop'].includes(link?.phase);
    write('operating-source',p?.alpaca.provenance==='synthetic_fixture'?'LIVE WORKFLOW · SYNTHETIC API FIXTURE':'LIVE TELESCOPE · native Alpaca');
    const equipmentProfile=p?structuredClone(p):p;
    if(p?.observatory?.active)for(const group of equipmentProfile.equipment?.groups||[]){
      const sample=p.observatory.telemetry?.groups.find(g=>g.device_type===group.device_type&&g.number===group.number);
      if(sample)group.telemetry={groups:[sample]};
    }
    paintEquipment(equipmentProfile,data?.motion,busy()||uncertainAction,elapsed,sendAction);
    if(!p){renderLive(null,data,busy(),uncertainAction,actionError);paintExistingPreview(null,busy(),0);paintJourney(data,null,busy(),true);paintConsumer(null);paintConsole(null,data,busy(),0,sendAction,true);$('dashboard').hidden=false;write('live-link-state','No telescope selected. No hardware request sent.');return;}
    const connection=link.stale?'Unknown / stale':link.connected===true?'Connected (reported)':link.connected===false?'Disconnected':'Unknown';
    const ownership=uncertainAction?'Ownership uncertain · local action outcome unknown · no blind cleanup':authority.text;
    write('live-link-state',`${connection} · ${link.phase} · ${ownership}`);
    const reasons={owner_lease_expired_or_context_lost:'The local backend lease expired or its context changed. A true readback cannot restore ownership; no takeover or automatic disconnect.',previous_session_unreconciled:'The backend restarted with an unresolved connection. Saved profiles and markers cannot restore ownership.',unowned_telescope_connection:'The telescope reports connected, but its owner is unknown. Read-only equipment checks may continue without changing either link.'};
    write('live-action-status',actionError||(busy()?'Operation pending. No duplicate requests will be sent.':link.error?`${reasons[link.error]||link.error}${link.error_number!==null?' · Alpaca ErrorNumber '+link.error_number:''}. Check the telescope; use Check connection for read-only reconciliation. No automatic retry.`:'Individual checks pause automatic observation. Use the Observatory connection bar for a unified session.'));
    write('telescope-title',p.name);write('device-model',p.model_name);write('backend',`${p.ip}:${p.port} · native Alpaca · ${b.link.source}`);
    const groups=b.telemetry.groups, mount=groups.find(g=>g.device_type==='telescope'&&g.number===0),props=mount?.properties||{};
    write('camera-profile','Camera interfaces have independent connection checks; no exposure or image request is sent.');
    const rows=[['Tracking',readingText(props.tracking)],['Right ascension',readingText(props.rightascension)],['Declination',readingText(props.declination)],['Slewing',readingText(props.slewing)],['AtPark',readingText(props.atpark)],['EquatorialSystem',props.equatorialsystem?.state==='available'?`${props.equatorialsystem.value} · ${systems[props.equatorialsystem.value]}`:readingText(props.equatorialsystem)],['Battery','Unavailable · no confirmed source'],['Free storage','Unavailable · no confirmed source'],['Ambient temperature','Unavailable · no confirmed source']];
    for(const g of groups.filter(g=>g.device_type==='camera')){
      const c=g.properties.camerastate;rows.push([g.name+' · acquisition',c?.state==='available'?`${cameraStates[c.value]} · ${readingText(c)}`:readingText(c)]);
      rows.push([g.name+' · CCD temperature',readingText(g.properties.ccdtemperature)]);
    }
    $('telemetry').replaceChildren(...rows.map(([name,value])=>{const row=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=name;dd.textContent=value;row.append(dt,dd);return row;}));
    write('telemetry-freshness',mount?.freshness?.toUpperCase()||'NOT READ');
    write('telemetry-time',`Source: ${mount?.source||'not observed'} · last successful reading ${mount?.last_success_at||'none'}. Values expire after 30 seconds; AtPark does not verify arm position.`);
    write('preview-title','No live preview');write('preview-provenance','NO LIVE IMAGE');$('preview').hidden=true;$('preview-warning').hidden=true;$('preview-empty').hidden=false;
    $('preview').parentElement.classList.add('unavailable');document.querySelector('.watermark').hidden=true;
    write('preview-reason','No camera image yet. Plan your next target while live image capture is being integrated.');write('preview-kind','Image unavailable');write('preview-camera','No synthetic image substituted');write('preview-freshness','UNAVAILABLE');write('preview-time','No genuine capture timestamp.');
    write('phase','SESSION DATA UNAVAILABLE');write('target','No genuine acquisition session data');
    write('session-description',`Application: ${busy()?'operation pending':'idle dashboard'}. Telescope link: ${connection}. Camera acquisition is shown only from camera state readings; no active imaging session is inferred.`);
    $('session-progress').hidden=true;$('progress-label').hidden=true;write('elapsed','Elapsed unavailable');write('frames','Frame counts unavailable');
    write('dashboard-control-note','Motion, tracking changes, imaging, focus, filters and schedule execution remain disabled.');write('dashboard-footer-source','Live values show their source and freshness. No simulated fallback.');
    const events=(link.history||[]).slice(-6);$('events').replaceChildren(...events.map(e=>{
      const item=document.createElement('li'),stamp=document.createElement('time'),message=document.createElement('span');
      stamp.dateTime=e.at;stamp.title=e.at;stamp.textContent=new Date(e.at).toISOString().slice(11,19);
      message.textContent=`${e.method} ${e.member}${e.error_number!==null?' · ErrorNumber '+e.error_number:''}`;
      item.append(stamp,message);return item;
    }));
    document.querySelector('.activity-panel .tag').textContent='APPLICATION LINK LOG';document.querySelector('.fixture-clock span').textContent='Latest link observation';write('clock',link.observed_at||'Not observed');
    write('live-diagnostics',JSON.stringify(p.preview?{...b,preview:p.preview}:b,null,2));$('dashboard').dataset.deviceId=p.id;$('dashboard').hidden=false;
    renderLive(p,data,busy(),uncertainAction,actionError);paintExistingPreview(p,busy(),elapsed);paintJourney(data,p,busy(),true);paintConsumer(p);paintConsole(p,data,busy(),elapsed,sendAction,true,readError);
  }
  async function sendAction(value){
    if(busy()&&!['motion_cancel','session_stop','session_disconnect','cancel_observatory_search'].includes(value.action))return;
    if(['session_acquire','session_preview_existing'].includes(value.action))leaveSavedCapture();
    if(value.action==='session_acquire')$('preview-camera-select').value=String(value.selection.camera);
    const stateRead=value.action==='session_read_state';
    pending=true;actionError='';if(stateRead)readError='';paint();
    try{return await load(value);}catch(error){actionError=error.message;if(stateRead)readError=error.message;if(value.action.includes('connect')||value.action==='motion_execute')uncertainAction=true;}
    finally{pending=false;paint();if(busy()&&!poll)load().catch(()=>{});}
  }
  async function load(value) {
    const generation=++request;
    if(value&&!token){const s=await fetch('/api/settings/v1',{cache:'no-store'});token=(await s.json()).csrf_token;}
    const response=await fetch('/api/telescopes/v1',value?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify(value),signal:AbortSignal.timeout(7000)}:{cache:'no-store',signal:AbortSignal.timeout(5000)});
    const result=await response.json();if(!response.ok)throw new Error(result.error||'Local telescope service unavailable');
    if(generation!==request)return;
    if(!Array.isArray(result.devices))throw new Error('Invalid local inventory');data=result;fetchedAt=performance.now();uncertainAction=false;
    if(['connect_discovered','observe_discovered'].includes(value?.action)&&result.devices.some(d=>d.source==='alpaca'&&d.id===result.selected_id))selected=result.selected_id;
    if(!profile())selected=result.devices.find(d=>d.source==='alpaca'&&d.observatory?.active)?.id||result.devices.find(d=>d.source==='alpaca'&&d.id===result.selected_id)?.id||result.devices.find(d=>d.source==='alpaca'&&d.id===result.live_operation?.record_id)?.id||result.devices.find(d=>d.source==='alpaca')?.id||null;
    if(selected&&data.observe_control?.profile_id===selected)enterLive();
    paint();
    if(active()&&busy()&&!poll){const until=performance.now()+(data?.observatory_operation?.action==='session_acquire'?245000:160000);poll=setInterval(async()=>{if(polling)return;if(performance.now()>until){clearInterval(poll);poll=null;write('live-action-status','Local operation outcome unavailable. Reload/check explicitly; no hardware retry.');return;}polling=true;try{await load();}catch{clearInterval(poll);poll=null;}finally{polling=false;}},400);}
    if(!busy()&&poll){clearInterval(poll);poll=null;}
    return result;
  }
  $('operating-mode').addEventListener('change',async()=>{
    if($('operating-mode').value==='simulator'&&(busy()||uncertainAction||data?.live_reset_blocked)){$('operating-mode').value=mode;write('live-action-status','Disconnect or resolve uncertain ownership before changing modes.');return;}
    mode=$('operating-mode').value;rememberMode(mode);$('simulator-connect').hidden=active();$('journey-panel').hidden=!active();document.body.dataset.mode=mode;if(!active()){$('connection-recovery').hidden=true;$('equipment-status').hidden=true;$('motion-preparation').hidden=true;}$('live-controls').hidden=!active();$('simulator-controls').hidden=active();modeChanged();
    if(active()){try{await load();await register(!document.hidden);await load();}catch{write('connection-banner','Local device service unavailable. No live values or simulated substitute.');}}
  });
  $('live-device-selector').addEventListener('change',async()=>{
    const next=$('live-device-selector').value;
    if(busy()||profileLocked()){$('live-device-selector').value=selected;return;}
    await register(false);selected=next;await sendAction({action:'select',id:selected});await register(true);paint();
  });
  for(const [id,action] of [['live-connect','live_connect'],['live-disconnect','live_disconnect'],['live-check','live_reconcile'],['live-refresh','live_refresh']]){
    $(id).addEventListener('click',async()=>{if(!active()||busy()||!selected)return;
      if(action==='live_connect'&&!window.confirm('Connect Telescope 0 only? Confirm idle, no imaging/schedules, physical clearance and observation, voice feedback enabled, and other controllers disconnected. No arm, motor or camera operation will be sent.'))return;
      pending=true;actionError='';paint();try{await load({action,id:selected});}catch(error){actionError=error.message;if(['live_connect','live_disconnect'].includes(action))uncertainAction=true;}finally{pending=false;paint();if(busy()&&!poll)load().catch(()=>{});}
    });
  }
  $('live-stop').addEventListener('click',async()=>{if(active()&&selected)try{await load({action:profile()?.observatory?.active||profile()?.observatory?.job?.state==='running'?'session_stop':'live_stop',id:selected});}catch(error){actionError=error.message;paint();}});
  const viewId=newBrowserId().replaceAll('-','');let registering=false;
  async function register(visible){
    if(registering||!selected)return;registering=true;
    try{
      if(!token){const response=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});token=(await response.json()).csrf_token;}
      await fetch('/api/telescopes/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify({action:'session_view',id:selected,view_id:viewId,visible}),signal:AbortSignal.timeout(5000),keepalive:!visible});
    }catch{/* Registration expires after 20 seconds. Failure cannot grant ownership. */}finally{registering=false;}
  }
  function enterLive(){
    if(active())return;
    mode='live';rememberMode(mode);$('operating-mode').value=mode;document.body.dataset.mode=mode;
    $('live-controls').hidden=false;$('simulator-controls').hidden=true;$('simulator-connect').hidden=true;
    modeChanged();paint();register(!document.hidden).then(()=>load()).catch(()=>{});
  }
  async function primary(){
    if(pending)return;
    const action=$('session-toggle').dataset.action;
    if(action==='open_observe'){location.assign('/observe');return;}
    if(action==='guided_help'){location.assign('/welcome');return;}
    if(action==='review_equipment'){location.hash='equipment';document.querySelector('.interface-details').open=true;return;}
    if(action==='open_connection_diagnostics'){location.hash='diagnostics';$('connection-expert').open=true;return;}
    if(action==='choose_telescope'){$('journey-device').focus();return;}
    if(action==='review_connection'){$('recovery-guide').open=true;$('recovery-inspection').hidden=false;$('recovery-inspected').focus();return;}
    if(action==='find_observatory'||action==='cancel_observatory_search'){await sendAction({action});return;}
    if(action==='connect_discovered'){await sendAction({action,candidate_id:selectedCandidate()});register(!document.hidden);return;}
    if(!selected)return;
    if(action==='reconnect_after_restart'&&!$('journey-restarted').checked){$('journey-restarted').focus();write('journey-message','Confirm that you restarted safely before reconnecting.');return;}
    const value={action:action==='reconnect_after_restart'?'continue_observatory':action,id:selected};
    if(value.action==='continue_observatory')value.after_restart=action==='reconnect_after_restart';
    if(action==='session_review')value.confirmed_idle=$('recovery-inspected').checked;
    await sendAction(value);register(!document.hidden);
  }
  $('journey-address-form').addEventListener('submit',async event=>{event.preventDefault();if(!active()||busy()||sessionExpired())return;write('journey-address-status','');await sendAction({action:'verify_observatory',ip:$('journey-ip').value.trim(),port:Number($('journey-port').value)});if(actionError)write('journey-address-status',actionError);});
  $('journey-observe').addEventListener('click',()=>{if(active()&&!busy()&&selectedCandidate())sendAction({action:'observe_discovered',candidate_id:selectedCandidate()});});
  document.addEventListener('openseestar:access-required',()=>{token=null;if(poll){clearInterval(poll);poll=null;}paint();});
  $('session-toggle').addEventListener('click',()=>{if(active())primary();});
  $('preview-camera-select').addEventListener('change',paint);
  $('preview-read').addEventListener('click',()=>{
    const value=$('preview-camera-select').value,number=Number(value);
    if(value!==''&&active()&&!busy()&&profile()?.preview?.cameras.includes(number))
      sendAction({action:'session_preview_existing',id:selected,number});
  });
  for (const id of ['preview-plan-reviewed','preview-supervised','preview-physical-normal'])
    $(id).addEventListener('change',paint);
  $('preview-status-check').addEventListener('click',()=>{
    const number=Number($('preview-camera-select').value);
    if(active()&&!busy()&&profile()?.preview?.status?.some(row=>row.number===number))
      sendAction({action:'session_image_status',id:selected,number});
  });
  $('preview-qualify').addEventListener('click',()=>{
    const number=Number($('preview-camera-select').value);
    if(active()&&!busy()&&!$('preview-qualify').disabled)
      sendAction({action:'session_qualify_exposure',id:selected,number,
                  confirmed:$('preview-supervised').checked,dry_run_confirmed:$('preview-plan-reviewed').checked});
  });
  $('preview-accept-qualification').addEventListener('click',()=>{
    const number=Number($('preview-camera-select').value);
    if(active()&&!busy()&&!$('preview-accept-qualification').disabled)
      sendAction({action:'session_accept_first_light',id:selected,number,confirmed:$('preview-physical-normal').checked});
  });
  $('preview').addEventListener('error',event=>{
    const img=event.currentTarget, src=img.getAttribute('src');
    if(active()&&src?.startsWith('/api/preview/v1/frame/')){img.dataset.failedPreview=src;paint();}
  });
  installConsole(sendAction);installCaptureHistory();
  document.addEventListener('openseestar:preview-mode',paint);
  $('simulator-connection-action').addEventListener('click',async()=>{
    if(pending||busy())return;enterLive();
    await sendAction(profile()?{action:'connect_observatory',id:selected}:{action:'find_observatory'});
  });
  $('journey-device').addEventListener('change',()=>{chooseCandidate();paint();});
  $('recovery-inspected').addEventListener('change',paint);
  $('session-check').addEventListener('click',()=>{if(active()&&selected)sendAction({action:'session_reconcile',id:selected});});
  $('session-stop').addEventListener('click',()=>{if(active()&&selected)sendAction({action:'session_stop',id:selected});});
  $('session-refresh').addEventListener('click',()=>{if(active()&&selected)sendAction({action:'session_refresh',id:selected});});
  $('session-auto').addEventListener('click',()=>{if(active()&&selected)sendAction({action:'session_auto',id:selected,enabled:!profile()?.observatory?.automatic});});
  document.addEventListener('visibilitychange',()=>register(active()&&!document.hidden));
  window.addEventListener('pagehide',()=>register(false));
  setInterval(()=>{if(active())register(!document.hidden);},8000);
  // Snapshot reads are local only. There is one hardware scheduler in the backend,
  // regardless of how many tabs fetch this cached state.
  setInterval(async()=>{
    if(!active()||document.hidden||pending||poll||polling)return;
    polling=true;try{await load();}catch{actionError='Local service unavailable. Readings keep aging; no reconnect attempted.';paint();}finally{polling=false;}
  },2000);
  // Cached-state GET only. This also reveals unresolved server ownership after a page reload.
  load().then(()=>{if(preferredMode(userConfig?.welcome_mode||'simulator')==='live')enterLive();restoreExperience();if(data?.live_reset_blocked&&!active())write('connection-banner','The local service has an active or uncertain live link. Select Live Telescope to inspect it; no hardware request has been sent.');}).catch(()=>{});
  setInterval(paint,1000);
  window.addEventListener('beforeunload',event=>{if(!sessionExpired()&&(uncertainAction||profile()?.observatory?.safety_stop||busy())){event.preventDefault();event.returnValue='';}});
  return {active,warning:()=>data?.live_reset_blocked?'The local service has an active or uncertain live link. Select Live Telescope to inspect it. This view remains simulated.':null};
}
