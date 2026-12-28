// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {observingWeather} from '/observing-weather.js';
import {continuousIntervals, intersectIntervals, scheduleIntervals} from '/planner-model.js';

const labels={
 favourable:'Favourable',unfavourable:'Outside preferences',unavailable:'Unavailable',
 stale:'Stale',conflicting:'Conflicting',
 cloud:'Cloud exceeds preference',precipitation_probability:'Precipitation probability exceeds preference',
 precipitation:'Precipitation forecast',gust:'Gusts exceed preference',dew_margin:'Small dew-point margin',
 conflicting_hours:'Conflicting values for the same forecast hour',missing_hour:'Missing forecast hour',
 forecast_stale:'Forecast has expired',forecast_unavailable:'No forecast to assess',
 missing_cloud:'Cloud unavailable',missing_precipitation_probability:'Precipitation probability unavailable',
 missing_precipitation:'Precipitation amount unavailable',missing_gust:'Gusts unavailable',
 missing_dew_margin:'Temperature or dew point unavailable',
};
const node=(tag,text)=>{const item=document.createElement(tag);if(text)item.textContent=text;return item;};
const bounds=slot=>[Date.parse(slot.start),Date.parse(slot.end)];
const siteSpec=site=>site?[site.id,site.latitude,site.longitude,site.timezone,site.elevation_m??0]:null;

export function weatherOverlap(row, weather) {
 const opportunities=scheduleIntervals(row?.opportunity?.intervals||[]);
 return intersectIntervals(opportunities, weather);
}

export function createPlannerWeather({getSite,getGeometry,getTarget,getWindow,csrf,onChange}) {
 const $=id=>document.getElementById(id);
 const consent=$('planning-weather-consent'), strict=$('planning-weather-use');
 const controls=[...document.querySelectorAll('[data-weather-limit]')];
 const page=$('planning-weather');
 const defaults=Object.fromEntries(controls.map(input=>[input.dataset.weatherLimit,Number(input.defaultValue)]));
 let preferenceRead, preferenceKey;
 const setLimits=values=>{for(const input of controls)input.value=values[input.dataset.weatherLimit];};
 let siteKey='',request,forecast=null,pending=false,issue='',expiryTimer,visibleKey='',visibleGeometry;
 const limits=()=>Object.fromEntries(controls.map(input=>[input.dataset.weatherLimit,input.valueAsNumber]));
 const validLimits=()=>controls.every(input=>input.validity.valid);
 const eligibleSite=()=>{const site=getSite();return site&&!site.simulation_site?site:null;};
 const context=()=>JSON.stringify(siteSpec(getSite()));
 const slotSet=()=>forecast?.forecast_state==='available'?forecast.slots:[];
 const favourable=()=>continuousIntervals(slotSet().filter(slot=>slot.state==='favourable').map(bounds));
 const time=instant=>siteClock(getSite()?.timezone||'UTC', {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'shortOffset'}).format(new Date(instant));
 const reasonText=slot=>slot.reasons.map(code=>labels[code]||code.replaceAll('_',' ')).join(' · ');
 const mode=()=>strict.checked?validLimits()&&forecast?.forecast_state==='available'?
   {revision:forecast.revision,limits:forecast.limits,intervals:favourable()}:
   {revision:null,limits:limits(),intervals:[]}:null;

 function statusAt(instant) {
  if(!forecast)return 'Local forecast unavailable';
  if(forecast.forecast_state!=='available')return 'Site forecast '+forecast.forecast_state;
  const slot=slotSet().find(row=>{const [a,b]=bounds(row);return a<=instant&&instant<b;});
  return slot?'Site forecast · '+labels[slot.state]+(slot.reasons.length?' · '+reasonText(slot):''):'Site forecast unavailable at this time';
 }
 function invalidate(nextIssue) {
  clearTimeout(expiryTimer);
  forecast=null;issue=nextIssue;
  paint(true);onChange();
 }
 function paint(force=false){
  const site=getSite(),spec=context();
  if(spec!==siteKey){
   siteKey=spec;request?.abort();request=null;pending=false;forecast=null;issue='';
   strict.checked=false;consent.checked=false;clearTimeout(expiryTimer);
   setLimits(defaults);preferenceRead?.abort();preferenceKey=null;
  }
  if(eligibleSite() && csrf() && preferenceKey!==spec){
   preferenceKey=spec;
   const controller=preferenceRead=new AbortController();
   api('preferences',AbortSignal.any([controller.signal,AbortSignal.timeout(6500)])).then(data=>{
    if(controller!==preferenceRead||controller.signal.aborted||context()!==spec)return;
    const changed=Object.entries(data.limits).some(([name,value])=>limits()[name]!==value);
    setLimits(data.limits);
    if(changed)invalidate('Saved site weather preferences loaded.');
   }).catch(error=>{
    if(controller===preferenceRead&&!controller.signal.aborted)
     invalidate(error.message||'Saved weather preferences could not be read.');
   });
  }
  const viewWindow=getWindow();
  const geometry=getGeometry();
  const signature=JSON.stringify([spec,forecast?.revision,forecast?.forecast_state,issue,pending,
    strict.checked,consent.checked,viewWindow?.start.utc,viewWindow?.end.utc]);
  if(!force&&signature===visibleKey&&geometry===visibleGeometry)return;
  visibleKey=signature;visibleGeometry=geometry;
  $('planning-weather-location').textContent=site?.simulation_site?
   'Holodeck has modelled conditions in Weather. This outlook uses the actual weather service for configured real sites.':
   site?.name?site.name+' · '+site.timezone:'Choose a configured observing site.';
  $('planning-weather-load').disabled=pending||!eligibleSite()||!validLimits();
  $('planning-weather-refresh').disabled=pending||!eligibleSite()||!validLimits()||!consent.checked;
  for(const input of [consent,strict,...controls])input.disabled=!eligibleSite()||!csrf();
  $('planning-weather-status').textContent=issue||(pending?'Checking site forecast…':forecast?
   (forecast.forecast_state==='available'?'Forecast available':forecast.provider_unavailable?'Weather provider unavailable · review the last forecast below':
    'Forecast '+forecast.forecast_state):'Weather outlook is optional. Geometry-only planning is available.');
  const actual=$('planning-weather-snapshot'), slots=$('planning-weather-hours'), opportunities=$('planning-weather-opportunities');
  actual.replaceChildren();slots.replaceChildren();opportunities.replaceChildren();
  if(forecast?.received_at){
   actual.append(node('p',forecast.source+' · received '+time(forecast.received_at)+
    (forecast.forecast_at?' · current model valid at '+time(forecast.forecast_at):'')));
   actual.append(node('p','Model issue time is unavailable. Current precipitation is modelled. Model visibility describes near-surface range. Astronomical transparency and seeing require other evidence.'));
   observingWeather(actual,forecast,site.timezone,{compact:true,showHours:false});
  }
  if(!forecast?.slots.length)return;
  const table=node('table'),caption=node('caption','Modelled weather by hour · '+site.timezone);
  const header=table.createTHead().insertRow(),body=table.createTBody();
  for(const name of ['Local interval','Suitability','Cloud','Precipitation','Wind, gusts and visibility','Dew margin','Reasons']){
   const th=node('th',name);th.scope='col';header.append(th);
  }
  const F=(value,suffix)=>Number.isFinite(value)?value+suffix:'—';
  const byTime=new Map(forecast.series.map(row=>[row.at,row]));
  for(const slot of forecast.slots){
   const readings=slot.values, later=byTime.get(slot.end)||{};
   const row=body.insertRow();row.dataset.weatherState=slot.state;
   const th=node('th',time(slot.start)+' → '+time(slot.end));th.scope='row';row.append(th);
   for(const value of [labels[slot.state],
    F(readings.cloud,'%')+' total · low '+F(later.cloud_cover_low,'%')+' · mid '+F(later.cloud_cover_mid,'%')+' · high '+F(later.cloud_cover_high,'%'),
    F(readings.precipitation_probability,'%')+' · '+F(readings.precipitation,' mm'),
    F(later.wind_speed_10m,' km/h')+' · gust '+F(readings.gust,' km/h')+
      (Number.isFinite(later.visibility)?' · model visibility '+F(later.visibility/1000,' km'):''),
    F(readings.dew_margin,' °C'),reasonText(slot)||'Within preferences'])row.append(node('td',value));
  }
  table.prepend(caption);slots.append(table);
  const list=node('ul');
  for(const [a,b] of favourable())list.append(node('li',time(a)+' → '+time(b)));
  opportunities.append(node('p',list.children.length?'Favourable forecast intervals for this site':'No favourable intervals established'));
  if(list.children.length)opportunities.append(list);
  const tonight=getWindow();
  if(tonight){
   const range=[[Date.parse(tonight.start.utc),Date.parse(tonight.end.utc)]];
   const minutes=windows=>Math.floor(windows.reduce((total,[a,b])=>total+b-a,0)/60000);
   const scoped=intersectIntervals(favourable(),range);
   opportunities.append(node('p',minutes(scoped)+' min of favourable weather inside the selected observing window.'));
   for(const row of geometry?.values()||[]){
    if(row.status!=='calculated')continue;
    const target=getTarget(row.id)?.name||row.id;
    opportunities.append(node('p',target+' · '+minutes(weatherOverlap(row,scoped))+' min overlapping calculated target opportunity'));
   }
  }
 }
 async function api(action,signal,revision){
  const site=eligibleSite();
  if(!site)throw Error('Weather needs a configured real observing site.');
  const response=await fetch('/api/environment/v1',{method:'POST',cache:'no-store',signal,
   headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf()||''},
   body:JSON.stringify({action,site_id:site.id,site:siteSpec(site),...(action==='preferences'?{}:{limits:limits()}),
    ...(action==='plan_forecast'?{consent:consent.checked}:{}),...(revision?{revision}:{})})});
  const data=await response.json();
  if(!response.ok)throw Error(data.error||'Forecast unavailable');
  return data;
 }
 async function load(action){
  if(pending||!validLimits())return;
  const captured=context(), controller=new AbortController();
  request=controller;pending=true;issue='';paint(true);
  try{
   const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(12000)]);
   if(action==='save_preferences'){
    await api(action,signal);
    action='outlook';
   }
   const data=await api(action,signal);
   if(request!==controller||captured!==context())return;
   forecast=data;
   clearTimeout(expiryTimer);
   if(data.forecast_state==='available'){
    const lifetime=Date.parse(data.expires_at)-Date.parse(data.checked_at);
    expiryTimer=setTimeout(()=>invalidate('Forecast expired. Review the latest outlook before using forecast limits.'),
      Math.max(0,Math.min(3600000,Number.isFinite(lifetime)?lifetime:0)));
   }
  }catch(error){
   if(request!==controller)return;
   forecast=null;issue=error.message;
  }finally{
   if(request===controller){request=null;pending=false;paint(true);onChange();}
  }
 }
 consent.onchange=()=>{if(!consent.checked&&pending){request?.abort();request=null;pending=false;}paint(true);};
 strict.onchange=()=>{paint(true);onChange();};
 $('planning-weather-load').onclick=()=>void load('outlook');
 $('planning-weather-refresh').onclick=()=>void load('plan_forecast');
 for(const input of controls)input.onchange=()=>{
  preferenceRead?.abort();
  request?.abort();request=null;pending=false;
  if(!input.reportValidity()||!validLimits()){
   invalidate('Correct the weather preferences before using forecast limits.');
   return;
  }
  invalidate('Saving site weather preferences…');
  void load('save_preferences');
 };
 async function verify(){
  const before=mode();
  if(!before)return;
  if(!before.revision)throw Error('Fresh forecast required. Load Weather outlook or explicitly use geometry-only planning.');
  const saved=JSON.stringify([context(),before]);
  try{
   const latest=await api('verify',AbortSignal.timeout(6500),before.revision);
   if(saved!==JSON.stringify([context(),mode()])||latest.revision!==before.revision)
    throw Error('Weather inputs changed. Review Weather outlook and run SMART Optimize again.');
  }catch(error){invalidate(error.message);throw error;}
 }
 page.closest('dialog')?.addEventListener('close',()=>{consent.checked=false;paint();});
 async function adopt(revision, preferences){
  if(!revision)return;
  const site=eligibleSite();
  if(!site)throw Error('Choose the configured WISH site before allocating.');
  strict.checked=true;
  preferenceRead?.abort();
  setLimits(preferences);
  invalidate('Checking the forecast used by WISH…');
  await load('outlook');
  if(!forecast||forecast.revision!==revision||forecast.forecast_state!=='available'){
   const note='The WISH forecast changed. Review Weather outlook before allocating, or explicitly use geometry-only planning.';
   invalidate(note);
   throw Error(note);
  }
 }
 function advisory(){
  if(strict.checked){strict.checked=false;paint(true);onChange();}
 }
 return {sync:paint,mode,verify,statusAt,adopt,advisory,preferences:limits,summary:()=>strict.checked?
  (forecast?.forecast_state==='available'?'Forecast limits active · site-wide estimates':'Forecast limits active · fresh forecast needed'):
  'Geometry-only allocation · weather advisory'};
}
