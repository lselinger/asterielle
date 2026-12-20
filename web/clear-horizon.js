// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Profile survey editor. Geometry and scheduling remain in the visibility service.
import {imageProvenance} from '/picture-sources.js';
import {surveyAssistance} from '/survey-assistance.js';

const KEY='asterielle.angular-surveys.v1';
const CHANGED='asterielle.angular-survey.changed';
const ENDPOINT='/api/obstruction-survey/v1';
const $=id=>document.getElementById(id);
const fields=['azimuth','span','lower','upper','uncertainty','state'];
const inside=(n,lo,hi)=>Number.isFinite(n)&&n>=lo&&n<=hi;

function readRegions(input){
 const rows=input.split('\n').filter(line=>line.trim()).map((line,index)=>{
  const values=line.split(',').map(value=>value.trim());
  if(values.length!==6||values.some(value=>!value))throw Error('Region '+(index+1)+' needs six entries.');
  const [azimuth,span,lower,upper,uncertainty]=values.slice(0,5).map(Number);
  const state=values[5].toLowerCase();
  if(!inside(azimuth,0,360-1e-9)||!inside(span,.01,180)||!inside(lower,0,90)||!inside(upper,0,90)||
     lower>=upper||!inside(uncertainty,0,20)||!['clear','obstructed'].includes(state))
    throw Error('Region '+(index+1)+' has invalid bounds, uncertainty or state.');
  return {azimuth,span,lower,upper,uncertainty,state};
 });
 if(rows.length<1||rows.length>32)throw Error('Enter 1–32 regions.');
 return rows;
}

function plot(regions){
 const canvas=$('survey-plot'),ctx=canvas.getContext('2d'),w=canvas.width,h=canvas.height;
 const ox=38,oy=10,x=w-55,y=h-40;
 const px=az=>ox+x*az/360,py=el=>oy+y*(90-el)/90;
 ctx.fillStyle='#101827';ctx.fillRect(0,0,w,h);ctx.font='13px system-ui';
 ctx.strokeStyle='#455674';ctx.fillStyle='#e8f2ff';ctx.lineWidth=1;
 for(const az of [0,90,180,270,360]){ctx.beginPath();ctx.moveTo(px(az),oy);ctx.lineTo(px(az),py(0));ctx.stroke();ctx.fillText(String(az)+'°',px(az)-10,py(0)+18);}
 for(const alt of [0,30,60,90]){ctx.beginPath();ctx.moveTo(ox,py(alt));ctx.lineTo(px(360),py(alt));ctx.stroke();ctx.fillText(String(alt)+'°',4,py(alt)+5);}
 for(const {azimuth,span,lower,upper,uncertainty,state} of regions){
  ctx.strokeStyle=state==='clear'?'#76edc4':'#ffb16f';ctx.lineWidth=2;
  for(const wrap of [-360,0]){
   const a=azimuth+wrap,b=a+span;
   if(b<=0||a>=360)continue;
   ctx.setLineDash(state==='obstructed'?[5,4]:[]);
   ctx.strokeRect(px(Math.max(0,a)),py(upper),px(Math.min(360,b))-px(Math.max(0,a)),py(lower)-py(upper));
   const left=Math.max(0,a+uncertainty),right=Math.min(360,b-uncertainty);
   if(left<right&&lower+uncertainty<upper-uncertainty){
    ctx.fillStyle=state==='clear'?'#76edc433':'#ffb16f35';
    ctx.fillRect(px(left),py(upper-uncertainty),px(right)-px(left),py(lower+uncertainty)-py(upper-uncertainty));
   }
  }
 }
 ctx.setLineDash([]);
}

export function createSurvey({getSite,onChange}){
 const regions=$('survey-regions'),enabled=$('survey-use'),instrument=$('survey-instrument');
 const message=$('survey-status'),images=$('survey-images'),preview=$('survey-image');
 const editor=$('survey-editor'),measured=$('survey-measured'),expiry=$('survey-expiry');
 let stored={},revision=null,latest=0,problem='',shown='',imageRows=[],controller,csrf,reading,writing=false;
 let evidence=null;
 const assistance=surveyAssistance({getSite,getCsrf:()=>revision!==null&&!problem&&!reading?csrf:null,getPlacement:()=>instrument.value.trim(),
  getTimes:()=>({measured:time(measured),expires:time(expiry)}),
  setRegion(region,state,model,id){
   if (getSite()?.simulation_site || !current() && revision===null) throw Error('Choose a verified physical observing site.');
   if (evidence && evidence.calibration.id!==model.id) throw Error('Start a new map with this alignment. Earlier revisions are retained.');
   const next=Object.fromEntries(fields.map(key=>[key,key==='state'?state:region[key]]));
   // A ceiling keeps the entered uncertainty at least as large as the computed bound.
   next.uncertainty=Math.ceil(next.uncertainty*10000)/10000;
   const line=fields.map(key=>next[key]).join(', ');
   const updated=[regions.value.trim(),line].filter(Boolean).join('\n');
   readRegions(updated);
   regions.value=updated;
   evidence={calibration:model,frames:[...new Set([...(evidence?.frames||[]),id])]};
   readPlot();
  },
 });
 function openWorkflow(review=false,load=true){
  editor.open=true;
  $('survey-assistance').open=true;
  if(!review)$('survey-pass').open=true;
  const target=review?$('survey-find'):$('survey-presets');
  target.scrollIntoView({block:'center'});
  if(review){if(load)target.click();}
  else if(!instrument.value.trim())instrument.focus();
  else $('survey-preset').focus({preventScroll:true});
 }
 $('survey-primary-capture').onclick=()=>openWorkflow();
 $('survey-primary-review').onclick=()=>openWorkflow(true);
 const key=()=>getSite()?.id||'';
 const location=()=>{const site=getSite();return site?[site.latitude,site.longitude,site.elevation_m??0]:null;};
 const entries=()=>stored[key()]?.history||[];
 const current=()=>entries().at(-1)||null;
 const scope=()=>({site_id:key(),mode:getSite()?.simulation_site?'simulator':'live'});
 const profile=()=>{
  const record=current();
  return record&&stored[key()].enabled?{survey:record,context:{...scope(),instrument:stored[key()].placement}}:null;
 };
 const recheck='Obstruction survey changed. Refresh observing windows and review the plan again.';
 const unavailable='Obstruction survey could not be verified. Refresh observing windows to retry.';
 async function exchange(options={}){
  const response=await fetch(ENDPOINT,{cache:'no-store',signal:AbortSignal.timeout(10000),...options});
  const value=await response.json();
  if(!response.ok)throw Error(value.error||unavailable);
  return value;
 }
 async function write(entries,expected){
  return exchange({method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},
    body:JSON.stringify({revision:expected,entries})});
 }
 function adopt(value){
  if(value.revision<latest)throw Error('Survey history was replaced or removed. Review the observatory profile and reload Mission Control.');
  latest=value.revision;
  if(revision!==value.revision){
   const selected=key();
   if(JSON.stringify(stored[selected])!==JSON.stringify(value.entries[selected]))shown='';
   revision=value.revision;
   stored=value.entries;
  }
  problem='';
 }
 function fail(error){
  revision=null;
  problem=error?.message||unavailable;
 }
 async function read(){
  const value=await exchange();
  csrf=value.csrf_token;
  if(value.revision!==0||latest>0)return value;
  // An intact pre-upgrade library is imported once. Keep the original local
  // bytes, including unreadable data, for export or operator recovery.
  const legacy=localStorage.getItem(KEY);
  if(legacy===null)return value;
  let entries;
  try {
   entries=JSON.parse(legacy);
   if(!entries||Array.isArray(entries)||typeof entries!=='object')throw Error();
  } catch {
   throw Error('Earlier obstruction survey could not be read. Restore its browser backup, then refresh observing windows.');
  }
  return Object.keys(entries).length?write(entries,0):value;
 }
 function refresh(){
  if(writing)return Promise.resolve();
  if(!reading){
   const initial=revision, initialProblem=problem;
   reading=read().then(adopt).catch(fail).finally(()=>{
    reading=null;
    if(revision!==initial||problem!==initialProblem)onChange();
   });
  }
  return reading;
 }
 async function verify(expected){
  if(expected===null||revision!==expected||problem||writing)throw Error(problem||recheck);
  try {
   const value=await exchange();
   if(value.revision!==expected){
    if(revision===expected){adopt(value);problem=recheck;onChange();}
    throw Error(recheck);
   }
  } catch(error) {
   if(revision===expected){fail(error);onChange();}
   throw error;
  }
  if(reading)await reading;
  if(revision!==expected||problem||writing)throw Error(problem||recheck);
 }
 async function persist(row){
  const expected=revision;
  const selected=key();
  if(expected===null||reading||writing)throw Error(problem||recheck);
  writing=true;
  onChange();
  try {
   const value=await write({...stored,[selected]:row},expected);
   adopt(value);
   try{localStorage.setItem(CHANGED,String(value.revision));}catch{/* Server remains authoritative. */}
  } catch (error) {
   fail(error);
   throw error;
  } finally {
   writing=false;
  }
 }
 function readPlot(){try{plot(readRegions(regions.value));}catch{plot([]);}}
 function clearPhoto(){controller?.abort();controller=null;imageRows=[];images.replaceChildren(new Option('Choose a saved frame',''));preview.hidden=true;preview.removeAttribute('src');$('survey-image-label').textContent='';}
 function controls(){
  const site=getSite(),entry=current(),siteKey=key();
  if(siteKey!==shown){
   shown=siteKey;clearPhoto();assistance.reset();
   evidence=entry?.evidence || null;assistance.restore(evidence?.calibration);
   instrument.value=stored[siteKey]?.placement||'';
   measured.value=entry?.measured_utc||'';expiry.value=entry?.expires_utc||'';
   regions.value=entry?.regions?.map(row=>fields.map(key=>row[key]).join(', ')).join('\n')||'';
   readPlot();
  }
  assistance.redraw();
  enabled.checked=!!profile();
  const locked=revision===null||writing;
  enabled.disabled=locked||!entry;
  $('survey-load-demo').hidden=!site?.simulation_site;
  $('survey-save').disabled=locked||!site;
  $('survey-invalidate').disabled=locked||!entry?.valid;
  $('survey-export').disabled=!entry;
  if(locked){message.textContent=problem||'Checking the observatory survey…';return;}
  const scope=entry&&JSON.stringify(entry.location)===JSON.stringify(location())&&entry.instrument===stored[siteKey]?.placement;
  message.textContent=!site?'Choose an observing site.':!entry?'No angular survey saved for this site.':
   !entry.valid?'Survey invalidated. Active survey guidance is unknown until updated.':
   !scope?'Survey placement or site changed. Review and measure again.':
   (entry.source==='controlled_fixture'?'Controlled Holodeck example':'Observer-entered measurements')+
     ' · '+entries().length+' saved revision(s) · valid through '+entry.expires_utc+'.';
 }
 async function attempt(action){
  try{await action();onChange();}catch(error){onChange();message.textContent=error.message;}
 }
 function placement(){const value=instrument.value.trim();if(!value||value.length>100)throw Error('Identify the telescope placement and instrument.');return value;}
 function time(input){
  const value=input.value.trim();
  if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(value)||!Number.isFinite(Date.parse(value))||
     new Date(value).toISOString().replace('.000','')!==value)throw Error('Enter a UTC time such as 2026-12-17T03:30:00Z.');
  return value;
 }
 regions.addEventListener('input',readPlot);
 $('survey-save').onclick=()=>attempt(async ()=>{
  const site=getSite();if(!site)return;
  const identity=placement(),at=time(measured),until=time(expiry);
  if(until<=at)throw Error('Expiry must be after measurement.');
  const record={schema_version:evidence?3:2,valid:true,site_id:key(),instrument:identity,location:location(),
   source:site.simulation_site?'controlled_fixture':'observer',measured_utc:at,expires_utc:until,regions:readRegions(regions.value),...(evidence?{evidence}:{})};
  await persist({enabled:true,placement:identity,history:[...entries(),record]});
 });
 enabled.onchange=()=>attempt(async ()=>{
  const entry=current();if(!entry)return;
  await persist({...stored[key()],placement:placement(),enabled:enabled.checked});
 });
 instrument.addEventListener('change',()=>{
  if(revision!==null&&current()&&stored[key()].placement!==instrument.value.trim()){
   attempt(()=>persist({...stored[key()],placement:placement()}));
  }
 });
 $('survey-invalidate').onclick=()=>attempt(async ()=>{
  if(!current()?.valid)return;
  await persist({...stored[key()],history:[...entries(),{...current(),valid:false}]});
 });
 $('survey-export').onclick=()=>{
  if(!current())return;
  const url=URL.createObjectURL(new Blob([JSON.stringify(entries(),null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='clear-horizon-survey.json';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),5000);
 };
 $('survey-new-map').onclick=()=>{
  if(regions.value.trim()&&!confirm('Start an empty map draft? Earlier saved revisions will be retained.'))return;
  evidence=null;regions.value='';assistance.restore(null);readPlot();
 };
 $('survey-load-demo').onclick=()=>{
  evidence=null;assistance.restore(null);
  if(!getSite()?.simulation_site)return;
  instrument.value='Controlled ridge, building and tree fixture';
  const sample=getSite().simulated_at||'2026-12-17T03:30:00Z';
  const tick=Date.parse(sample);
  measured.value=new Date(tick-86400000).toISOString().slice(0,19)+'Z';
  expiry.value=new Date(tick+86400000).toISOString().slice(0,19)+'Z';
  // This controlled westward path crosses a building, then a canopy
  // and the gap beneath it in the Prairie M31 rehearsal.
  regions.value=['175, 70, 64, 89, 1, clear','247, 16, 0, 85, 1, obstructed',
   '265, 29, 16, 42, 1, clear','265, 29, 44, 64, 1, obstructed',
   '265, 29, 66, 85, 1, clear'].join('\n');
  readPlot();message.textContent='Example entered. Review or edit the regions, then save to use this controlled fixture.';
 };
 $('survey-list-images').onclick=async()=>{
  clearPhoto();const source=key(),request=new AbortController();controller=request;
  try{
   const response=await fetch('/api/captures/v1',{cache:'no-store',signal:AbortSignal.any([request.signal,AbortSignal.timeout(5000)])});
   if(!response.ok)throw Error('The capture library is unavailable.');
   const data=await response.json();if(controller!==request||source!==key())return;
   const expected=getSite()?.simulation_site?'simulated':'telescope';
   imageRows=(data.captures||[]).filter(row=>row.state==='available'&&row.preview_available!==false&&
    imageProvenance(row).token===expected&&/^[a-f0-9]{32}$/.test(row.id)).slice(0,20);
   images.append(...imageRows.map((row,index)=>new Option((row.camera===1?'Wide Angle':'Telephoto')+' · '+imageProvenance(row).label+' · '+(row.saved_at||'Saved frame'),String(index))));
   $('survey-image-label').textContent=imageRows.length?'Choose a frame for visual review. The image has no angular registration.':'No saved camera preview is available in this observatory mode.';
  }catch(error){if(!request.signal.aborted)$('survey-image-label').textContent=error.message;}
 };
 images.onchange=()=>{
  const row=images.value===''?null:imageRows[Number(images.value)];
  if(row){preview.src='/api/captures/v1/'+row.id+'/preview';preview.hidden=false;
   $('survey-image-label').textContent=imageProvenance(row).label+' · reference image only. Enter angular measurements independently.';}
  else{preview.removeAttribute('src');preview.hidden=true;}
 };
 preview.addEventListener('error',()=>{preview.hidden=true;$('survey-image-label').textContent='The saved frame could not be displayed.';});
 editor.addEventListener('toggle',()=>{if(!editor.open)clearPhoto();});
 document.addEventListener('close',event=>{if(event.target.id==='desk-site')clearPhoto();},true);
 window.addEventListener('pagehide',clearPhoto);
 window.addEventListener('storage',event=>{
  if(event.key===CHANGED||revision===0&&(event.key===KEY||event.key===null)){
   revision=null;
   onChange();
   void refresh();
  }
 });
 window.addEventListener('focus',()=>{if(!writing)void refresh();});
 window.addEventListener('pageshow',event=>{if(event.persisted&&!writing)void refresh();});
 plot([]);
 return {profile,controls,refresh,verify,scope,
  revision:()=>problem||writing?null:revision,problem:()=>problem,csrf:()=>csrf,
  reviewFrame:id=>{openWorkflow(true,false);void assistance.selectFrame(id);},
 };
}
