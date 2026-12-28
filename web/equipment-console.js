// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {rememberDisclosure} from '/observatory-preferences.js';
import {pulseRows} from '/pulse-telemetry.js';
import {cameraLabel,telescopeStatus,uncertainConnection} from '/observatory-preferences.js';
import {statusWorkbench} from '/status-workbench.js';
import {weatherWidget} from '/workbench/weather-widget.js';
import {demoWeather,weatherModel} from '/workbench/weather-data.js';
import {observingWeather} from '/observing-weather.js';
import {identifiedModel,paintModelArt,installModelArt} from '/model-artwork.js';
import {captureStatus} from '/existing-preview.js';
import {modelSpecs} from '/model-specs.js';
import {wideCameraControls} from '/equipment-status.js';
const $=id=>document.getElementById(id),ns='http://www.w3.org/2000/svg';
const text=(id,value)=>{if($(id).textContent!==value)$(id).textContent=value;};
const node=(tag,value,cls)=>{const e=document.createElement(tag);if(value!==undefined)e.textContent=value;if(cls)e.className=cls;return e;};
const WEATHER_KEY='openseestar.environment';
const weatherViewActive=()=>!document.hidden&&['observatory','equipment'].includes(document.body.dataset.workspace);
let current=null,send=null,elapsed=0,weather=null,weatherSite=null,weatherPending=false,weatherGeneration=0,weatherAttempted=new Set(),weatherDue=new Map(),weatherSuccess=new Map(),prefs={schema_version:1,enabled:false,bortle:{}};
let pointingReview=null,pointingProfile=null;
const statusWeatherView={hour:0,details:false,showDewPoint:true};
try{const saved=JSON.parse(localStorage.getItem(WEATHER_KEY));if(saved?.schema_version===1&&Object.keys(saved).length===3&&typeof saved.enabled==='boolean'&&saved.bortle&&typeof saved.bortle==='object'&&!Array.isArray(saved.bortle)&&Object.values(saved.bortle).every(v=>Number.isInteger(v)&&v>=1&&v<=9))prefs=saved;}catch{}
const savePrefs=()=>{try{localStorage.setItem(WEATHER_KEY,JSON.stringify(prefs));}catch{text('eq-weather-status','Preference could not be saved; weather remains optional.');}};
function available(p){return ['available','cached'].includes(p?.state)&&p.value!==null&&p.age_seconds+elapsed<(p.fresh_for_seconds??(p.cache_policy==='static'?600:30));}
function expired(p){return p?.state==='stale'||p?.last_success&&p.age_seconds+elapsed>=(p.fresh_for_seconds??(p.cache_policy==='static'?600:30));}
function value(p,f=String){return available(p)?f(p.value):p?.state==='connection_unknown'?'Connection uncertain':p?.state==='unsupported'?'Unsupported':p?.state==='disconnected'?'Disconnected':p?.state==='stale'||p?.value!==null&&p?.value!==undefined&&p?.age_seconds+elapsed>=p?.fresh_for_seconds?'Stale':p?.state==='connection_required'?'Connection required':p?.state==='not_verified'?'Not yet verified':p?.state==='not_exposed'?'Not exposed':'Unavailable';}
const source=p=>p?.last_success?`${p.source==='synthetic_fixture'?'Synthetic peer':'Onboard Alpaca'} · ${p.last_success.received_at} · ${Math.floor(p.age_seconds+elapsed)}s old${p.error_number!==null?' · ErrorNumber '+p.error_number:''}`:'No verified reading';
function rows(target,items){
 const signature=JSON.stringify(items);
 if($(target).dataset.rows===signature)return;$(target).dataset.rows=signature;
 $(target).replaceChildren(...items.map(([label,display,origin])=>{const row=node('div'),dt=node('dt',label),dd=node('dd',display);dd.title=origin||'No verified source';if(origin==='Manufacturer specification')dd.append(node('small','SPEC'));row.append(dt,dd);return row;}));
}
function paintPassiveMount(snapshot){
 const section=$('eq-passive-mount');
 if(!section)return;
 section.hidden=!snapshot;
 if(!snapshot)return;
 const {values,outcomes}=snapshot;
 const age=Math.floor(snapshot.age_seconds+elapsed);
 const historical=snapshot.stale||age>=30;
 const active=values.slewing===true||values.tracking===true;
 const yesNo=b=>b?'Yes':'No';
 const degrees=n=>n.toFixed(2)+'°';
 const modes=['Alt/Az','Polar','German polar'];
 const readings=[
  ['Home switch','athome',yesNo],['Logical Park','atpark',yesNo],
  ['Tracking','tracking',yesNo],['Slewing','slewing',yesNo],
  ['Altitude','altitude',degrees],['Azimuth','azimuth',degrees],
  ['Mount mode','alignmentmode',n=>modes[n]??'Unknown ('+n+')']
 ];
 text('eq-passive-note',
  `${historical?'Historical snapshot':'Mount interface reports disconnected'} · ${age} s before now · ${snapshot.source==='synthetic_fixture'?'Synthetic peer':'Alpaca driver '+snapshot.driver}. `+
  (active&&!historical?'The driver reports activity. Check the controlling app and actual instrument before taking control.':
   'Check actual arm position and controller ownership before taking control.'));
 rows('eq-passive-rows',readings.map(([label,key,format])=>[
  label,Object.hasOwn(values,key)?format(values[key]):outcomes[key]==='not_implemented'?'Unsupported':'Unavailable',
  snapshot.observed_at+(historical?' · historical':' · read-only')
 ]));
}

function group(kind,number=0){return (current?.inspection?.groups?.length&&current.inspection.groups.some(group=>Object.keys(group.properties).length)?current.inspection.groups:current?.observatory?.telemetry?.groups||[]).find(g=>g.device_type===kind&&g.number===number);}
function properties(kind,number=0){return group(kind,number)?.properties||{};}
function extra(key){return current?.device_telemetry?.fields?.[key];}
function extraValue(key){const p=extra(key);return available(p)?`${typeof p.value==='number'?Number(p.value.toFixed(2)):typeof p.value==='boolean'?(p.value?'Yes':'No'):p.value}${p.unit?' '+p.unit:''}`:p?.status_label&&['not_exposed','not_verified','unavailable','connection_required'].includes(p.state)?p.status_label:value(p);}
function extraSource(key){const p=extra(key);return p?.received_at?`${p.source==='synthetic_fixture'?'Synthetic peer':'Onboard Alpaca'} · ${p.path} · ${p.received_at} · ${Math.floor(p.age_seconds+elapsed)}s old · ErrorNumber ${p.error_number}${p.reason?' · '+p.reason:''}`:p?.reason||'No verified reading';}
function sourcePaint(){
 const fields=current?.device_telemetry?.fields||{};
 rows('eq-source-readings',Object.entries(fields).filter(([key])=>!key.includes('/')||key.startsWith('switch:')).map(([key,p])=>[key.includes('/')?`${key} · ${p.label}`:p.label,extraValue(key),extraSource(key)]));
 const data=JSON.stringify(current?.device_telemetry||{},null,2);if($('eq-source-diagnostics').textContent!==data)$('eq-source-diagnostics').textContent=data;
}
function modelKey(){return identifiedModel(current);}
function specValue(property,field,spec){return available(property)&&property.value!==''?[value(property),source(property)]:spec?.[field]?[spec[field],'Manufacturer specification']:['Unavailable','No verified source'];}
function weatherPaint(){
 const simulated=current?.source==='simulated';
 if(simulated&&current.simulated_site){
  const selected=current.simulated_site;
  text('eq-weather-status','Synthetic conditions · '+selected.name);
  $('eq-weather-enable').hidden=$('eq-weather-disable').hidden=true;
  const host=$('eq-weather-values'),signature=JSON.stringify(selected);
  if(host.dataset.values!==signature){
   host.dataset.values=signature;
   const demo=demoWeather('night',selected);
   const paint=()=>weatherWidget(host,demo,statusWeatherView,paint);
   paint();
  }
  return;
 }
 const weatherHost=$('eq-weather-values'),instrument=document.body.dataset.workspace==='equipment';weatherHost.classList.toggle('eq-weather-values',!instrument);if(instrument)weatherHost.dataset.kind='weather';else{weatherHost.classList.remove('wx-widget');delete weatherHost.dataset.kind;}
 const config=window.OpenSeestarConfig,site=config?.sites?.find(s=>s.id===config.active_site_id),zone=site?.timezone||Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC';
 if($('weather-location'))text('weather-location',site?`Forecast location: ${site.name} · ${zone}`:'No observing site selected.');
 text('eq-site-context',site?`⌖ ${site.name} · ${zone}`:`⌖ Location not selected · browser timezone ${zone}`);
 try{text('eq-local-time',siteClock(zone, {dateStyle:'medium',timeStyle:'short'}).format(new Date()));}catch{text('eq-local-time',new Date().toLocaleString());}
 const bortle=site&&prefs.bortle[site.id];text('eq-sky-context',bortle?`Bortle ${bortle} · your estimate`:'Sky brightness · not measured');
 $('eq-bortle').disabled=!site;$('eq-save-bortle').disabled=!site;
 if(document.activeElement!==$('eq-bortle'))$('eq-bortle').value=bortle||'';
 $('eq-weather-enable').disabled=!site||weatherPending;$('eq-weather-enable').textContent=weatherPending?'Getting weather…':prefs.enabled?'Try weather again':'Add free weather';$('eq-weather-enable').hidden=prefs.enabled&&weather?.site_id===site?.id&&weather.state==='available';$('eq-weather-disable').hidden=!prefs.enabled;
 if(!site){$('eq-weather-values').replaceChildren(node('p','Weather needs an observing site. Outdoor measurements are separate from the camera.'));delete $('eq-weather-values').dataset.values;text('eq-weather-status','Add an observing site in Settings. Browser timezone does not determine location.');return;}
 if(weatherViewActive()&&prefs.enabled&&(!weatherAttempted.has(site.id)||Date.now()>=(weatherDue.get(site.id)??Infinity))&&!weatherPending){weatherAttempted.add(site.id);fetchWeather(site);}
 const valid=prefs.enabled&&weather?.site_id===site.id&&weather.state==='available'&&Date.now()-Date.parse(weather.received_at)<3600000&&Date.now()-Date.parse(weather.forecast_at)<3600000;
 $('eq-weather-enable').hidden=false;if(!weatherPending)$('eq-weather-enable').textContent=prefs.enabled?'Refresh weather':'Add free weather';
 const signature=JSON.stringify([valid,weatherPending,weather?.state,weather?.values,weather?.series,zone,document.body.dataset.workspace]);
 if($('eq-weather-values').dataset.values!==signature){
  $('eq-weather-values').dataset.values=signature;$('eq-weather-values').replaceChildren();
  if(document.body.dataset.workspace==='equipment'){
   const raw=prefs.enabled&&weather?.site_id===site.id?{...weather,state:weather.state==='available'&&!valid?'stale':weather.state}:{state:weatherPending?'checking':'unavailable',values:{},source:prefs.enabled?'Open-Meteo':'Optional forecast is off'};
   const model={...weatherModel(raw,{site:site.name,zone,demo:/synthetic/i.test(raw.source||'')}),live:true};
   const paint=()=>weatherWidget($('eq-weather-values'),model,statusWeatherView,paint);paint();
  }else if(valid)observingWeather($('eq-weather-values'),weather,zone,{compact:!!$('eq-weather-values').closest('#environment-standalone')});
  else $('eq-weather-values').append(node('p',weatherPending?'Waiting for weather data…':prefs.enabled?'Forecast unavailable or stale. Refresh manually or wait for the bounded automatic refresh.':'Enable the optional observing forecast to see cloud cover and local conditions.'));
 }
 const last=site&&weatherSuccess.get(site.id);
 const success=last?` · last successful receipt ${new Date(last).toLocaleString()}`:'';
 const forecastTime=valid?siteClock(zone, {hour:'2-digit',minute:'2-digit',timeZoneName:'short'}).format(new Date(weather.forecast_at)):'';
 if($('weather-brief'))text('weather-brief',weatherPending?'Getting forecast…':valid?`${weather.source} · forecast estimates · ${forecastTime}`:prefs.enabled?'Forecast unavailable or stale':'Optional weather · off');
 text('eq-weather-status',weatherPending?'Getting optional weather…':valid?`${weather.source} · forecast ${forecastTime} · received ${Math.max(0,Math.floor((Date.now()-Date.parse(weather.received_at))/60000))} min ago · forecast estimates${success} · automatic refresh every 20 min while visible`:prefs.enabled?`Weather unavailable or stale${success}. Telescope information remains independent.`:'Optional free weather · your site stays local until you agree to sharing.');
}
async function fetchWeather(site){
 if(weatherPending||!weatherViewActive()||!prefs.enabled)return;
 const generation=++weatherGeneration;
 weatherDue.set(site.id,Date.now()+1200000);
 weatherPending=true;weatherSite=site.id;
 try{
  const settings=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(10000)}).then(r=>{if(!r.ok)throw new Error();return r.json();});
  // Consent/site may change while obtaining CSRF. Do not dispatch the provider
  // request after revocation, navigation to another site or hiding the page.
  if(generation!==weatherGeneration||!prefs.enabled||!weatherViewActive()||window.OpenSeestarConfig?.active_site_id!==site.id)return;
  const response=await fetch('/api/environment/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':settings.csrf_token},body:JSON.stringify({action:'weather',site_id:site.id,consent:true}),signal:AbortSignal.timeout(10000)});
  const result=await response.json();if(!response.ok)throw new Error();
  if(generation===weatherGeneration&&prefs.enabled&&window.OpenSeestarConfig?.active_site_id===site.id){weather=result;if(result.state==='available')weatherSuccess.set(site.id,result.received_at);if(result.state==='checking'||result.provider_unavailable)weatherDue.set(site.id,Date.now()+(result.state==='checking'?15000:120000));}
 }catch{if(generation===weatherGeneration&&prefs.enabled&&window.OpenSeestarConfig?.active_site_id===site.id){weather=weather?.site_id===site.id&&weather.forecast_at?{...weather,state:'stale',provider_unavailable:true}:{site_id:site.id,state:'unavailable',values:{},source:'Forecast request failed'};weatherDue.set(site.id,Date.now()+120000);}}
 finally{weatherPending=false;weatherPaint();}
}
function inventoryPaint(){
 if($('eq-capability-groups').dataset.profile!==current.id){$('eq-capability-groups').replaceChildren();$('eq-capability-groups').dataset.profile=current.id;}
 const groups=current.inspection?.groups||[],signature=JSON.stringify(groups.map(g=>[g.key,g.name,g.status]));
 if($('eq-interfaces').dataset.inventory!==signature){
  $('eq-interfaces').dataset.inventory=signature;
  $('eq-interfaces').replaceChildren(...groups.map(g=>{const li=node('li');li.append(node('span',`${g.device_type==='camera'?'▣':g.device_type==='telescope'?'⌖':'◇'} ${g.name}`),node('small',g.availability==='connection_required'?'Not connected':g.availability||g.status));return li;}));
 }
 const existing=new Map([...$('eq-capability-groups').children].map(n=>[n.dataset.key,n]));
 const keys=new Set(groups.map(g=>g.key));for(const [key,details] of existing)if(!keys.has(key))details.remove();
 for(const g of groups){
  let details=existing.get(g.key);
  if(!details){
   details=node('details');details.dataset.key=g.key;details.append(node('summary',`${g.name} · ${g.device_type} ${g.number}`));
   const button=node('button','Inspect capabilities');button.type='button';button.addEventListener('click',()=>send({action:'session_capabilities',id:current.id,device_type:g.device_type,number:g.number}));const raw=node('details');raw.append(node('summary','Technical readbacks'),node('pre',undefined,'eq-raw'));
   rememberDisclosure(raw,'equipment-readbacks-'+g.key);
   details.append(button,node('dl'),raw);$('eq-capability-groups').append(details);
  }
  const summary=details.querySelector('summary'),label=`${g.name} · ${g.device_type} ${g.number}`;if(summary.textContent!==label)summary.textContent=label;
  details.querySelector('button').disabled=current.observatory?.job?.state==='running';
  const list=details.querySelector('dl'),signature=JSON.stringify(g.properties);
  if(list.dataset.signature===signature)continue;list.dataset.signature=signature;
  list.replaceChildren(...Object.entries(g.properties).map(([name,p])=>{const row=node('div'),dd=node('dd',`${value(p,v=>typeof v==='boolean'?(v?'Yes':'No'):Array.isArray(v)?v.join(', ')||'None advertised':v)}${available(p)&&p.unit?' '+p.unit:''}`);dd.title=source(p);row.append(node('dt',p.label||name),dd);return row;}));
  details.querySelector('pre').textContent=JSON.stringify(g,null,2);
 }
}
function cameraPaint(busy){
 const groups=(current.inspection?.groups||[]).filter(g=>g.device_type==='camera');
 const armed=current.preview?.acquisition;
 const selector=$('acquisition-camera-select'),choice=selector.dataset.profile===current.id?selector.value:String(armed?.enabled?armed.camera:0);
 text('eq-picture',armed?.enabled?`Review ${cameraLabel(armed.camera)} test exposure`:'▣ Take a picture');
 const choices=JSON.stringify(groups.map(g=>[g.number,g.interface_role,g.name]));
 if(selector.dataset.choices!==choices){selector.replaceChildren(...groups.map(g=>new Option(`${['wide_angle','telephoto'].includes(g.interface_role)?cameraLabel(g.number):g.name}`,g.number)));selector.dataset.choices=choices;}
 selector.dataset.profile=current.id;if(groups.some(g=>String(g.number)===choice))selector.value=choice;
 selector.disabled=busy||!groups.length;
 text('acquisition-camera-note',armed?.enabled&&String(armed.camera)===selector.value?`${cameraLabel(armed.camera)} is armed for one supervised test exposure. Review its current settings below.`:`${selector.value==='1'?'Wide-angle':'Telephoto'} camera selected for planning. Live exposure is disabled for this camera in the current session.`);
 const fieldFocus=document.activeElement?.dataset.acquisitionField,presetFocus=document.activeElement?.dataset.exposureSeconds,fieldCamera=document.activeElement?.closest('.camera-summary')?.dataset.number;
 const expanded=new Set([...$('eq-cameras').querySelectorAll('details[open]')].map(n=>n.closest('.camera-summary').dataset.number+':'+n.className)),focus=document.activeElement?.closest('.camera-summary')?.dataset.number;
 const signature=JSON.stringify([current.id,groups,current.hardware_capabilities,current.observatory.optional_camera,current.observatory.telephoto_disconnect_enabled,current.observatory.owned_interfaces,current.observatory.safety_stop,current.observatory.error,busy,Math.floor(elapsed/5)]);if($('eq-cameras').dataset.readings===signature)return;$('eq-cameras').dataset.readings=signature;
 $('eq-cameras').replaceChildren(...groups.map(g=>{
  const p=g.properties,card=node('article'),connected=available(p.connected)&&p.connected.value===true,closed=available(p.connected)&&p.connected.value===false;
  card.className='camera-summary';card.dataset.number=String(g.number);card.append(node('h4',['wide_angle','telephoto'].includes(g.interface_role)?cameraLabel(g.number):g.name),node('p',connected?(available(p.camerastate)?['Connected · Camera idle','Connected · Waiting','Connected · Exposing','Connected · Reading','Connected · Downloading','Connected · Camera needs attention'][p.camerastate.value]:'Connected · state unavailable'):closed?'Disconnected · select a camera in Live View':p.connected?.state==='connection_unknown'?'Connection uncertain':expired(p.connected)?'Connection reading is stale':'Connection not checked / unavailable'));

  const sensor=node('p',p.ccdtemperature?.state==='not_verified'&&p.ccdtemperature?.measurement_qualification==='unverified'?'Sensor temperature: Not yet verified':available(p.ccdtemperature)?`Camera sensor: ${p.ccdtemperature.value.toFixed(1)} °C`:p.ccdtemperature?.state==='unsupported'?'Sensor temperature unsupported':p.ccdtemperature?.state==='stale'?'Sensor temperature stale':closed?'Connect this camera to read its sensor temperature.':'Sensor temperature unavailable');sensor.title=source(p.ccdtemperature);card.append(sensor);
  const stamp=p.ccdtemperature?.last_success?p.ccdtemperature:p.connected;
  if(stamp?.last_success)card.append(node('small',`${stamp.source==='synthetic_fixture'?'Synthetic peer':'Onboard Alpaca'} · ${Math.floor(stamp.age_seconds+elapsed)}s since ${stamp===p.ccdtemperature?'sensor reading':'connection check'}`));
  const capabilities=current.hardware_capabilities?.devices.find(d=>d.device_type==='camera'&&d.number===g.number);
  const readings=node('dl');readings.className='camera-readings';
  const good=name=>available(p[name])&&(!capabilities?.properties[name]||capabilities.properties[name].state==='supported');
  const add=(label,names,format)=>{
   if(!names.every(good))return;
   const row=node('div'),dd=node('dd',format(...names.map(n=>p[n].value)));
   const age=Math.max(...names.map(n=>p[n].age_seconds+elapsed));
   dd.title=names.map(n=>`${n}: ${source(p[n])}`).join(' · ');
   dd.append(node('small',`${p[names[0]].source==='synthetic_fixture'?'Synthetic peer':'Native Alpaca'} · ${Math.floor(age)}s old`));
   row.append(node('dt',label),dd);readings.append(row);
  };
  add('Sensor dimensions',['cameraxsize','cameraysize'],(x,y)=>`${x} × ${y} pixels`);
  add('Pixel size',['pixelsizex','pixelsizey'],(x,y)=>`${x} × ${y} µm`);
  add('Sensor pattern',['sensortype'],v=>['Monochrome','Colour','RGGB','CMYG','CMYG2','LRGB'][v]||'Driver-specific');
  add('Exposure range',['exposuremin','exposuremax'],(lo,hi)=>`${lo}–${hi} s · driver limits, not a qualified capture range`);
  add('Exposure step',['exposureresolution'],v=>`${v} s`);
  add('Gain',['gain','gainmin','gainmax'],(v,lo,hi)=>`${v} · driver range ${lo}–${hi}`);
  add('Offset',['offset','offsetmin','offsetmax'],(v,lo,hi)=>`${v} · driver range ${lo}–${hi}`);
  add('Binning',['binx','biny','maxbinx','maxbiny'],(x,y,mx,my)=>`${x} × ${y} · maximum ${mx} × ${my}`);
  add('Readout mode',['readoutmode','readoutmodes'],(v,modes)=>`${modes[v]??v} · ${modes.length} advertised mode${modes.length===1?'':'s'}`);
  add('Frame region',['startx','starty','numx','numy'],(x,y,w,h)=>`${w} × ${h} pixels at ${x}, ${y}`);
  add('Last exposure',['imageready'],v=>v?'Existing image reported · retrieval requires qualification':'No completed exposure reported');
  const sensorDetails=node('details');sensorDetails.className='camera-specification-details';sensorDetails.open=expanded.has(String(g.number)+':camera-specification-details');sensorDetails.append(node('summary','Sensor specifications & current parameters'),readings);card.append(sensorDetails);
  const version=available(p.interfaceversion)?p.interfaceversion.value:null,compatible=version===null||version>=1&&version<=3;
  if(closed&&g.number===0&&current.model_key==='s30-pro'&&compatible){
   const button=node('button','Connect telephoto camera');button.type='button';button.disabled=busy||current.observatory.safety_stop;button.addEventListener('click',()=>send({action:'session_camera_connect',id:current.id}));card.append(button);
  }else if(connected&&g.number===0&&current.observatory.telephoto_disconnect_enabled&&current.observatory.owned_interfaces.includes('camera:0')){
   const button=node('button','Disconnect telephoto camera');button.type='button';button.dataset.cameraDisconnect='0';button.disabled=busy||current.observatory.safety_stop;button.addEventListener('click',()=>{if(window.confirm('Disconnect Camera 0 (telephoto) only, retaining the mount connection for arm control? Fresh checks must confirm tracking off, no slewing and camera Idle.'))send({action:'session_camera_disconnect',id:current.id});});card.append(button);
  }else if(g.number===1&&current.observatory.optional_camera)card.append(wideCameraControls(current,busy,send));
  else if(closed)card.append(node('small','This interface’s connection workflow has not been qualified. Read-only checks remain available.'));
  const details=node('details');details.className='camera-source-details';details.open=expanded.has(String(g.number)+':camera-source-details');details.append(node('summary','Sensor details & sources'));
  const dl=node('dl');for(const name of ['connected','name','description','ccdtemperature','camerastate','sensorname','cameraxsize','cameraysize','pixelsizex','pixelsizey','exposuremin','exposuremax','exposureresolution','maxbinx','maxbiny','cooleron','coolerpower','cangetcoolerpower','cansetccdtemperature','heatsinktemperature']){
   const reading=p[name];if(!reading)continue;const row=node('div'),dd=node('dd',`${value(reading,v=>typeof v==='boolean'?(v?'Yes':'No'):v)}${available(reading)&&reading.unit?' '+reading.unit:''}`);dd.title=[source(reading),reading.qualification_note].filter(Boolean).join(' · ');if(name==='sensorname'&&available(reading)&&reading.value==='')dd.textContent='Sensor model not reported';row.append(node('dt',reading.label||name),dd);dl.append(row);
  }
  if(available(p.exposuremin)&&available(p.exposuremax))details.append(node('p','Driver limits describe proposed settings; the entire range has not been tested.','eq-footnote'));
  if(p.ccdtemperature?.measurement_qualification==='unverified'&&p.ccdtemperature.last_success)details.append(node('p',`Driver reported ${p.ccdtemperature.last_success.value} °C; physical measurement validity unverified · ${source(p.ccdtemperature)}`,'eq-footnote'));
  details.append(dl,node('p',source(p.ccdtemperature),'eq-footnote'));card.append(details);
  if(capabilities)card.append(acquisitionDraft(capabilities,current.id,busy,send,current.preview?.acquisition));
  return card;
 }));
 if(fieldFocus!==undefined)$('eq-cameras').querySelector(`[data-number="${fieldCamera}"] [data-acquisition-field="${fieldFocus}"]`)?.focus({preventScroll:true});
 else if(presetFocus!==undefined)$('eq-cameras').querySelector(`[data-number="${fieldCamera}"] [data-exposure-seconds="${presetFocus}"]`)?.focus({preventScroll:true});
 else if(focus!==undefined)$('eq-cameras').querySelector(`[data-number="${focus}"] button`)?.focus({preventScroll:true});
}
function networkPaint(){
 const n=current.network||{},age=n.age_seconds===null||n.age_seconds===undefined?null:n.age_seconds+elapsed;
 const origin=n.source==='synthetic_fixture'?'Synthetic peer':'Native Alpaca transport';
 rows('eq-network',[
  ['Telescope address',n.host||current.ip,'Verified profile endpoint'],['Alpaca port',String(n.port||current.port),'Verified management endpoint'],
  ['Transport',n.transport||'Native Alpaca / HTTP','Application transport'],['Hostname',n.hostname||'Not reported','No reverse-DNS probe performed'],
  ['Discovery',({alpaca_udp:'Local Alpaca discovery',manual_ip:'Manual address verification',saved_endpoint:'Remembered endpoint verification'})[n.discovery_method]||'Not recorded',n.endpoint_source],
  ['Last contact',n.last_contact_at||'Not checked this run',origin+' · response received, not proof of device readiness'],['Last transport failure',n.last_failed_at||'None recorded this run',origin],
  ['Request latency',n.latency_ms!==null&&n.latency_ms!==undefined?`${n.latency_ms.toFixed(1)} ms`:'Not measured',origin+' · latest completed request'],
  ['Contact freshness',age===null?'Not checked':`${Math.floor(age)}s old${age>=30?' · stale':''}`,origin],
  ['Telescope Wi-Fi mode','Not exposed','No supported read-only Alpaca source'],['Telescope SSID','Not exposed','Computer Wi-Fi is not telescope Wi-Fi'],['Wi-Fi signal','Not exposed','No supported source'],['Device-reported addresses','Not exposed','Profile IP is not a device network report']
 ]);
 text('eq-network-note','Contact information comes from this server’s actual requests. A response does not establish which Wi-Fi network the telescope joined. Native Alpaca HTTP itself is not encrypted.');
 const server=window.OpenSeestarNetwork;
 text('eq-server-listener',server?`Asterielle server: ${server.current.address}:${server.current.port} · ${server.tls?'HTTPS':server.current.mode==='loopback'?'HTTP · this computer':'HTTP LAN · unencrypted'}${server.restart_required?' · saved listener change awaits restart':''}`:'Asterielle listener details are available in Settings.');
}
function pointingSignature(){
 const device=current?.hardware_capabilities?.devices.find(d=>d.device_type==='telescope'&&d.number===0);
 return JSON.stringify([current?.id,device?.connection_generation,...['connected','canslewasync','cansettracking','slewing','tracking','atpark','equatorialsystem'].map(k=>{
  const p=device?.properties[k];return [p?.state,p?.value,p?.received_at];
 })]);
}
function pointingPaint(busy){
 if(pointingProfile!==current.id){pointingProfile=current.id;pointingReview=null;text('eq-pointing-result','Read device state, then enter a target to review.');}
 const m=properties('telescope');
 rows('eq-pointing-facts',[
  ['Equatorial GoTo',value(m.canslewasync,v=>v?'Advertised · unqualified':'Not supported'),source(m.canslewasync)],
  ['Tracking control',value(m.cansettracking,v=>v?'Advertised · unqualified':'Not supported'),source(m.cansettracking)],
  ['Driver coordinate frame',value(m.equatorialsystem,v=>['Unknown/custom','Topocentric of date','J2000 / ICRS','J2050','B1950 / FK4'][v]),source(m.equatorialsystem)],
  ['Logical park state',value(m.atpark,v=>v?'Parked (driver)':'Not parked (driver)'),source(m.atpark)]
 ]);
 $('eq-pointing-review').disabled=busy;
 if(!pointingReview)return;
 if(pointingReview.signature!==pointingSignature()||Date.now()-Date.parse(pointingReview.report.created_at)>=30000){
  pointingReview=null;text('eq-pointing-result','Readings changed or the review expired. Review the target again against current state.');return;
 }
 const r=pointingReview.report,synthetic=Object.values(r.facts).some(p=>p.provenance==='simulated');
 text('eq-pointing-result',`${synthetic?'Synthetic peer · ':''}${r.valid?'Coordinates match the reported driver frame. GoTo remains disabled. Physical deployment, clock/site, target visibility, Sun clearance and supervised qualification are still required.':r.errors.join(' ')} No telescope command was sent.`);
}
function healthPaint(session,measured){
 const interfaces=(current.inspection?.groups||[]).filter(g=>g.device_type==='telescope'&&g.number===0||g.device_type==='camera'&&[0,1].includes(g.number)),counts={};
 const rows=interfaces.map(g=>{
  const connected=g.properties.connected,activity=g.properties[g.device_type==='telescope'?'slewing':'camerastate'];
  let state='Not checked',category='not checked',detail='No connection reading has been requested.';
  if(available(connected)){
   if(connected.value===false){state='Disconnected';category='disconnected';detail='Driver reports this interface disconnected. This is not a hardware failure.';}
   else if(g.telemetry_interrupted){
    state='Live readings interrupted';category='unavailable';
    detail='The driver reports a connection, but current instrument readings failed. Check live state before resuming.';
   }else if(available(activity)){
    state=g.device_type==='camera'&&activity.value===5?'Camera reported error':'Responding';
    category=state==='Responding'?'responding':'camera error';detail=source(activity);
   }else{state=expired(activity)?'Connected · status stale':activity?.state==='unsupported'?'Connected · status unsupported':'Connected · status unavailable';category='connected';detail=source(connected);}
  }else if(connected?.state==='connection_unknown'){
   state='Connection uncertain';category='unavailable';
   detail=connected.last_success?`A later read reported NotConnected. Last confirmed ${connected.last_success.value?'connected':'disconnected'} at ${connected.last_success.received_at}.`:'A read reported NotConnected. No current connection reading.';
  }else if(connected?.state==='unsupported'){
   state='Connection status unsupported';category='unsupported';detail=source(connected);
  }else if(expired(connected)){
   state='Connection reading stale';category='stale';detail=source(connected);
  }else if(connected?.network_attempted||connected?.error_number!=null&&connected.error_number!==0||connected?.outcome&&!['not_read','success','connection_unknown'].includes(connected.outcome)){
   state='Connection read failed';category='read failed';detail=connected.error_number!=null?`Alpaca ErrorNumber ${connected.error_number}`:'Latest connection request did not produce a usable reading.';
  }else if(connected?.state==='unavailable'){
   state='Connection unavailable';category='unavailable';detail='No current usable connection reading.';
  }
  counts[category]=(counts[category]||0)+1;
  return {label:`${g.device_type==='telescope'?'Mount':g.interface_role==='telephoto'?'Telephoto camera':g.interface_role==='wide_angle'?'Wide-angle camera':'Camera'} · ${g.device_type==='telescope'?'Telescope':'Camera'} ${g.number}`,name:g.name,state,category,detail};
 });
 text('eq-health-summary',Object.entries(counts).map(([label,count])=>`${count} ${label}`).join(' · '));
 const signature=JSON.stringify(rows),target=$('eq-health-interfaces');
 if(target.dataset.rows!==signature){
  target.dataset.rows=signature;
  target.replaceChildren(...rows.map(r=>{const row=node('div'),dt=node('dt',r.label),dd=node('dd',r.state);row.dataset.state=r.category;
   if(r.name)dt.append(node('small',r.name));dd.title=r.detail;row.append(dt,dd);return row;}));
 }
 const notes=[];
 if(measured)notes.push(`${measured} available property readings`);
 notes.push(session.polling==='watching'?`Automatic observation · ${session.interval_seconds}s cadence`:session.polling==='backoff'?'Updates slowed':'Updates paused');
 if(session.safety_stop)notes.push('Application safety check required · observation stopped');
 $('eq-health-list').replaceChildren(...notes.map(label=>node('li',label)));
 document.querySelector('.eq-health').hidden=!interfaces.length&&!session.safety_stop;
}
export function paintConsole(profile,data,busy,seconds,dispatch,active=true,readError=''){
 current=profile;send=dispatch;elapsed=seconds;
 const equipment=document.body.dataset.workspace==='equipment';
 const visible=!!profile&&(equipment||active&&document.body.dataset.workspace==='observatory');
 $('contact-equipment').hidden=!visible;
 document.body.classList.toggle('contact-experience',active&&!!profile);
 document.body.classList.toggle('equipment-identity-visible',visible&&equipment);
 document.body.classList.toggle('equipment-passive',visible&&!active);
 const environment=document.querySelector('.eq-environment'),home=$('eq-environment-home'),standalone=$('environment-standalone');
 const weatherVisible=['observatory','equipment'].includes(document.body.dataset.workspace);
 standalone.hidden=visible||!weatherVisible;
 if(visible&&environment.parentElement!==home.parentElement)home.after(environment);
 else if(!visible&&environment.parentElement!==standalone)standalone.append(environment);
 statusWorkbench(equipment);
 if(weatherVisible)weatherPaint();
 const fields=profile?.device_telemetry?.fields||{};
 window.OpenSeestarWorkbenchStatus={title:profile?.name||'No telescope selected',detail:telescopeStatus(profile,data?.observe_control||data?.live_view),readings:[['Battery','battery'],['Tracking','telescope:0/tracking'],['Pointing','telescope:0/azimuth']].map(([label,key])=>({label,value:value(fields[key])+((available(fields[key])&&fields[key].unit)?' '+fields[key].unit:'')}))};
 window.dispatchEvent(new Event('openseestar-status'));
 if(!visible)return;
 if(!active){
  paintPassiveMount(null);
  const key=profile.model_key,spec=modelSpecs[key];
  text('eq-name',spec?.name||profile.model_name||'Configured telescope');
  text('eq-model-line','Configured equipment · Simulator is the acquisition source');
  paintModelArt({image:$('eq-model-render'),use:$('eq-model-use'),figure:$('eq-model-render').closest('figure'),caption:$('eq-art-caption')},key,spec?.name);
  text('eq-status',data.operating_context?.simulator_telemetry?.connected?'Simulator connected':'Simulator selected');
  text('eq-status-note','Telemetry and observations in this mode are simulated.');
  $('eq-status').parentElement.parentElement.dataset.state='waiting';
  text('eq-link','Simulated telescope');
  text('eq-storage',spec?.storage?'Published capacity · '+spec.storage:'Storage capacity unavailable');
  const readings=data.operating_context?.simulator_telemetry;
  text('eq-battery',Number.isFinite(readings?.battery_percent)?readings.battery_percent+'%':'Battery unavailable');
  text('eq-charge',readings?.charging?'Charging · simulated':'Simulated telemetry');
  text('eq-free-storage',Number.isFinite(readings?.storage_free_gb)?readings.storage_free_gb+' GB simulated':'Free storage unavailable');
  for(const id of ['eq-battery','eq-charge','eq-free-storage'])$(id).removeAttribute('title');
  rows('eq-details',[['Model',spec?.name||profile.model_name,'Configured equipment'],
   ...[['Aperture','aperture'],['Focal length','focal'],['Sensor','sensor'],['Resolution','resolution'],['Field of view','fov']]
      .filter(([,field])=>spec?.[field]).map(([label,field])=>[label,spec[field],'Manufacturer specification'])]);
  rows('eq-live',[['Acquisition source','Simulator','Synthetic capture mode'],...(!readings?.connected?[]:[
   ['Arm',readings.arm,'Simulated position'],['Tracking',readings.tracking?'On':'Off','Simulated state'],
   ['Camera',readings.camera_state,'Simulated state'],['Filter',readings.filter,'Simulated selection'],
   ['Focus',String(readings.focus_position),'Virtual encoder steps']])]);
  text('eq-reading-age','Published specifications describe the configured model.');
  $('eq-spec-source').href=spec?.url||'https://www.seestar.com/';
  $('eq-sensor-source').hidden=!spec?.pixel_source;
  $('eq-sensor-source').href=spec?.pixel_source||'https://www.sony-semicon.com/';
  for(const id of ['eq-read-state','eq-auto-updates','eq-inspect','eq-picture'])$(id).disabled=true;
  return;
 }
 $('eq-picture').disabled=false;
 const key=modelKey(),spec=modelSpecs[key],s=profile.observatory,m=properties('telescope'),c=properties('camera');
 text('eq-name',profile.model_name||'Your telescope');text('eq-model-line',`${profile.name} · ${key==='unknown'?'model not identified':'ZWO · '+spec.name}`);
 paintModelArt({image:$('eq-model-render'),use:$('eq-model-use'),figure:$('eq-model-render').closest('figure'),caption:$('eq-art-caption')},key,spec?.name);
 $('eq-model-art').setAttribute('aria-label',`Original ${spec?.name||'unidentified telescope'} illustration; pose does not show live arm position`);
 const connected=available(m.connected)&&m.connected.value===true,camConnected=available(c.connected)&&c.connected.value===true;
 const interrupted=kind=>profile.inspection?.groups?.some(g=>g.device_type===kind&&g.number===0&&g.telemetry_interrupted);
 const liveInterrupted=interrupted('telescope')||interrupted('camera');
 const mountResponding=connected&&available(m.slewing)&&!interrupted('telescope');
 const cameraResponding=camConnected&&available(c.camerastate)&&!interrupted('camera');
 const responding=[mountResponding,cameraResponding].filter(Boolean).length;
 const measured=(profile.inspection?.groups||[]).filter(g=>g.device_type==='telescope'&&g.number===0||g.device_type==='camera'&&[0,1].includes(g.number)).flatMap(g=>Object.values(g.properties)).filter(p=>available(p)).length;
 const updatesNotStarted=s.owned_interfaces.length>0&&!s.active&&!s.safety_stop;
 const uncertain=uncertainConnection(profile);
 const expired=!responding&&[m.connected,c.connected].some(p=>p?.state==='stale');
 const armRecovery=false;
 const observe=data?.observe_control?.profile_id===profile.id?data.observe_control:null;
 const working=s.job?.state==='running'||observe?.busy;
 text('eq-status',armRecovery?'Recovery required':working?'Busy':s.safety_stop?'Observation paused':liveInterrupted?'Live readings interrupted':s.control_blocked?'Control needs attention':uncertain?'Connection uncertain':responding===2?(s.owned_interfaces.includes('telescope:0')&&s.owned_interfaces.includes('camera:0')?'Connected':'Responding · control not connected'):mountResponding?'Mount responding':cameraResponding?'Camera responding':expired?'Readings expired':updatesNotStarted?'Backend connected':profile.alpaca.service_reachable?'Service reachable':'Connect to your telescope');
 text('eq-status-note',armRecovery?'Check the arm before telescope control.':liveInterrupted&&!s.safety_stop?'The driver still reports a connection. Read device state again before resuming. Check for active movement or exposure before disconnecting.':s.control_blocked?'Open Observe and use Check equipment. If another observatory is connected, disconnect it there first.':working?'Equipment operation in progress.':s.safety_stop?'Equipment safety check required · no physical command sent':uncertain?'A later read reported NotConnected. Read device state again to check the affected interface.':expired?(s.polling==='paused'?'Automatic updates are paused · last readings are historical':'Last readings are historical · read device state to check again'):updatesNotStarted?'Observatory telemetry updates have not been started':s.observation_session&&!s.owned_interfaces.length?'Read-only session · existing connections unchanged':'Physical preparation and imaging are not verified');
 const statusNote=$('eq-status-note');
 const controlLink=node('a',observe?'Manage connection in Observe':armRecovery?'Recover arm controls':working?'View telescope controls':'Open telescope controls');
 controlLink.href=observe?'/observe':'/imaging?source=hardware#control';controlLink.className='button compact';
 statusNote.append(document.createTextNode(' '),controlLink);
 $('eq-status').parentElement.parentElement.dataset.state=armRecovery||s.safety_stop||liveInterrupted||s.control_blocked||s.control_state==='attention'?'attention':responding===2?'responding':'waiting';
 text('eq-link',responding||profile.alpaca.service_reachable?'◉ Native service reachable':'◌ Service not checked');text('eq-storage',spec?.storage?`Published capacity: ${spec.storage} · specification`:'Total capacity not verified');
 text('eq-battery',available(extra('battery'))?`Battery · ${extraValue('battery')}`:`Camera sensor · ${value(c.ccdtemperature,v=>v.toFixed(1)+' °C')}`);
 const telescopeStorage=data.storage?.telescope;
 const charge=extra('charging'),chargeInput=extra('external_power');
 const powerReading=available(charge)?`Charge status · ${charge.value}`:available(chargeInput)?`Charge input · ${chargeInput.value?'Online':'Offline'}`:null;
 text('eq-charge',powerReading??`Telephoto · ${value(c.camerastate,v=>['Idle','Waiting','Exposing','Reading','Downloading','Error'][v])}`);
 text('eq-free-storage',telescopeStorage?.state==='available'?`${(telescopeStorage.available_bytes/1024**3).toFixed(1)} GiB available on telescope image share`:'');
 $('eq-battery').title=available(extra('battery'))?extraSource('battery'):source(c.ccdtemperature);
 $('eq-charge').title=available(charge)?extraSource('charging'):available(chargeInput)?extraSource('external_power'):source(c.camerastate);
 $('eq-free-storage').title=available(extra('storage_free'))?extraSource('storage_free'):source(c.cameraxsize);
 const optical=[['Aperture',available(m.aperturediameter)?`${m.aperturediameter.value*1000} mm`:spec?.aperture||'Unavailable',available(m.aperturediameter)?source(m.aperturediameter):'Manufacturer specification'],['Focal length',available(m.focallength)?`${m.focallength.value*1000} mm`:spec?.focal||'Unavailable',available(m.focallength)?source(m.focallength):'Manufacturer specification'],['Sensor',...specValue(c.sensorname,'sensor',spec)],['Resolution',available(c.cameraxsize)&&available(c.cameraysize)?`${c.cameraxsize.value} × ${c.cameraysize.value}`:spec?.resolution||'Unavailable',available(c.cameraxsize)&&available(c.cameraysize)?source(c.cameraxsize):'Manufacturer specification'],['Pixel size',available(c.pixelsizex)?`${c.pixelsizex.value} µm`:spec?.pixel||'Unavailable',available(c.pixelsizex)?source(c.pixelsizex):spec?.pixel?'Manufacturer specification':'Not yet exposed'],['Field of view',...specValue(null,'fov',spec)]];
 rows('eq-details',[['Model',profile.model_name,'Verified management identity'],...optical]);
 rows('eq-technical-identity',[
  ...(extra('firmware')?.last_success?[['Firmware',extraValue('firmware'),extraSource('firmware')]]:[]),
  ['Driver',value(m.driverinfo),source(m.driverinfo)],['Driver version',value(m.driverversion),source(m.driverversion)]
 ]);
 $('eq-spec-source').href=spec?.url||'https://www.seestar.com/';
 $('eq-sensor-source').hidden=!spec?.pixel_source;$('eq-sensor-source').href=spec?.pixel_source||'https://www.sony-semicon.com/';
 const cameraStates=['Idle','Waiting','Exposing','Reading','Downloading','Error'];
 const mountValue=(p,format)=>p?.state==='stale'&&p.last_success?`${format(p.last_success.value)} · stale`:value(p,format);
 rows('eq-live',[
  ['Mount',mountValue(m.slewing,v=>v?'Moving (reported)':'Stationary (reported)'),source(m.slewing)],
  ['Camera',value(c.camerastate,v=>cameraStates[v]),source(c.camerastate)],['Tracking',mountValue(m.tracking,v=>v?'Tracking':'Not tracking'),source(m.tracking)],
  ['Park state',mountValue(m.atpark,v=>v?'Parked (driver)':'Not parked (driver)'),source(m.atpark)],
  ...pulseRows(profile.id,profile.device_telemetry?.fields).map(([label,value])=>[label,value,'Existing Alpaca equipment readings']),
  ...[['level','Level / tilt'],['filter','Filter']].filter(([key])=>extra(key)?.last_success).map(([key,label])=>[label,extraValue(key),extraSource(key)]),
  ['RA / Dec',available(m.rightascension)&&available(m.declination)?`${m.rightascension.value.toFixed(3)} h / ${m.declination.value.toFixed(2)}°`:'Unavailable',source(m.rightascension)],
  ['Alt / Az',available(m.altitude)&&available(m.azimuth)?`${m.altitude.value.toFixed(1)}° / ${m.azimuth.value.toFixed(1)}°`:'Unavailable',source(m.altitude)],
  ['Coordinate frame',value(m.equatorialsystem,v=>['Unknown / custom','Topocentric (of date)','J2000','J2050','B1950 (FK4)'][v]),source(m.equatorialsystem)]
 ]);
 paintPassiveMount(group('telescope')?.passive_mount);
 const connections=[m.connected,c.connected],ages=connections.filter(p=>available(p)).map(p=>p.age_seconds+elapsed);
 const last=connections.filter(p=>p?.last_success&&p.age_seconds!==null).sort((a,b)=>a.age_seconds-b.age_seconds)[0];
 text('eq-reading-age',updatesNotStarted&&!measured?'Observatory updates have not been started. Device readings are unavailable.':ages.length?`${Math.floor(Math.max(...ages))}s since connection readings · ${profile.alpaca.provenance==='synthetic_fixture'?'synthetic peer':'native device'} · camera sensor ≠ outdoor air`:last?`No current equipment readings. Last successful connection read ${Math.floor(last.age_seconds+elapsed)}s ago. Device state is not current.`:'No current equipment readings. Manufacturer specifications are not telemetry.');
 healthPaint(s,measured);
 text('eq-inspection-progress',profile.inspection?.state==='running'?`Reading equipment… ${profile.inspection.requests} responses published`:profile.inspection?.generation?`Latest inspection: ${profile.inspection.outcome}. Property details retain source, time and exact error status.`:'Connect or Inspect equipment to populate actual device properties.');
 $('eq-read-state').disabled=busy||s.safety_stop||Boolean(observe&&observe.source!=='alpaca');
 const automatic=s.active&&s.automatic&&!s.paused,capped=s.supervised_poll_limit!=null&&s.automatic_cycles>=s.supervised_poll_limit;
 $('eq-auto-updates').disabled=busy||s.safety_stop||!s.active||capped||Boolean(observe&&observe.source!=='alpaca');
 text('eq-auto-updates',capped?'Automatic updates capped':automatic?'Pause auto-refresh':'Start auto-refresh');
 text('eq-read-state-note',readError||observe?.error||(observe?.busy?'Waiting for the observatory operation to finish…':observe&&observe.source!=='alpaca'?'Use Observe to check the telescope it controls.':automatic?'Read-only auto-refresh is enabled while this view is visible. Read device state takes one sample and pauses automatic updates.':s.job?.action==='session_read_state'?s.job.state==='running'?'Reading available device properties…':s.job.error==='bounded_partial'?'Device state updated with partial results. Automatic updates are paused.':s.job.error?'Some readings could not be updated. Available results retain their source and age.':'Device state updated. Automatic updates are paused.':'Read once without reconnecting. Automatic updates will stay paused.'));
 $('eq-inspect').disabled=busy||Boolean(observe);inventoryPaint();sourcePaint();cameraPaint(busy);networkPaint();pointingPaint(busy);
 if(s.observation_session&&!s.safety_stop){
  $('connection-recovery').hidden=true;$('consumer-help').hidden=true;$('journey-panel').hidden=true;
  $('session-toggle').dataset.action=s.owned_interfaces.length?'session_disconnect':s.active?'session_end_observation':'connect_observatory';text('session-toggle',s.owned_interfaces.length?'Disconnect':s.active?'Stop observing':'Connect');$('session-toggle').disabled=busy;
  text('session-state',liveInterrupted?'Live readings interrupted':responding===2?'Equipment responding':mountResponding?'Mount responding':cameraResponding?'Camera responding':'Observing available interfaces');text('session-hint',s.owned_interfaces.length?'Opened connections and observed interfaces tracked separately.':'Read-only access. Other connections are unchanged.');
 }
 if(observe){
  $('session-toggle').dataset.action='open_observe';
  text('session-toggle','Manage in Observe');$('session-toggle').disabled=false;
  text('session-hint','This equipment connection is shared with Workbench, Observe and Pocket.');
 }
}
export function installConsole(dispatch){
 send=dispatch;
 const targetId=new URLSearchParams(location.search).get('pointing');
 if(targetId){
  const values=()=>JSON.stringify(['eq-pointing-ra','eq-pointing-dec','eq-pointing-frame'].map(id=>$(id).value)),before=values();
  (async()=>{try{
   if(targetId.length>100)throw new Error('Invalid target');
   const response=await fetch('/api/catalogue/v1/objects?ids='+encodeURIComponent(targetId),{cache:'no-store',signal:AbortSignal.timeout(5000)});
   if(!response.ok)throw new Error('Catalogue unavailable');const data=await response.json(),target=data.targets?.[0];
   if(data.targets.length!==1||target.id!==targetId||target.frame!=='J2000'||typeof target.name!=='string'||!Number.isFinite(target.ra_hours)||target.ra_hours<0||target.ra_hours>=24||!Number.isFinite(target.dec_degrees)||Math.abs(target.dec_degrees)>90)throw new Error('Invalid coordinates');
   if(values()!==before)return;
   $('eq-pointing-ra').value=String(target.ra_hours);$('eq-pointing-dec').value=String(target.dec_degrees);$('eq-pointing-frame').value='2';document.querySelector('.eq-pointing').open=true;
   text('eq-pointing-target',`${target.name} · catalogue J2000 coordinates. No conversion or telescope command was sent.`);
  }catch{text('eq-pointing-target','The requested catalogue target could not be loaded. Enter coordinates explicitly; no telescope command was sent.');}})();
 }
 // Offline weather must not push the simulator's preview/activity below the
 // established first-screen layout. The connected console retains its own slot.
 if($('home-condition-slot'))$('home-condition-slot').append($('environment-standalone'));
 else ($('observatory-now')||$('dashboard')).after($('environment-standalone'));
 installModelArt({image:$('eq-model-render'),figure:$('eq-model-render').closest('figure')});
 $('eq-weather-consent-check').checked=prefs.enabled;
 const stopWeather=()=>{weatherGeneration++;prefs.enabled=false;weather=null;savePrefs();weatherPaint();};
 $('eq-weather-consent-check').addEventListener('change',()=>{if(!$('eq-weather-consent-check').checked&&prefs.enabled)stopWeather();});
 $('eq-inspect').addEventListener('click',()=>{if(current)send({action:'session_inspect',id:current.id});});
 $('eq-read-state').addEventListener('click',()=>{if(current)send({action:'session_read_state',id:current.id});});
 $('eq-auto-updates').addEventListener('click',()=>{if(current)send({action:'session_auto',id:current.id,enabled:!current.observatory.automatic});});
 $('eq-pointing-form').addEventListener('input',()=>{pointingReview=null;if($('eq-pointing-target').textContent)text('eq-pointing-target','Coordinates edited. Confirm their reference frame.');text('eq-pointing-result','Target changed. Review it against current device readings.');});
 $('eq-pointing-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!current)return;
  const profile=current.id,signature=pointingSignature(),inputs=() => [$('eq-pointing-ra').value,$('eq-pointing-dec').value,$('eq-pointing-frame').value];
  const entered=JSON.stringify(inputs());
  const result=await send({action:'review_pointing',id:profile,selection:{ra_hours:Number($('eq-pointing-ra').value),dec_degrees:Number($('eq-pointing-dec').value),frame:Number($('eq-pointing-frame').value)}});
  if(current?.id!==profile)return;
  if(entered!==JSON.stringify(inputs()))return;
  if(!result?.pointing_review){text('eq-pointing-result','The review did not finish. No telescope command was sent.');return;}
  pointingReview={signature,report:result.pointing_review};pointingPaint(false);
 });
 const revealDraft=draft=>{
  if(!draft)return;
  for(let parent=draft;parent;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
  draft.scrollIntoView({block:'start'});
 };
 $('eq-picture').addEventListener('click',()=>{
  const acquisition=current?.preview?.acquisition;
  const number=Number($('acquisition-camera-select').value||0);
  const draft=$('eq-cameras').querySelector(`[data-number="${number}"] .acquisition-draft`);
  if(number===1&&!(acquisition?.enabled&&acquisition.camera===number)){revealDraft(draft);text('acquisition-camera-note','Wide Angle selected. Live exposure is disabled in this session. No exposure was sent; Camera 0 is not substituted.');return;}
  if(draft&&acquisition?.enabled&&acquisition.camera===number){revealDraft(draft);return;}
  if(acquisition?.report?.state==='complete'){$('existing-preview-slot').scrollIntoView({block:'start'});return;}
  $('eq-imaging-dialog').showModal();
 });$('eq-imaging-close').addEventListener('click',()=>$('eq-imaging-dialog').close());
 $('eq-saved-captures').addEventListener('click',()=>document.dispatchEvent(new Event('openseestar:open-capture-history')));
 $('eq-open-saved').addEventListener('click',()=>{$('eq-imaging-dialog').close();document.dispatchEvent(new Event('openseestar:open-capture-history'));});
 $('acquisition-camera-select').addEventListener('change',()=>{
  const number=Number($('acquisition-camera-select').value),card=$('eq-cameras').querySelector(`[data-number="${number}"]`);
  const draft=card?.querySelector('.acquisition-draft');revealDraft(draft);
  const armed=current?.preview?.acquisition;
  text('acquisition-camera-note',armed?.enabled&&armed.camera===number?`${cameraLabel(number)} is armed for one supervised test exposure.`:`${cameraLabel(number)} selected for planning. Live exposure is disabled in this session.`);
  card?.scrollIntoView({block:'start'});
 });
 $('eq-weather-enable').addEventListener('click',()=>{
  const site=window.OpenSeestarConfig?.sites.find(s=>s.id===window.OpenSeestarConfig.active_site_id);if(!site)return;
  $('eq-weather-consent').open=true;
  if(!$('eq-weather-consent-check').checked){$('eq-weather-consent-check').focus();text('eq-weather-status','Confirm optional site sharing below, then select Add free weather.');return;}
  prefs.enabled=true;savePrefs();$('eq-weather-consent').open=false;weatherAttempted.add(site.id);fetchWeather(site);
 });
 $('eq-weather-disable').addEventListener('click',()=>{$('eq-weather-consent-check').checked=false;stopWeather();});
 $('eq-save-bortle').addEventListener('click',()=>{
  const site=window.OpenSeestarConfig?.active_site_id,value=$('eq-bortle').valueAsNumber;if(!site)return;
  if($('eq-bortle').value==='' ){delete prefs.bortle[site];}else if(Number.isInteger(value)&&value>=1&&value<=9)prefs.bortle[site]=value;else{$('eq-bortle').reportValidity();return;}
  savePrefs();weatherPaint();
 });
}

// One planning interface; actual execution stays behind the separate strict gate.
const forms=new Map();
let acquisitionProfile=null;
const labels={duration_seconds:'Exposure (seconds)',bin_x:'X binning',bin_y:'Y binning',start_x:'Start X',start_y:'Start Y',num_x:'Width (pixels)',num_y:'Height (pixels)',gain:'Gain',offset:'Offset',readout_mode:'Readout mode index'};
const members={bin_x:'binx',bin_y:'biny',start_x:'startx',start_y:'starty',num_x:'numx',num_y:'numy',gain:'gain',offset:'offset',readout_mode:'readoutmode'};
const supported=p=>p?.state==='supported';

function acquisitionDraft(device,key,busy,dispatch,acquisition){
 if(acquisitionProfile!==key){forms.clear();acquisitionProfile=key;}
 const p=device.properties,context=device.connection_generation;
 let root=forms.get(device.number);
 if(!root||root.dataset.context!==context){
  root=node('details');root.className='acquisition-draft';root.dataset.context=context;
  root.append(node('summary','Acquisition settings · dry run'));
  root.append(node('p','Check proposed settings for this camera interface. To acquire and stack an astronomical target, open Observe.'));
  const limits=node('p');limits.className='acquisition-driver-limits';root.append(limits);
  const inspect=node('button','Inspect camera capabilities');inspect.type='button';inspect.dataset.capabilityInspect='';
  inspect.addEventListener('click',()=>dispatch({action:'session_capability_matrix',id:key,device_type:'camera',number:device.number}));root.append(inspect);
  const form=node('form');form.noValidate=true;form.dataset.camera=String(device.number);
  const advanced=node('details');advanced.className='acquisition-advanced';advanced.append(node('summary','Binning, frame region and readout settings'));
  const advancedFields=node('div');advanced.append(advancedFields);
  for(const [field,label] of Object.entries(labels)){
   const wrapper=node('label',label),input=node('input');input.type='number';input.dataset.acquisitionField=field;
   input.step=field==='duration_seconds'?'any':'1';
   input.addEventListener('input',()=>{input.dataset.edited='true';});
   const reading=p[members[field]];
   input.value=field==='duration_seconds'?String((device.exposure_presets_seconds||[]).find(v=>v>=.05)??device.exposure_presets_seconds?.[0]??(acquisition?.enabled&&acquisition.camera===device.number? .05:'')):supported(reading)?String(reading.value):'';
   wrapper.append(input,node('small'));(['duration_seconds','gain'].includes(field)?form:advancedFields).append(wrapper);
  }
  form.append(advanced);
  const presets=node('div');presets.className='acquisition-presets';presets.setAttribute('role','group');presets.setAttribute('aria-label','Exposure duration presets');form.prepend(presets);
  const button=node('button','Check proposed settings');button.type='submit';form.append(button);
  form.addEventListener('submit',event=>{
   event.preventDefault();
   const selection={camera:device.number};
   for(const [field] of Object.entries(labels)){
    const input=form.querySelector(`[data-acquisition-field="${field}"]`);
    selection[field]=input.value===''?null:Number(input.value);
   }
   dispatch({action:'validate_acquisition',id:key,selection});
  });
  root.append(form,node('p'));
  root.lastElementChild.className='acquisition-result';root.lastElementChild.setAttribute('aria-live','polite');
  const capture=node('button','Take one test photograph');capture.type='button';capture.className='acquisition-capture';
  capture.addEventListener('click',()=>{
   const selection={camera:device.number};
   for(const [field] of Object.entries(labels)){
    const input=form.querySelector(`[data-acquisition-field="${field}"]`);selection[field]=input.value===''?null:Number(input.value);
   }
   const tracked=current?.preview?.acquisition?.mount_requirement==='connected_tracking_on';
   if(window.confirm(`First Light: one Camera ${selection.camera} exposure of ${selection.duration_seconds} seconds, unchanged gain/settings, and one image transfer. Confirm current supervised approval, ${tracked?'already tracking, non-slewing equipment with current mount ownership':'stationary idle equipment, tracking off'} and covered optics or a safe view away from the Sun. No mount operation or retry will be sent.`))dispatch({action:'session_acquire',id:key,selection,confirmed:true});
  });
  const progress=node('p');progress.className='acquisition-progress';progress.setAttribute('role','status');
  root.append(capture,progress);
  const cancel=node('button','Cancel wait (does not abort camera)');cancel.type='button';cancel.className='acquisition-cancel';cancel.addEventListener('click',()=>dispatch({action:'session_stop',id:key}));root.append(cancel);
  const reason=node('p');reason.className='acquisition-authorization';root.append(reason);
  const saved=node('button','Open saved captures');saved.type='button';saved.className='acquisition-history';saved.addEventListener('click',()=>document.dispatchEvent(new Event('openseestar:open-capture-history')));root.append(saved);
  const diagnostic=node('details');diagnostic.className='acquisition-diagnostics';diagnostic.append(node('summary','Acquisition details'),node('pre'));root.append(diagnostic);
  rememberDisclosure(root,'camera-acquisition-'+device.number);
  rememberDisclosure(root.querySelector('.acquisition-advanced'),'camera-settings-'+device.number);
  forms.set(device.number,root);
 }
 const min=p.exposuremin,max=p.exposuremax;
 root.querySelector('.acquisition-driver-limits').textContent=supported(min)&&supported(max)
  ?`Driver-reported exposure ${min.value}–${max.value} s. Planning cap 30 s. ${acquisition?.enabled&&device.number===acquisition.camera?'Armed single-exposure cap '+acquisition.max_duration_seconds+' s.':'Live exposure is disabled in this session.'}`
  :'Current exposure limits need a capability inspection.';
 const presets=root.querySelector('.acquisition-presets'),durations=device.exposure_presets_seconds||[],presetKey=JSON.stringify(durations);
 presets.hidden=!device.connected||!durations.length;
 if(presets.dataset.values!==presetKey){
  presets.dataset.values=presetKey;
  presets.replaceChildren(...durations.map(duration=>{const button=node('button',duration<1?`${duration*1000} ms`:`${duration} s`);button.type='button';button.dataset.exposureSeconds=String(duration);
   button.addEventListener('click',()=>{const input=root.querySelector('[data-acquisition-field="duration_seconds"]');input.value=String(duration);input.dispatchEvent(new Event('input',{bubbles:true}));});return button;}));
 }
 for(const button of presets.querySelectorAll('button'))button.disabled=busy||!device.connected;
 for(const [field] of Object.entries(labels)){
  const input=root.querySelector(`[data-acquisition-field="${field}"]`),reading=p[members[field]];
  const optional=['gain','offset','readout_mode'].includes(field);
  if(field!=='duration_seconds'&&input.dataset.edited!=='true'&&supported(reading))input.value=String(reading.value);
  input.disabled=busy||!device.connected||(field!=='duration_seconds'&&!supported(reading));
  const lower=field==='gain'?p.gainmin:field==='offset'?p.offsetmin:null,upper=field==='gain'?p.gainmax:field==='offset'?p.offsetmax:null;
  const choices=field==='gain'?p.gains:field==='offset'?p.offsets:field==='readout_mode'?p.readoutmodes:null;
  const named=supported(choices)&&choices.value.length>0;
  const lo=field==='duration_seconds'?(supported(min)?min.value:null):named?0:supported(lower)?lower.value:null;
  const hi=field==='duration_seconds'?(supported(max)?Math.min(max.value,30):null):named?choices.value.length-1:supported(upper)?upper.value:null;
  for(const [attr,v] of [['min',lo],['max',hi]])if(v!==null)input.setAttribute(attr,String(v));else input.removeAttribute(attr);
  let list=input.parentElement.querySelector('datalist');
  if(named){if(!list){list=node('datalist');list.id=`acquisition-${device.number}-${field}-choices`;input.parentElement.append(list);}input.setAttribute('list',list.id);list.replaceChildren(...choices.value.map((label,index)=>new Option(label,String(index))));}
  else{input.removeAttribute('list');list?.remove();}
  input.parentElement.querySelector('small').textContent=field==='duration_seconds'?'Your proposed duration':supported(reading)?`Driver currently reports ${reading.value}${supported(lower)&&supported(upper)?' · range '+lower.value+'–'+upper.value:''}`:`${reading?.state||'untested'} · ${optional?'leave unchanged':'inspect capabilities first'}`;
  input.title=field==='duration_seconds'?'Your selection, checked against driver limits and application policy':supported(reading)
   ?`Current driver-reported value ${reading.value}. Your proposed value is separate.`
   :`${reading?.state||'untested'} · ${reading?.reason||'No current supported value'}${optional?' · leave unchanged':''}`;
 }
 root.querySelector('[data-capability-inspect]').disabled=busy;
 root.querySelector('form button[type="submit"]').disabled=busy||!device.connected||!device.owned;
 const result=device.acquisition_dry_run;
 const selection=()=>Object.fromEntries([['camera',device.number],...Object.keys(labels).map(field=>{const value=root.querySelector(`[data-acquisition-field="${field}"]`).value;return [field,value===''?null:Number(value)];})]);
 const matches=result&&Object.entries(selection()).every(([field,value])=>result.selected?.[field]===value);
 root.querySelector('.acquisition-result').textContent=matches
  ?result.valid?'Settings pass the local checks. Hardware authorization and acquisition qualification are still required.':result.errors.join(' · ')
  :device.connected?'Your selections have not been checked.':'Connect this camera to validate current hardware constraints.';
 const capture=root.querySelector('.acquisition-capture');capture.hidden=device.number!==acquisition?.camera||!acquisition?.enabled;
 const updateExecution=()=>{
 const duration=Number(root.querySelector('[data-acquisition-field="duration_seconds"]').value);
 const changed=Object.entries(members).some(([field,member])=>{const input=root.querySelector(`[data-acquisition-field="${field}"]`);return input.value!==''&&supported(p[member])&&Number(input.value)!==p[member].value;});
 capture.disabled=busy||!device.owned||extra(`camera:${device.number}/connected`)?.state==='connection_unknown'||(supported(p.connected)&&p.connected.value===false)||!Number.isFinite(duration)||duration<=0||duration>1||changed;
 capture.title=changed?'This qualification leaves gain, binning, ROI and readout unchanged. Check other proposals locally; their hardware changes are not qualified.':'One separately authorized exposure; no automatic retry.';
 };root.oninput=()=>{updateExecution();root.querySelector('.acquisition-result').textContent='Settings changed. Check the proposed settings again.';};updateExecution();
 root.querySelector('.acquisition-cancel').hidden=device.number!==acquisition?.camera||!acquisition?.running;
 const report=device.number===acquisition?.camera?acquisition.report:null;
 root.querySelector('.acquisition-authorization').textContent=acquisition?.enabled&&device.number===acquisition.camera?'One supervised attempt is armed for this camera only. Gain, binning, ROI and readout settings must remain unchanged.':device.number===1?'Camera 1 settings can be checked independently. Live exposure is disabled in this session.':!device.connected&&device.owned?'This camera is owned; cached status is stale. The armed test rechecks the connection before any exposure.':!device.connected?'Connect this camera before hardware preparation. Saved captures do not need a connection.':!device.owned?'This camera may respond read-only, but this backend has no capture ownership. No takeover or disconnect will be attempted.':!acquisition?.enabled?'Routine execution is off. A new supervised attempt requires explicit authorization and the First Light gate.':'One supervised attempt is armed. Gain, binning, ROI and readout settings must remain unchanged.';
 if(acquisition?.enabled&&device.number===acquisition.camera&&acquisition.mount_requirement==='connected_tracking_on')root.querySelector('.acquisition-authorization').append(' Tracked First Light requires an already tracking, non-slewing mount owned by this backend; no tracking or GoTo command is sent.');
 root.querySelector('.acquisition-history').hidden=!report?.original_preserved;
 root.querySelector('.acquisition-diagnostics pre').textContent=report?JSON.stringify(report,null,2):'No acquisition attempted in this backend session.';
 root.querySelector('.acquisition-progress').textContent=device.number!==acquisition?.camera?'':report
  ?captureStatus(report)
  :acquisition?.enabled?'First Light is armed for one supervised test, up to 1 second. Settings changes are not permitted.':'';
 if(report?.preview_save_warning)root.querySelector('.acquisition-progress').append(node('span',' '+report.preview_save_warning));
 return root;
}
