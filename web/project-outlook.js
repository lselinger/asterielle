// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteDate} from '/observing-time.js';
import {configuredPlanningSite, planningSiteSelection, planningSiteIdentity, planningSiteLabel, createStore, DEFAULT_OBSERVING_CONSTRAINTS, OBSERVING_DIRECTIONS, formatDuration, intersectIntervals, newId, readWindowConstraints,
  readWindowIntent, saveWindowIntent, scheduleIntervals, STORAGE_KEY, validateLibraryManifest, WINDOW_KEY,
  windowIntentKey, withPlanWrite} from '/planner-model.js';
import {readSkylines, skylineFor} from '/planner-horizon.js';
import {requestVisibility} from '/planner-window.js';
import {intervalLabels, observingIntervals, siteTime} from '/sky-dome.js';

const HANDOFF='asterielle.project-outlook.handoff';
const SURVEY='/api/obstruction-survey/v1';
const NIGHTS=7;
const timeout=()=>AbortSignal.timeout(10000);
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
const element=(tag,text)=>{
 const item=document.createElement(tag);
 if(text!==undefined)item.textContent=text;
 return item;
};
function button(text,action){
 const item=element('button',text);item.type='button';item.onclick=action;return item;
}
function labelled(name,input){
 const label=element('label',name);label.append(input);return label;
}
function choice(rows){
 const select=element('select');
 for(const [value,label] of rows){const option=element('option',label);option.value=value;select.append(option);}
 return select;
}
async function read(path,signal=timeout()){
 const response=await fetch(path,{cache:'no-store',signal});
 if(!response.ok)throw Error('Could not read current '+(path===SURVEY?'survey':'observatory')+' evidence. Retry before using the outlook.');
 return response.json();
}
const coordinates=site=>({latitude:site.latitude,longitude:site.longitude,timezone:site.timezone,
 ...(site.elevation_m===undefined?{}:{elevation_m:site.elevation_m})});
const siteKey=({source,site})=>[source,planningSiteIdentity(site)];
const windowKey=window=>window?[window.date,window.time,window.end_time,window.end_next_day,
 window.fold??null,window.end_fold??null]:null;
const changedReview=()=>Object.assign(
 Error('Outlook inputs changed. Review this night again through Project outlook. Any saved visits remain in the plan.'),
 {code:'outlook_changed'});
const optionKey=({source,site})=>source==='configured'?source:site.id;
function surveyInputs(site,revision){
 return {horizon:skylineFor(site,site.simulation_site?{}:readSkylines()),survey_revision:revision,
  survey_scope:{site_id:site.id,mode:site.simulation_site?'simulator':'live'}};
}
function projectKey(project,goalId){
 const goal=project.goals.find(item=>item.id===goalId);
 return goal&&!project.archived?{
  id:project.id,version:project.version,generation:project.generation,mode:project.mode,root:project.root,
  goal:goal.id,field:goal.field,panel:goal.panel,filter:goal.filter,seconds:goal.seconds
 }:null;
}
function offsetDay(date,offset){
 const day=new Date(date+'T00:00:00Z');
 if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||!Number.isFinite(+day)||day.toISOString().slice(0,10)!==date)
  throw Error('Choose a valid site-local starting date.');
 day.setUTCDate(day.getUTCDate()+offset);return day.toISOString().slice(0,10);
}
function observingContext(state,settings,operating) {
 const plan=state.plans.find(row=>row.id===state.selected_plan_id);
 const configured=configuredPlanningSite(settings.config);
 const simulated=operating.mode==='simulator';
 const sites=simulated?Object.entries(operating.simulator_planning_sites||{}).map(([id,site])=>({
  source:'holodeck',site:{...site,id:'holodeck-'+id,simulation_site:id}
 })):operating.mode==='live'?[
  ...(configured?[{source:'configured',site:configured}]:[]),
  ...state.sites.map(site=>({source:'alternative',site}))
 ]:[];
 const preferred=simulated?sites.find(row=>row.site.simulation_site===operating.simulator_site):
  planningSiteSelection(plan,state.sites,configured);
 return {plan,sites,preferred:preferred?.site&&optionKey(preferred),
  clock:simulated?Date.parse(operating.simulator_telemetry?.simulated_at):Date.now()};
}

async function loadContext(catalogue=null) {
 const [library,settings,hud]=await Promise.all([catalogue??read('/api/catalogue/v1/manifest').then(validateLibraryManifest),
  read('/api/settings/v1'),read('/api/observatory/v1/hud')]);
 const store=createStore(localStorage,library);
 if(!store.writable)throw Error(store.problem);
 return {store,library,...observingContext(store.state,settings,hud.operating_context||{})};
}
function preferences(context,site){
 const id=context.plan?.id, key=windowIntentKey(id,site);
 const schedule=context.plan?.schedule?.context;
 const saved=schedule?.site&&same(planningSiteIdentity({id:site.id,simulation_site:site.simulation_site,...schedule.site}),planningSiteIdentity(site))?schedule:null;
 const value=saved??readWindowConstraints(key,site)??DEFAULT_OBSERVING_CONSTRAINTS;
 return {window:readWindowIntent(key,site)??{time:'12:00',end_time:'12:00',end_next_day:true},
  constraints:{minimum_altitude:value.minimum_altitude,sectors:OBSERVING_DIRECTIONS.filter(sector=>value.sectors.includes(sector))}};
}
async function compareNight(site,window,constraints,survey,target,abort){
 const attempt=()=>AbortSignal.any([abort,AbortSignal.timeout(60000)]);
 let resolved;
 try{resolved=await requestVisibility('window',{site:coordinates(site),window},attempt());}
 catch(error){
  if(!error.message.startsWith('Start:')&&!error.message.startsWith('End:'))throw error;
  return {window,error:error.message};
 }
 const data=await requestVisibility('calculate',{site:coordinates(site),session:{...resolved.session,...constraints},
  target_ids:[target],...survey},attempt());
 const track=data.targets.find(row=>row.id===target);
 const limits=data.data_valid_until_utc;
 if(track?.status!=='calculated')
  return {window,limits,error:track?.status==='offline_data_out_of_range'?
   'Full window outside the supported offline astronomy range.': 'Pinned field coordinates unavailable.'};
 const intervals=observingIntervals(track,data.astronomical_darkness,Date.parse(data.start_utc),Date.parse(data.end_utc));
 const durations=Object.fromEntries(Object.keys(intervalLabels).map(state=>[state,
  intervals.reduce((sum,row)=>sum+(row.state===state?(row.end-row.start)/1000:0),0)]));
 const darkGeometry=intersectIntervals(scheduleIntervals(track.intervals),scheduleIntervals(data.astronomical_darkness));
 const unconfirmed=intersectIntervals(darkGeometry,intervals.filter(row=>row.state==='unknown')
  .map(row=>[row.start,row.end])).length>0;
 return {window,limits,intervals,durations,unconfirmed,provenance:data.data_status,darkness:data.astronomical_darkness.length};
}
const labelDuration=seconds=>seconds<60&&seconds>0?'<1 min':formatDuration(Math.floor(seconds/60)*60);

async function verifyOutlook(context,selected,evidence,windowPreferences,inherited) {
 const [survey,current]=await Promise.all([read(SURVEY),loadContext(context.library)]);
 const latest=current.sites.find(row=>optionKey(row)===optionKey(selected));
 if(inherited&&(current.plan?.id!==context.plan?.id||current.preferred!==optionKey(selected)))
  throw Error('The source plan’s observing site changed. Choose a site explicitly or reopen Project outlook.');
 if(!latest||!same(siteKey(latest),siteKey(selected))||
    !same(preferences(current,latest.site),windowPreferences))
  throw Error('Observing site or planning preferences changed. Reopen Project outlook to review the current inputs.');
 if(!same(surveyInputs(latest.site,survey.revision),evidence))
  throw Error('Observing evidence changed. Check the dates again to restore clearance guidance.');
 return current;
}

async function handoff(context,selected,night,windowPreferences,evidence,key,inherited,getProject,stillOpen){
 const {site,source}=selected;
 const current=await verifyOutlook(context,selected,evidence,windowPreferences,inherited);
 const project=await getProject();
 if(!same(projectKey(project,key.goal),key)||!project.goals.find(goal=>goal.id===key.goal)?.remaining)
  throw Error('Project changed. Review the current objective before continuing.');
 return withPlanWrite(async ()=>{
  if(!stillOpen())throw Error('The selected outlook is no longer open.');
  // The browser plan lock may have queued behind another edit. Recheck before writing.
  const latest=await verifyOutlook(context,selected,evidence,windowPreferences,inherited);
  const store=latest.store;
  if(!stillOpen()||store.original()!==current.store.original()||localStorage.getItem(STORAGE_KEY)!==store.original())
   throw Error('The browser plan changed. Recheck the outlook before continuing.');
  const state=store.state;
  const id=newId(),name='Project outlook · '+night.window.date;
  state.plans.push({id,name,site_id:source==='alternative'?site.id:null,items:[]});
  state.selected_plan_id=id;
  store.prepare(state);
  const record={id,key,site:siteKey(selected),window:night.window,constraints:windowPreferences.constraints,evidence};
  const prior=localStorage.getItem(WINDOW_KEY);
  const priorHandoff=sessionStorage.getItem(HANDOFF);
  sessionStorage.setItem(HANDOFF,JSON.stringify(record));
  try{
   if(!saveWindowIntent(windowIntentKey(id,site),site,night.window,record.constraints))
    throw Error('The selected observing window could not be saved.');
   store.save(state);
  }catch(error){
   if(prior===null)localStorage.removeItem(WINDOW_KEY);else localStorage.setItem(WINDOW_KEY,prior);
   if(priorHandoff===null)sessionStorage.removeItem(HANDOFF);else sessionStorage.setItem(HANDOFF,priorHandoff);
   throw error;
  }
  const params=new URLSearchParams({plan:id,project:project.id,from:'projects',returnProject:project.id,outlook:'1'});
  if(site.simulation_site)params.set('site',site.simulation_site);
  return '/planner?'+params+'#plan';
 });
}

// Continue project creates unscheduled visits and checks the current project ledger.
export async function outlookReview({id,project,selection,refreshSite,visibility,surveyRevision,getProject}){
 const saved=sessionStorage.getItem(HANDOFF);
 const record=JSON.parse(saved||'null');
 if(!record||record.id!==id||record.key.id!==project)
  throw Error('This outlook handoff is unavailable. Open the project to review the night again.');
 const binding={site:record.site,window:windowKey(record.window),constraints:record.constraints,
  survey_revision:record.evidence.survey_revision};

 const verifyCurrent=(settings=null)=>{
  const selected=selection(), current=visibility();
  if(!selected?.site||sessionStorage.getItem(HANDOFF)!==saved)throw changedReview();
  // The Settings reply used by the write is newer than the planner's last poll.
  const site=selected.source==='configured'&&settings?
   configuredPlanningSite(settings.config):selected.site;
  const intent=readWindowIntent(windowIntentKey(id,selected.site),selected.site);
  const revision=surveyRevision();
  if(!same(siteKey(selected),binding.site)||!same(planningSiteIdentity(site),binding.site[1])||
     !same(windowKey(intent),binding.window)||!same(windowKey(current.planWindow),binding.window)||
     !same({minimum_altitude:current.minimum_altitude,sectors:current.sectors},binding.constraints)||
     !same(surveyInputs(selected.site,binding.survey_revision),record.evidence)||
     (revision!==null&&revision!==binding.survey_revision))
   throw changedReview();
 };
 const verify=async()=>{
  const [latest,survey]=await Promise.all([getProject(),read(SURVEY)]);
  await refreshSite();
  verifyCurrent();
  if(!same(projectKey(latest,record.key.goal),record.key)||survey.revision!==binding.survey_revision)
   throw changedReview();
 };
 await verify();
 return {rows:new Map([[record.key.goal,720]]),verify,verifyCurrent,binding,context:true,
  finish:()=>{if(sessionStorage.getItem(HANDOFF)===saved)sessionStorage.removeItem(HANDOFF);}};
}

export async function showProjectOutlook(ui,project,getProject,back){
 const context=await loadContext();
 if(!ui.modal.open)return;
 ui.heading.textContent='Project outlook';
 ui.modal.classList.add('project-outlook-dialog');
 ui.body.classList.add('project-outlook-body');
 function returnToProject(){
  ui.modal.classList.remove('project-outlook-dialog');
  ui.body.classList.remove('project-outlook-body');
  back();
 }
 const returnButton=button('Back to project',returnToProject);
 const goals=project.goals.filter(goal=>goal.remaining>0);
 const describe=goal=>`${goal.panel?'Panel '+goal.panel:'Single field'} · ${goal.filter==='lp'?'LP':'IR/CUT'} · ${goal.seconds} s · ${formatDuration(goal.remaining)} remaining`;
 const summary=element('p',`${project.composition_name} · Composition R${project.number} · ${project.mode==='simulator'?'Holodeck':'Real observatory'}`);
 summary.className='project-outlook-description';
 if(!goals.length||!context.sites.length||(context.sites[0]?.source==='holodeck')!==(project.mode==='simulator')){
  ui.body.replaceChildren(summary,element('p',!goals.length?'There are no remaining objectives.':
   'Choose a saved observing site and switch the observatory to this project’s mode before checking dates.'),returnButton);
  return;
 }
 const site=choice(context.sites.map(row=>[optionKey(row),planningSiteLabel(row.site,row.source)]));
 if(context.preferred)site.value=context.preferred;
 else {
  const placeholder=element('option','Select an observing site');placeholder.value='';placeholder.disabled=true;
  site.prepend(placeholder);site.value='';
 }
 site.required=true;
 const goal=choice(goals.map(row=>[row.id,describe(row)]));
 const first=element('input');first.type='date';first.required=true;
 const cadence=choice([['1','Seven consecutive nights'],['7','One night per week for seven weeks']]);
 const description=element('p');description.className='project-outlook-description';
 const status=element('p');status.className='project-outlook-status';status.setAttribute('role','status');
 const results=element('div');results.className='project-outlook-nights';
 const objectiveSummary=element('p');
 const form=element('form');form.className='project-outlook-form';
 const submit=element('button','Check dates');submit.type='submit';
 form.append(labelled('Observing site',site),labelled('Pinned objective',goal),labelled('First evening',first),
  labelled('Date selection',cadence),submit);
 const selectedSite=()=>context.sites.find(row=>optionKey(row)===site.value);
 function explain(){
  const current=selectedSite()?.site;
  if(!current){description.textContent='Select an observing site.';return;}
  const {window,constraints}=preferences(context,current);
  objectiveSummary.textContent=describe(goals.find(row=>row.id===goal.value));
  description.textContent=`${current.timezone} · Local ${window.time}–${window.end_time}${window.end_next_day?' next day':''} · Minimum altitude ${constraints.minimum_altitude}° · Directions ${constraints.sectors.join(', ')||'none'}.`;
 }
 function minDate(){
  const selected=selectedSite()?.site;
  if(!selected)return;
  const clock=Number.isFinite(context.clock)?context.clock:Date.now();
  first.min=siteDate(selected.timezone,clock);
  if(!first.value||first.value<first.min)first.value=first.min;
 }
 let controller=null,revision=null,checking=false,poll=null,transferring=false,explicitSite=false;
 function reset(message=''){
  controller?.abort();controller=null;revision=null;status.textContent=message;results.replaceChildren();
 }
 function changed(){reset();explain();}
 form.onchange=event=>{if(event.target===site)explicitSite=true;minDate();changed();};
 async function watch(){
  if(!revision||checking||document.hidden)return;
  checking=true;
  const active=revision;
  try{
   await verifyOutlook(context,active.selected,active.evidence,active.preferences,active.inherited);
  }catch(error){if(revision===active)reset(error.message);}
  finally{checking=false;}
 }
 function storage(event){
  if(event.key===null||[STORAGE_KEY,WINDOW_KEY,'openseestar.horizons.v1'].includes(event.key))void watch();
 }
 function finish(){
  reset();clearInterval(poll);
  window.removeEventListener('storage',storage);
  window.removeEventListener('focus',watch);
  ui.modal.removeEventListener('close',finish);
 }
 returnButton.onclick=()=>{finish();returnToProject();};
 window.addEventListener('storage',storage);
 window.addEventListener('focus',watch);
 ui.modal.addEventListener('close',finish);
 poll=setInterval(watch,6000);
 function showNight(night,selected,preferences,evidence,key,inherited,active){
  const article=element('article');article.className='project-outlook-night';
  const heading=element('h3',night.window.date);
  article.append(heading);
  if(night.error){article.append(element('p',night.error));return article;}
  const counts=night.durations;
  const entries=['usable','obstructed','unknown'].map(state=>labelDuration(counts[state])+' '+intervalLabels[state].toLowerCase());
  article.append(element('p',entries.join(' · ')+(!night.darkness?' · No astronomical darkness':'')));
  const bar=element('div');bar.className='project-outlook-bar';bar.setAttribute('aria-hidden','true');
  const details=element('details'),times=element('ul');
  details.append(element('summary','Intervals and reasons'),times);
  for(const row of night.intervals){
   const span=element('span');span.dataset.state=row.state;span.style.flexGrow=String(row.end-row.start);bar.append(span);
   const li=element('li',siteTime(row.start,selected.site,true)+' → '+siteTime(row.end,selected.site,true)+' · '+intervalLabels[row.state]+' · '+row.reason);
   li.dataset.state=row.state;times.append(li);
  }
  article.append(bar,details);
  if(night.provenance==='predicted')article.append(element('small','Predicted Earth orientation · '+
   (night.unconfirmed&&counts.usable===0?'clearance remains unknown':'within the offline data range')));
  else if(night.unconfirmed&&counts.usable===0)article.append(element('small','Clearance remains unknown during dark geometry.'));

  if(counts.usable>0||night.unconfirmed){
   const review=button(counts.usable>0?'Review this night in planner':'Review night with unknown clearance',async()=>{
    if(transferring)return;
    transferring=true;review.disabled=true;
    try{
     const url=await handoff(context,selected,night,preferences,evidence,key,inherited,getProject,()=>controller===active&&ui.modal.open);
     location.assign(url);
    }catch(error){if(controller===active)reset(error.message);}
    finally{transferring=false;}
   });
   article.append(review);
  }
  return article;
 }
 form.onsubmit=async event=>{
  event.preventDefault();reset();
  const active=controller=new AbortController();
  const selected=selectedSite(), objective=goals.find(item=>item.id===goal.value);
  if(!selected)return;
  const key=projectKey(project,objective.id), inherited=!explicitSite;
  let best=null,limit='';
  try{
   status.textContent='Checking current project, site and survey…';
   const [survey,latest]=await Promise.all([read(SURVEY),getProject()]);
   if(controller!==active)return;
   if(!same(projectKey(latest,objective.id),key))
    throw Error('Project changed. Reopen Project outlook to use the current objectives.');
   const evidence=surveyInputs(selected.site,survey.revision);
   const currentPreferences=preferences(context,selected.site);
   const {window,constraints}=currentPreferences;
   const verify=()=>verifyOutlook(context,selected,evidence,currentPreferences,inherited);
   await verify();
   if(controller!==active)return;
   revision={selected,evidence,preferences:currentPreferences,inherited};
   const settings={date:first.value,step:Number(cadence.value)};
   for(let i=0;i<NIGHTS;i++){
    if(controller!==active)return;
    const date=offsetDay(settings.date,i*settings.step);
    status.textContent=`Checking ${date} · ${i+1} of ${NIGHTS} evenings…`;
    const night=await compareNight(selected.site,{...window,date},constraints,evidence,objective.field,active.signal);
    await verify();
    if(controller!==active)return;
    limit=night.limits||limit;
    const card=showNight(night,selected,currentPreferences,evidence,key,inherited,active);
    results.append(card);
    const usable=night.durations?.usable;
    if(usable>0&&(!best||usable>best.usable))best={card,usable,date};
   }
   await watch();
   if(controller!==active)return;
   if(best)best.card.querySelector('h3').append(element('small',' · Most usable time'));
   status.textContent=(best?`Most usable time on ${best.date}.`:'No confirmed usable time in these evenings.')+
    (limit?` Offline data require the full window to end before ${limit.replace('T',' ')} UTC.`:'');
  }catch(error){if(controller===active)reset(error.code==='survey_changed'?
   'Survey changed during calculation. Clearance was removed. Check the dates again.':error.message);}
 };
 minDate();explain();
 ui.body.replaceChildren(summary,element('p','Astronomical outlook for the field centre. Weather suitability is evaluated separately in the planner.'),form,objectiveSummary,description,status,results,returnButton);
 site.focus();
}
