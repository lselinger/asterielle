// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {formatDuration,readWindowIntent,saveWindowIntent,withPlanWrite} from '/planner-model.js';
// Local-time resolution and solar geometry come exclusively from Python.
// The server owns calculation slots across all pages and browser contexts.
export async function requestVisibility(action,body,signal,onBusy=()=>{}) {
  const delays=[1000,2000,4000,8000];
  for(let attempt=0;;attempt++){
    signal.throwIfAborted();
    const response=await fetch('/api/visibility/v1/'+action,{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal});
    const data=await response.json();
    if(response.status===503&&data.code==='calculation_busy'&&attempt<delays.length){
      onBusy();
      await new Promise((resolve,reject)=>{
        function abort(){clearTimeout(timer);reject(signal.reason);}
        const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve();},delays[attempt]);
        signal.addEventListener('abort',abort,{once:true});
        if(signal.aborted)abort();
      });
      continue;
    }
    if(!response.ok)throw Error(data.error??'Local calculation unavailable');
    if(data.source!=='calculated'||data.physical_control!==false)throw Error('Unexpected calculation source');
    return data;
  }
}

export function createObservingWindow({getSite, onChange,getPlanId=()=>null,canSave=()=>true,queueAstronomy=job=>job()}) {
  const $=id=>document.getElementById(id);
  const eventNames={sunset:'Sunset',civil_dusk:'Civil dusk',nautical_dusk:'Nautical dusk',astronomical_dusk:'Astronomical dusk',astronomical_dawn:'Astronomical dawn',nautical_dawn:'Nautical dawn',civil_dawn:'Civil dawn',sunrise:'Sunrise'};
  const presetNames={sun:'Sunset → sunrise',civil:'Civil dusk → dawn (−6°)',nautical:'Nautical dusk → dawn (−12°)',astronomical:'Astronomical dusk → dawn (−18°)'};
  let loadedPlan=null,loadedContext='',loadedVirtual=false,context='', solarContext='', resolved=null, solar=null, windowToken=0, solarToken=0;
  let pendingWindow=null,pendingSolar=null,timer=null, dateAuto=true,lastZone='',inputZone='';
  let savedIntent=null;
  let knownAmbiguity={start:false,end:false};
  const node=(tag,text,className)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(className)n.className=className;return n;};
  function siteInput() {
    const site=getSite();
    if(!site)throw new Error('Choose or save an observing site. Its latitude, longitude and IANA timezone are required.');
    if(!Number.isFinite(site.latitude)||Math.abs(site.latitude)>90||!Number.isFinite(site.longitude)||Math.abs(site.longitude)>180||!site.timezone)throw new Error('Site configuration is incomplete or invalid. Edit the observing site.');
    try{new Intl.DateTimeFormat('en',{timeZone:site.timezone}).format();}catch{throw new Error('Site timezone is invalid. Edit the observing site.');}
    return {latitude:site.latitude,longitude:site.longitude,timezone:site.timezone,...(site.elevation_m===undefined?{}:{elevation_m:site.elevation_m})};
  }
  function today(zone) {
    const parts=new Intl.DateTimeFormat('en',{...(zone?{timeZone:zone}:{}),year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(getSite()?.simulated_at?new Date(getSite().simulated_at):new Date());
    const get=type=>parts.find(p=>p.type===type).value;return `${get('year')}-${get('month')}-${get('day')}`;
  }
  function intent() {
    const startFold=$('window-fold').value,endFold=$('window-end-fold').value;
    return {date:$('window-date').value,time:$('window-time').value,end_time:$('window-end').value,
      end_next_day:$('window-next-day').value==='true',...(startFold===''?{}:{fold:Number(startFold)}),...(endFold===''?{}:{end_fold:Number(endFold)})};
  }
  const windowKey=()=>getSite()?.simulation_site&&getPlanId()?getPlanId()+'@holodeck:'+getSite().simulation_site:getPlanId();
  function siteIdentity() {
    const site=getSite();
    if(!site)return null;
    // Advancing Holodeck's clock does not change an explicitly selected
    // observing window or the site used to resolve its endpoints.
    const {simulated_at,...identity}=site;
    return identity;
  }
  const key=()=>JSON.stringify([siteIdentity(),intent()]);
  const valid=()=>resolved!==null&&context===key();
  function windowMessage(text,error=false) {$('window-status').textContent=text;$('window-status').className=`small ${error?'warning':'muted'}`;}
  function labelTime(event) {const local=event.rounded_local??event.local;return local.slice(0,16).replace('T',' ')+' '+local.slice(-6);}
  function missingReason(name) {
    if(!solar)return 'Unavailable · no solar calculation';
    const threshold=name==='sunset'||name==='sunrise'?'sun':name.split('_')[0];
    const state=solar.thresholds[threshold].status;
    if(state==='offline_data_out_of_range')return 'Unavailable · outside offline data range';
    if(state==='always_above')return 'Does not occur · Sun stays above this boundary';
    if(state==='always_below')return 'Does not occur · Sun stays below this boundary';
    return 'Does not occur in this noon-to-noon interval';
  }
  function renderSolar() {
    $('solar-events').replaceChildren();$('night-timeline').replaceChildren();
    for(const [id,label] of Object.entries(presetNames)) {
      const option=$('window-preset').querySelector(`option[value="${id}"]`),preset=solar?.presets[id];
      option.disabled=!preset?.available;option.textContent=label+(preset?.available?'':' · unavailable');option.title=preset?.reason??'Calculate solar boundaries for this site and date first.';
    }
    if(!solar)return;
    const detail=$('solar-detail').checked;
    for(const [name,label] of Object.entries(eventNames)) {
      if(!detail&&!['sunset','sunrise','astronomical_dusk','astronomical_dawn'].includes(name))continue;
      const event=solar.events[name],row=node('div',undefined,'solar-event');row.append(node('dt',label));
      const value=node('dd');if(event){const time=node('time',labelTime(event));time.dateTime=event.local;value.append(time);}else value.textContent=missingReason(name);
      row.append(value);$('solar-events').append(row);
    }
    if(solar.status!=='calculated')return;
    const ns='http://www.w3.org/2000/svg';
    const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 600 48');svg.setAttribute('role','img');svg.setAttribute('aria-label','Night timeline from local noon to following noon. Sunset, astronomical dusk, astronomical dawn and sunrise are marked when present. Exact local times and missing events are listed below.');
    const shape=(tag,attributes)=>{const s=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attributes))s.setAttribute(k,v);svg.append(s);return s;};
    const a=Date.parse(solar.range_start.utc),b=Date.parse(solar.range_end.utc),x=event=>8+(Date.parse(event.utc)-a)/(b-a)*584;
    shape('rect',{x:8,y:16,width:584,height:16,rx:8,class:'night-day'});
    for(const [name,style] of [['sun','night-twilight'],['astronomical','night-dark']]) {
      for(const interval of solar.thresholds[name].below_intervals)shape('rect',{x:x(interval.start),y:16,width:Math.max(0,x(interval.end)-x(interval.start)),height:16,class:style});
    }
    for(const [name,label] of Object.entries(eventNames)) {
      const event=solar.events[name],core=['sunset','sunrise','astronomical_dusk','astronomical_dawn'].includes(name);
      if(!event||(!core&&!detail))continue;
      const tick=shape('line',{x1:x(event),x2:x(event),y1:core?7:13,y2:core?41:35,class:name.startsWith('sun')?'solar-tick sun-tick':'solar-tick twilight-tick'});
      const title=document.createElementNS(ns,'title');title.textContent=`${label}: ${labelTime(event)}`;tick.append(title);
    }
    $('night-timeline').append(svg,node('p','Local noon → following noon · orange: sunset/rise · blue: twilight','small muted'));
  }
  async function loadSolar(site,date) {
    const submitted=JSON.stringify([site,date]),token=++solarToken;pendingSolar?.abort();pendingSolar=new AbortController();const controller=pendingSolar;
    solar=null;renderSolar();$('refresh-solar').disabled=true;$('solar-status').textContent=`Calculating solar boundaries offline · ${site.timezone}…`;
    try{
      const data=await queueAstronomy(()=>token===solarToken&&submitted===solarContext?requestVisibility('solar',{site,date},controller.signal,()=>{
        if(token===solarToken)$('solar-status').textContent='Calculations are busy. Waiting to calculate solar boundaries…';
      }):null);if(!data)return;
      if(token!==solarToken||submitted!==solarContext)return;
      solar=data;renderSolar();
      const absent=Object.entries(presetNames).filter(([name])=>!data.presets[name].available).map(([,label])=>label);
      $('solar-status').textContent=data.status==='calculated'?`Calculated solar boundaries · ${data.timezone} · IERS ${data.data_status}; valid before ${data.data_valid_until_utc.slice(0,10)} UTC. ${absent.length?'Unavailable suggestions: '+absent.join('; ')+'.':'All suggestions available.'} Choose a preset to populate editable times.`:`Solar events unavailable: outside offline data range (ending before ${data.data_valid_until_utc.slice(0,10)} UTC). Custom windows remain editable.`;
    }catch(error){if(token===solarToken){$('solar-status').textContent=`Solar events unavailable: ${error.message}. Custom windows remain editable.`;}}
    finally{if(token===solarToken){$('refresh-solar').disabled=false;onChange();}}
  }
  async function persist(proposal,{defaultOnly=false}={}){
    const site=getSite(),id=windowKey(),identity=loadedContext;
    if(!id||!canSave())return false;
    return withPlanWrite(()=>{
      if(id!==windowKey()||identity!==loadedContext||!canSave())return false;
      const current=readWindowIntent(id,site);
      if(defaultOnly&&current)return false;
      if(JSON.stringify(current)!==JSON.stringify(savedIntent)&&JSON.stringify(current)!==JSON.stringify(proposal)){
        windowMessage('Window changed in another workspace. Your entered times are still here. Load the latest plan before saving again.',true);
        return false;
      }
      if(!saveWindowIntent(id,site,proposal)){
        windowMessage('Window could not be saved in this browser. Entered times retained.',true);
        return false;
      }
      savedIntent=proposal;
      return true;
    });
  }
  function sync() {
    const identity=JSON.stringify([getPlanId(),siteIdentity()]);
    let initializeIntent=false;
    if(identity!==loadedContext){
      const simulated=Boolean(getSite()?.simulation_site);
      if(loadedContext&&(loadedPlan!==getPlanId()||loadedVirtual!==simulated)){
        dateAuto=true;lastZone='';inputZone='';knownAmbiguity={start:false,end:false};
        $('window-time').value='20:00';$('window-end').value='04:00';$('window-next-day').value='true';
        $('window-fold').value='';$('window-end-fold').value='';
      }
      loadedPlan=getPlanId();loadedVirtual=simulated;loadedContext=identity;
      const saved=savedIntent=readWindowIntent(windowKey(),getSite());
      initializeIntent=!saved;
      if(saved){
        for(const [key,id] of Object.entries({date:'window-date',time:'window-time',end_time:'window-end',end_next_day:'window-next-day',fold:'window-fold',end_fold:'window-end-fold'}))
          $(id).value=saved[key]===undefined?'':String(saved[key]);
        dateAuto=false;inputZone=getSite().timezone;
      }
    }
    let site;
    try{site=siteInput();}catch(error){
      if(context!==key()){context=key();windowToken++;solarToken++;pendingWindow?.abort();pendingSolar?.abort();clearTimeout(timer);resolved=null;solar=null;solarContext='';renderSolar();}
      $('window-duration').value='Unavailable';windowMessage(error.message,true);$('refresh-solar').disabled=true;$('solar-status').textContent=error.message;return;
    }
    if(inputZone&&inputZone!==site.timezone){$('window-fold').value='';$('window-end-fold').value='';knownAmbiguity={start:false,end:false};}
    inputZone=site.timezone;
    if(dateAuto&&lastZone!==site.timezone){$('window-date').value=today(site.timezone);lastZone=site.timezone;}
    // Retain a default for linked Capture views. Rendering may fill an empty slot,
    // but only an explicit edit can replace a stored window.
    if(initializeIntent)void persist(intent(),{defaultOnly:true});
    const next=key();
    if(next!==context){
      context=next;const token=++windowToken;pendingWindow?.abort();clearTimeout(timer);resolved=null;
      $('window-fold').parentElement.hidden=!knownAmbiguity.start;$('window-end-fold').parentElement.hidden=!knownAmbiguity.end;
      $('window-duration').value='Resolving…';windowMessage(`Resolving both endpoints in ${site.timezone}…`);
      timer=setTimeout(async()=>{
        pendingWindow=new AbortController();const controller=pendingWindow;
        try{
          const data=await requestVisibility('window',{site,window:intent()},controller.signal);
          if(token!==windowToken||next!==key())return;
          resolved=data;const m=data.duration_minutes;knownAmbiguity=data.ambiguous;
          $('window-fold').parentElement.hidden=!data.ambiguous.start;$('window-end-fold').parentElement.hidden=!data.ambiguous.end;
          $('window-duration').value=`${formatDuration(m*60)} elapsed`;
          windowMessage(`${labelTime(data.start)} → ${labelTime(data.end)} · ${data.timezone}. Duration includes DST changes.`);
        }catch(error){if(token===windowToken){resolved=null;$('window-duration').value='Unavailable';windowMessage(error.message,true);
          if(error.message.includes('Ambiguous')){const end=error.message.startsWith('End:');knownAmbiguity[end?'end':'start']=true;$(end?'window-end-fold':'window-fold').parentElement.hidden=false;}}}
        finally{if(token===windowToken)onChange();}
      },120);
    }
    const nextSolar=JSON.stringify([site,$('window-date').value]);
    if(nextSolar!==solarContext){solarContext=nextSolar;$('window-preset').value='custom';loadSolar(site,$('window-date').value);}
  }
  function init() {
    let zone;try{zone=siteInput().timezone;}catch{}
    $('window-date').value=today(zone);lastZone=zone??'';
    $('window-fold').parentElement.hidden=true;$('window-end-fold').parentElement.hidden=true;
    for(const id of ['window-date','window-time','window-end','window-next-day','window-fold','window-end-fold']) {
      $(id).addEventListener('change',()=>{if(id==='window-date'){dateAuto=false;$('window-fold').value='';$('window-end-fold').value='';knownAmbiguity={start:false,end:false};}
        if(id==='window-time'){$('window-fold').value='';knownAmbiguity.start=false;}if(id==='window-end'||id==='window-next-day'){$('window-end-fold').value='';knownAmbiguity.end=false;}$('window-preset').value='custom';sync();void persist(intent());onChange();});
    }
    $('window-preset').addEventListener('change',()=>{
      const preset=solar?.presets[$('window-preset').value];if(!preset?.available)return;
      const w=preset.window;dateAuto=false;knownAmbiguity={start:false,end:false};$('window-time').value=w.time;$('window-end').value=w.end_time;
      $('window-next-day').value=String(w.end_next_day);$('window-fold').value=String(w.fold);$('window-end-fold').value=String(w.end_fold);sync();void persist(intent());onChange();
    });
    $('solar-detail').addEventListener('change',renderSolar);
    window.addEventListener('pagehide',()=>{pendingSolar?.abort();pendingWindow?.abort();});
    $('refresh-solar').addEventListener('click',()=>{context='';solarContext='';sync();onChange();});
    sync();
  }
  return {init,sync,reload:()=>{loadedContext='';sync();},intent,valid,snapshot:()=>({resolved:valid()?resolved:null,solar:solar?.status==='calculated'?solar:null}),
    apply:async proposal=>{if(!await persist(proposal))return false;dateAuto=false;for(const [key,id] of Object.entries({date:'window-date',time:'window-time',end_time:'window-end',end_next_day:'window-next-day',fold:'window-fold',end_fold:'window-end-fold'}))$(id).value=String(proposal[key]??'');$('window-preset').value='custom';sync();onChange();return true;},minutes:()=>valid()?resolved.duration_minutes:null,session:()=>{if(!valid())throw new Error('Resolve a valid observing window first.');return resolved.session;}};
}
