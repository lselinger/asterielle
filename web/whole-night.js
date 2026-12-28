// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {altitudeShape as shape,altitudeX,altitudeSolarBands} from '/night-timeline.js';
import {trajectoryPlot, planTargetStyles, coversOpportunity, obstructionSegments, bounds, sampleAltitude, altitudeProjector, altitudeTicks} from '/celestial-trajectory.js';
import {createSmartPreview} from '/smart-preview.js';
import {formatDuration,visitGoalSeconds,visitFrameCapacity,observingObjectives,SELECTION_KEY,scheduleConflicts,scheduleGaps,reviewAcquisitionWindow,repackSchedule,scheduleIntervals,scheduleContext,scheduleZones} from '/planner-model.js';
// Exclusive single-telescope proposed occupancy; astronomy is supplied by visibility.py.
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const blockDuration=seconds=>formatDuration(seconds).replaceAll(' min','m').replaceAll(' h','h');
const utc=ms=>new Date(ms).toISOString(),ms=stamp=>Date.parse(stamp);
const intervals=rows=>(rows||[]).map(i=>[ms(i.start.utc),ms(i.end.utc)]);
const seconds=(rows,a,b)=>rows.reduce((n,i)=>n+Math.max(0,Math.min(b,i[1])-Math.max(a,i[0])),0)/1000;
export function createWholeNight({getPlan,getSite,getTarget,saveSchedule,windowUI,getConstraints,getGeometry,calculate,openTarget,getCalculationState,getPlanWriteState,getOptimizationProjection,verifyPlanning,weather}){
 const host=document.getElementById('whole-night-overview');let planId=null,draft=null,order=[],dirty=false,key='',message='',gesture=null,refreshGraph=()=>{},cursorTime=null,view='compare',zoom=1,adjustmentsOpen=false,selectedEntry=null,fullRange=false,attempt=null;
 try{selectedEntry=localStorage.getItem(SELECTION_KEY);}catch{}
 if(selectedEntry)host.dataset.selectedEntry=selectedEntry;
 function context(){const r=windowUI.snapshot().resolved,s=getSite(),c=getConstraints();return r&&s&&Number.isFinite(c.minimum_altitude)?scheduleContext(s,r.start.utc,r.end.utc,c):null;}
 function solarForWindow(){const solar=windowUI.snapshot().solar,ctx=context();return solar&&ctx&&ms(ctx.start_utc)>=ms(solar.range_start.utc)&&ms(ctx.end_utc)<=ms(solar.range_end.utc)?solar:null;}
 const matches=()=>JSON.stringify(draft?.context)===JSON.stringify(context());
 let renderObjectives=[],visitNames=new Map();
 const targetLabel=t=>{
  if(!t)return 'Target metadata unavailable';
  const designation=t.identifiers?.[0];
  return designation&&designation.trim().toLowerCase()!==t.name.trim().toLowerCase()
   ?designation+' · '+t.name:t.name;
 };
 const name=id=>{
  const i=getPlan()?.items.find(i=>i.id===id),t=getTarget(i?.target_id),number=visitNames.get(id);
  const identity=targetLabel(t);
  return number?identity+' · Visit '+number:identity;
 };
 let zones=scheduleZones();
 const allocationLabel=instant=>label(instant,zones.allocation);
 function label(instant,zone=zones.axis){return siteClock(zone, {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'shortOffset'}).format(new Date(instant));}
 const inputs=new Map();
 let optimizationUndo=null;
 function optimizationSnapshot({saving=false}={}){
  const write=getPlanWriteState();
  return {...write,...getOptimizationProjection(),plan:getPlan(),draft,context:context(),
    weather:weather.mode(),mode:getSite()?.simulation_site ? 'simulator' : 'live',draftVersion,gesture:!!gesture,externalPending:write.externalPending||
      (!saving&&persisting)||!getCalculationState().current};
 }
 function markEdited(){
  draftVersion++;
  optimizationUndo=null;
 }
 const smart=createSmartPreview({
  snapshot:optimizationSnapshot,verify:verifyPlanning,inspect:optimizationVisual,targetName:name,exactRange,
  focusReturn:()=>document.querySelector('[data-smart-optimize]')?.focus({preventScroll:true}),
  applyDraft(edit){
   const prior={dirty,order:[...order],inputs:new Map(inputs),attempt,message};
   draft=edit.draft;
   inputs.clear();
   mutate('Optimization applied to the draft. Save schedule to keep it.',{edit,prior});
  },
 });
 function undoOptimization(){
  const undo=optimizationUndo;
  if(!undo)return;
  try{draft=undo.edit.undo(optimizationSnapshot());}
  catch{
   optimizationUndo=null;
   message='The plan or observing limits changed. The newer draft was kept.';
   render();
   return;
  }
  draftVersion++;
  optimizationUndo=null;
  ({dirty,order,attempt,message}=undo.prior);
  inputs.clear();
  for(const [id,value] of undo.prior.inputs)inputs.set(id,value);
  render();
  document.querySelector('[data-smart-optimize]')?.focus({preventScroll:true});
 }
 function exactTime(instant){
  return siteClock(zones.axis, {month:'short',day:'numeric',
   hour:'2-digit',minute:'2-digit',second:'2-digit',...(instant%1000?{fractionalSecondDigits:3}:{}),
   hourCycle:'h23',timeZoneName:'shortOffset'}).format(instant);
 }
 function exactRange([a,b]){return exactTime(a)+' → '+exactTime(b);}
 const issueNames={window:'Observing window',darkness:'Astronomical darkness (Sun ≤ −18°)',
  altitude:'Minimum altitude and selected directions',skyline:'Known skyline clearance',opportunity:'Calculated usable interval',
  weather:'Favourable forecast hours'};
 function windowReview(id,a,b){
  if(!matches()||!draft)return {message:context()?'Review the schedule against the current observing window.':'Set an observing window to allocate time.'};
  if(!Number.isSafeInteger(a)||!Number.isSafeInteger(b)||b-a<60000||b-a>2880*60000)return {message:'Enter a start offset and a duration from 1 minute to 48 hours.'};
  const item=getPlan()?.items.find(entry=>entry.id===id),row=getGeometry()?.get(item?.target_id);
  const darkness=getCalculationState().darknessIntervals,knownSkyline=row?.opportunity?.clearance&&row.opportunity.clearance!=='unknown';
  const atmosphere=weather.mode();
  if(atmosphere&&!atmosphere.revision)return {message:'Review a fresh Weather outlook or use geometry-only planning.'};
  const review=reviewAcquisitionWindow(draft,id,a,b,{
   opportunity:row?.opportunity?scheduleIntervals(row.opportunity.intervals):null,
   visibility:row?.status==='calculated'?scheduleIntervals(row.intervals):null,
   darkness:darkness?scheduleIntervals(darkness):null,
   skyline:knownSkyline?scheduleIntervals(row.obstruction.intervals.filter(i=>i.state==='clear')):null,
   weather:atmosphere?.intervals,
  });
  function describe(issue){
   if(issue.kind==='overlap')return 'Overlaps '+issue.blocks.map(block=>name(block.entry_id)+' ('+exactRange([ms(block.start_utc),ms(block.end_utc)])+')').join(', ')+'.';
   const nearest=issue.rows.reduce((best,range)=>!best||distance(range)<distance(best)?range:best,null);
   function distance([start,end]){return Math.max(start-a,0)+Math.max(b-end,0);}
   return nearest?issueNames[issue.kind]+' permits '+exactRange(nearest)+'.':issueNames[issue.kind]+' provides no usable time this night.';
  }
  const primary=review.issues[0];
  if(review.unavailable){
   const status=getCalculationState();
   const pending=status.busy||(!status.current&&!status.error);
   const reason=pending?'Calculating observing limits…':'Observing limits unavailable. Refresh observing windows.';
   return {message:primary?describe(primary)+' '+reason:reason};
  }
  if(!primary)return {valid:true};
  const goal=visitGoalSeconds(item),proposal=review.correction;
  const missing=proposal ? goal-(item.wall_budget?visitFrameCapacity(item,proposal.duration/1000):proposal.duration/1000) : 0;
  const impact=missing>0?' Leaves '+formatDuration(missing)+' of the integration goal unallocated.':'';
  return {message:describe(primary),details:review.issues.slice(1).map(describe),proposal,impact,
   change:proposal&&(proposal.duration<b-a?'Shorten by '+formatDuration((b-a-proposal.duration)/1000)+'.':'Keep '+formatDuration((b-a)/1000)+'.'),
   noCorrection:!proposal&&(row.opportunity.intervals.length?'No free usable interval of at least one minute remains.':'No time meets darkness, elevation, directions and known skyline limits this night.'),
   unknownSkyline:!knownSkyline};
 }
 function scheduleFeedback(host,result,apply){
  host.replaceChildren();host.hidden=result.valid;
  if(result.valid)return;
  host.append(node('p',result.message));
  if(result.proposal){
   const {start,end}=result.proposal;
   const preview=node('p','Suggested '+exactRange([start,end])+'. '+result.change+result.impact+(result.unknownSkyline?' Skyline clearance unknown.':''));
   preview.dataset.smartSuggestion='';host.append(preview);
   const accept=node('button','SMART Correct');accept.type='button';accept.dataset.smartCorrect='';accept.className='primary-action';
   accept.onclick=()=>{if(accept.isConnected)apply(start,end);};host.append(accept);
  }else if(result.noCorrection)host.append(node('p',result.noCorrection));
  const detail=result.details||[];
  if(detail.length){const info=node('details');info.append(node('summary','Calculation details'),...detail.map(value=>node('p',value)));host.append(info);}
 }
 function mutate(notice,undo=null){
  markEdited();optimizationUndo=undo;attempt=null;dirty=true;message=notice;render();
 }
 function block(id){return draft?.blocks.find(b=>b.entry_id===id);}
 function rejectAllocation(reason,proposed=null){
  message=reason;attempt=proposed;
  const row=document.activeElement?.closest('.whole-entry');
  const prompt=row?.querySelector('.schedule-row-feedback')||
    [...document.querySelectorAll('.desk-dialog[open] .desk-dialog-feedback')].at(-1);
  if(prompt){prompt.hidden=false;prompt.textContent=reason;prompt.scrollIntoView({block:'nearest'});}
  const status=document.getElementById('whole-status');if(status){status.hidden=false;status.textContent=reason;}
  refreshGraph();return false;
 }
 function setBlock(id,a,b,{editor=false}={}){
  if(!getPlan()?.items.some(i=>i.id===id))return rejectAllocation('Allocation not applied: the target is no longer in the selected plan.');
  const ctx=context();if(!ctx)return rejectAllocation('Allocation not applied: select a site and resolve the observing window first.');
  if(!matches())return rejectAllocation('Context review required: existing allocations belong to the previous site, date, window or limits. Review the schedule context before applying this block.');
  if(!Number.isFinite(a)||!Number.isFinite(b))return rejectAllocation('Allocation not applied: enter valid start and end dates/times.');
  if(b-a<60000)return rejectAllocation('Allocation not applied: end must be at least one minute after start.');
  if(Math.abs(a-ms(ctx.start_utc))>2880*60000||Math.abs(b-ms(ctx.end_utc))>2880*60000)return rejectAllocation('Keep draft times within two days of this availability.');
  if(editor){
   const review=windowReview(id,a,b);
   if(!review.valid)return rejectAllocation(review.message,{start:a,end:b});
  }
  const next={entry_id:id,start_utc:utc(a),end_utc:utc(b)},existing=block(id);
  inputs.delete(id);
  if(existing)Object.assign(existing,next);else draft.blocks.push(next);
  const errors=scheduleConflicts(draft);mutate(`${name(id)} scheduled in draft: ${label(a)} → ${label(b)} (${formatDuration((b-a)/1000)}). Integration goal unchanged. ${errors.length?scheduleReview(errors):'Save schedule to keep this allocation.'}`);return true;
 }
 function shifted(start,end,delta,edge){
  const a=ms(draft.context.start_utc),z=ms(draft.context.end_utc),minimum=60000;
  if(edge==='start')return [Math.max(a,Math.min(end-minimum,start+delta)),end];
  if(edge==='end')return [start,Math.min(z,Math.max(start+minimum,end+delta))];
  if(end-start>z-a)return [start,end];const movement=Math.max(a-start,Math.min(z-end,delta));return [start+movement,end+movement];
 }
 const allocationSurface=target=>target.closest?.('[data-column-entry],[data-block]');
 function selectEntry(id, focus=false, share=true){
  if(!getPlan()?.items.some(item=>item.id===id))return;
  selectedEntry=id;host.dataset.selectedEntry=id;
  if(share){try{if(localStorage.getItem(SELECTION_KEY)!==id)localStorage.setItem(SELECTION_KEY,id);}catch{}}
  for(const card of document.querySelectorAll('[data-item-id]'))card.classList.toggle('trajectory-selected',[...card.querySelectorAll('[data-visit-id]')].some(visit=>visit.dataset.visitId===id));
  render();
  if(focus)openEditor(id);
 }
 function openEditor(id,field='inspect-entry'){
  const editor=document.getElementById('desk-schedule-editor');
  if(!editor)return;
  editor.dataset.targetEntry=id;
  for(const row of editor.querySelectorAll('[data-whole-entry]'))row.hidden=row.dataset.wholeEntry!==id;
  if(!editor.open)editor.showModal();
  editor.querySelector(`[data-${field}="${id}"]`)?.focus();
 }
 function editFields(id){selectEntry(id);openEditor(id,'block-start');}
 function gestureMessage(id){
  const b=block(id),start=ms(b.start_utc),end=ms(b.end_utc);
  const item=getPlan().items.find(i=>i.id===id),row=getGeometry()?.get(item.target_id);
  const altitude=row?.samples?.length?sampleAltitude(row.samples,(start+end)/2):null;
  return `${name(id)} · ${label(start)} → ${label(end)} · ${formatDuration((end-start)/1000)} wall time${altitude===null?'':` · midpoint ${altitude.toFixed(1)}° calculated`} · unsaved. Integration goal unchanged.`;
 }
 // Capture belongs to the stable overview, not a column replaced during live redraw.
 host.tabIndex=-1;
 // Chromium does not consistently honor touch-action on SVG child hit surfaces.
 host.addEventListener('touchstart',event=>{if(allocationSurface(event.target))event.preventDefault();},{passive:false});
 host.addEventListener('pointerdown',event=>{
  const surface=allocationSurface(event.target);if(!surface||!matches()||gesture||event.button!==0||event.isPrimary===false)return;
  const id=surface.dataset.columnEntry||surface.dataset.block,b=block(id),chart=surface.closest('svg'),lane=surface.closest('.whole-lane');if(!b)return;
  event.preventDefault();attempt=null;selectedEntry=id;host.dataset.selectedEntry=id;try{localStorage.setItem(SELECTION_KEY,id);}catch{}host.focus({preventScroll:true});host.setPointerCapture(event.pointerId);
  const width=chart?chart.getBoundingClientRect().width*(chart.viewBox.baseVal.width-80)/chart.viewBox.baseVal.width:lane.getBoundingClientRect().width;
  gesture={id:event.pointerId,entry:id,edge:event.target.closest('[data-edge]')?.dataset.edge,x:event.clientX,y:event.clientY,start:ms(b.start_utc),end:ms(b.end_utc),width,active:false,wasDirty:dirty,surface:chart?'column':'block',threshold:event.pointerType==='touch'?8:4};
 });
 host.addEventListener('pointermove',event=>{
  if(!gesture||event.pointerId!==gesture.id)return;event.preventDefault();
  const g=gesture;if(!g.active&&Math.hypot(event.clientX-g.x,event.clientY-g.y)<g.threshold)return;g.active=true;
  const snap=(event.altKey?1:5)*60000,delta=Math.round((event.clientX-g.x)/g.width*(ms(draft.context.end_utc)-ms(draft.context.start_utc))/snap)*snap;
  const [start,end]=shifted(g.start,g.end,delta,g.edge),b=block(g.entry);b.start_utc=utc(start);b.end_utc=utc(end);dirty=g.wasDirty||start!==g.start||end!==g.end;markEdited();refreshGraph();updateDraftState();
 });
 function finishGesture(type){
  const g=gesture;if(!g)return;gesture=null;
  if(type!=='pointerup'){const b=block(g.entry);if(b){b.start_utc=utc(g.start);b.end_utc=utc(g.end);}dirty=g.wasDirty;message='Gesture cancelled; original allocation restored.';}
  else if(g.active){
   inputs.delete(g.entry);
   attempt=null;
   message=gestureMessage(g.entry);
  }
  if(host.hasPointerCapture(g.id))host.releasePointerCapture(g.id);
  if(type==='pointerup'&&!g.active&&!g.edge){inspect(g.entry);return;}
  render();const selector=g.surface==='column'?`[data-column-entry="${g.entry}"]`:`[data-block="${g.entry}"]`;(host.querySelector(selector+(g.edge?` [data-edge="${g.edge}"]`:''))||host.querySelector(selector))?.focus({preventScroll:true});
 }
 for(const type of ['pointerup','pointercancel','lostpointercapture'])host.addEventListener(type,event=>{if(gesture&&event.pointerId===gesture.id)finishGesture(type);});
 host.addEventListener('click',event=>{const surface=allocationSurface(event.target);if(surface){event.preventDefault();if(event.detail===0&&!event.target.closest('[data-edge]'))inspect(surface.dataset.columnEntry||surface.dataset.block);}});
 host.addEventListener('keydown',event=>{
  if(gesture){if(event.key==='Escape'){event.preventDefault();finishGesture('pointercancel');}return;}
  const surface=allocationSurface(event.target);if(!surface)return;const id=surface.dataset.columnEntry||surface.dataset.block,edge=event.target.closest('[data-edge]')?.dataset.edge;
  if(['Enter',' '].includes(event.key)&&!edge){event.preventDefault();inspect(id);return;}
  if(!matches()||!['ArrowLeft','ArrowRight'].includes(event.key))return;event.preventDefault();const b=block(id);selectedEntry=id;
  setBlock(id,...shifted(ms(b.start_utc),ms(b.end_utc),(event.key==='ArrowRight'?1:-1)*(event.shiftKey?15:1)*60000,edge));
  const selector=surface.dataset.columnEntry?`[data-column-entry="${id}"]`:`[data-block="${id}"]`;(host.querySelector(selector+(edge?` [data-edge="${edge}"]`:''))||host.querySelector(selector))?.focus({preventScroll:true});
 });
 function reorder(id,delta){const i=order.indexOf(id),j=i+delta;if(j<0||j>=order.length)return;[order[i],order[j]]=[order[j],order[i]];if(draft?.blocks.length)draft=repackSchedule(draft,order);mutate('Order changed: staged allocations repacked from the first start, preserving block durations and integration goals. Review before saving.');}
 function inspect(id){selectEntry(id);if(!matches()){rejectAllocation(context()?'Context review required before allocating time: review the existing schedule against the current site, date, window and limits. Existing allocations have not been shifted or discarded.':'Observing context unavailable: select a site and resolve the observing window before allocating time.');host.scrollIntoView({block:'start'});host.querySelector('[data-schedule-context]')?.focus({preventScroll:true});return;}const item=getPlan().items.find(i=>i.id===id),target=getTarget(item?.target_id),allocation=block(id),originalPlan=getPlan().id;if(!target){message='Wait for target metadata.';render();return;}
  const mode={initial:allocation?[ms(allocation.start_utc),ms(allocation.end_utc)]:null,showReview:(host,a,b,apply)=>scheduleFeedback(host,windowReview(id,a,b),apply),onApply:(a,b)=>getPlan()?.id===originalPlan?setBlock(id,a,b,{editor:true}):rejectAllocation('Allocation not applied: return to the original plan; a different plan is now selected.'),error:()=>message,onReturn:()=>{host.scrollIntoView({block:'start'});(host.querySelector(view==='schedule'?`[data-column-entry="${id}"]`:`[data-curve-legend="${id}"]`)||host.querySelector(`[data-inspect-entry="${id}"]`))?.focus({preventScroll:true});}};
  openTarget(target,visitGoalSeconds(item)/60,()=>{
    const visit=getPlan()?.items.find(i=>i.id===id);
    return visit?visitGoalSeconds(visit)/60:null;
  },mode,{id,label:`Visit ${visitNames.get(id)??1}`,getTarget:()=>{
    const plan=getPlan(),visit=plan?.id===originalPlan?plan.items.find(row=>row.id===id):null;
    return visit?getTarget(visit.target_id):null;
  }});
 }
 function warnings(item,b){if(!b){const r=getGeometry()?.get(item.target_id);return r?.status==='calculated'?`Unscheduled · retained in plan. ${formatDuration(r.visibility_seconds)} calculated visibility; longest ${formatDuration(r.longest_interval_seconds)}. Visibility is not allocated time; physical clearance depends on the entered environmental measurements.`:'Unscheduled · retained in plan. Visibility uncalculated/unavailable; clearance unknown.';}const a=ms(b.start_utc),z=ms(b.end_utc),duration=(z-a)/1000,r=getGeometry()?.get(item.target_id),solar=solarForWindow();const out=[];
  if(visitGoalSeconds(item)>(item.wall_budget?visitFrameCapacity(item,duration):duration))
    out.push('Integration goal exceeds estimated capacity in this block; goal unchanged');
  if(!matches())out.push('Site/date/availability/limits changed: review context before saving');
  if(r?.status!=='calculated')out.push('Visibility uncalculated/unavailable');
  else{const usable=seconds(intervals(r.intervals),a,z);if(r.horizon_events?.some(e=>e.kind==='set'&&ms(e.utc)>a&&ms(e.utc)<z))out.push('Target sets during this block');if(r.samples?.length){let above=r.samples[0].altitude_degrees>=0,cursor=ms(r.samples[0].utc),visible=[];for(const e of r.horizon_events||[]){if(above)visible.push([cursor,ms(e.utc)]);above=e.kind==='rise';cursor=ms(e.utc);}if(above)visible.push([cursor,ms(r.samples.at(-1).utc)]);const geometric=seconds(visible,a,z);if(geometric<duration-.5)out.push(geometric<.5?'Below geometric horizon during block':'Part of block is below geometric horizon');}if(usable<duration-.5)out.push(r.horizon_state==='below_throughout'?'Below geometric horizon during availability':'Part below minimum altitude / outside selected directions, possibly below horizon or setting');out.push(`${formatDuration(usable)} calculated visibility in block`);
   const surveyed=r.opportunity?.clearance==='survey';
   if(r.obstruction?.profile_state==='measured'||surveyed){
    const clear=seconds(intervals(r.obstruction.intervals.filter(i=>i.state==='clear')),a,z);
    if(surveyed)out.push(clear<duration-.5?'Angular survey: part blocked, uncertain or unmeasured':'Clear within entered angular survey limits');
    else out.push(clear<duration-.5?'Entered skyline: part blocked, uncertain or unmeasured':'Above entered skyline within calculation limits');
   }else out.push('Physical obstruction clearance unknown');}
  if(solar?.status==='calculated'){const dark=seconds(intervals(solar.thresholds.astronomical.below_intervals),a,z);if(dark<duration-.5)out.push('Extends into twilight/daylight');}else out.push('Darkness unavailable or not fully covered by the calculated noon-to-noon range');
  out.push(weather.statusAt((a+z)/2));
  return out.join(' · ')+'. Moon limits and overhead are not included.';
 }
 let styleFor=planTargetStyles([]);
 function targetStyle(id){return styleFor(getPlan().items.find(item=>item.id===id)?.target_id||id);}
 function conflictRanges(){return scheduleConflicts(draft).filter(e=>e.kind==='overlap').map(e=>{const [a,b]=e.entries.map(block);return {a:Math.max(ms(a.start_utc),ms(b.start_utc)),b:Math.min(ms(a.end_utc),ms(b.end_utc)),entries:e.entries};});}
 function combinedChart(a,z,solar,button,preview=null){
  const editable=!preview, prefix=editable?'whole':'smart-preview';
  const schedule=()=>preview||draft;
  const allocationFor=id=>schedule().blocks.find(b=>b.entry_id===id);
  const bound=()=>!!preview||matches();
  const legend=node('div',undefined,'whole-curve-legend');legend.setAttribute('aria-label','Trajectory and allocation controls');
  const plot=trajectoryPlot({start:a,end:z,timezone:zones.axis,solar,minimum:getConstraints().minimum_altitude,title:'Calculated altitude and proposed acquisition windows',fullRange});
  const {svg,x}=plot;svg.classList.add('whole-altitude-chart');svg.setAttribute('tabindex',0);svg.setAttribute('role','group');
  const windows=shape('g',{'aria-hidden':'true'});svg.append(windows);
  const defs=shape('defs'),conflicts=shape('g',{'aria-label':'Scheduled-time conflicts'}),curves=plot.layer(),highlights=plot.layer();svg.append(defs,conflicts,curves,highlights);
  const refs=new Map(),quickLabels=[],geometry=getGeometry(),readout=node('div',undefined,'whole-chart-readout');readout.id=prefix+'-chart-details';svg.setAttribute('aria-describedby',readout.id);
  const crosshair=shape('line',{y1:28,y2:240,class:'whole-crosshair',visibility:'hidden'});svg.append(crosshair);
  for(const group of renderObjectives){
   const ids=group.visits.map(visit=>visit.id),item=group.visits[0];
   const pick=()=>ids.includes(selectedEntry)?selectedEntry:item.id;
   const id=item.id,r=geometry?.get(item.target_id),style=targetStyle(id),allocation=ids.some(allocationFor);
   const target=getTarget(item.target_id);
   const captionName=target?.mosaic_root?'Panel '+target.panel_number+' · '+target.mosaic_name:target?.name;
   const key=editable?button(captionName||name(id),()=>inspect(pick())):node('span',captionName||item.target_id);
   if(target?.mosaic_root)key.title=target.name;
   key.className='whole-curve-key';
   key.style.setProperty('--target-color',style.color);
   const swatch=shape('svg',{viewBox:'0 0 32 10','aria-hidden':'true'});
   swatch.append(shape('line',{x1:1,x2:31,y1:5,y2:5,stroke:style.color,'stroke-width':3,'stroke-dasharray':style.dash}));
   key.prepend(swatch);
   if(editable){
    const groupControls=node('div',undefined,'whole-objective-controls');
    groupControls.style.setProperty('--target-color',style.color);
    key.dataset.curveLegend=pick();
    key.dataset.scheduleFocus='curve-'+id;
    const action=()=>bound()&&allocationFor(pick())?'Edit window':'Allocate';
    const caption=node('small',action(),'whole-curve-action');
    key.append(caption);
    const updateKey=()=>{
     const selected=ids.includes(selectedEntry);
     key.dataset.selected=String(selected);
     key.dataset.scheduled=String(bound()&&!!allocationFor(pick()));
     key.setAttribute('aria-label',action()+' for '+name(pick()));
     caption.textContent=action();
    };
    updateKey();
    quickLabels.push(updateKey);
    groupControls.append(key);
    if(ids.length>1){
     const visits=node('select');
     visits.setAttribute('aria-label','Choose acquisition visit for '+targetLabel(target));
     visits.dataset.scheduleFocus='curve-visits-'+id;
     for(const visitId of ids){
      const option=node('option','Visit '+visitNames.get(visitId));
      option.value=visitId;
      visits.append(option);
     }
     visits.value=pick();
     visits.onchange=()=>selectEntry(visits.value);
     groupControls.append(visits);
    }
    legend.append(groupControls);
   }else legend.append(key);
   if(r?.status!=='calculated'||!r.samples?.length){key.append(node('small',r?' · '+r.status.replaceAll('_',' '):' · calculating'));continue;}
   const curve=plot.curve(r,item.target_id,{stroke:style.color,'stroke-dasharray':style.dash,tabindex:editable?0:-1,role:editable?'button':'img','data-curve-entry':id,'aria-label':name(id)+' altitude curve'+(editable?'; Enter opens individual editor':'')});
   const points=curve.getAttribute('points');
   if(r.samples.every(sample=>sample.altitude_degrees<0))key.append(node('small',' · Below horizon'));
   curves.append(obstructionSegments(plot,r,a,z));
   if(ids.includes(selectedEntry))curve.classList.add('trajectory-focus');const title=shape('title');title.textContent=(getTarget(item.target_id)?.name||item.target_id)+' · calculated composition centre';curve.append(title);curves.append(curve);if(editable){curve.addEventListener('click',()=>inspect(pick()));curve.addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();inspect(pick());}});}
   for(const visitId of ids){
    const clip=shape('clipPath',{id:prefix+'-allocation-'+visitId}),rect=shape('rect',{y:28,height:212});clip.append(rect);defs.append(clip);
    const active=shape('polyline',{points,fill:'none',stroke:style.color,'clip-path':`url(#${prefix}-allocation-${visitId})`,class:'whole-allocated-curve','data-allocated-curve':visitId});highlights.append(active);
    rect.setAttribute('width',0);
    if(!refs.has(id))refs.set(id,{curve,blocks:new Map()});
    refs.get(id).blocks.set(visitId,{rect,active});
   }
  }
  function describe(instant){const valid=[...refs.keys()].map(id=>{const r=geometry.get(getPlan().items.find(i=>i.id===id).target_id),sample=r.samples.reduce((best,s)=>Math.abs(ms(s.utc)-instant)<Math.abs(ms(best.utc)-instant)?s:best);return {id,sample};}).sort((a,b)=>b.sample.altitude_degrees-a.sample.altitude_degrees);
   if(!valid.length){readout.textContent='Altitude curves appear after site/time calculation. No telescope time is allocated automatically.';return;}
   const time=ms(valid[0].sample.utc);if(editable)cursorTime=time;crosshair.setAttribute('x1',x(time));crosshair.setAttribute('x2',x(time));crosshair.setAttribute('visibility','visible');readout.replaceChildren(node('strong',`${label(time)} · calculated sample`));
   const values=node('span',valid.map(({id,sample})=>`${targetLabel(getTarget(getPlan().items.find(item=>item.id===id)?.target_id))}: ${sample.altitude_degrees.toFixed(1)}°`).join(' · '));readout.append(values);
   readout.append(node('span',weather.statusAt(time)));
   const occupied=bound()?schedule().blocks.filter(b=>ms(b.start_utc)<=time&&ms(b.end_utc)>time):[];readout.append(node('span',!bound()?'Schedule context needs review':occupied.length>1?'Scheduled conflict: '+occupied.map(b=>name(b.entry_id)).join(' + '):occupied.length?'Telescope assigned to '+name(occupied[0].entry_id):'Telescope idle · no time assigned at this instant'));
  }
  svg.addEventListener('pointermove',event=>{const r=svg.getBoundingClientRect();describe(a+Math.max(0,Math.min(1,((event.clientX-r.left)/r.width*900-58)/820))*(z-a));});
  svg.addEventListener('pointerdown',event=>{const r=svg.getBoundingClientRect();describe(a+Math.max(0,Math.min(1,((event.clientX-r.left)/r.width*900-58)/820))*(z-a));});
  svg.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight'].includes(event.key))return;event.preventDefault();const first=refs.keys().next().value;if(!first)return;const samples=geometry.get(getPlan().items.find(i=>i.id===first).target_id).samples;let index=samples.reduce((best,s,i)=>Math.abs(ms(s.utc)-(cursorTime??a))<Math.abs(ms(samples[best].utc)-(cursorTime??a))?i:best,0);index=Math.max(0,Math.min(samples.length-1,index+(event.key==='ArrowRight'?1:-1)*(event.shiftKey?3:1)));describe(ms(samples[index].utc));});
  const sync=()=>{windows.replaceChildren();if(editable&&attempt){
   const lo=Math.max(a,attempt.start),hi=Math.min(z,attempt.end);
   if(hi>lo){const rejected=shape('rect',{x:x(lo),y:28,width:x(hi)-x(lo),height:212,class:'whole-conflict-band','data-rejected-window':''});const title=shape('title');title.textContent=message;rejected.append(title);windows.append(rejected);}
  }if(bound())for(const b of schedule().blocks){const lo=Math.max(a,ms(b.start_utc)),hi=Math.min(z,ms(b.end_utc));if(hi<=lo)continue;const color=targetStyle(b.entry_id).color;windows.append(shape('rect',{x:x(lo),y:28,width:x(hi)-x(lo),height:212,fill:color,opacity:.13}),...([lo,hi].map(t=>shape('line',{x1:x(t),x2:x(t),y1:28,y2:240,stroke:color,opacity:.7}))));}conflicts.replaceChildren();if(editable&&matches())for(const interval of conflictRanges()){const start=Math.max(a,interval.a),end=Math.min(z,interval.b);if(end<=start)continue;const rect=shape('rect',{x:x(start),y:28,width:x(end)-x(start),height:212,class:'whole-conflict-band','data-conflict-start':utc(interval.a),'data-conflict-end':utc(interval.b)});const title=shape('title');title.textContent=`Scheduled conflict ${label(interval.a)} → ${label(interval.b)}: ${interval.entries.map(name).join(' / ')}`;rect.append(title);conflicts.append(rect);}
   for(const ref of refs.values()){
    let scheduled=false;
    for(const [id,{rect,active}] of ref.blocks){
     const b=bound()?allocationFor(id):null;
     active.setAttribute('visibility',b?'visible':'hidden');
     if(b){
      scheduled=true;
      const start=Math.max(a,ms(b.start_utc)),end=Math.min(z,ms(b.end_utc));
      rect.setAttribute('x',x(start));rect.setAttribute('width',Math.max(0,x(end)-x(start)));
     }
    }
    ref.curve.classList.toggle('is-scheduled',scheduled);
   }
   quickLabels.forEach(update=>update());
   describe(cursorTime!==null&&cursorTime>=a&&cursorTime<=z?cursorTime:a);
  };sync();return {legend,svg,readout,sync};
 }
 // Reuse the trajectory plot and lane scale without binding editing gestures.
 function optimizationVisual(before,after){
  const [a,z]=[ms(after.context.start_utc),ms(after.context.end_utc)];
  const chart=combinedChart(a,z,solarForWindow(),null,after);
  const visual=node('section',undefined,'smart-visual');
  const strip=node('div',undefined,'smart-visual-rail whole-scroll');
  strip.tabIndex=0;
  strip.setAttribute('role','region');
  strip.setAttribute('aria-label','Optimization trajectory and acquisition timeline');
  chart.svg.setAttribute('aria-label','Celestial Trajectory with proposed acquisition windows');
  const canvas=node('div',undefined,'whole-canvas');
  const lanes=node('div',undefined,'whole-schedule-rows smart-lanes');
  const left=58/900*100,right=22/900*100;
  lanes.style.marginLeft=left+'%';lanes.style.marginRight=right+'%';
  const indexed=schedule=>new Map(schedule.blocks.map(b=>[b.entry_id,b]));
  const old=indexed(before),next=indexed(after);
  for(const id of order){
   const lane=node('div',undefined,'whole-lane smart-lane');
   lane.style.setProperty('--target-color',targetStyle(id).color);
   const legend=node('span',getTarget(getPlan().items.find(i=>i.id===id).target_id)?.identifiers?.[0]||name(id),'desk-lane-label');
   legend.title=name(id);
   lane.append(legend);
   const pretty=b=>b?exactRange([ms(b.start_utc),ms(b.end_utc)]):'Unscheduled';
   lane.setAttribute('role','img');
   lane.setAttribute('aria-label',name(id)+'. Draft: '+pretty(old.get(id))+'. Proposed: '+pretty(next.get(id)));
   for(const [index,b] of [old.get(id),next.get(id)].entries()){
    if(!b)continue;
    const start=Math.max(a,ms(b.start_utc)),end=Math.min(z,ms(b.end_utc));
    if(end<=start)continue;
    const bar=node('span',undefined,index?'smart-lane-next':'smart-lane-prior');
    bar.style.left=((start-a)/(z-a)*100)+'%';
    bar.style.width=((end-start)/(z-a)*100)+'%';
    bar.title=(index?'Proposed: ':'Current draft: ')+pretty(b);
    lane.append(bar);
   }
   lanes.append(lane);
  }
  canvas.append(chart.svg,lanes);
  strip.append(canvas);
  visual.append(node('h3','Celestial Trajectory'),node('p','Outlined blocks show the current draft. Solid blocks and shaded chart windows show the proposal.','small muted'),strip,chart.readout);
  return visual;
 }
 // The itinerary is a projection of the same draft blocks and backend samples.
 function itineraryChart(a,z,solar,button){
  const blocks=matches()?[...draft.blocks].sort((a,b)=>ms(a.start_utc)-ms(b.start_utc)):[];
  const width=Math.max(900,Math.min(2400,blocks.length*120))*zoom,plotWidth=width-80,x=t=>altitudeX(t,a,z,plotWidth),altitudeY=altitudeProjector(fullRange);
  const legend=node('div',undefined,'whole-itinerary-key'),readout=node('div','Drag a column to move; drag edge grips to resize. Click for individual details. Point or focus for exact times.','whole-chart-readout');readout.id='whole-chart-details';
  const ends=[],lanes=new Map();for(const b of blocks){let lane=ends.findIndex(end=>end<=ms(b.start_utc));if(lane<0)lane=ends.length;ends[lane]=ms(b.end_utc);lanes.set(b.entry_id,lane);}
  const height=330+Math.max(0,ends.length-1)*58,svg=shape('svg',{viewBox:`0 0 ${width} ${height}`,class:'whole-itinerary-chart',role:'group','aria-label':'Night Schedule: chronological target columns on shared time and altitude axes','aria-describedby':readout.id});
  svg.append(shape('rect',{x:58,y:28,width:plotWidth,height:212,class:solar?'nt-day':'whole-unknown-plot'}));
  for(const {a:start,b:end,cls}of altitudeSolarBands(solar,a,z))svg.append(shape('rect',{x:x(start),y:28,width:x(end)-x(start),height:212,class:cls}));
  for(const altitude of altitudeTicks(fullRange)){svg.append(shape('line',{x1:58,x2:width-22,y1:altitudeY(altitude),y2:altitudeY(altitude),class:altitude===0?'nt-horizon':'nt-grid'}));const text=shape('text',{x:48,y:altitudeY(altitude)+4,'text-anchor':'end'});text.textContent=altitude+'°';svg.append(text);}
  svg.append(shape('line',{x1:58,x2:width-22,y1:altitudeY(getConstraints().minimum_altitude),y2:altitudeY(getConstraints().minimum_altitude),class:'nt-limit'}));
  const short=t=>siteClock(zones.axis, {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t));
  const ticks=Math.max(6,Math.floor(plotWidth/140));for(let i=0;i<=ticks;i++){const t=a+(z-a)*i/ticks;svg.append(shape('line',{x1:x(t),x2:x(t),y1:28,y2:240,class:'nt-grid'}));const text=shape('text',{x:x(t),y:18,'text-anchor':i===0?'start':i===ticks?'end':'middle'});text.textContent=siteClock(zones.axis, {day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t));svg.append(text);}
  const defs=shape('defs'),columns=shape('g'),curves=shape('g'),conflicts=shape('g');svg.append(defs,columns,curves,conflicts);const refs=new Map(),geometry=getGeometry();
  for(const [index,b]of blocks.entries()){
   const id=b.entry_id,start=Math.max(a,ms(b.start_utc)),end=Math.min(z,ms(b.end_utc));if(end<=start)continue;
   const style=targetStyle(id),item=getPlan().items.find(i=>i.id===id),r=geometry?.get(item.target_id),col=shape('g',{class:'whole-target-column',tabindex:0,role:'group','data-column-entry':id,'data-column-start':b.start_utc,'data-column-end':b.end_utc,'aria-label':`${index+1}. ${name(id)}; ${label(ms(b.start_utc))} to ${label(ms(b.end_utc))}; ${formatDuration((ms(b.end_utc)-ms(b.start_utc))/1000)}. Open individual timeline.`});col.style.setProperty('--target-color',style.color);
   const title=shape('title');title.textContent=col.getAttribute('aria-label');col.append(title,shape('rect',{x:x(start),y:28,width:x(end)-x(start),height:212,rx:5,class:'whole-column-surface'}));
   const footer=250+lanes.get(id)*58;col.append(shape('rect',{x:x(start),y:footer,width:x(end)-x(start),height:52,rx:4,class:'whole-column-label-surface'}));
   const labelClip=shape('clipPath',{id:'whole-label-'+id});labelClip.append(shape('rect',{x:x(start)+5,y:footer,width:Math.max(0,x(end)-x(start)-10),height:52}));defs.append(labelClip);
   const textGroup=shape('g',{'clip-path':`url(#whole-label-${id})`});const available=Math.max(0,Math.floor((x(end)-x(start)-12)/7)),full=name(id),compact=getTarget(item.target_id)?.identifiers?.[0]||full;
   for(const [offset,value]of [[15,available>=full.length?full:available>=(getTarget(item.target_id)?.name||full).length?(getTarget(item.target_id)?.name||full):available>=compact.length?compact:String(index+1)],[31,short(ms(b.start_utc))+'–'+short(ms(b.end_utc))],[46,formatDuration((ms(b.end_utc)-ms(b.start_utc))/1000)]]){const text=shape('text',{x:x(start)+6,y:footer+offset});text.textContent=value;textGroup.append(text);}col.append(textGroup);columns.append(col);
   const clip=shape('clipPath',{id:'whole-itinerary-'+id});clip.append(shape('rect',{x:x(start),y:28,width:x(end)-x(start),height:212}));defs.append(clip);
   if(r?.status==='calculated'&&r.samples?.length){const curve=shape('polyline',{points:r.samples.map(sample=>[x(ms(sample.utc)),altitudeY(sample.altitude_degrees)].join(',')).join(' '),fill:'none',stroke:style.color,'clip-path':`url(#whole-itinerary-${id})`,class:'whole-itinerary-segment','data-segment-entry':id});curves.append(curve);}else{const text=shape('text',{x:x(start)+6,y:110,'clip-path':`url(#whole-itinerary-${id})`});text.textContent='Altitude unavailable';col.append(text);}
   const describe=instant=>{readout.replaceChildren(node('strong',name(id)),node('span',`${label(ms(b.start_utc))} → ${label(ms(b.end_utc))} · ${formatDuration((ms(b.end_utc)-ms(b.start_utc))/1000)} allocated wall time`));if(r?.status==='calculated'&&r.samples?.length){const sample=r.samples.reduce((best,s)=>Math.abs(ms(s.utc)-instant)<Math.abs(ms(best.utc)-instant)?s:best);readout.append(node('span',`${label(ms(sample.utc))} · ${sample.altitude_degrees.toFixed(1)}° altitude · calculated sample, not measured pointing`));}else readout.append(node('span','Altitude unavailable; allocation is retained.'));};
   col.addEventListener('focus',()=>{selectedEntry=id;host.querySelectorAll('.whole-target-column').forEach(n=>n.classList.toggle('selected',n.dataset.columnEntry===id));describe((start+end)/2);});col.addEventListener('pointermove',event=>{const bounds=svg.getBoundingClientRect();describe(Math.max(start,Math.min(end,a+((event.clientX-bounds.left)/bounds.width*width-58)/plotWidth*(z-a))));});
   col.classList.toggle('selected',selectedEntry===id);col.classList.toggle('held',gesture?.entry===id&&gesture.active);
   col.setAttribute('aria-label',col.getAttribute('aria-label')+' Drag to move; arrows move one minute, Shift fifteen. Focus an edge to resize.');title.textContent=col.getAttribute('aria-label');
   if(x(end)-x(start)>=60)for(const edge of ['start','end']){const hitWidth=Math.min(44,(x(end)-x(start))/2),left=edge==='start'?x(start):x(end)-hitWidth,handle=shape('g',{class:'whole-column-edge',tabindex:0,role:'slider','aria-orientation':'horizontal','aria-valuemin':edge==='start'?0:(ms(b.start_utc)-a)/60000+1,'aria-valuemax':edge==='start'?(ms(b.end_utc)-a)/60000-1:(z-a)/60000,'aria-valuenow':(ms(edge==='start'?b.start_utc:b.end_utc)-a)/60000,'aria-valuetext':label(ms(edge==='start'?b.start_utc:b.end_utc)),'data-edge':edge,'aria-label':`Resize ${edge} of ${name(id)}; left/right one minute, Shift fifteen`});handle.append(shape('rect',{x:left,y:100,width:hitWidth,height:64,fill:'transparent'}),shape('line',{x1:edge==='start'?x(start)+5:x(end)-5,x2:edge==='start'?x(start)+5:x(end)-5,y1:116,y2:148}));col.append(handle);}
   const grip=shape('text',{x:(x(start)+x(end))/2,y:232,'text-anchor':'middle',class:'whole-column-grip'});grip.textContent='↔';col.append(grip);
   const key=button(`${index+1}. ${name(id)} · ${short(ms(b.start_utc))}–${short(ms(b.end_utc))} · ${formatDuration((ms(b.end_utc)-ms(b.start_utc))/1000)}`,()=>inspect(id));key.className='whole-itinerary-entry';key.style.setProperty('--target-color',style.color);const entry=node('div',undefined,'whole-itinerary-item');entry.append(key,button('Adjust times',()=>editFields(id)));legend.append(entry);refs.set(id,col);
  }
  const gaps=shape('g',{'aria-label':'Idle telescope time'});svg.insertBefore(gaps,columns);if(matches())for(const [start,end]of scheduleGaps(draft)){const gap=shape('rect',{x:x(start),y:28,width:x(end)-x(start),height:212,class:'whole-idle-gap','data-idle-start':utc(start),'data-idle-end':utc(end)});const title=shape('title');title.textContent=`Idle ${label(start)} → ${label(end)} · ${formatDuration((end-start)/1000)}`;gap.append(title);gaps.append(gap);if(x(end)-x(start)>45){const text=shape('text',{x:(x(start)+x(end))/2,y:224,'text-anchor':'middle',class:'whole-idle-label'});text.setAttribute('y',208);text.textContent='Idle';const duration=shape('tspan',{x:(x(start)+x(end))/2,dy:18});duration.textContent=formatDuration((end-start)/1000);text.append(duration);gaps.append(text);}}
  const issues=node('div',undefined,'whole-itinerary-conflicts');for(const interval of matches()?conflictRanges():[]){const lo=Math.max(a,interval.a),hi=Math.min(z,interval.b);if(hi<=lo)continue;conflicts.append(shape('rect',{x:x(lo),y:28,width:x(hi)-x(lo),height:212,class:'whole-conflict-band','data-conflict-start':utc(interval.a),'data-conflict-end':utc(interval.b)}));const row=node('div');row.append(node('strong',`Time conflict · ${label(interval.a)} → ${label(interval.b)} · ${formatDuration((interval.b-interval.a)/1000)} overlap`));for(const id of interval.entries){refs.get(id)?.classList.add('conflict');row.append(button(name(id),()=>inspect(id)));}issues.append(row);}legend.append(issues);
  // Preserve direct block dragging below; rebuild this projection from the draft only.
  const sync=()=>{};return {legend,svg,readout,sync,width};
 }
 function allocationIssues(){
  return (draft?.blocks||[]).flatMap(b=>{
   const start=ms(b.start_utc),end=ms(b.end_utc);
   const review=windowReview(b.entry_id,start,end);
   if(!review.valid)return [name(b.entry_id)+': '+review.message];
   return [];
  });
 }
 let persisting=false,draftVersion=0;
 function updateDraftState(){
  document.dispatchEvent(new CustomEvent('asterielle:schedule-draft',{detail:dirty}));
 }
 function discardDraft(){
  if(gesture)finishGesture('pointercancel');
  markEdited();inputs.clear();dirty=false;planId=null;key='';sync();updateDraftState();
 }
 async function persistDraft(){
  if(gesture)finishGesture('pointercancel');
  if(!dirty)return {ok:true};
  if(persisting)return {ok:false,message:'A schedule save is already in progress.'};
  const invalid=!draft||!matches()?'Review the observing site and window before saving.':
    scheduleConflicts(draft).length?'Resolve overlapping windows before saving.':allocationIssues()[0];
  if(invalid)return {ok:false,message:invalid,review:true};
  const chronological=[...order].sort((a,b)=>{
   const x=block(a),y=block(b);
   return x&&y?ms(x.start_utc)-ms(y.start_utc):x?-1:y?1:0;
  });
  const version=draftVersion;
  const undo=optimizationUndo, expectedPlan=planId;
  persisting=true;
  try {
   if(!await saveSchedule(structuredClone(draft),chronological,expectedPlan,()=>{
    if(version!==draftVersion||!matches()||allocationIssues().length)
     throw Error('The draft or observing limits changed while saving. Review it and save again.');
    if(undo)undo.edit.validateForSave(optimizationSnapshot({saving:true}));
   },verifyPlanning))return {ok:false,message:'The schedule could not be saved. '+(document.getElementById('planner-status')?.firstChild?.textContent||'Review the current plan and try again.')};
  } finally {persisting=false;}
  if(draftVersion!==version)return {ok:false,message:'The earlier schedule saved. Review the newer edits before leaving.'};
  optimizationUndo=null;dirty=false;key='';message='Schedule saved locally.';sync();updateDraftState();
  return {ok:true};
 }
 function allocationHeadline(errors=scheduleConflicts(draft)){
  const unscheduled=getPlan().items.length-draft.blocks.length;
  return errors.length?'Resolve conflicting allocations before saving':!matches()?'Saved allocations need context review before they can be plotted':!draft.blocks.length?'All visits are unscheduled. Allocate a window or try SMART Optimize.':unscheduled?`${unscheduled} ${unscheduled===1?"visit needs":"visits need"} observing time`:'All visits have assigned time';
 }
 function scheduleReview(errors){
  if(errors.length)return 'Time conflict: '+errors.map(e=>{if(e.kind!=='overlap')return name(e.entries[0])+' is outside plan availability';const [a,b]=e.entries.map(block);return `${e.entries.map(name).join(' / ')} · ${allocationLabel(Math.max(ms(a.start_utc),ms(b.start_utc)))} → ${allocationLabel(Math.min(ms(a.end_utc),ms(b.end_utc)))} · ${formatDuration((Math.min(ms(a.end_utc),ms(b.end_utc))-Math.max(ms(a.start_utc),ms(b.start_utc)))/1000)} overlap`;}).join('; ')+'. Adjust or unassign a block; saving is blocked.';
  if(!matches())return `Site, date or limits changed. Existing allocations use ${zones.allocation}. Review the schedule context before saving.`;
  const count=draft.blocks.length,total=getPlan().items.length;
  if(!count)return `No telescope time assigned yet · ${total} visits unscheduled. Select a visit to allocate time, or compare altitudes first.`;
  return `${count} of ${total} visits scheduled${count<total?` · ${total-count} still need time`:''} · unfilled time is idle. This is a proposed plan, not execution.`;
 }
 function paintConditions(ctx,plan,calculation){
  const container=document.getElementById('desk-conditions');
  if(!container)return;
  container.replaceChildren();
  const geometry=getGeometry();
  const rows=renderObjectives.map(group=>geometry?.get(group.id)).filter(Boolean);
  const panel=(title,glyph)=>{
   const section=node('section',undefined,'panel desk-readout'),heading=node('h2',title);
   const icon=node('span',glyph,'desk-tool-glyph');icon.setAttribute('aria-hidden','true');heading.prepend(icon);section.append(heading);container.append(section);
   return section;
  };
  const facts=(section,entries)=>{
   const list=node('dl');
   for(const [label,value]of entries)list.append(node('dt',label),node('dd',value));
   section.append(list);
  };
  const site=getSite();
  const clearance=rows.map(row=>row.opportunity?.clearance);
  const survey=rows.find(row=>row.opportunity?.clearance==='survey')?.obstruction;
  const skyline=survey?(survey.profile_state==='measured'?
   (survey.survey_provenance==='controlled_fixture'?'Controlled survey · Holodeck':'Angular survey'):
   'Survey · '+survey.profile_state.replaceAll('_',' ')):clearance.includes('unknown')?'Unmeasured or incomplete':clearance.includes('simulated')?'Modelled · Holodeck':clearance.includes('measured')?'Measured':'Unavailable';
  const sitePanel=panel('Site & horizon','⌖');
  sitePanel.append(node('strong',site?.name||'No planning site'));
  facts(sitePanel,[['Time zone',site?.timezone||'Unknown'],['Minimum altitude',ctx?`${ctx.minimum_altitude}°`:'Unknown'],['Environmental visibility',skyline]]);
  if(site?.simulation_site)sitePanel.append(node('small','Simulated site · no live conditions','muted'));
  const sky=panel('Moon & sky','◐');
  const row=geometry?.get(plan.items.find(item=>item.id===(selectedEntry||order[0]))?.target_id);
  const moon=row?.samples?.find(sample=>Number.isFinite(sample.moon_illumination_fraction));
  const separation=row?.samples?.map(sample=>sample.moon_separation_degrees).filter(Number.isFinite)||[];
  if(moon&&Number.isFinite(moon.moon_altitude_degrees)&&separation.length){
   const lit=Math.round(moon.moon_illumination_fraction*100);
   const meter=node('meter');meter.min=0;meter.max=100;meter.value=lit;meter.setAttribute('aria-label','Calculated lunar illumination at window start');
   const phase=node('div',undefined,'desk-lunar');phase.append(node('strong',lit+'%'),meter);sky.append(phase);
   facts(sky,[['Illumination sample',label(ms(moon.utc))],['Moon altitude',moon.moon_altitude_degrees.toFixed(1)+'°'],['Closest sampled separation',Math.min(...separation).toFixed(1)+'°']]);
   sky.append(node('small',name(selectedEntry||order[0]),'muted'));
  }else sky.append(node('p','Lunar samples unavailable','small muted'));
  const check=panel('Plan check','✓');
  const readiness=node('strong',calculation.current?'Checking allocations…':'Awaiting visibility calculation');
  readiness.id='desk-readiness';readiness.setAttribute('role','status');
  const actions=node('div',undefined,'smart-check-actions');
  const launch=node('button','SMART Optimize','primary-action');
  launch.type='button';launch.dataset.smartOptimize='';
  launch.setAttribute('aria-haspopup','dialog');
  launch.disabled=!plan.items.length||!draft||!matches()||!calculation.current||getPlanWriteState().externalPending;
  launch.onclick=()=>{if(!gesture&&!persisting)smart.open();};
  actions.append(launch);
  if(optimizationUndo){
   const undo=node('button','Undo Optimization');
   undo.type='button';undo.dataset.smartUndo='';undo.onclick=undoOptimization;
   actions.append(undo);
  }
  check.append(readiness,actions,node('small',weather.summary(),'muted'));
 }
 function render(){
  smart.invalidate();
  const plan=getPlan();host.hidden=!plan;if(!plan)return;renderObjectives=observingObjectives(plan);
  visitNames=new Map(renderObjectives.flatMap(group=>group.visits.length>1?group.visits.map((item,index)=>[item.id,index+1]):[]));
  styleFor=planTargetStyles(renderObjectives.map(group=>group.id));refreshGraph=()=>{};const focused=document.activeElement?.dataset?.scheduleFocus,focusEntry=document.activeElement?.closest('.whole-entry')?.dataset.wholeEntry;
  const metrics=document.getElementById('desk-metrics'), actionsDock=document.getElementById('desk-schedule-actions');
  const editor=document.getElementById('desk-schedule-editor'), editorBody=editor?.querySelector('.desk-schedule-content');
  const legendScroll=host.querySelector('.whole-curve-legend')?.scrollLeft??0;
  host.replaceChildren();const feedback=editor?.querySelector('.desk-dialog-feedback');if(feedback)feedback.hidden=true;metrics?.replaceChildren();actionsDock?.replaceChildren();editorBody?.replaceChildren();
  const heading=node('div',undefined,'panel-heading'),title=node('div');title.append(node('h2','Celestial Trajectory'));heading.append(title);host.append(heading);
  const info=document.getElementById('desk-plan-identity')||node('p',undefined,'small muted');if(!info.isConnected)title.append(info);
  const summary=node('div',undefined,'whole-summary'),status=node('p',message,'small');
  status.id='whole-status';status.setAttribute('role','status');status.hidden=!message||message.startsWith('Saved proposed schedule')||message.startsWith('Proposed schedule saved');
  (metrics||host).append(summary);
  const gestureFeedback=node('p','', 'whole-gesture-feedback small');
  gestureFeedback.setAttribute('role','status');
  const mobileTarget=node('p',undefined,'desk-mobile-target');host.append(mobileTarget);
  const calculation=getCalculationState();
  if(calculation.error||(!calculation.current&&plan.items.length)){
   const feedback=node('p',calculation.error?`Observing windows unavailable: ${calculation.error}`:calculation.busy?'Calculating observing windows…':'Resolving observing window…','whole-calculation small');feedback.setAttribute('role','status');host.append(feedback);
  }
  const ctx=context(),bound=!!draft,errors=bound?scheduleConflicts(draft):[],conflicted=new Set(errors.flatMap(e=>e.entries));
  zones=scheduleZones(ctx,draft?.context);
  const totalGoals=plan.items.reduce((n,i)=>n+visitGoalSeconds(i),0);
  const allocatedGoals=bound?plan.items.filter(i=>block(i.id)).reduce((n,i)=>n+visitGoalSeconds(i),0):0;
  const occupied=bound?((ms(draft.context.end_utc)-ms(draft.context.start_utc))-scheduleGaps(draft).reduce((n,[a,b])=>n+b-a,0))/60000:0;
  const count=matches()?draft?.blocks.length||0:0;
  const stats=[
   ['◷','Observing window',ctx?formatDuration((ms(ctx.end_utc)-ms(ctx.start_utc))/1000):'Unresolved'],
   ['≋','Integration goals',formatDuration(totalGoals)],
   ['⌖','Allocated time',matches()?formatDuration(occupied*60):'Needs review'],
   ['◐','Astronomical darkness',calculation.darkness==null?'Unknown':formatDuration(calculation.darkness)],
   ['▤','Scheduled visits',`${count} / ${plan.items.length}`],
  ];
  for(const [glyph,label,value]of stats){
   const stat=node('span'),icon=node('i',glyph,'desk-metric-glyph'),reading=node('span');
   icon.setAttribute('aria-hidden','true');reading.append(node('small',label),node('strong',value));stat.append(icon,reading);summary.append(stat);
  }
  info.textContent=`${plan.name} · ${getSite()?.name||'No planning site'} · ${ctx?label(ms(ctx.start_utc))+' → '+label(ms(ctx.end_utc)):'Window unresolved'}`;
  summary.title=`Allocated targets carry ${formatDuration(allocatedGoals)} integration goals. Allocated time is planned telescope occupancy.`;
  const review=node('p',scheduleReview(errors),'whole-review small');if(bound&&totalGoals*1000>ms(draft.context.end_utc)-ms(draft.context.start_utc))review.textContent+=' Total integration goals exceed availability; no goal was shortened.';review.classList.toggle('warning',errors.length>0);review.hidden=!!draft?.blocks.length&&!errors.length;host.append(review);
  const actions=node('div',undefined,'button-row whole-actions');
  const toolbar=node('div',undefined,'whole-toolbar');heading.append(toolbar);
  const button=(text,action,disabled=false)=>{const b=node('button',text);b.type='button';b.disabled=disabled;b.onclick=action;return b;};
  const views=node('div',undefined,'whole-view-switch');views.setAttribute('role','group');views.setAttribute('aria-label','Whole-night view');
  for(const [value,text]of [['compare','Trajectories & timeline'],['schedule','Allocated sky']]){const choice=button(text,()=>{view=value;render();host.querySelector(`[data-night-view="${value}"]`)?.focus({preventScroll:true});});choice.dataset.nightView=value;choice.setAttribute('aria-pressed',String(view===value));views.append(choice);}toolbar.append(views);
  if(view==='schedule'){const density=node('label','Timeline zoom '),select=node('select');select.setAttribute('aria-label','Night schedule zoom');for(const value of [1,1.5,2,3]){const option=node('option',`${value}×`);option.value=value;select.append(option);}select.value=zoom;select.onchange=()=>{zoom=Number(select.value);render();};density.append(select);views.append(density);}
  const rangeToggle=button(fullRange?'−90–90°':'0–90°',()=>{fullRange=!fullRange;render();host.querySelector('[data-altitude-range]')?.focus({preventScroll:true});});
  rangeToggle.dataset.altitudeRange='';rangeToggle.setAttribute('aria-label','Full altitude range');rangeToggle.setAttribute('aria-pressed',String(fullRange));views.append(rangeToggle);
  const calculateButton=button(calculation.busy?'Updating observing windows…':'Refresh observing windows',calculate,!ctx||!plan.items.length||!getCalculationState().ready||getCalculationState().busy);calculateButton.dataset.wholeCalculate='';
  const save=button('Save schedule',async()=>{
   save.disabled=true;
   const outcome=await persistDraft();
   if(!outcome.ok){message=outcome.message;render();}
  },!dirty||!matches()||errors.length>0);save.dataset.scheduleSave='';save.dataset.scheduleFocus='save';
  const discard=button('Discard schedule edits',discardDraft,!dirty);
  const rebase=button(draft?'Review current context & shift blocks':'Use current availability',()=>{if(!ctx)return;if(draft){const shift=ms(ctx.start_utc)-ms(draft.context.start_utc);draft.blocks.forEach(b=>{b.start_utc=utc(ms(b.start_utc)+shift);b.end_utc=utc(ms(b.end_utc)+shift);});draft.context=structuredClone(ctx);}else draft={version:1,context:structuredClone(ctx),blocks:[]};mutate('Current site/availability adopted in the draft. Blocks shifted by start-time difference, durations unchanged; recalculate and review warnings.');},!ctx||matches());rebase.dataset.scheduleContext='';
  actions.append(save,calculateButton);(actionsDock||toolbar).append(actions);const options=node('details',undefined,'whole-options');options.open=!!draft&&!matches();options.append(node('summary','Schedule options · discard / review context'));const optionActions=node('div',undefined,'button-row');optionActions.append(discard,rebase);options.append(optionActions);
  if(bound){const axisContext=ctx||draft.context,a=ms(axisContext.start_utc),z=ms(axisContext.end_utc),range=z-a,rail=node('div',undefined,'whole-scroll'),canvas=node('div',undefined,'whole-canvas'),rows=node('div',undefined,'whole-schedule-rows');
   rail.tabIndex=0;rail.setAttribute('role','region');rail.setAttribute('aria-label','Whole-night chart and telescope timeline; scroll horizontally on small screens');
   const solar=solarForWindow(),chart=view==='schedule'?itineraryChart(a,z,solar,button):combinedChart(a,z,solar,button);const axisWidth=chart.width||900;if(chart.width)canvas.style.minWidth=chart.width+'px';rows.style.marginLeft=(58/axisWidth*100)+'%';rows.style.marginRight=(22/axisWidth*100)+'%';canvas.append(chart.svg);
   rows.setAttribute('aria-label','Acquisition schedule');
   const timeline=node('div',undefined,'timeline-heading');
   timeline.append(node('h3','Acquisition timeline','desk-timeline-title'));
   const pending=order.filter(id=>!block(id));
   if(pending.length&&matches()){
    timeline.append(node('strong','Unscheduled','visit-pending'));
    for(const id of pending){
     const visit=plan.items.find(item=>item.id===id),target=getTarget(visit.target_id);
     const title=target?.framing_for?target.name:target?.identifiers?.[0]||visit.target_id;
     const assign=button('Allocate '+title+(visitNames.has(id)?' · Visit '+visitNames.get(id):''),()=>editFields(id));
     assign.dataset.pendingVisit=id;assign.setAttribute('aria-label','Allocate '+name(id));
     assign.style.setProperty('--target-color',targetStyle(id).color);timeline.append(assign);
    }
    timeline.append(node('small','Or try SMART Optimize.'));
   }
   rows.append(timeline);
   const backdrop=container=>{container.append(node('span',undefined,'whole-band '+(solar?'whole-day':'whole-unknown')));if(solar?.status==='calculated')for(const [threshold,cls]of [['sun','whole-civil'],['civil','whole-nautical'],['nautical','whole-astro'],['astronomical','whole-dark']])for(const i of solar.thresholds[threshold].below_intervals){const lo=Math.max(a,ms(i.start.utc)),hi=Math.min(z,ms(i.end.utc));if(hi<=lo)continue;const band=node('span',undefined,'whole-band '+cls);band.style.left=((lo-a)/range*100)+'%';band.style.width=((hi-lo)/range*100)+'%';container.append(band);}};
   const occupied=node('div',undefined,'whole-occupied');occupied.setAttribute('aria-label','Combined telescope occupancy');backdrop(occupied);
   for(const b of (matches()?draft.blocks:[])){const part=node('span',undefined,'whole-occupied-block');part.dataset.occupiedEntry=b.entry_id;part.style.setProperty('--target-color',targetStyle(b.entry_id).color);part.style.left=((ms(b.start_utc)-a)/range*100)+'%';part.style.width=((ms(b.end_utc)-ms(b.start_utc))/range*100)+'%';part.title=name(b.entry_id);occupied.append(part);}rows.append(occupied);const conflictLayer=node('div',undefined,'whole-conflict-times');occupied.append(conflictLayer);
   for(const group of renderObjectives){
    const item=group.visits[0],target=getTarget(item.target_id);
    const lane=node('div',undefined,'whole-lane');lane.dataset.entry=item.id;backdrop(lane);
    lane.style.setProperty('--target-color',targetStyle(item.id).color);
    const laneText=target?.mosaic_root?'P'+target.panel_number:target?.framing_for?target.name:target?.identifiers?.[0]||item.target_id;
    const laneLabel=node('span',laneText,'desk-lane-label');
    laneLabel.title=target?.name||item.target_id;lane.append(laneLabel);
    laneLabel.addEventListener('click',()=>editFields(group.visits.find(visit=>!block(visit.id))?.id||item.id));
    for(const interval of getGeometry()?.get(item.target_id)?.opportunity?.intervals||[]){
     const [start,end]=bounds(interval),part=node('span',undefined,'trajectory-opportunity');
     part.style.left=((start-a)/range*100)+'%';part.style.width=((end-start)/range*100)+'%';
     part.title='Calculated opportunity · '+label(start)+' → '+label(end);lane.append(part);
    }
    if(!matches()){
     const visit=group.visits.find(visit=>!block(visit.id))||item;
     const assign=button('Review window',()=>editFields(visit.id));
     assign.className='whole-unscheduled';assign.setAttribute('aria-label',`Review window for ${name(visit.id)}`);
     lane.append(assign);rows.append(lane);continue;
    }
    for(const visit of group.visits){
     const id=visit.id,b=block(id);
     if(!b)continue;
     const bar=node('div',undefined,'whole-block');bar.style.setProperty('--target-color',targetStyle(id).color);bar.classList.toggle('trajectory-selected',id===selectedEntry);bar.tabIndex=0;bar.role='group';bar.dataset.scheduleFocus=id;bar.dataset.block=id;bar.classList.toggle('conflict',conflicted.has(id));bar.setAttribute('aria-label',`${name(id)} block; left/right moves one minute, Shift fifteen minutes`);
    const paint=()=>{bar.style.left=((ms(b.start_utc)-a)/range*100)+'%';bar.style.width=((ms(b.end_utc)-ms(b.start_utc))/range*100)+'%';const text=bar.querySelector('small');if(text)text.textContent=siteClock(zones.axis, {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(b.start_utc))+'–'+siteClock(zones.axis, {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(b.end_utc));};paint();bar.title=name(id);const text=node('span',blockDuration((ms(b.end_utc)-ms(b.start_utc))/1000),'desk-block-length'),time=node('small',siteClock(draft.context.site?.timezone||'UTC', {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(b.start_utc))+'–'+siteClock(draft.context.site?.timezone||'UTC', {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(b.end_utc)));bar.append(text,time);if(visitNames.has(id))bar.append(node('span','V'+visitNames.get(id),'whole-visit-number'));
    for(const edge of ['start','end']){const handle=node('button',edge==='start'?'‹':'›');handle.type='button';handle.className='whole-edge '+edge;handle.dataset.edge=edge;handle.setAttribute('aria-label',`Resize ${edge} of ${name(id)}; arrow keys one minute, Shift fifteen`);bar.append(handle);}
    lane.append(bar);
    }
    rows.append(lane);
   }if(view==='schedule'){const adjustments=node('details',undefined,'whole-adjustments');adjustments.open=adjustmentsOpen;adjustments.append(node('summary','Adjust blocks directly · drag / resize'));adjustments.append(rows);adjustments.addEventListener('toggle',()=>{adjustmentsOpen=adjustments.open;});canvas.append(adjustments);}else canvas.append(rows);rail.append(canvas);if(view==='compare'){host.append(chart.legend);chart.legend.scrollLeft=legendScroll;}host.append(gestureFeedback,rail);host.append(review,chart.readout);if(view==='schedule')host.append(chart.legend);
   const chartHelp=node('p',(view==='schedule'?'Drag columns to move; drag edge grips to resize. Snap: 5 min, Alt: 1 min. Click for individual details. Gaps are idle. ':'Thin/dashed curves compare every target; thick sections show assigned time. ')+(solar?'Shading: daylight · civil · nautical · astronomical twilight · darkness.':'Solar context unavailable; no day/night assumed.')+' Crossing curves are normal; red time bands mean a scheduling conflict. Dashed horizontal line is minimum altitude. Point or focus for details; tap/Enter opens a target. Swipe horizontally on narrow screens.','small whole-chart-help');const help=node('details');help.className='whole-help';help.append(node('summary','Reading and editing the chart'),chartHelp);host.append(help);
   if(view==='schedule'){
    const unassigned=order.filter(id=>!block(id));const welcome=node('div',undefined,'whole-unscheduled-targets');
    welcome.append(node('strong',allocationHeadline(errors)));
    if(!draft.blocks.length)welcome.append(node('p','No telescope time is assigned. Compare Altitudes to explore the night, or select a target below and apply an observing block.','small'));
    welcome.append(node('p','Drag to move · drag edge grips to resize · click for details. Swipe the time axis or empty sky to scroll. Adjust times provides precise fields, including narrow columns.','small'));
    for(const id of unassigned){const b=button(name(id)+' · Allocate time',()=>inspect(id));b.dataset.allocateEntry=id;welcome.append(b);}host.insertBefore(welcome,rail);
   }
   refreshGraph=()=>{chart.sync();if(view==='schedule'){const updated=itineraryChart(a,z,solar,button);canvas.querySelector('.whole-itinerary-chart')?.replaceWith(updated.svg);chart.legend.replaceChildren(...updated.legend.childNodes);chart.readout.replaceWith(updated.readout);chart.readout=updated.readout;}const errors=scheduleConflicts(draft),bad=new Set(errors.flatMap(e=>e.entries));host.querySelectorAll('[data-block]').forEach(bar=>bar.classList.toggle('conflict',bad.has(bar.dataset.block)));conflictLayer.replaceChildren();if(matches())for(const interval of conflictRanges()){const band=node('span',undefined,'whole-occupancy-conflict');band.style.left=((interval.a-a)/range*100)+'%';band.style.width=((interval.b-interval.a)/range*100)+'%';band.title=`Conflict ${label(interval.a)} → ${label(interval.b)}`;conflictLayer.append(band);}host.querySelectorAll('[data-occupied-entry]').forEach(part=>{const b=block(part.dataset.occupiedEntry);if(b){part.style.left=((ms(b.start_utc)-a)/range*100)+'%';part.style.width=((ms(b.end_utc)-ms(b.start_utc))/range*100)+'%';}});};
   const draw=refreshGraph;refreshGraph=()=>{draw();const failures=scheduleConflicts(draft);const headline=host.querySelector('.whole-unscheduled-targets>strong');if(headline)headline.textContent=allocationHeadline(failures);review.textContent=scheduleReview(failures);review.classList.toggle('warning',failures.length>0);const issues=allocationIssues();if(issues.length){review.textContent+=' '+issues.join(' ');review.classList.add('warning');}review.hidden=!failures.length&&!issues.length&&!!draft.blocks.length;save.disabled=!dirty||!matches()||failures.length>0||issues.length>0;
    const readiness=document.getElementById('desk-readiness');
    if(readiness){readiness.textContent=failures.length||issues.length?'Review schedule warnings':!matches()?'Site or window needs review':!calculation.current?'Awaiting visibility calculation':!draft.blocks.length?'No windows allocated':`${draft.blocks.length} ${draft.blocks.length===1?'window':'windows'} within calculated opportunity`;readiness.classList.toggle('warning',!!(failures.length||issues.length));}
    const mobileId=selectedEntry||order[0];
    mobileTarget.textContent='';
    const byId=new Map(plan.items.map(item=>[item.id,item]));
    const short=siteClock(zones.allocation, {hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
    const conflicted=new Set(failures.flatMap(f=>f.entries));
    for(const card of document.querySelectorAll('[data-objective]')){
     const row=getGeometry()?.get(card.dataset.objective),opportunity=row?.opportunity;
     const available=card.querySelector('[data-objective-opportunity]');
     available.textContent=opportunity?`${formatDuration(opportunity.intervals.reduce((total,i)=>total+(ms(i.end.utc)-ms(i.start.utc))/1000,0))} opportunity${opportunity.clearance==='unknown'?' · skyline unknown':''}`:'Opportunity unavailable';
     let allocated=0,problem='',pendingCount=0;
     for(const output of card.querySelectorAll('[data-card-allocation]')){
      const id=output.dataset.cardAllocation,item=byId.get(id),allocation=block(id);
      if(!item)continue;
      output.textContent=allocation?`${short.format(ms(allocation.start_utc))}–${short.format(ms(allocation.end_utc))} · ${dirty?'Draft':'Allocated'}${matches()?'':' · '+zones.allocation}`:'Unscheduled';
      output.parentElement.querySelector('.visit-allocate').hidden=!!allocation;
      if(!allocation)pendingCount++;
      if(id===mobileId)mobileTarget.textContent=`${getTarget(item.target_id)?.name||name(id)} · ${output.textContent}`;
      const duration=allocation?(ms(allocation.end_utc)-ms(allocation.start_utc))/1000:0;
      allocated+=duration;
      const warning=output.parentElement.querySelector('.card-warning');
      if(!warning.hasAttribute('data-missing-centre')){
       warning.textContent=allocation&&!matches()?'Site or window changed':conflicted.has(id)?'Schedule conflict':allocation&&!coversOpportunity(row,ms(allocation.start_utc),ms(allocation.end_utc))?'Outside verified opportunity':allocation&&visitGoalSeconds(item)>(item.wall_budget?visitFrameCapacity(item,duration):duration)?'Goal exceeds estimated capacity':'';
       warning.hidden=!warning.textContent;
      }
      if(warning.textContent&&!problem)problem=(visitNames.get(id)?'Visit '+visitNames.get(id)+' · ':'')+warning.textContent;
     }
     card.querySelector('.visit-pending').textContent=pendingCount?' · '+pendingCount+' unscheduled':'';
     card.querySelector('.visit-hint').hidden=!pendingCount;
     card.querySelector('[data-objective-allocation]').textContent=formatDuration(allocated)+(dirty?' draft wall time':' saved wall time');
     const warning=card.querySelector('[data-objective-warning]');warning.textContent=problem;warning.hidden=!problem;
    }
    for(const b of draft.blocks){const start=ms(b.start_utc),end=ms(b.end_utc),bar=host.querySelector(`[data-block="${b.entry_id}"]`);if(bar){bar.style.left=((start-a)/range*100)+'%';bar.style.width=((end-start)/range*100)+'%';bar.classList.toggle('held',gesture?.entry===b.entry_id&&gesture.active);bar.querySelector('.desk-block-length').textContent=blockDuration((end-start)/1000);bar.querySelector('small').textContent=siteClock(zones.axis, {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(start))+'–'+siteClock(zones.axis, {hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(end));bar.title=name(b.entry_id)+' · '+bar.querySelector('small').textContent;}
     if(!gesture?.active)continue;
     const offset=editorBody?.querySelector(`[data-block-start="${b.entry_id}"]`),duration=editorBody?.querySelector(`[data-block-duration="${b.entry_id}"]`);if(offset)offset.value=(start-a)/60000;if(duration)duration.value=(end-start)/60000;
    }
    const warning=failures.length?'Time conflict':issues.length?'Observing opportunity needs review':'';
    gestureFeedback.textContent=gesture?.active
      ? (warning ? warning+' · ' : '')+gestureMessage(gesture.entry)
      : warning ? warning+' · See details below the timeline.' : '';
    gestureFeedback.classList.toggle('warning',!!warning);
    const gapText=host.querySelector('.whole-gaps');if(gapText)gapText.textContent='Unallocated: '+scheduleGaps(draft).map(([start,end])=>`${allocationLabel(start)} → ${allocationLabel(end)} (${formatDuration((end-start)/1000)})`).join(' · ');
   };
   const gaps=scheduleGaps(draft);(editorBody||host).append(node('p',`Unallocated: ${gaps.length?gaps.map(([start,end])=>`${allocationLabel(start)} → ${allocationLabel(end)} (${formatDuration((end-start)/1000)})`).join(' · '):'none'}`,'small whole-gaps'));
  }
  host.append(status);
  const list=node('ol',undefined,'whole-sequence');
  (editorBody||host).append(list,options);
  if(bound&&!matches())host.append(button('Review schedule context',()=>{if(editor&&!editor.open)editor.showModal();}));
  paintConditions(ctx,plan,calculation);
  for(const [index,id]of order.entries()){const item=plan.items.find(i=>i.id===id);if(!item)continue;const b=block(id),row=node('li',undefined,'whole-entry');row.dataset.wholeEntry=id;row.hidden=Boolean(editor?.dataset.targetEntry&&editor.dataset.targetEntry!==id);row.classList.toggle('trajectory-selected',selectedEntry===id);row.classList.toggle('conflict',conflicted.has(id));const title=button(name(id),()=>inspect(id));title.dataset.inspectEntry=id;title.dataset.scheduleFocus='inspect-'+id;title.className='whole-target';row.append(title,node('p',`${formatDuration(visitGoalSeconds(item))} integration goal · ${b?(matches()?'':zones.allocation+' · ')+allocationLabel(ms(b.start_utc))+' → '+allocationLabel(ms(b.end_utc))+' · '+formatDuration((ms(b.end_utc)-ms(b.start_utc))/1000)+' allocated wall time':'Unscheduled'}`,'small'));
   const tools=node('div',undefined,'button-row');const earlier=button('Earlier',()=>reorder(id,-1),index===0),later=button('Later',()=>reorder(id,1),index===order.length-1);for(const b of [earlier,later]){b.title='Reorder and repack staged blocks from earliest start, preserving durations';b.setAttribute('aria-label',`${b.textContent}: ${name(id)}; repack blocks preserving durations`);}tools.append(earlier,later);
   const feedback=node('div',undefined,'desk-dialog-feedback schedule-row-feedback');
   feedback.setAttribute('aria-live','polite');
   if(draft){
    const base=ms(draft.context.start_utc),numbers=inputs.get(id);
    const startLabel=node('label','Start · elapsed min from availability'),startField=node('input');
    startField.type='number';startField.step='any';startField.value=numbers?.start??(b?(ms(b.start_utc)-base)/60000:0);
    startField.dataset.blockStart=id;startField.dataset.scheduleFocus='start-'+id;
    startField.setAttribute('aria-label',`Start offset minutes for ${name(id)}`);startLabel.append(startField);
    const durationLabel=node('label','Block wall time (min)'),duration=node('input');
    duration.type='number';duration.min=1;duration.max=2880;duration.step='any';
    duration.value=numbers?.duration??(b?(ms(b.end_utc)-ms(b.start_utc))/60000:item.duration_minutes);
    duration.dataset.blockDuration=id;duration.dataset.scheduleFocus='duration-'+id;
    duration.setAttribute('aria-label',`Allocated wall minutes for ${name(id)}`);durationLabel.append(duration);
    const times=()=>{
     const start=base+Math.round(startField.valueAsNumber*60000);
     return [start,start+Math.round(duration.valueAsNumber*60000)];
    };
    const apply=button('Apply block edit',async()=>{
     const range=times();
     if(!windowReview(id,...range).valid){
      attempt=range.every(Number.isFinite)?{start:range[0],end:range[1]}:null;
      refreshGraph();feedback.scrollIntoView({block:'nearest'});return;
     }
     await applyEditorBlock(...range);
    });
    apply.dataset.applyBlock=id;apply.dataset.scheduleFocus='apply-'+id;
    async function applyEditorBlock(start,end){
     const version=draftVersion;
     try{await verifyPlanning();}
     catch(error){rejectAllocation(error.message);return false;}
     if(!apply.isConnected||draftVersion!==version)return false;
     return setBlock(id,start,end,{editor:true});
    }
    const correct=async(start,end)=>{
     if(await applyEditorBlock(start,end)||!apply.isConnected)return;
     scheduleFeedback(feedback,windowReview(id,...times()),correct);
    };
    const update=()=>scheduleFeedback(feedback,windowReview(id,...times()),correct);
    for(const field of [startField,duration])field.addEventListener('input',()=>{
     inputs.set(id,{start:startField.value,duration:duration.value});update();
     const range=times();
     attempt=feedback.hidden||!range.every(Number.isFinite)?null:{start:range[0],end:range[1]};
     refreshGraph();
    });
    row.append(startLabel,durationLabel);tools.append(apply);
    if(b)tools.append(button('Unschedule',()=>{inputs.delete(id);draft.blocks=draft.blocks.filter(x=>x.entry_id!==id);mutate('Allocation removed from draft; target and integration goal retained.');}));
    else tools.append(button('Find suitable slot',()=>{
     const result=windowReview(id,...times());
     if(result.valid)apply.click();
     else if(result.proposal&&result.proposal.duration===times()[1]-times()[0])correct(result.proposal.start,result.proposal.end);
     else{update();feedback.scrollIntoView({block:'nearest'});}
    }));
    update();
   }else{feedback.append(node('p','Set an observing window to allocate time.'));}
   const diagnostics=node('details',undefined,'whole-advisory');diagnostics.append(node('summary','Scientific diagnostics'),node('p',warnings(item,b)));
   row.append(tools,feedback,diagnostics);list.append(row);
  }
  if(!plan.items.length)host.append(node('p','Add targets to start planning your observing night.','small'));
  if(focused){
   const restored=editorBody?.querySelector(`[data-schedule-focus="${focused}"]`)||host.querySelector(`[data-schedule-focus="${focused}"]`);
   (restored&&!restored.disabled?restored:editorBody?.querySelector(`[data-inspect-entry="${focusEntry}"]`))?.focus({preventScroll:true});
  }
  refreshGraph();updateDraftState();

 }
 function sync(){const plan=getPlan(),ctx=context();if(!plan){host.hidden=true;planId=null;gesture=null;markEdited();smart.invalidate();return;}
  const next=JSON.stringify([plan,ctx,getCalculationState(),weather.mode(),weather.summary(),windowUI.snapshot().solar,getGeometry()?[...getGeometry()].map(([id,r])=>[id,r]):null]);if(next===key){refreshGraph();return;}key=next;
  if(planId!==plan.id){markEdited();inputs.clear();gesture=null;planId=plan.id;draft=plan.schedule?structuredClone(plan.schedule):ctx?{version:1,context:structuredClone(ctx),blocks:[]}:null;order=plan.items.map(i=>i.id);dirty=false;message=plan.schedule?'Saved proposed schedule.':'Targets stay unscheduled until you allocate them.';}
  else{if(ctx&&!plan.schedule&&!dirty&&!draft?.blocks.length)draft={version:1,context:structuredClone(ctx),blocks:[]};if(!draft&&ctx&&!plan.schedule)draft={version:1,context:structuredClone(ctx),blocks:[]};const ids=plan.items.map(i=>i.id);order=order.filter(id=>ids.includes(id));for(const id of ids)if(!order.includes(id))order.push(id);if(draft)draft.blocks=draft.blocks.filter(b=>ids.includes(b.entry_id));if(!dirty&&plan.schedule){draft=structuredClone(plan.schedule);order=ids;}}
  // No old allocations remain to reconcile. Adopt current context without losing
  // explicit removals, dirty state, saved-plan identity or integration goals.
  if(ctx&&draft&&!draft.blocks.length)draft.context=structuredClone(ctx);
  if(gesture&&!matches()){finishGesture('pointercancel');message='Planning context changed during drag; review before saving.';}if(!gesture)render();
 }
 window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
 return {sync,selectEntry:id=>selectEntry(id,true),syncSelection:id=>selectEntry(id,false,false),focusTarget:id=>selectEntry(id),hasDraft:()=>dirty||!!gesture,
  sharedChanged:()=>{smart.invalidate();const b=document.querySelector('[data-smart-optimize]');if(b)b.disabled=true;},
  reset:()=>{markEdited();planId=null;key='';dirty=false;attempt=null;gesture=null;},
  persistDraft,discardDraft};
}
