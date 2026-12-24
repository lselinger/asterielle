// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {heaterText} from '/heater-control.js';
import {installOperatingContext} from '/observatory-mode.js';
import {pulseRows} from '/pulse-telemetry.js';
import {installPocketMagic} from '/pocket-magic.js';
import {paintStorage} from '/observatory-storage.js';
import {installPlannerPresence} from '/session-presence.js';
import {pictureFrame,temporaryImageBrightness} from '/picture-frame.js';
const byId=id=>document.getElementById(id);
const pictureHost=byId('recorded-picture');
const livePicture=pictureFrame(pictureHost,{showIdentity:false});
const night=byId('pocket-night');
const theme=window.OpenSeestarTheme;
let previousTheme=theme.get();
const nativeBrightness=temporaryImageBrightness(byId('native-viewport'),byId('native-colour'));
function showNightState() {
  night.setAttribute('aria-pressed',String(theme.get()==='red-night-vision'));
  nativeBrightness.reset();
  byId('native-colour').hidden=theme.get()!=='red-night-vision'||byId('frame').hidden;
}
night.addEventListener('click',()=>{
  if(theme.get()==='red-night-vision') theme.set(previousTheme==='red-night-vision'?'deep-space':previousTheme);
  else {previousTheme=theme.get();theme.set('red-night-vision');}
});
new MutationObserver(showNightState).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
showNightState();
const demo=new URLSearchParams(location.search).get('demo')==='1';
if(!demo){
  fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)})
    .then(response=>response.ok?response.json():null)
    .then(settings=>{if(settings)installPlannerPresence(settings.config,settings.csrf_token);})
    .catch(()=>{});
}
const observatory=document.createElement('details');
const observatoryCaption=document.createElement('summary');observatoryCaption.textContent='Observatory mode';
observatory.append(observatoryCaption);document.querySelector('header.top').after(observatory);
observatory.hidden=demo;
const {paint:paintMode}=installOperatingContext(observatory,{
  stayOnPage:true,
  onMode(simulated){
    observatoryCaption.textContent=simulated?'Holodeck active · Observatory Mode':'Observatory Mode';
    observatoryCaption.classList.toggle('simulator-indicator',simulated);
  },
  onError(){observatory.open=true;}
});
document.addEventListener('asterielle:operating-context',event=>paintMode(event.detail));
const since=performance.now();
let state=null, timer, request, frameRequest, frameKey=null, frameURL=null, pendingStop=null, demoStopped=false;
if(demo){try{demoStopped=sessionStorage.getItem('pocket.demo-stopped')==='1';}catch{}}
let tab='overview', generation=0, transport='connecting', stopMessage='';
const names={disconnected:'Disconnected',idle:'Idle',imaging:'Imaging',reconnecting:'Reconnecting',
  unavailable:'Unavailable',preparing:'Preparing',stopping:'Stopping',connecting:'Connecting',nudging:'Steering mount'};
const actionLinks={remote:'/?view=remote',equipment:'/?classic=1#equipment',stargazing:'/?view=stargazing',observe:'/observe'};
const number=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0;
const time=value=>number(value)?[Math.floor(value/3600),Math.floor(value%3600/60),Math.floor(value%60)]
  .map(n=>String(n).padStart(2,'0')).join(':'):'—';
const text=(id,value)=>{const e=byId(id);if(e.textContent!==value)e.textContent=value;};
const tone=(id,value)=>{byId(id).dataset.tone=value;};
function pair(label,value){
  const group=document.createElement('div'),term=document.createElement('dt'),detail=document.createElement('dd');
  term.textContent=label;detail.textContent=value;group.append(term,detail);return group;
}
function clearFrame(){
  frameRequest?.abort();frameRequest=null;
  if(frameURL)URL.revokeObjectURL(frameURL);
  frameURL=null;frameKey=null;byId('frame').hidden=true;byId('frame').removeAttribute('src');byId('no-frame').hidden=false;
  text('frame-caption','');
  nativeBrightness.reset();
  byId('native-colour').hidden=true;
}
function showFrame(url,label){
  const image=byId('frame');
  image.alt=label;
  image.hidden=true;
  byId('no-frame').hidden=false;
  image.src=url;
  text('frame-caption',label);
}
const paintMagic=installPocketMagic(post,refresh);

function render(){
  const current=transport==='online'?state:null, hud=current?.hud, stack=current?.stack;
  paintMode(hud?.operating_context);
  paintMagic(demo ? null : current?.magic);
  byId('storage').hidden=demo;
  if(!demo)paintStorage(byId('storage'),current?.storage);
  const weather=current?.weather;
  byId('pocket-weather').hidden=!weather||demo;
  if(weather){
    const values=Object.entries({cloud_cover:'cloud',precipitation:'modelled precipitation',wind_gusts_10m:'gusts'})
      .flatMap(([key,label])=>{
        const sample=weather.values?.[key];
        return sample?.availability==='available'&&number(sample.value)?[`${label} ${sample.value}${sample.unit}`]:[];
      });
    text('pocket-weather-status',[weather.site,weather.source,
      weather.state==='available'?'Current forecast model':weather.state,
      ...values].join(' · '));
  }
  const phase=current?.phase||transport, imaging=phase==='imaging';
  text('phase',current?.stop_verified&&phase==='idle'?(current.outcome==='stopped'?'Stopped session':'Completed session'):names[phase]||names.unavailable);
  tone('phase',imaging?'healthy':['reconnecting','unavailable','stopping'].includes(phase)?'warn':'quiet');
  text('connection',hud?.connection||names[phase]||names.unavailable);
  tone('connection',hud?.connection==='Connected'?'healthy':['reconnecting','unavailable'].includes(phase)?'warn':'quiet');
  byId('battery').hidden=!number(hud?.battery);
  if(number(hud?.battery)){text('battery',hud.battery+'% battery');tone('battery',hud.battery<=15?'warn':'healthy');}
  const recorded=current?.source==='recorded';
  const sharedPicture=recorded||Boolean(current?.picture?.independent_stack);
  text('preview-title',sharedPicture&&current.picture?.recorded_outcome?'Saved stack':'Live stack');
  const source=recorded?'Recorded Sky · replayed acquisition':current?.source==='indoor'?'Indoor Hybrid · emulated sky':
    current?.source==='alpaca'?'Independent onboard camera':current?.source==='telescope'?'Astronomical imaging':hud?.connection==='Simulator'?'Holodeck':'';
  byId('source').hidden=!source||demo;text('source',source);
  const warning=hud?.warning||(phase==='reconnecting'&&!current?'Connection interrupted. Check the private network or VPN.':'');
  byId('notice').hidden=!warning;text('warning',warning);
  const warningURL=actionLinks[hud?.warning_link];
  const warningAction=byId('warning-action');warningAction.hidden=!warningURL;
  if(warningURL)warningAction.href=warningURL;else warningAction.removeAttribute('href');
  text('target',current?.target||'Observatory');
  text('exposure',[number(stack?.seconds)&&stack.seconds+(current?.source==='alpaca'?' s requested':' s subexposure'),current?.filter,current?.verified_plan_visit?'Linked Holodeck plan visit':null,current?.mount_mode,
    current?.alignment].filter(Boolean).join(' · '));
  const integrated=stack?.integration_seconds,goal=stack?.goal_seconds,elapsed=stack?.elapsed_seconds??stack?.elapsed_real_seconds;
  text('timer',time(integrated));text('goal',number(goal)?'Goal '+time(goal):number(integrated)?'No timed goal':'');
  const hasGoal=number(integrated)&&number(goal)&&goal>0;
  byId('goal-track').hidden=!hasGoal;
  if(hasGoal){
    const pc=Math.min(100,Math.floor(integrated/goal*100));
    byId('progress').value=pc;text('percentage',pc+'%');
  }
  const endMinutes=imaging&&hasGoal&&integrated>0&&number(elapsed)&&elapsed>0?Math.ceil((goal-integrated)*elapsed/integrated/60):null;
  byId('estimate').hidden=!number(endMinutes);
  if(number(endMinutes)){
    const expected=new Date(Date.now()+endMinutes*60000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
    text('estimate',endMinutes===0?'Integration goal reached':'Estimated finish '+expected+' · about '+endMinutes+' min');
  }
  const {accepted,rejected}=stack||{};
  const rate=number(accepted)&&number(rejected)&&accepted+rejected>0?Math.round(100*accepted/(accepted+rejected))+'%':'—';
  byId('stats').replaceChildren(pair('Accepted',number(accepted)?accepted:'—'),
    pair('Rejected',number(rejected)?rejected:'—'),pair('Success rate',rate));
  if(recorded)byId('context').replaceChildren(
    ...[number(stack?.processed)?pair('Frames processed',stack.processed+' / '+(stack.discovered??'—')):null,
        number(elapsed)?pair('Replay elapsed',time(elapsed)):null].filter(Boolean));
  else byId('context').replaceChildren(pair('Tracking',hud?.tracking===true?'On':hud?.tracking===false?'Off':'—'),
    pair('Session elapsed',time(elapsed)));
  const equipment=byId('equipment-readings');
  let equipmentRows=!demo&&hud ? pulseRows(hud.telemetry_profile_id,hud.device_telemetry,hud.operating_context) : [];
  if(!demo&&current?.source==='alpaca'){
    equipmentRows=equipmentRows.filter(([label])=>label!=='Dew heater switch');
    equipmentRows.push(['Dew heater',heaterText(current.heater)]);
  }
  equipment.hidden=!equipmentRows.length;
  equipment.querySelector('dl').replaceChildren(...equipmentRows.map(([label,value])=>pair(label,value)));
  byId('idle-links').hidden=phase==='imaging'||phase==='stopping'||phase==='preparing';
  byId('demo-link').hidden=demo;
  byId('stop-bar').hidden=!current?.can_stop&&phase!=='stopping'&&!stopMessage;
  const stop=byId('stop');
  stop.hidden=!current?.can_stop&&phase!=='stopping';
  stop.disabled=!current?.can_stop||pendingStop;
  text('stop',phase==='stopping'?(recorded?'Stopping replay…':'Stopping imaging…'):(recorded?'Stop Replay':'Stop Imaging'));
  text('stop-status',stopMessage);
  const history=byId('history');
  const rows=(hud?.history||[]).map(event=>{
    const row=document.createElement('li'),when=document.createElement('time'),message=document.createElement('span');
    row.dataset.tone=event.warning?'warn':'healthy';
    when.dateTime=event.at;const date=new Date(event.at);
    when.textContent=Number.isFinite(date.getTime())?date.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}):'';
    message.textContent=event.message;row.append(when,message);return row;
  });
  if(!rows.length){const empty=document.createElement('li');empty.textContent=hud?'No recent events':'Activity unavailable';rows.push(empty);}
  history.replaceChildren(...rows);
  if (!current) {
    pictureHost.hidden=true;
    byId('native-viewport').hidden=false;
    clearFrame();
  } else {
    pictureHost.hidden=!sharedPicture;
    byId('native-viewport').hidden=sharedPicture;
    if (sharedPicture) {
      livePicture.update(current.picture);
      text('frame-caption',current.preview_label||'');
    }
    else {
      livePicture.update({source:null});
      if (!imaging) clearFrame();
    }
  }
  text('no-frame',recorded&&current.preview&&!imaging?'Loading saved stack preview':imaging?'Waiting for an accepted stack preview':
     phase==='reconnecting'?'Preview temporarily unavailable':'No active stack preview');
}
function changeTab(){
  tab=['overview','stack','activity'].includes(location.hash.slice(1))?location.hash.slice(1):'overview';
  document.body.dataset.tab=tab;
  byId('overview').hidden=tab!=='overview';byId('activity').hidden=tab!=='activity';
  byId('preview').hidden=tab==='activity';byId('expand').hidden=tab==='stack';
  for(const link of document.querySelectorAll('.tabs a')){
    if(link.hash==='#'+tab)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');
  }
}
async function api(url,options={}){
  const response=await fetch(url,{cache:'no-store',...options});
  if(response.status===401){location.replace('/access?return=/pocket');throw Error('Sign in again');}
  if(!response.ok)throw Error('Observatory request unavailable');
  return response;
}
async function post(url,value,signal){
  const {csrf_token}=await (await api('/api/settings/v1',{signal})).json();
  return api(url,{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf_token},
    body:JSON.stringify(value),signal});
}
async function readFrame(current){
  if(demo){
    if(current.preview&&frameKey!==current.preview){frameKey=current.preview;showFrame(current.preview,'Synthetic simulator preview');}
    return;
  }
  const session=current.session, accepted=current.stack?.accepted;
  const recordedPreview=(current.source==='recorded'||current.picture?.independent_stack)&&current.preview;
  if((!recordedPreview&&(!Number.isInteger(accepted)||accepted<1))||!session||frameRequest)return;
  const key=session+':'+accepted+':'+(current.preview||'');
  if(frameKey===key)return;
  if(frameKey&&!frameKey.startsWith(session+':'))clearFrame();
  const controller=new AbortController();frameRequest=controller;
  const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(16000)]);
  try{
    const response=current.preview ? await api(current.preview,{signal}) :
      await post('/api/preview/v1/live',{action:'sky_frame',session},signal);
    if(requestIsCurrent()){
      if(['image/jpeg','image/png'].includes(response.headers.get('Content-Type'))){
        const next=URL.createObjectURL(await response.blob());
        if(!requestIsCurrent()){URL.revokeObjectURL(next);return;}
        if(frameURL)URL.revokeObjectURL(frameURL);
        frameURL=next;frameKey=key;showFrame(next,current.preview_label||'Native stack preview · '+accepted+' accepted at request');
      }else{
        const payload=await response.json();
        if(!requestIsCurrent())return;
        const busy=payload.preview_status==='Reading stack preview';
        if(!busy)frameKey=key;
        text('frame-caption',frameURL?'Last available native stack · awaiting update':payload.preview_status||'Stack preview unavailable');
      }
    }
  }catch{
    if(requestIsCurrent())text('frame-caption',frameURL?'Last available native stack · update interrupted':'Stack preview unavailable');
  }finally{if(frameRequest===controller)frameRequest=null;}
  function requestIsCurrent(){return !signal.aborted&&transport==='online'&&state?.session===session&&(state.phase==='imaging'||Boolean(recordedPreview&&state.preview===current.preview));}
}
async function refresh(){
  clearTimeout(timer);
  if(request||document.hidden)return;
  const controller=new AbortController(), version=generation;request=controller;
  const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(5500)]);
  try{
    const scenario=demoStopped?'idle':byId('scenario').value;
    const query=demo?'?demo='+scenario+'&tick='+Math.min(86400,Math.floor((performance.now()-since)/1000)):'';
    const next=await (await api('/api/pocket/v1'+query,{signal})).json();
    if(generation!==version)return;
    if(state?.session!==next.session)clearFrame();
    if(pendingStop&&(next.session!==pendingStop||['idle','unavailable','disconnected'].includes(next.phase))){
      stopMessage=next.stop_verified&&next.session===pendingStop?(next.source==='recorded'?'Replay stopped.':'Imaging stop verified.'):
        'Stop is unverified here. Check Astronomical Imaging.';
      pendingStop=null;
    }
    state=next;transport='online';render();
    if(next.source!=='recorded'&&!next.picture?.independent_stack&&next.phase==='imaging')void readFrame(next);
  }catch{
    if(generation===version){transport='reconnecting';render();}
  }finally{
    if(request===controller)request=null;
    if(!document.hidden)timer=setTimeout(refresh,generation===version?2200:0);
  }
}
byId('stop').addEventListener('click',async()=>{
  if(!state?.can_stop||transport!=='online'||pendingStop||!window.confirm(demo?'Stop this simulated observation?':state.source==='recorded'?'Stop this recorded replay?':'Stop the current imaging session?'))return;
  if(demo){demoStopped=true;try{sessionStorage.setItem('pocket.demo-stopped','1');}catch{}stopMessage='Simulated imaging stopped.';generation++;request?.abort();void refresh();return;}
  const session=state.session;pendingStop=session;stopMessage='Requesting Stop…';render();
  try{await post('/api/pocket/v1/stop',{session},AbortSignal.timeout(10000));if(pendingStop===session)stopMessage='Stop requested. Waiting for the observatory.';}
  catch{if(pendingStop===session){pendingStop=null;stopMessage='Stop could not be confirmed. Check imaging state before retrying.';}}
  render();void refresh();
});
byId('demo-controls').hidden=!demo;
byId('scenario').addEventListener('change',()=>{demoStopped=false;try{sessionStorage.removeItem('pocket.demo-stopped');}catch{}stopMessage='';generation++;request?.abort();clearFrame();void refresh();});
window.addEventListener('hashchange',()=>{changeTab();window.scrollTo(0,0);});
document.addEventListener('visibilitychange',()=>{if(document.hidden){clearTimeout(timer);request?.abort();clearFrame();}else void refresh();});
window.addEventListener('online',()=>void refresh());
window.addEventListener('offline',()=>{generation++;request?.abort();transport='reconnecting';render();});
if(window.isSecureContext&&'serviceWorker' in navigator){
  navigator.serviceWorker.register('/pocket/sw.js',{scope:'/pocket'}).catch(()=>{});
}
changeTab();void refresh();

if(location.hash==='#install'){
  history.replaceState(null,'','/pocket');
  if(!matchMedia('(display-mode: standalone)').matches)byId('install-guide').hidden=false;
}
byId('install-dismiss').onclick=()=>{byId('install-guide').hidden=true;};


byId('frame').addEventListener('load',event=>{
  if(transport!=='online'||(state?.phase!=='imaging'&&!(state?.source==='recorded'&&state.preview))||!event.currentTarget.naturalWidth)return;
  event.currentTarget.hidden=false;
  byId('native-colour').hidden=theme.get()!=='red-night-vision';
  byId('no-frame').hidden=true;
});
byId('frame').addEventListener('error',event=>{
  event.currentTarget.hidden=true;
  event.currentTarget.removeAttribute('src');
  byId('no-frame').hidden=false;
  text('no-frame','Stack preview unavailable');
  text('frame-caption','');
});
