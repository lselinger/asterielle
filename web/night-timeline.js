// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {catalogueExtent,installTargetPictures} from '/target-pictures.js';
import {formatDuration} from '/planner-model.js';
import {observingIntervals,renderIntervals,siteTime} from '/sky-dome.js';
// Astronomy/time-zone resolution stays in the existing Python visibility APIs.
const NS='http://www.w3.org/2000/svg';
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const shape=(tag,attrs={})=>{const n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);return n;};
// Shared display primitives. Values remain authoritative backend samples, not new astronomy.
export const altitudeX=(instant,start,end,width=820)=>58+(instant-start)/(end-start)*width;
export const altitudeY=altitude=>28+(90-altitude)/180*212;
export const altitudePoints=(samples,start,end,width=820)=>samples.map(s=>`${altitudeX(Date.parse(s.utc),start,end,width)},${altitudeY(s.altitude_degrees)}`).join(' ');
export function altitudeSolarBands(solar,start,end){
 const bands=[];if(solar?.status!=='calculated')return bands;
 for(const [boundary,cls]of [['sun','nt-civil'],['civil','nt-nautical'],['nautical','nt-astro'],['astronomical','nt-dark']])for(const i of solar.thresholds[boundary].below_intervals){const a=Math.max(start,Date.parse(i.start.utc)),b=Math.min(end,Date.parse(i.end.utc));if(b>a)bands.push({a,b,cls});}return bands;
}
export {shape as altitudeShape};
export function createNightTimeline({getSite,getSiteIdentity,verifySite=()=>Promise.resolve(),getPlanId,windowUI,getConstraints,surveyRequest,verifySurvey,refreshSurvey,rejectSurvey,openDome,queueAstronomy=job=>job()}) {
 const host=document.getElementById('target-night-timeline');
 let target=null,goal=0,loaded='',generation=0,editToken=0,pending=null,track=null,solar=null,start=0,end=0,draft=null,dirty=false,gesture=null,goalGetter=null,allocation=null,preciseEditing=false,applying=false,chart,selection,status,advice,review,readout,save,startInput,endInput,startFold,endFold;
 let preciseTimer, form, origin=null, cursor, darkness=null, domeButton, intervalList;
 const heldDrafts=new Map();
 let draftKey;
 function nightContext(){
  const intent=windowUI.intent();
  return [getPlanId(),getSiteIdentity(),
    intent.date,intent.time<'12:00'];
 }
 const context=()=>JSON.stringify([nightContext(),getConstraints(),surveyRequest()]);
 const formatter=()=>siteClock(getSite().timezone, {year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
 function local(ms){const parts=formatter().formatToParts(new Date(ms)),v=k=>parts.find(p=>p.type===k).value;return `${v('year')}-${v('month')}-${v('day')}T${v('hour')}:${v('minute')}`;}
 const label=ms=>siteClock(getSite().timezone, {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'shortOffset'}).format(new Date(ms));
 const x=ms=>altitudeX(ms,start,end);
 const instant=x=>start+(Math.max(58,Math.min(878,x))-58)/820*(end-start);
 const y=altitudeY;
 const geometryKey=t=>JSON.stringify([t?.id,t?.ra_hours,t?.dec_degrees,t?.frame]);
 const current=()=>track&&loaded===context()&&(!origin||geometryKey(origin.getTarget())===geometryKey(target));
 const intervals=()=>observingIntervals(track,darkness,start,end);
 const editorKey=()=>JSON.stringify([nightContext(),geometryKey(target),origin?.id,Boolean(allocation)]);
 function keepDraft(){
  if(!draftKey)return;
  if(dirty||preciseEditing){
   heldDrafts.set(draftKey,[startInput.value,endInput.value,startFold.value,endFold.value]);
  }else heldDrafts.delete(draftKey);
 }
 function finishClose(){
  if(host.hidden)return;
  keepDraft();
  clearTimeout(preciseTimer);
  pending?.abort();
  generation++;
  host.hidden=true;
  if(allocation?.onReturn)allocation.onReturn();
  else origin?.onReturn?.();
 }
 function closeTimeline(){
  const window=host.closest('dialog');
  if(window?.open)window.close();
  else finishClose();
 }
 function refresh(){
  if(origin&&geometryKey(origin.getTarget())!==geometryKey(target)){
   status.textContent='The originating visit changed. Reopen it before reviewing its timeline. Pending times remain with the original field.';
   return;
  }
  if(editorKey()!==draftKey&&(dirty||preciseEditing)){
   status.textContent='The site or observing evening changed. Pending times are kept with the original visit and evening. Close the timeline and reopen it to review the new context.';
   return;
  }
  keepDraft();
  void open(target,goal,goalGetter,allocation,origin,{recheck:true,at:cursor});
 }
 // The header, Escape and the return button all use the dialog's close event.
 document.addEventListener('close',event=>{
  if(event.target===host.closest('dialog'))finishClose();
 },true);
 function domeContext(){
  if(host.hidden||!current())return null;
  return {site:getSite(),window:{start:{utc:new Date(start).toISOString()},end:{utc:new Date(end).toISOString()}},
    darkness,tracks:[{target,data:track}],visitId:origin?.id,visitLabel:origin?.label};
 }
 function showDome(){
  if(!domeContext())return;
  openDome({instant:cursor,read:domeContext,onReturn:at=>{
   if(!host.isConnected||host.hidden)return;
   host.scrollIntoView({block:'start',behavior:'instant'});
   if(Number.isFinite(at)){
    if(current())inspect(at);
    else cursor=at;
   }
   if(domeButton.disabled)status.focus({preventScroll:true});
   else domeButton.focus({preventScroll:true});
  }});
 }
 async function request(kind,body,signal){
  const requested=generation;
  const job=async()=>{
   if(requested!==generation)throw Error('Superseded calculation');
   const response=await fetch('/api/visibility/v1/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:AbortSignal.any([signal,AbortSignal.timeout(60000)])});
   const result=await response.json();
   if(!response.ok){
    const error=Error(result.error||'Calculation unavailable');
    if(kind==='calculate'&&response.status===409&&result.code==='survey_changed')
     rejectSurvey(body.survey_revision,error,true);
    throw error;
   }
   if(result.source!=='calculated'||result.physical_control!==false)throw Error('Unexpected calculation source');
   return result;
  };
  return kind==='window'?job():queueAstronomy(job);
 }
 function siteInput(){const s=getSite();return {latitude:s.latitude,longitude:s.longitude,timezone:s.timezone,...(s.elevation_m===undefined?{}:{elevation_m:s.elevation_m})};}
 function fold(ms){const key=local(ms);for(let earlier=ms-60000;earlier>=ms-10800000;earlier-=60000)if(local(earlier)===key)return 1;return 0;}
 function proposal(){const a=local(draft[0]),b=local(draft[1]);return {date:a.slice(0,10),time:a.slice(11),end_time:b.slice(11),end_next_day:a.slice(0,10)!==b.slice(0,10),fold:fold(draft[0]),end_fold:fold(draft[1])};}
 function intervalSeconds(intervals,a,b){return (intervals||[]).reduce((sum,i)=>sum+Math.max(0,Math.min(b,Date.parse(i.end.utc))-Math.max(a,Date.parse(i.start.utc))),0)/1000;}
 function update({keepFields=false}={}){
  if(!draft||!selection)return;
  selection.setAttribute('x',x(draft[0]));selection.setAttribute('width',x(draft[1])-x(draft[0]));
  for(const [edge,index] of [['start',0],['end',1]]){const handle=chart.querySelector(`[data-edge="${edge}"]`),ms=draft[index];handle.setAttribute('x',x(ms)-10);handle.setAttribute('aria-valuenow',String(Math.round((ms-start)/60000)));handle.setAttribute('aria-valuetext',label(ms));}
  if(!keepFields){startInput.value=local(draft[0]);endInput.value=local(draft[1]);}
  const darkIntervals=solar.thresholds.astronomical.below_intervals;const both=track.intervals.reduce((sum,i)=>sum+intervalSeconds(darkIntervals,Math.max(draft[0],Date.parse(i.start.utc)),Math.min(draft[1],Date.parse(i.end.utc))),0);
  const seconds=(draft[1]-draft[0])/1000,usable=intervalSeconds(track.intervals,...draft),dark=intervalSeconds(solar.thresholds.astronomical.below_intervals,...draft);
  const saved=windowUI.snapshot().resolved,clipped=saved&&(Date.parse(saved.start.utc)<start||Date.parse(saved.end.utc)>end);
  advice.textContent=`${clipped?'The saved window extends outside this plot; only its intersection is displayed. Saving a draft replaces the plan window. ':''}${formatDuration(seconds)} ${allocation?'allocated block':'proposed wall-clock window'} · ${formatDuration(goal*60)} integration goal (unchanged). ${goal*60>seconds?'Advisory: integration exceeds the window. ':''}${formatDuration(usable)} meets altitude/direction limits; ${formatDuration(dark)} astronomical darkness; ${formatDuration(both)} satisfies both. ${dark<seconds-.5?'Part of this window is outside astronomical darkness. ':''}${usable<seconds-.5?'Part is below your altitude limit or outside selected directions. ':''}Overheads and rejected exposures are not estimated; wall time is not accepted integration. Review observing intervals for the applicable clearance evidence and reasons.`;
  const revision=editToken;
  if(!preciseEditing)allocation?.showReview(review,...draft,async(a,b)=>{
   if(revision!==editToken||!current()||preciseEditing)return;
   try{await verifySurvey();}catch(error){status.textContent=error.message;return;}
   if(revision!==editToken||!current()||preciseEditing)return;
   if(allocation.onApply(a,b)){dirty=false;closeTimeline();}
   else status.textContent=allocation.error();
  });
  save.disabled=!(dirty||preciseEditing)||!current();
 }
 function clamp(a,b){const duration=b-a;if(a<start){a=start;b=a+duration;}if(b>end){b=end;a=b-duration;}return [Math.max(start,a),Math.min(end,b)];}
 function edit(a,b){if(!current()||b-a<60000)return;clearTimeout(preciseTimer);preciseEditing=false;editToken++;draft=[Math.max(start,Math.round(a/60000)*60000),Math.min(end,Math.round(b/60000)*60000)];dirty=true;status.textContent=allocation?'Unsaved allocation edit. Apply to whole-night draft, then Save schedule; availability and integration goals remain unchanged.':'Unsaved draft. Save window applies it to this plan; integration goals are unchanged.';update();}
 function inspect(ms){
  if(!current()||!Number.isFinite(ms))return;
  cursor=Math.min(end,Math.max(start,ms));
  const marker=chart.querySelector('.nt-cursor');
  if(marker){marker.setAttribute('x1',x(cursor));marker.setAttribute('x2',x(cursor));}
  const sample=track.samples.reduce((best,s)=>Math.abs(Date.parse(s.utc)-cursor)<Math.abs(Date.parse(best.utc)-cursor)?s:best);
  readout.textContent=`${siteTime(cursor,getSite(),true)} · nearest calculated sample ${label(Date.parse(sample.utc))} · altitude ${sample.altitude_degrees.toFixed(1)}° · azimuth ${sample.azimuth_degrees===null?'undefined at zenith':sample.azimuth_degrees.toFixed(1)+'°'}`;
 }
 function pointer(event){if(!current())return;const bounds=chart.getBoundingClientRect(),point=(event.clientX-bounds.left)/bounds.width*900;inspect(instant(point));if(gesture&&event.pointerId===gesture.id){if(gesture.mode==='pan'){chart.parentElement.scrollLeft=gesture.scroll+gesture.clientX-event.clientX;return;}const change=Math.round((instant(point)-gesture.time)/60000)*60000;if(gesture.mode==='move')edit(...clamp(gesture.draft[0]+change,gesture.draft[1]+change));else if(gesture.mode==='start')edit(Math.min(gesture.draft[0]+change,gesture.draft[1]-60000),gesture.draft[1]);else edit(gesture.draft[0],Math.max(gesture.draft[1]+change,gesture.draft[0]+60000));}}
 function finish(event){if(gesture&&event.pointerId===gesture.id){gesture=null;chart.classList.remove('dragging');}}
 function draw(){
  chart.replaceChildren();chart.setAttribute('aria-label',`${target.name}: calculated altitude versus local time. Use window handles or precise time fields to edit.`);
  chart.append(shape('rect',{x:58,y:28,width:820,height:212,class:'nt-day'}));
  for(const {a,b,cls} of altitudeSolarBands(solar,start,end))chart.append(shape('rect',{x:x(a),y:28,width:x(b)-x(a),height:212,class:cls}));
  for(const alt of [-90,-60,-30,0,30,60,90]){chart.append(shape('line',{x1:58,x2:878,y1:y(alt),y2:y(alt),class:alt===0?'nt-horizon':'nt-grid'}));const text=shape('text',{x:48,y:y(alt)+4,'text-anchor':'end'});text.textContent=alt+'°';chart.append(text);}
  const limit=getConstraints().minimum_altitude;chart.append(shape('line',{x1:58,x2:878,y1:y(limit),y2:y(limit),class:'nt-limit'}));
  for(let i=0;i<=6;i++){const ms=start+(end-start)*i/6;chart.append(shape('line',{x1:x(ms),x2:x(ms),y1:28,y2:240,class:'nt-grid'}));const text=shape('text',{x:x(ms),y:263,'text-anchor':i===0?'start':i===6?'end':'middle'});text.textContent=siteClock(getSite().timezone, {day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(ms));chart.append(text);}
  const curve=shape('polyline',{points:altitudePoints(track.samples,start,end),class:'nt-curve',fill:'none'});chart.append(curve);
  const rows=intervals();
  for(const i of rows)chart.append(shape('line',{x1:x(i.start),x2:x(i.end),y1:277,y2:277,class:`nt-interval nt-interval-${i.state}`}));
  renderIntervals(intervalList,rows,getSite(),inspect);
  domeButton.disabled=false;
  chart.append(shape('line',{y1:28,y2:280,class:'nt-cursor','pointer-events':'none'}));
  selection=shape('rect',{y:28,height:212,class:'nt-selection','data-drag':'move',tabindex:0,role:'group','aria-label':'Move proposed window. Left/right arrows move one minute; Shift moves fifteen minutes.'});chart.append(selection);
  for(const edge of ['start','end']){const handle=shape('rect',{y:28,width:20,height:212,rx:4,class:'nt-handle','data-drag':edge,'data-edge':edge,tabindex:0,role:'slider','aria-label':`${edge==='start'?'Start':'End'} of proposed window`,'aria-valuemin':0,'aria-valuemax':Math.round((end-start)/60000),'aria-orientation':'horizontal'});chart.append(handle);}
  update({keepFields:preciseEditing});
 }
 function scientificDetails(content){
  const details=node('details');details.append(node('summary','Scientific diagnostics'),content);return details;
 }
 async function previewTimes(){
  clearTimeout(preciseTimer);
  if(!current()){status.textContent='Timeline is no longer current. Refresh it before applying times.';return false;}
  if(!form.reportValidity()){status.textContent='Enter a valid local start and end date/time.';return false;}
  preciseEditing=true;const token=generation,requestToken=++editToken,ctx=context(),a=startInput.value,b=endInput.value;
  try{
   if(b.slice(0,10)!==a.slice(0,10)&&new Date(b.slice(0,10)+'T12:00:00Z')-new Date(a.slice(0,10)+'T12:00:00Z')!==86400000)throw new Error('Choose the same or following local day.');
   const d=await request('window',{site:siteInput(),window:{date:a.slice(0,10),time:a.slice(11),end_time:b.slice(11),end_next_day:a.slice(0,10)!==b.slice(0,10),...(startFold.value===''?{}:{fold:Number(startFold.value)}),...(endFold.value===''?{}:{end_fold:Number(endFold.value)})}},AbortSignal.timeout(10000));
   if(token!==generation||requestToken!==editToken||ctx!==context())return false;
   const times=[Date.parse(d.start.utc),Date.parse(d.end.utc)];if(times[0]<start||times[1]>end)throw new Error('Keep the draft within this plotted noon-to-noon period; change the observing date to use another night.');
   if(times[1]-times[0]<60000)throw new Error('End must be at least one minute after start.');
   draft=times;dirty=true;preciseEditing=false;
   status.textContent='Entered times checked. Apply to keep this draft.';
   review.replaceChildren();review.hidden=true;
   update({keepFields:true});return true;
  }catch(error){
   if(token===generation&&requestToken===editToken&&ctx===context()){
    review.hidden=false;review.textContent=error.message;
   }
   return false;
  }
 }
 function build(){
  host.replaceChildren();const heading=node('div',undefined,'panel-heading'),title=node('div');title.append(node('p','NIGHT CHOREOGRAPHER · PLANNING ONLY','eyebrow'),node('h2',target.name));title.append(node('p',`${target.identifiers?.[0]&&target.identifiers[0]!==target.name?target.identifiers[0]+' · ':''}${Number.isFinite(target.ra_hours)&&Number.isFinite(target.dec_degrees)?`RA ${target.ra_hours.toFixed(5)} h · Dec ${target.dec_degrees.toFixed(5)}° · ${target.frame||'catalogue coordinates'}`:'Coordinates unavailable'}`,'small muted'));const close=node('button',allocation?'Back to whole-night':'Close timeline');close.type='button';close.onclick=closeTimeline;heading.append(title,close);
  if(origin?.label)title.append(node('p',origin.label,'small muted'));
  status=node('p','Calculating noon-to-noon geometry…','small');status.setAttribute('role','status');status.tabIndex=-1;
  const refreshButton=node('button','Refresh timeline');
  refreshButton.type='button';refreshButton.onclick=refresh;
  domeButton=node('button','Show on Sky Dome');domeButton.type='button';domeButton.disabled=true;domeButton.onclick=showDome;
  chart=shape('svg',{viewBox:'0 0 900 292',class:'nt-chart',role:'group'});
  chart.addEventListener('pointerdown',event=>{const mode=event.target.dataset.drag||(event.pointerType==='touch'?'pan':null);if(!mode||!current()||event.button!==0)return;event.preventDefault();event.target.focus();chart.setPointerCapture(event.pointerId);gesture={id:event.pointerId,mode,scroll:chart.parentElement.scrollLeft,clientX:event.clientX,time:instant((event.clientX-chart.getBoundingClientRect().left)/chart.getBoundingClientRect().width*900),draft:[...draft]};chart.classList.add('dragging');});
  chart.addEventListener('pointermove',pointer);
  chart.addEventListener('click',event=>{
   if(event.target.dataset.drag||!current())return;
   const bounds=chart.getBoundingClientRect();
   inspect(instant((event.clientX-bounds.left)/bounds.width*900));
  });for(const type of ['pointerup','pointercancel','lostpointercapture'])chart.addEventListener(type,finish);
  chart.addEventListener('keydown',event=>{const mode=event.target.dataset.drag;if(!mode||!current()||!['ArrowLeft','ArrowRight'].includes(event.key))return;event.preventDefault();const delta=(event.key==='ArrowRight'?1:-1)*(event.shiftKey?15:1)*60000;if(mode==='move')edit(...clamp(draft[0]+delta,draft[1]+delta));else if(mode==='start')edit(Math.min(draft[0]+delta,draft[1]-60000),draft[1]);else edit(draft[0],Math.max(draft[1]+delta,draft[0]+60000));inspect(mode==='end'?draft[1]:draft[0]);});
  readout=node('p','Hover or touch for time/altitude/azimuth; on mobile swipe unselected sky to pan the chart.','nt-readout small');readout.setAttribute('aria-live','off');
  const legend=node('div',undefined,'nt-legend');for(const [cls,text]of [['nt-day','Daylight*'],['nt-civil','Civil twilight*'],['nt-nautical','Nautical twilight'],['nt-astro','Astronomical twilight'],['nt-dark','Darkness']]){const part=node('span',text);part.prepend(node('i',undefined,cls));legend.append(part);}
  form=node('form',undefined,'nt-precise');
  const field=(text,input)=>{const label=node('label',text);label.append(input);form.append(label);};
  startInput=node('input');endInput=node('input');for(const input of [startInput,endInput]){input.type='datetime-local';input.required=true;}
  startInput.dataset.timeline='start';endInput.dataset.timeline='end';field(allocation?'Local block start':'Local window start',startInput);field(allocation?'Local block end':'Local window end',endInput);
  const foldSelect=()=>{const s=node('select');for(const [v,text]of [['','Ask if repeated'],['0','First occurrence'],['1','Second occurrence']]){const o=node('option',text);o.value=v;s.append(o);}return s;};
  startFold=foldSelect();endFold=foldSelect();field('Start DST hour',startFold);field('End DST hour',endFold);
  const preview=node('button','Preview times');preview.type='submit';form.append(preview);
  function editPreciseTimes(){
   preciseEditing=true;
   editToken++;
   clearTimeout(preciseTimer);
   review.replaceChildren();
   review.hidden=false;
   review.textContent='Checking the entered times…';
   save.disabled=!current();
   preciseTimer=setTimeout(()=>{
    if(!form.checkValidity())review.textContent='Enter both local times to check this allocation.';
    else void previewTimes();
   },200);
  }
  for(const kind of ['input','change'])form.addEventListener(kind,editPreciseTimes);
  form.addEventListener('submit',async event=>{event.preventDefault();await previewTimes();});
  advice=node('p',undefined,'nt-advice small');review=node('div',undefined,'desk-dialog-feedback schedule-row-feedback');review.setAttribute('aria-live','polite');review.hidden=true;save=node('button',allocation?'Apply to Night Schedule':'Save window to this plan');save.type='button';save.className='primary-button';save.disabled=true;
  save.onclick=async()=>{
   if(applying)return;if(!current()){status.textContent='Timeline is no longer current. Refresh before applying.';return;}applying=true;save.disabled=true;
   const original=generation;
   try{
    // Entered times can be applied directly. Preview is optional, not a second commit.
    if((preciseEditing||startInput.value!==local(draft[0])||endInput.value!==local(draft[1]))&&!await previewTimes())return;
    if(!dirty){status.textContent='Choose or adjust the observing interval before applying.';return;}editToken++;
    await verifySurvey();
    if(original!==generation||!current())return;
    if(allocation){if(allocation.onApply(...draft)){dirty=false;closeTimeline();}else status.textContent=allocation.error?.()||'Allocation not applied: return to the original plan and review context.';return;}
    if(!await windowUI.apply(proposal())){status.textContent='Window could not be saved in this browser. Draft retained; check storage permissions.';return;}
    dirty=false;status.textContent='Window saved for this plan in this browser. Goals unchanged; no execution authorized. Recalculate plan visibility for the new window.';
   }catch(error){status.textContent=error.message;}finally{applying=false;if(!host.hidden)save.disabled=!current()||(!dirty&&!preciseEditing);}
  };
  const reset=node('button','Discard draft');reset.type='button';reset.onclick=()=>{const r=windowUI.snapshot().resolved;if(!current()||!r)return;clearTimeout(preciseTimer);editToken++;preciseEditing=false;if(allocation?.initial){draft=[...allocation.initial];dirty=false;update();return;}draft=[Math.max(start,Date.parse(r.start.utc)),Math.min(end,Date.parse(r.end.utc))];dirty=false;update();status.textContent='Draft discarded; showing the current plan window.';};
  const actions=node('div',undefined,'button-row');actions.append(save,reset,refreshButton);if(allocation)actions.append(node('p','Preview times only updates the highlighted interval. Apply to Night Schedule validates and adds it to the schedule immediately; Save schedule keeps the plan. Preview is optional.','small muted'));
  const chartWrap=node('div',undefined,'nt-chart-wrap');chartWrap.tabIndex=0;chartWrap.setAttribute('role','region');chartWrap.setAttribute('aria-label','Altitude chart; scroll horizontally on small screens, or use precise times below');chartWrap.append(chart);
  const reference=node('div',undefined,'night-target-reference');
  const extent=catalogueExtent(target);if(extent)reference.append(extent);
  installTargetPictures().reference(target,reference);
  const intervalDetails=scientificDetails(intervalList=node('ul',undefined,'observing-intervals'));
  intervalDetails.firstChild.textContent='Observing intervals and reasons';
  const viewActions=node('div',undefined,'button-row');viewActions.append(domeButton);
  host.append(heading,status,legend,node('p',`Drag the highlighted window or its edges to edit. The dashed line marks the ${getConstraints().minimum_altitude}° minimum. The strip below shows usable, obstructed, unknown and outside-limit intervals.`,'small muted'),chartWrap,readout,viewActions,intervalDetails,form,review,allocation?scientificDetails(advice):advice,actions,reference,node('p','Site-local time with UTC offsets in details. Geometry: offline Astropy/ERFA, no target refraction. Horizon is geometric, not a measured skyline. *Solar daylight/civil boundary uses conventional −0.833° sunset; other bands use −6°, −12°, −18°. Curve is sampled/interpolated, not measured pointing. Phase 1 availability remains browser-local outside plan exports. Allocated-block edits return to the whole-night draft and are persisted/exported only by Save schedule.','small muted'));
 }
 async function open(nextTarget,minutes,getGoal=()=>minutes,mode=null,returnContext=null,{recheck=false,at=null}={}){
  clearTimeout(preciseTimer);
  pending?.abort();
  const token=++generation, controller=new AbortController();
  pending=controller;
  target=nextTarget;
  goal=minutes;
  goalGetter=getGoal;
  allocation=mode;
  origin=returnContext;
  draftKey=editorKey();
  const savedDraft=heldDrafts.get(draftKey);
  loaded='';
  track=null;
  darkness=null;
  draft=null;
  cursor=at;
  dirty=false;
  preciseEditing=Boolean(savedDraft);
  gesture=null;
  host.hidden=false;
  build();
  if(savedDraft){
   [startInput.value,endInput.value,startFold.value,endFold.value]=savedDraft;
   status.textContent='Pending times retained. Rechecking observing evidence…';
  }
  host.scrollIntoView({block:'start',behavior:'instant'});
  const snapshot=windowUI.snapshot();
  if(!getSite()||!snapshot.resolved||!snapshot.solar){
   status.textContent='Select a site and resolve its observing window before refreshing the timeline.';
   return;
  }
  try{
   if(recheck)await refreshSurvey();
   if(token!==generation||controller.signal.aborted)return;
   if(editorKey()!==draftKey)throw Error('The observing context changed. Pending times are kept for their original visit and evening.');
   if(surveyRequest().survey_revision===null)throw Error('Survey evidence is unavailable. Refresh the timeline to retry.');
   const ctx=context();
   solar=snapshot.solar;
   if(windowUI.intent().time<'12:00'){
    const date=new Date(windowUI.intent().date+'T12:00:00Z');
    date.setUTCDate(date.getUTCDate()-1);
    solar=await request('solar',{site:siteInput(),date:date.toISOString().slice(0,10)},controller.signal);
    if(token!==generation)return;
    if(ctx!==context())throw Error('Observing evidence changed. Refresh before continuing.');
    if(solar.status!=='calculated')throw Error('Solar boundaries unavailable for the previous evening');
   }
   start=Date.parse(solar.range_start.utc);
   end=Date.parse(solar.range_end.utc);
   const data=await request('calculate',{site:siteInput(),session:{date:solar.date,time:'12:00',
    duration_minutes:(end-start)/60000,...getConstraints()},...surveyRequest(),target_ids:[target.id]},controller.signal);
   await verifySite();
   if(token!==generation||controller.signal.aborted)return;
   if(ctx!==context()||origin&&geometryKey(origin.getTarget())!==geometryKey(target))
    throw Error('Observing evidence or the selected visit changed. Review the current visit before continuing.');
   const result=data.targets[0];
   if(result?.status!=='calculated')throw Error(`Track unavailable: ${result?.status||'missing result'}`);
   track=result;
   darkness=data.astronomical_darkness;
   loaded=ctx;
   host.classList.remove('nt-stale');
   draft=allocation?.initial?[...allocation.initial]:[Math.max(start,Date.parse(snapshot.resolved.start.utc)),Math.min(end,Date.parse(snapshot.resolved.end.utc))];
   draw();
   const states={above_throughout:'Above the geometric horizon throughout this plotted period (not proof of physical clearance)',below_throughout:'Below the geometric horizon throughout this plotted period',crosses_horizon:'Crosses the geometric horizon'};
   status.textContent=`Calculated · ${getSite().name} · ${getSite().timezone} · IERS ${data.data_status}. ${states[track.horizon_state]||''}. ${(track.horizon_events||[]).map(e=>`${e.kind}: ${label(Date.parse(e.utc))}`).join(' · ')}. Peak ${track.peak_altitude_degrees.toFixed(1)}° at ${label(Date.parse(track.peak_time.utc))}.`;
   inspect(Number.isFinite(at)?at:draft[0]);
   if(preciseEditing)await previewTimes();
  }catch(error){
   if(token===generation){
    track=null;
    status.textContent=`Timeline unavailable: ${error.message}${dirty||preciseEditing?' Pending times are retained.':''}`;
   }
  }
 }
 function retireTrack(message){
  generation++;
  pending?.abort();
  clearTimeout(preciseTimer);
  review.replaceChildren();
  review.hidden=true;
  gesture=null;
  track=null;
  loaded='';
  renderIntervals(intervalList,[],getSite(),inspect);
  chart.querySelectorAll('.nt-interval').forEach(line=>line.remove());
  host.classList.add('nt-stale');
  domeButton.disabled=true;
  save.disabled=true;
  status.textContent=message+(dirty||preciseEditing?' Pending times are retained.':'');
 }
 function sync(){
  if(!target||host.hidden)return;
  const nextGoal=goalGetter?.();
  if(nextGoal==null||origin&&geometryKey(origin.getTarget())!==geometryKey(target)){
   retireTrack('The originating visit changed. Reopen it before reviewing its timeline.');
   return;
  }
  if(loaded&&loaded!==context()){
   retireTrack('Observing evidence changed or is unavailable. Refresh the timeline before continuing.');
   return;
  }
  if(Number.isFinite(nextGoal)&&nextGoal!==goal){
   goal=nextGoal;
   if(current()&&!preciseEditing)update();
  }
  if(current()&&!dirty&&!gesture&&!allocation&&!preciseEditing){
   const r=windowUI.snapshot().resolved;
   if(r&&!document.activeElement?.closest('.nt-precise')){
    draft=[Math.max(start,Date.parse(r.start.utc)),Math.min(end,Date.parse(r.end.utc))];
    update();
   }
  }
 }
 return {open,sync};
}
