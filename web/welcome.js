// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {newBrowserId} from '/browser-id.js';
import {renderReady} from '/ready-screen.js';
import {rememberMode} from '/observatory-preferences.js';
import {installDeveloperTools} from '/developer-tools.js';
const $=id=>document.getElementById(id),radio=name=>document.querySelector(`input[name=${name}]:checked`).value;
let config,token,step=0,data=null,candidate=null,manual=false,busy=false,searchStarted=false,monitorTimer=null,started=0,preparing=false,viewId=newBrowserId(),lastRecovery='',fetchedAt=performance.now();
const draftSiteId=newBrowserId();
const detailed=new URLSearchParams(location.search).has('edit');
let requestSequence=0;
const message=text=>{$('welcome-status').textContent=text;};
const profile=()=>data?.devices.find(p=>p.id===data.selected_id&&p.source==='alpaca');
async function api(value){
 const sequence=++requestSequence;
 const response=await fetch('/api/telescopes/v1',value?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify(value),signal:AbortSignal.timeout(7000)}:{cache:'no-store',signal:AbortSignal.timeout(5000)});
 const result=await response.json();if(!response.ok)throw new Error(result.error||'Your local service is unavailable.');
 if(sequence===requestSequence){data=result;fetchedAt=performance.now();}return result;
}
function show(index){
 step=index;document.querySelectorAll('[data-welcome-step]').forEach(n=>{n.hidden=Number(n.dataset.welcomeStep)!==index;});
 $('welcome-progress').parentElement.hidden=!detailed;
 $('welcome-step').textContent=`${index+1} of 4`;$('welcome-progress').value=index+1;$('welcome-back').hidden=!detailed||index===0;
 $('welcome-next').textContent=!detailed||index===3?'Connect':'Continue';
 if(index===3)$('welcome-review').textContent=`${candidate?.name||profile()?.model_name||'Your telescope'} · ${$('welcome-name').value.trim()||'Asterielle Observatory'}`;
 document.querySelector(`[data-welcome-step="${index}"] h1`).focus();
 if(index===1&&!detailed&&!searchStarted&&!profile()){
  $('welcome-find').hidden=false;$('welcome-next').hidden=true;return;
 }
 if(index===1&&!searchStarted){
  searchStarted=true;
  if(profile()){candidate={name:profile().model_name,record_id:profile().id};$('welcome-found').hidden=false;$('welcome-found').textContent=`${candidate.name} remembered. Connection will be checked when you continue.`;$('welcome-search').textContent='Your saved telescope is selected.';$('welcome-next').disabled=false;}
  else search();
 }
}
function siteChoice(){
 const kind=radio('location');if(kind==='later')return null;
 if(kind==='saved')return config.sites.find(s=>s.id===$('welcome-saved-site').value)||null;
 const lat=$('welcome-latitude'),lon=$('welcome-longitude'),zone=$('welcome-timezone').value.trim();
 if(!lat.value||!lon.value||!lat.checkValidity()||!lon.checkValidity())throw new Error('Enter a latitude and longitude, use your location, or choose Later.');
 try{new Intl.DateTimeFormat('en',{timeZone:zone});if(!zone)throw new Error();}catch{throw new Error('Choose a valid timezone for your observing site.');}
 return {id:draftSiteId,name:$('welcome-site-name').value.trim()||'Observing site',latitude:lat.valueAsNumber,longitude:lon.valueAsNumber,elevation_m:0,timezone:zone};
}
function locationFields(){
 const kind=radio('location');$('welcome-site').hidden=!['home','custom'].includes(kind);$('welcome-saved').hidden=kind!=='saved';
 if(kind==='home')$('welcome-site-name').value='Home';if(kind==='custom'&&$('welcome-site-name').value==='Home')$('welcome-site-name').value='Observing site';
}
async function save(mode){
 const next=structuredClone(config),site=detailed?siteChoice():config.sites.find(s=>s.id===config.active_site_id);
 next.observatory_name=$('welcome-name').value.trim()||'Asterielle Observatory';
 if(site){const index=next.sites.findIndex(s=>s.id===site.id);if(index<0)next.sites.push(site);else if(site.id===draftSiteId)next.sites[index]=site;}
 next.active_site_id=site?.id||null;next.experience_level=radio('experience');next.welcome_mode=mode;next.completed=true;
 if(detailed)next.check_availability=mode==='live'&&$('welcome-availability').checked;
 const response=await fetch('/api/settings/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify(next),signal:AbortSignal.timeout(10000)});
 const result=await response.json();if(!response.ok)throw new Error('Your settings could not be saved. Reload before trying again; existing data is preserved.');
 config=result.config;rememberMode(mode);document.body.dataset.experience=config.experience_level;
}
function paintSearch(){
 const journey=data?.connection_journey;
 if(!manual){
  const results=journey?.candidates||[];
  if(results.length===1)candidate=results[0];
  if(results.length>1&&!results.some(c=>c.candidate_id===candidate?.candidate_id))candidate=null;
  const previous=$('welcome-device').value,signature=JSON.stringify(results.map(c=>[c.candidate_id,c.name]));
  if($('welcome-device').dataset.signature!==signature){
   $('welcome-device').dataset.signature=signature;
   $('welcome-device').replaceChildren(new Option('Choose your telescope',''),...results.map((c,i)=>new Option(c.name+(results.filter(r=>r.name===c.name).length>1?` · ${i+1}`:''),c.candidate_id)));
   $('welcome-device').value=previous;
  }
  $('welcome-choice').hidden=results.length<2;
 }
 const searching=['searching','cancelling'].includes(journey?.state)||data?.alpaca_setup?.state==='running';
 $('welcome-found').hidden=!candidate;$('welcome-found').textContent=candidate?`${candidate.name} found. So far, so good.`:'';
 $('welcome-search').textContent=searching?'Searching for your telescope…':candidate?'Your telescope’s service is verified. We’ll connect only when you approve.':journey?.state==='choose'?'Choose the telescope you want to use.':"We can’t find your telescope. Check that it’s powered on and connected to your network.";
 $('welcome-search-help').hidden=searching||!!candidate||journey?.state==='choose';
 if(step===1){$('welcome-next').disabled=searching||!candidate;$('welcome-next').hidden=!detailed&&!candidate;}
 $('welcome-search-again').disabled=searching;$('welcome-manual').disabled=searching;
}
function showResult(){
 preparing=false;$('welcome-preparing').hidden=true;$('welcome-ready').hidden=false;$('welcome-simulator').hidden=true;
 paintResult();
 const heading=$('welcome-ready-summary').querySelector('h1');heading.tabIndex=-1;heading.focus();
}
function paintResult(){
 const p=profile();renderReady($('welcome-ready-summary'),p,(performance.now()-fetchedAt)/1000);
 const g=p?.observatory?.guided||{},s=p?.observatory;
 const phase=g.phase||'unavailable';if(lastRecovery!==phase){lastRecovery=phase;$('welcome-restarted').checked=false;}
 const recovery=s?.recovery?.required||s?.error||!(s?.readiness?.ready_for_control??s?.readiness?.ready_for_sky);
 $('welcome-recovery').hidden=!recovery;$('welcome-restart-check').hidden=phase!=='restart';
 if(s?.observation_session&&!s.safety_stop&&s.telemetry?.groups.some(g=>g.device_connected===true))$('welcome-recovery').hidden=true;
 const resume=!!s?.owned_interfaces?.length&&s.error&&!s.safety_stop&&s.polling==='paused';
 $('welcome-recover').hidden=!!s?.safety_stop||(!resume&&(phase==='assistance'||s?.owned_interfaces?.length&&['connected','partial'].includes(phase)));
 $('welcome-recover').disabled=busy;
 const copy=s?.safety_stop?'Requests stopped for a safety check. Inspect your telescope, finish any activity in its controlling app, and use the manufacturer’s safe recovery instructions. Asterielle will not send a stop or disconnect command.':
  phase==='controller'?'Another connection may still be open. Finish imaging or schedules and disconnect in the other controller, then continue here. Asterielle has not taken it over.':
  phase==='restart'?'The previous connection is still open. If you cannot find its controller, be present with the telescope idle and clear, then follow the manufacturer’s normal shutdown and startup procedure. Asterielle cannot restart it.':
  phase==='assistance'?'The connection is still unresolved. Stop here, close other controllers and check power and Wi-Fi. If needed, ask for supervised recovery help. Your plans and settings are safe.':
  s?.owned_interfaces?.length?'Your verified connection is retained. Some readings are unavailable. You can explore and plan; equipment status will show which measurements need attention.':'Check power, Wi-Fi and that other controllers are disconnected. No connection has been taken over.';
 $('welcome-recovery-copy').textContent=copy;
 $('welcome-recover').textContent=resume?'Resume equipment updates':!p?'Find my telescope':phase==='controller'?'Continue connecting':phase==='restart'?'Reconnect after restart':'Try connecting again';
}
async function register(visible){
 if(!profile())return;
 try{await fetch('/api/telescopes/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify({action:'session_view',id:profile().id,view_id:viewId,visible}),signal:AbortSignal.timeout(5000),keepalive:!visible});}catch{}
}
function scheduleMonitor(){clearTimeout(monitorTimer);monitorTimer=setTimeout(monitor,400);}
async function monitor(){
 if(busy)return scheduleMonitor();
 try{
  await api();
  if(preparing){
   const s=profile()?.observatory;$('welcome-prepare-status').textContent=s?.job?.stage||'Verifying and connecting your telescope…';
   if(s?.job?.state==='complete'){await register(!document.hidden);await api();showResult();}
  }else if(step===1&&$('welcome-ready').hidden)paintSearch();
  else if(!$('welcome-ready').hidden)paintResult();
  const pending=data?.observatory_operation?.state==='running'||['running','cancelling'].includes(data?.alpaca_setup?.state)||['searching','cancelling'].includes(data?.connection_journey?.state);
  if(pending&&performance.now()-started<100000)return scheduleMonitor();
  if(preparing){showResult();message('Preparation could not be confirmed. No automatic connection retry was sent.');}
 }catch{message('The local service is unavailable. Reload to check the outcome; no automatic connection retry was sent.');if(preparing)showResult();}
}
async function search(){
 if(busy)return;busy=true;searchStarted=true;candidate=null;manual=false;message('');$('welcome-find').hidden=true;$('welcome-next').disabled=true;
 try{await api({action:'find_observatory'});started=performance.now();paintSearch();scheduleMonitor();}
 catch{message('Search could not start. Finish any existing session, or check your local service.');$('welcome-search-help').hidden=false;}
 finally{busy=false;}
}
async function connectFromWelcome(){
 if(busy||!candidate)return;
 busy=true;message('');$('welcome-next').disabled=true;
 try{
  if(!candidate.record_id)await api({action:'remember_alpaca',candidate_id:candidate.candidate_id,name:candidate.name});
  const id=candidate.record_id||data.selected_id;
  await save('live');
  const response=await fetch('/api/observe/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},
   body:JSON.stringify({action:'connect',source:'alpaca',profile_id:id}),signal:AbortSignal.timeout(10000)});
  const result=await response.json();
  if(!response.ok)throw new Error(result.error||'The telescope could not connect.');
  location.assign('/observe');
 }catch(error){message(error.message);$('welcome-next').disabled=false;}finally{busy=false;}
}
async function prepare(){
 if(busy||!candidate)return;busy=true;message('');$('welcome-next').disabled=true;
 try{
  await save('live');$('welcome-form').hidden=true;$('welcome-preparing').hidden=false;$('welcome-simulator').hidden=true;preparing=true;started=performance.now();
  if(candidate.record_id)await api({action:'connect_observatory',id:candidate.record_id});
  else if(manual){await api({action:'remember_alpaca',candidate_id:candidate.candidate_id,name:candidate.name});await api({action:'connect_observatory',id:data.selected_id});}
  else await api({action:'connect_discovered',candidate_id:candidate.candidate_id});
  scheduleMonitor();
 }catch(error){message(error.message);showResult();}finally{busy=false;$('welcome-next').disabled=false;}
}
$('welcome-form').addEventListener('submit',event=>{
 event.preventDefault();if(busy)return;
 if(!detailed){connectFromWelcome();return;}
 try{if(step===0)siteChoice();if(step===1&&!candidate)return;if(step===3){prepare();return;}message('');show(step+1);$('welcome-next').disabled=false;}
 catch(error){message(error.message);}
});
$('welcome-back').addEventListener('click',async()=>{
 if(busy)return;if(step===1&&['searching','cancelling'].includes(data?.connection_journey?.state)){await api({action:'cancel_observatory_search'});clearTimeout(monitorTimer);searchStarted=false;}
 message('');show(Math.max(0,step-1));$('welcome-next').disabled=false;
});
for(const n of document.querySelectorAll('input[name=location]'))n.addEventListener('change',locationFields);
$('welcome-device').addEventListener('change',()=>{candidate=data.connection_journey.candidates.find(c=>c.candidate_id===$('welcome-device').value)||null;paintSearch();});
$('welcome-find').addEventListener('click',search);
$('welcome-search-again').addEventListener('click',search);
$('welcome-manual').addEventListener('click',async()=>{
 if(busy)return;busy=true;candidate=null;message('');
 try{
  await api({action:'verify_alpaca',ip:$('welcome-ip').value.trim(),port:Number($('welcome-port').value)});started=performance.now();
  const end=performance.now()+25000;
  while(data.alpaca_setup.state==='running'&&performance.now()<end){await new Promise(r=>setTimeout(r,400));await api();}
  const result=data.alpaca_setup.results.find(r=>r.management_verified&&r.model);
  if(!result)throw new Error('The telescope did not verify at that address. Check the address and network.');
  manual=true;candidate={...result,name:result.model};$('welcome-choice').hidden=true;paintSearch();
 }catch(error){message(error.message);}finally{busy=false;}
});
$('welcome-use-location').addEventListener('click',()=>{
 const button=$('welcome-use-location');button.disabled=true;$('welcome-location-status').textContent='Waiting for location permission…';
 if(!navigator.geolocation){button.disabled=false;$('welcome-location-status').textContent='Location is unavailable here. Enter coordinates or choose Later.';return;}
 navigator.geolocation.getCurrentPosition(position=>{
  $('welcome-latitude').value=position.coords.latitude;$('welcome-longitude').value=position.coords.longitude;
  $('welcome-location-status').textContent='Location filled in locally. Check the timezone for this site.';button.disabled=false;
 },()=>{$('welcome-location-status').textContent='Location was not shared. Enter coordinates or choose Later.';button.disabled=false;},{timeout:8000,maximumAge:0,enableHighAccuracy:false});
});
$('welcome-simulator').addEventListener('click',async()=>{
 if(busy)return;busy=true;
 try{if(['searching','cancelling'].includes(data?.connection_journey?.state))await api({action:'cancel_observatory_search'});await save('simulator');location.assign('/');}
 catch(error){message(error.message);}finally{busy=false;}
});
$('welcome-stop').addEventListener('click',async()=>{if(profile())try{await api({action:'session_stop',id:profile().id});}catch{message('Could not confirm the stop. No hardware stop command was sent.');}});
$('welcome-recover').addEventListener('click',async()=>{
 if(busy)return;
 if(!profile()){$('welcome-ready').hidden=true;$('welcome-form').hidden=false;$('welcome-simulator').hidden=false;searchStarted=false;show(1);return;}
 if(profile().observatory.owned_interfaces.length&&profile().observatory.error&&profile().observatory.polling==='paused'&&!profile().observatory.safety_stop){
  busy=true;try{await api({action:'session_auto',id:profile().id,enabled:true});await register(!document.hidden);await api();paintResult();}catch{message('Updates could not be resumed. Check the local service.');}finally{busy=false;}return;
 }
 const phase=profile().observatory.guided?.phase;
 if(phase==='restart'&&!$('welcome-restarted').checked){message('Confirm a safe restart before reconnecting.');$('welcome-restarted').focus();return;}
 busy=true;preparing=true;$('welcome-preparing').hidden=false;$('welcome-ready').hidden=true;started=performance.now();
 try{await api(['controller','restart'].includes(phase)?{action:'continue_observatory',id:profile().id,after_restart:phase==='restart'}:{action:'connect_observatory',id:profile().id});scheduleMonitor();}
 catch(error){message(error.message);showResult();}finally{busy=false;}
});
document.addEventListener('visibilitychange',()=>register(!document.hidden));window.addEventListener('pagehide',()=>{clearTimeout(monitorTimer);register(false);});
setInterval(()=>{if(!$('welcome-ready').hidden&&!document.hidden){register(true);if(!busy)api().then(paintResult).catch(()=>{paintResult();message('Updates are unavailable. Your previous readings are aging.');});}},8000);
setInterval(()=>{if(!$('welcome-ready').hidden)paintResult();},1000);
installDeveloperTools();
try{
 const response=await fetch('/api/settings/v1',{signal:AbortSignal.timeout(5000)}),settings=await response.json();
 if(settings.application_build!=='phase-1ak-friendly-lan')throw new Error('Asterielle was updated. Close and reopen Asterielle, not your telescope, to finish the update.');
 if(!response.ok||!settings.config)throw new Error('Your settings need recovery. Existing files are preserved; open Settings for help.');
 config=settings.config;token=settings.csrf_token;await api();$('welcome-name').value=config.observatory_name;$('welcome-timezone').value=settings.suggested_timezone||Intl.DateTimeFormat().resolvedOptions().timeZone||'';
 if(config.sites.length){$('welcome-saved-option').hidden=false;$('welcome-saved-site').replaceChildren(...config.sites.map(s=>new Option(s.name,s.id)));if(config.active_site_id){document.querySelector('input[name=location][value=saved]').checked=true;$('welcome-saved-site').value=config.active_site_id;locationFields();}}
 document.querySelector(`input[name=experience][value=${config.experience_level}]`).checked=true;message('');
 if(config.completed&&!detailed&&!new URLSearchParams(location.search).has('connect')){await register(!document.hidden);await api();showResult();}else{$('welcome-form').hidden=false;$('welcome-simulator').disabled=false;show(detailed?0:1);}
}catch(error){message(error.message);const link=document.createElement('a');link.href='/settings';link.textContent='Open Settings';$('welcome-status').append(' ',link);}
