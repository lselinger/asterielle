// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sessionFetch as fetch} from '/browser-session.js';
import {numericIP} from '/onboarding-model.js';
const $=id=>document.getElementById(id);
let csrf=null,data=null,selected=null,cryptoReady=false,requestId=0,lastRendered=0,pending=false,poll=null,setupPoll=null,setupStarting=false,lastTarget=null,resultKey=null;
let dataReceivedAt=performance.now(), nativeAuthorization='unavailable';
const labels={disconnected:'Disconnected',connecting:'Connecting',authenticating:'Authenticating',verified:'Verified',ready:'Ready',disconnecting:'Disconnecting',failed:'Failed'};
const failures={transport_failure:'The simulated transport could not establish or maintain its connection. No automatic retry occurs.',authentication_rejected:'The simulator rejected authentication. Choose a successful outcome and explicitly retry.',verification_failed:'Verification was not accepted; no Ready state was reached.',timeout:'The attempt timed out and was cleaned up. Retry only when you choose.',invalid_response:'A response failed correlation or validation.',connection_lost:'The connection was lost and cleaned up.',authentication_failed:'The attempt failed. No automatic retry will occur.',cleanup_failed:'Cleanup quarantine: the session cannot be reused. Restart the application before trying this simulator again.'};
function message(text){$('auth-status').textContent=text;}
function device(){return data?.devices.find(d=>d.id===selected);}
function render(value){
  if(value!==data)dataReceivedAt=performance.now();
  data=value;renderSetup(value);if(!selected||!value.devices.some(d=>d.id===selected))selected=value.selected_id;
  const select=$('discovered-telescopes');select.replaceChildren(new Option('Choose a telescope',''));
  for(const d of value.devices)select.add(new Option(`${d.name} · ${d.source==='simulated'?'SIMULATED':d.source==='alpaca'?'Alpaca · remembered':'Manual / unverified'}`,d.id));
  select.value=selected||'';$('inventory-empty').hidden=!!value.devices.length;
  if($('manual-model').options.length===1)for(const model of value.models)$('manual-model').add(new Option(model.name,model.key));
  const d=device();$('telescope-details').hidden=!d;if(!d)return;
  const simulated=d.source==='simulated',alpaca=d.source==='alpaca',s=d.connection,active=['connecting','authenticating','verified','ready','disconnecting'].includes(s.state),quarantine=s.failure==='cleanup_failed';
  $('device-name').textContent=d.name;
  $('device-source').textContent=alpaca?`${d.alpaca.provenance==='synthetic_fixture'?'SYNTHETIC API FIXTURE':'NATIVE ALPACA'} · Remembered profile`:simulated?'SIMULATED · In-memory discovery and connection':d.source==='native_verified'?'Verified native discovery':'MANUAL · Unverified address; never contacted';
  $('device-model').textContent=d.model_name;
  $('model-art').dataset.model=d.model_key||'unknown';
  $('model-art').dataset.artSlot=value.models.find(model=>model.key===d.model_key)?.art_slot||'unknown';
  $('device-confidence').textContent={synthetic_profile:'Synthetic profile only',user_selected:'User selected; not device verified',advertised_model:'Reported by verified management API',unknown:'Unknown'}[d.identity_confidence]||'Unknown';
  $('device-ip').textContent=d.ip||'Not applicable · in-memory simulator';
  $('device-firmware').textContent=d.firmware||'Unknown · no firmware measurement';
  $('connection-state').textContent=alpaca?'Not queried · hardware control disabled':`${labels[s.state]||'Unknown'}${simulated?' · simulated':''}`;
  $('authentication-state').textContent=alpaca?'Not used for Alpaca management':d.authentication==='simulated_verified'?'Verified synthetic exchange':simulated?'Required · synthetic signer only':'Unknown · no authorized credential provisioned';
  $('last-status').textContent=d.last_status||'Unavailable · no current observation';
  $('connection-explanation').textContent=alpaca?'Remembered is not online. Explicitly reverify to check this service; management verification does not enable devices or controls.':failures[s.failure]||(simulated?'Connect exercises the shared Python authentication lifecycle. No telescope traffic.':'Live connection unavailable: protocol qualification and legitimate credential provisioning are required.');
  const evidence=d.qualification;
  $('qualification-state').textContent=!evidence?'Not tested. No qualified native result is attached.':
    `${evidence.source==='synthetic_fixture'?'SYNTHETIC EVIDENCE':evidence.source==='operator_reported'?'OPERATOR REPORT':'REVIEWED NATIVE EVIDENCE'} · Network ${evidence.network_reachable?'reachable':'not established'} · Native protocol ${evidence.native_responsive?'responsive':'not established'} · Authentication ${evidence.authentication} · Status ${evidence.status_received?'received during qualification':'not established'}${evidence.connection_lost?' · Connection lost':''}. Evidence reference: ${evidence.reference}. No active Ready session.`;
  const nativeEligible=alpaca&&d.model_key==='s30-pro'&&d.alpaca.provenance==='native_http_observation';
  $('native-authorize').hidden=!nativeEligible||nativeAuthorization==='unavailable'||!cryptoReady;
  $('credential-status').textContent=simulated?'This simulator uses a test authorization.':
    d.native_arm?.status_refresh?.credential_configured?'Authorization is saved on this observatory.':
    nativeEligible?'An authorization file from an authorized issuer is required for signed controls. Onboard Alpaca controls are available separately.':
      'Select a verified physical S30 Pro to set up signed controls.';

  $('dependency-status').textContent=cryptoReady?'Project-local cryptography runtime ready. This does not establish telescope trust.':'Project-local cryptography not ready. Simulation still works; real authentication requires the reviewed dependency bundle.';
  $('simulation-controls').hidden=!simulated;
  $('credential-readiness').hidden=alpaca;
  $('native-qualification-details').hidden=alpaca;
  $('simulated-lifecycle-details').hidden=alpaca;
  $('forget-explanation').textContent=alpaca?'Forget removes this saved profile and its cached readings. It does not close telescope connections. Unowned connection records are retained for a later check after rediscovery.':'Disconnect first. Discover again restores a forgotten simulator profile; it does not scan your LAN.';
  $('alpaca-verification-details').hidden=!alpaca;
  $('telemetry-panel').hidden=!alpaca;
  $('reverify-telescope').disabled=setupBusy();
  if(alpaca){renderAlpacaProfile(d);renderTelemetry(d);}
  $('connect-telescope').disabled=!simulated||active||quarantine||pending||setupBusy();
  $('connect-telescope').textContent=!simulated?(alpaca?'Hardware control disabled':'Experimental connection unavailable'):s.state==='failed'?'Retry simulator connection':'Connect simulator';
  $('disconnect-telescope').disabled=!simulated||!active||s.state==='disconnecting';
  $('disconnect-telescope').textContent=['connecting','authenticating','verified'].includes(s.state)?'Cancel connection':'Disconnect';
  $('forget-telescope').disabled=active||quarantine||setupBusy()||(alpaca&&d.observatory?.recovery?.can_forget===false);
  if(alpaca&&d.observatory?.recovery?.can_forget===false)$('forget-explanation').textContent='Disconnect this telescope’s owned session or review its pending safety check before forgetting. Other saved telescopes are unaffected.';
  $('capabilities').textContent=Object.entries(d.capabilities).map(([k,v])=>`${k}: ${v}`).join(' · ');
  $('auth-summary').textContent=`Attempt ${s.generation}. Source: ${d.source}. No ownership or live compatibility established.`;
  $('connection-events').replaceChildren(...d.events.map(state=>{const li=document.createElement('li');li.textContent=labels[state]||state;return li;}));
  if(document.activeElement!==$('rename-telescope'))$('rename-telescope').value=d.name;
}
function setupBusy(){return setupStarting||['running','cancelling'].includes(data?.alpaca_setup?.state);}
function inventory(items){
  const wrapper=document.createElement('div');wrapper.className='interface-inventory';
  const titles={telescope:'Telescope',camera:'Cameras',focuser:'Focusers',filterwheel:'FilterWheel',switch:'Switch'};
  const groups=new Map();
  for(const item of items){if(!groups.has(item.device_type))groups.set(item.device_type,[]);groups.get(item.device_type).push(item);}
  const ordered=[...groups.keys()].sort((a,b)=>Object.keys(titles).indexOf(a)-Object.keys(titles).indexOf(b));
  for(const kind of ordered){
    const detail=document.createElement('details'),summary=document.createElement('summary'),list=document.createElement('ul');
    summary.textContent=`${titles[kind]||kind} (${groups.get(kind).length})`;detail.open=kind==='telescope';
    for(const item of groups.get(kind).sort((a,b)=>a.number-b.number)){const li=document.createElement('li');li.textContent=`${item.name} · ${kind} ${item.number}`;list.append(li);}
    detail.append(summary,list);wrapper.append(detail);
  }
  return wrapper;
}
function displayDate(value){return value?new Date(value).toLocaleString():'Not yet verified';}
function showRecovery(reason){$('setup-recovery').hidden=false;$('recovery-reason').textContent=reason;}
function renderAlpacaProfile(d){
  const p=d.alpaca;
  $('alpaca-endpoint').textContent=`Native Alpaca · ${d.ip}:${d.port}`;
  $('alpaca-reachable').textContent=p.service_reachable===true?'Yes · at the last check':p.service_reachable===false?'No · at the last attempt':'Not checked this run';
  $('alpaca-verified').textContent=p.management_verified?'Alpaca verified · management only':p.verification_stale?'Previously verified · reverify to check now':p.checked_this_run?'Unverified · latest attempt failed':'Previously verified · reverify to check now';
  $('alpaca-versions').textContent=p.api_versions.join(', ');
  $('alpaca-last-verified').textContent=displayDate(p.last_verified_at);
  $('alpaca-last-attempt').textContent=displayDate(p.last_attempted_at);
  $('alpaca-profile-error').textContent=p.error?`Latest verification: ${p.error.replaceAll('_',' ')}. Last successful inventory is retained.`:'';
  $('alpaca-profile-interfaces').replaceChildren(inventory(p.interfaces));
}
function telemetryText(reading){
  if(reading.state!=='available'){
    const messages={unsupported:'Not supported by this driver',connection_required:'Needs a connected device; no connection change was requested',
      stale:'Stale · refresh to read again',unverified:'Reverify the service before using this reading',unavailable:'Not available'};
    const detail=reading.outcome==='budget_skipped'?' · outside this refresh’s request budget':reading.outcome==='timeout'?' · request timed out':'';
    return (messages[reading.state]||'Not available')+detail+(reading.error_number!==null&&reading.error_number!==0?` · Alpaca error ${reading.error_number}`:'');
  }
  const value=reading.value;
  if(reading.path.endsWith('/camerastate'))return ['Idle','Waiting','Exposing','Reading sensor','Downloading','Camera reported an error'][value]||'Unknown state';
  if(reading.path.includes('/filterwheel/')&&reading.path.endsWith('/position')&&value===-1)return 'Filter change in progress (reported -1)';
  return `${typeof value==='boolean'?(value?'Yes':'No'):Array.isArray(value)?value.join(', '):value}${reading.unit?' '+reading.unit:''}`;
}
function renderTelemetry(d){
  const t=structuredClone(d.telemetry),elapsed=Math.max(0,(performance.now()-dataReceivedAt)/1000);
  const verified=d.alpaca.management_verified&&(Date.now()-Date.parse(d.alpaca.last_verified_at)<300000);
  for(const group of t.groups){
    for(const reading of Object.values(group.properties)){
      if(reading.age_seconds!==null)reading.age_seconds+=elapsed;
      if(reading.state==='available'){
        if(!verified)reading.state='unverified';
        else if(reading.age_seconds>=30)reading.state='stale';
      }
    }
    if(group.properties.connected.state!=='available')group.device_connected=null;
    for(const [prop,reading]of Object.entries(group.properties))if(prop!=='connected'&&reading.state==='available'&&group.device_connected!==true)reading.state='connection_required';
    if(group.age_seconds!==null)group.age_seconds+=elapsed;
    group.freshness=!verified?'unverified':!group.last_success_at?'not read':Object.values(group.properties).some(p=>p.last_success&&p.state!=='available')?'stale':'fresh';
  }
  const job=data.alpaca_setup,active=setupBusy()&&job?.kind==='telemetry'&&job.record_id===d.id;
  $('refresh-telemetry').disabled=setupBusy()||!verified;
  $('telemetry-status').textContent=active?`${job.stage} · ${job.requests} GETs so far.`:!verified?'Reverify this profile before refreshing telemetry.':
    t.outcome==='not_refreshed'?'No telemetry readings yet. Select Refresh telemetry.':`Last refresh: ${t.outcome.replaceAll('_',' ')} · ${t.requests} GETs. Readings become stale after 30 seconds.`;
  $('telemetry-health').textContent=`Management API ${verified?'verified at the last check':'needs reverification'}. ${d.alpaca.service_reachable===false?'Last service check failed.':'Service verification is separate from each device connection.'} Hardware control disabled.`;
  const telescope=t.groups.find(g=>g.device_type==='telescope');
  const connected=telescope?.device_connected;
  const connectionText=!telescope||telescope.properties.connected.outcome==='not_read'?'Not queried':connected===true?'Yes · at the last telemetry reading':connected===false?'No · at the last telemetry reading':'Unknown · refresh or reverify before interpreting position';
  $('alpaca-device-connected').textContent=connectionText;$('connection-state').textContent=connectionText;
  for(const id of ['telemetry-connections','telemetry-position','telemetry-cameras','telemetry-focus','telemetry-other'])$(id).replaceChildren();
  for(const group of t.groups){
    const source=group.source==='synthetic_fixture'?'SIMULATED FIXTURE':group.source==='native_http_observation'?'Hardware · native Alpaca':'No observation';
    const meta=`${source} · ${group.freshness} · Last successful reading: ${displayDate(group.last_success_at)}${group.age_seconds!==null?' · '+Math.floor(group.age_seconds)+' seconds ago':''}`;
    const connection=document.createElement('p');connection.textContent=`${group.name}: ${group.device_connected===true?'Connected at last reading':group.device_connected===false?'Not connected':'Connection unknown'} · ${meta}`;
    $('telemetry-connections').append(connection);
    const section=document.createElement('div');section.className='telemetry-group';
    const heading=document.createElement('h5'),metadata=document.createElement('p'),list=document.createElement('dl');
    heading.textContent=group.name;metadata.textContent=meta;metadata.className='small muted';list.className='connection-details';
    for(const [prop,reading]of Object.entries(group.properties)){
      if(prop==='connected'&&['telescope','camera','focuser','filterwheel'].includes(group.device_type))continue;
      const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=reading.label;dd.textContent=telemetryText(reading);
      if(group.device_type==='filterwheel'&&prop==='position'&&reading.state==='available'&&reading.value>=0){
        const names=group.properties.names;dd.textContent+=names.state==='available'&&names.value[reading.value]?` · ${names.value[reading.value]}`:' · Filter name unavailable';
      }
      list.append(dt,dd);
    }
    section.append(heading,metadata,list);
    const target={telescope:'telemetry-position',camera:'telemetry-cameras',focuser:'telemetry-focus',filterwheel:'telemetry-focus'}[group.device_type]||'telemetry-other';
    $(target).append(section);
  }
  for(const id of ['telemetry-position','telemetry-cameras','telemetry-focus','telemetry-other'])if(!$(id).childElementCount)$(id).textContent='No matching interface was advertised.';
  $('telemetry-diagnostics').textContent=JSON.stringify(t,null,2);
}
function renderSetup(value){
  const job=value.alpaca_setup,busy=setupStarting||['running','cancelling'].includes(job?.state);
  const telemetry=job?.kind==='telemetry';
  $('discover-telescopes').disabled=busy;
  $('verify-manual-alpaca').disabled=busy;
  $('test-connection-again').disabled=busy;
  $('cancel-discovery').hidden=!busy;
  $('cancel-discovery').disabled=!job||job.state==='cancelling';
  $('cancel-discovery').textContent=telemetry?'Cancel telemetry refresh':'Cancel search';
  if(job&&!telemetry){
    $('discovery-state').textContent=busy?`${job.stage} ${job.requests} management GETs so far.`:job.error?job.guidance:`${job.results.filter(r=>r.management_verified).length} Alpaca service(s) verified. Nothing is connected or enabled.`;
    $('discovery-state').dataset.state=busy?'searching':job.error?'error':'verified';
    const key=JSON.stringify([job.id,job.state,job.results,value.devices.filter(d=>d.source==='alpaca').map(d=>[d.ip,d.port])]);
    if(key!==resultKey){
      resultKey=key;const cards=[];
      for(const item of job.results){
        const card=document.createElement('article');card.className='candidate-card';
        const heading=document.createElement('h3');heading.textContent=item.name;
        const state=document.createElement('p');state.className='source-label';state.textContent=item.management_verified?`Alpaca verified · ${value.devices.some(d=>d.source==='alpaca'&&d.ip===item.ip&&d.port===item.port)?'Remembered':'Not remembered'}`:'Discovered endpoint · management unverified';
        const address=document.createElement('p');address.textContent=`${item.ip}:${item.port} · ${item.source==='synthetic_fixture'?'SYNTHETIC API FIXTURE':'Native Alpaca'} · ${item.model||'Model not provided'}`;
        card.append(heading,state,address);
        if(item.management_verified){
          const meta=document.createElement('p');meta.textContent=`API ${item.api_versions.join(', ')} · Last verified ${displayDate(item.verified_at)} · Device connection not queried · Control disabled`;
          const label=document.createElement('label'),input=document.createElement('input'),remember=document.createElement('button');
          input.id='candidate-'+item.candidate_id;input.maxLength=80;input.value=item.name.slice(0,80);label.htmlFor=input.id;label.textContent='Remember with a friendly name';
          remember.type='button';remember.textContent='Remember device';remember.disabled=busy||job.state!=='complete';
          remember.addEventListener('click',()=>setupAction({action:'remember_alpaca',candidate_id:item.candidate_id,name:input.value.trim()}));
          card.append(meta,inventory(item.interfaces),label,input,remember);
        }else{const failure=document.createElement('p');failure.textContent=item.guidance+(item.error_number!==null&&item.error_number!==0?` Alpaca error ${item.error_number}.`:'');card.append(failure);}
        cards.push(card);
      }
      $('alpaca-results').replaceChildren(...cards);
    }
    if(!busy&&(job.error||job.results.some(r=>!r.management_verified)))showRecovery(job.guidance||'Some services could not be verified. Review their results and try the appropriate recovery step.');
    else if(!busy&&job.results.some(r=>r.management_verified))$('setup-recovery').hidden=true;
  }
  if(telemetry){
    $('discovery-state').textContent=busy?'Telemetry refresh in progress. Discovery is paused.':'Telemetry refresh finished. Discovery starts only when you choose.';
    $('alpaca-results').replaceChildren();resultKey=null;
  }
  for(const button of $('alpaca-results').querySelectorAll('button'))button.disabled=busy;
  if(busy&&!setupPoll)setupPoll=setInterval(()=>api().catch(()=>{}),300);
  if(!busy&&setupPoll){clearInterval(setupPoll);setupPoll=null;}
}
async function setupAction(value){
  if(setupBusy()&&value.action!=='cancel_discovery')return;
  setupStarting=true;if(data)renderSetup(data);
  try{await api(value);if(value.action==='remember_alpaca'){selected=data.selected_id;render(data);message('Telescope remembered. No device was enabled.');}else message(value.action==='cancel_discovery'?'Cancellation requested. The bounded active request may need up to five seconds to finish.':'Setup action started. Progress comes from the local service.');}
  catch(error){message(error.message);if(value.action!=='refresh_telemetry')showRecovery(error.message);}
  finally{setupStarting=false;if(data){renderSetup(data);render(data);}}
}
async function api(value){
  const id=++requestId;
  const response=await fetch('/api/telescopes/v1',value?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},body:JSON.stringify(value),signal:AbortSignal.timeout(15000)}:{signal:AbortSignal.timeout(5000)});
  const body=await response.json();
  if(!response.ok)throw new Error(body.error||'Action unavailable.');
  if(id>=lastRendered){lastRendered=id;render(body);}
  return body;
}
async function act(value){
  try{await api(value);message(value.action==='connect'?'Simulation attempt finished. Review the backend state and events.':value.action==='disconnect'?'Disconnect requested; state below comes from the backend.':value.action==='forget'?'Saved profile and cached readings removed. Hardware connections were not changed. Rediscover the telescope to check any retained connection.':'Remembered telescopes updated.');}
  catch(error){message(error.name==='TimeoutError'?'Request timed out; result may be unknown. Refresh state before retrying.':error.message);}
}
$('native-authorize-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const button=$('native-authorize-submit'), output=$('native-authorize-result');
  const file=$('native-authorization-file'), code=$('native-owner-code');
  const candidate=file.files[0], id=selected;
  if(!candidate||candidate.size<1||candidate.size>65536){
    output.textContent='Choose the authorization file supplied by your issuer.';
    return;
  }
  if(!id||nativeAuthorization==='unavailable')return;
  button.disabled=true;output.textContent='Checking authorization with the telescope…';
  try{
    const response=await fetch('/api/onboarding/v1/telescope-authorization',{
      method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},
      body:JSON.stringify({id,authorization:await candidate.text(),...(nativeAuthorization==='owner_code'?{code:code.value}:{})}),
      signal:AbortSignal.timeout(30000)
    });
    const body=await response.json();
    if(!response.ok||body.verified!==true)throw new Error(body.error||'Could not verify authorization.');
    output.textContent='The telescope verified this authorization. You can reconnect in Observe.';
    await api().catch(()=>{});
  }catch(error){
    output.textContent=error.name==='TimeoutError'?'The check timed out. Refresh this page to see whether authorization was saved.':error.message;
  }finally{
    file.value='';code.value='';button.disabled=false;
  }
});
$('refresh-telescopes').addEventListener('click',async()=>{try{await api();message('Backend state refreshed. No connection was started.');}catch{message('State refresh failed. No retry or connection was started.');}});
$('discovery-mode').addEventListener('change',()=>{$('discover-telescopes').textContent=$('discovery-mode').value==='simulated'?'Discover simulated telescopes':'Find telescopes';});
$('discover-telescopes').addEventListener('click',async()=>{
  if(setupBusy())return;
  if($('discovery-mode').value==='alpaca'){lastTarget=null;await setupAction({action:'find_alpaca'});return;}
  $('discover-telescopes').disabled=true;
  $('discovery-state').dataset.state='searching';$('discovery-state').textContent='Finding local simulated profiles… no network scan.';
  try{const result=await api({action:'discover',mode:'simulated'}),count=result.devices.filter(d=>d.source==='simulated').length;$('discovery-state').dataset.state='discovered';$('discovery-state').textContent=`${count} simulated profile${count===1?'':'s'} found locally. No LAN discovery was performed.`;}
  catch(error){$('discovery-state').dataset.state='error';$('discovery-state').textContent=`Discovery unavailable: ${error.message}`;}
  finally{$('discover-telescopes').disabled=false;}
});
$('alpaca-manual-form').addEventListener('submit',event=>{
  event.preventDefault();const ip=numericIP($('alpaca-ip').value.trim()),port=Number($('alpaca-port').value);
  if(!ip||!Number.isInteger(port)||port<1||port>65535){message('Enter a numeric IP address and port from 1 to 65535.');return;}
  lastTarget={ip,port};setupAction({action:'verify_alpaca',...lastTarget});
});
$('cancel-discovery').addEventListener('click',()=>{if(data?.alpaca_setup)setupAction({action:'cancel_discovery',job_id:data.alpaca_setup.id});});
$('reverify-telescope').addEventListener('click',()=>{if(selected){lastTarget={ip:device().ip,port:device().port,id:selected};setupAction({action:'reverify_alpaca',id:selected});}});
$('refresh-telemetry').addEventListener('click',()=>{if(selected&&device()?.source==='alpaca')setupAction({action:'refresh_telemetry',id:selected});});
$('test-connection-again').addEventListener('click',()=>{
  if(lastTarget?.id)setupAction({action:'reverify_alpaca',id:lastTarget.id});
  else if(lastTarget)setupAction({action:'verify_alpaca',...lastTarget});
  else if(device()?.source==='alpaca')setupAction({action:'reverify_alpaca',id:selected});
  else setupAction({action:'find_alpaca'});
});
$('use-manual-ip').addEventListener('click',()=>{$('manual-alpaca').open=true;$('alpaca-ip').focus();$('manual-alpaca').scrollIntoView({block:'nearest'});});
$('discovered-telescopes').addEventListener('change',async()=>{
  selected=$('discovered-telescopes').value||null;if(data)render(data);
  if(selected)await act({action:'select',id:selected});
});
$('manual-form').addEventListener('submit',async event=>{
  event.preventDefault();const ip=numericIP($('telescope-ip').value.trim());
  if(!ip){message('Enter a numeric unicast IP address. No DNS lookup or network probe occurs.');return;}
  selected=null;await act({action:'manual',ip,name:$('telescope-name').value.trim(),model_key:$('manual-model').value||null});
});
$('rename-form').addEventListener('submit',event=>{event.preventDefault();if(selected)act({action:'rename',id:selected,name:$('rename-telescope').value.trim()});});
$('forget-telescope').addEventListener('click',async()=>{if(selected)await act({action:'forget',id:selected});});
$('connect-telescope').addEventListener('click',async()=>{
  const d=device();if(!d||d.source!=='simulated'||pending)return;
  pending=true;render(data);message('Requesting a backend simulated connection. No hardware access.');
  // Read-only refresh while this explicit request is running; never auto-connect.
  poll=setInterval(()=>api().catch(()=>{}),500);
  try{await act({action:'connect',id:d.id,outcome:$('simulation-outcome').value});}
  finally{clearInterval(poll);poll=null;pending=false;try{await api();}catch{message('State refresh failed. No retry was started.');}if(data)render(data);}
});
$('disconnect-telescope').addEventListener('click',()=>{if(selected)act({action:'disconnect',id:selected});});
addEventListener('pagehide',()=>{
 clearInterval(telemetryAgeTimer);
 clearInterval(poll);poll=null;clearInterval(setupPoll);setupPoll=null;
 if(['running','cancelling'].includes(data?.alpaca_setup?.state))fetch('/api/telescopes/v1',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},body:JSON.stringify({action:'cancel_discovery',job_id:data.alpaca_setup.id})}).catch(()=>{});
});
// Age displayed samples locally. This timer makes no HTTP or telescope requests.
const telemetryAgeTimer=setInterval(()=>{const d=device();if(d?.source==='alpaca')renderTelemetry(d);},1000);
try{
  const response=await fetch('/api/onboarding/v1/readiness',{signal:AbortSignal.timeout(5000)});
  if(!response.ok)throw new Error('Local readiness unavailable');const ready=await response.json();csrf=ready.csrf_token;cryptoReady=ready.crypto.ready;
  nativeAuthorization=ready.native_authorization||'unavailable';
  $('native-owner-code-row').hidden=nativeAuthorization!=='owner_code';
  $('native-owner-code').required=nativeAuthorization==='owner_code';
  await api();message('Choose simulated discovery for offline work, or find your real Seestar with native Alpaca. Hardware control stays disabled.');
}catch{message('Local service unavailable. Reload after the application is running; no connection was started.');}
