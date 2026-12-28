// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {formatDuration, newId, withPlanWrite} from '/planner-model.js';
import {getProject} from '/photographic-projects.js';

const KEY='asterielle.wishes.v1';
const priorities={1:'Flexible',2:'Normal',3:'High'};
const problems={
  objective_changed:'The saved objective was replaced or removed. Review the project and add its current objective.',
  project_archived:'Restore this project before planning another visit.',
  mode_mismatch:'Switch to the project’s observatory mode to plan this objective.',
  goal_complete:'This project objective has reached its integration goal.',
  field_unavailable:'The saved photographic field cannot be verified.',
  night_elapsed:'This observing window has already ended.',
  no_astronomical_darkness:'This window contains no calculated astronomical darkness.',
  below_altitude_or_direction:'The target misses your altitude or compass limits during darkness.',
  obstruction_limits:'There is no confirmed gap through the entered obstructions during the geometric window.',
  no_favourable_forecast:'No favourable forecast overlaps this geometric opportunity.',
  below_one_minute:'The usable intervals are shorter than a whole-minute visit.',
  offline_data_out_of_range:'This night is outside the installed astronomy data range.',
  uncertain_coordinates:'The target coordinates are uncertain.',
  missing_coordinates:'The catalogue entry has no usable coordinates.',
};
const $=id=>document.getElementById(id);
const node=(tag,text,cls)=>{
  const item=document.createElement(tag);
  if(text!==undefined)item.textContent=text;
  if(cls)item.className=cls;
  return item;
};
function button(text,action) {
  const result=node('button',text);result.type='button';result.onclick=action;return result;
}
const filterLabel=value=>({ircut:'IR/CUT',lp:'LP'}[value]||'Filter at capture');
const capture=row=>filterLabel(row.filter)+(row.seconds?' · '+row.seconds+' s':' · Exposure at capture');
const field=row=>row.panel?'Panel '+row.panel:'Single field';
const sourceName=row=>row.revision?'Composition R'+row.revision:'Catalogue or personal target';

async function read(url,options={}) {
  const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(12000),...options});
  const data=await response.json();
  if(!response.ok)throw Error(data.error||'WISH data is unavailable. Sign in or retry.');
  return data;
}
function load() {
  const raw=localStorage.getItem(KEY);
  if(!raw)return {version:1,wishes:[]};
  if(raw.length>24000)throw Error('The saved WISH list exceeds its size limit. It has been preserved.');
  const data=JSON.parse(raw);
  if(data?.version!==1||!Array.isArray(data.wishes)||data.wishes.length>12||
     !data.wishes.every(row=>row&&typeof row.name==='string'&&typeof row.id==='string'&&row.priority in priorities))
    throw Error('The saved WISH list could not be read. It has been preserved.');
  return data;
}
export const readWishes=()=>load().wishes;
export function wishRequest(context,window,nights,policy,moon,selected) {
  const {site, selection, date, planId, planWindow, ...preferences}=context;
  if(!site)throw Error('Choose a configured site in Site & skyline before assessing.');
  if(!selected.length)throw Error('Select at least one photographic intention.');
  return {...preferences,site:[site.id,site.latitude,site.longitude,site.timezone,site.elevation_m??0],
    selection,window,nights,policy,moon,wishes:selected.map(({name,...row})=>row)};
}
export function wishApi(csrf,body,signal) {
  return read('/api/wish/v1',{method:'POST',signal,headers:{'Content-Type':'application/json',
    'X-OpenSeestar-CSRF':csrf||''},body:JSON.stringify(body)});
}
const identity=row=>JSON.stringify(row.kind==='project'?[row.project,row.goal]:[row.target,row.filter]);

export function installWish({context, csrf, transfer}) {
  const modal=$('desk-wish'), results=$('wish-results'), status=$('wish-status');
  const selection=$('wish-choice'), members=$('wish-member'), source=$('wish-source'), search=$('wish-search');
  let candidates=[], selected=[], generation=0, controller, busy=false, review, windowContext;
  const windowKey='asterielle.wish-availability.v1';
  const availability=()=>({date:$('wish-date').value,time:$('wish-start').value,end_time:$('wish-end').value,
    end_next_day:$('wish-next-day').checked,nights:$('wish-nights').valueAsNumber});
  function loadAvailability({site,planId,planWindow}){
    if(!planWindow?.date || !planWindow.time || !planWindow.end_time)return;
    const identity=JSON.stringify([planId,site?.id,site?.timezone,planWindow]);
    if(identity===windowContext)return;
    windowContext=identity;
    let draft;
    try{
      const saved=JSON.parse(sessionStorage.getItem(windowKey));
      if(saved?.identity===identity)draft=saved.window;
    }catch{/* The planning window is still available. */}
    const {date,time,end_time,end_next_day,nights}=draft??planWindow;
    $('wish-date').value=date;
    $('wish-start').value=time;
    $('wish-end').value=end_time;
    $('wish-next-day').checked=end_next_day===true;
    $('wish-nights').value=Number.isInteger(nights)&&nights>=1&&nights<=3?nights:1;
    clearReview();
  }
  const say=message=>{status.textContent=message;};
  const clearReview=()=>{review=null;results.replaceChildren();};
  function missing(error) {
    say(error.name==='TimeoutError'?'WISH timed out. Retry when local astronomy calculations are available.':error.message);
  }
  function currentList(){
    const host=$('wish-active');
    host.replaceChildren();
    const wishes=load().wishes;
    if(!wishes.length)host.append(node('li','Add a target, a saved field or a project objective to begin.'));
    for(const row of wishes){
      const item=node('li'), title=node('span',row.name), actions=node('span');
      const priority=node('select');
      priority.setAttribute('aria-label','Priority for '+row.name);
      priority.replaceChildren(...Object.entries(priorities).map(([key,label])=>new Option(label,key,key==row.priority,key==row.priority)));
      priority.onchange=()=>void change(rows=>{
        const existing=rows.find(old=>old.id===row.id);
        if(existing)existing.priority=Number(priority.value);
      });
      const remove=button('Remove wish',()=>void change(rows=>{
        const index=rows.findIndex(old=>old.id===row.id);
        if(index>=0)rows.splice(index,1);
      }));
      remove.setAttribute('aria-label','Remove wish for '+row.name);
      actions.append(priority,' ',remove);
      item.append(title,actions);host.append(item);
    }
    $('wish-run').disabled=!wishes.length||busy;
    $('wish-programme').disabled=!wishes.length||busy;
  }
  async function change(edit) {
    if(busy)return;
    try{
      await withPlanWrite(()=>{
        const raw=localStorage.getItem(KEY),data=load();
        edit(data.wishes);
        if(localStorage.getItem(KEY)!==raw)throw Error('Wishes changed in another tab. Review the latest list.');
        localStorage.setItem(KEY,JSON.stringify(data));
      });
      clearReview();currentList();say('Wish saved in this browser. Add another or request a programme.');
    }catch(error){missing(error);}
  }

  async function choices() {
    const token=++generation, type=source.value;
    selection.replaceChildren();members.replaceChildren();candidates=[];selected=[];
    $('wish-add-button').disabled=true;
    $('wish-search-label').hidden=$('wish-find').hidden=type!=='target';
    $('wish-capture').hidden=type==='project';
    $('wish-filter-label').hidden=$('wish-seconds-label').hidden=type==='project';
    $('wish-member-label').hidden=type==='target';
    if(type==='target'&&!search.value.trim())return;
    try{
      const records=type==='target'?(await read('/api/catalogue/v1/search?'+new URLSearchParams({q:search.value.trim(),page_size:20}))).targets:
        type==='project'?(await getProject()).projects.filter(row=>!row.archived):
        (await read('/api/framing/v1?list=1')).compositions;
      if(token!==generation)return;
      candidates=records.slice(0,200);
      selection.replaceChildren(...candidates.map(row=>new Option(
        row.name+(row.revision?' · R'+row.revision:'')+(type==='target'?' · '+row.id:''),row.id||row.field_id)));
      if(candidates.length)await membersForSelection();
      else say('No matching saved sources. Choose another source or search.');
    }catch(error){if(token===generation)missing(error);}
  }
  async function membersForSelection() {
    const token=++generation, type=source.value, id=selection.value;
    members.replaceChildren();selected=[];$('wish-add-button').disabled=true;
    if(!candidates.some(row=>(row.id||row.field_id)===id))return;
    try{
      if(type==='target'){
        $('wish-add-button').disabled=false;
        return;
      }
      if(type==='project'){
        const project=await getProject({id});
        if(token!==generation)return;
        selected=project.goals.filter(goal=>goal.remaining>0).map(goal=>({id:goal.id,
          label:[field(goal),capture(goal),formatDuration(goal.remaining)+' remaining'].join(' · '),
          name:project.name+' · '+field(goal)+' · '+filterLabel(goal.filter)}));
      }else{
        const {field:composition}=await read('/api/framing/v1?'+new URLSearchParams({field:id}));
        if(token!==generation)return;
        selected=(composition.mosaic?.panels||[composition]).map(record=>({
          id:record.field_id,label:record.number?'Panel '+record.number:'Single field',
          name:composition.name+' · R'+composition.revision+(record.number?' · Panel '+record.number:'')}));
      }
      if(token!==generation)return;
      members.replaceChildren(...selected.map(row=>new Option(row.label,row.id)));
      $('wish-add-button').disabled=!selected.length;
      if(!selected.length)say('This project has no unfinished objectives.');
    }catch(error){if(token===generation)missing(error);}
  }
  source.onchange=()=>void choices();
  selection.onchange=()=>void membersForSelection();
  search.oninput=()=>{if(source.value==='target'){generation++;selection.replaceChildren();$('wish-add-button').disabled=true;}};
  search.onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();void choices();}};
  $('wish-find').onclick=()=>void choices();
  $('wish-add').onsubmit=event=>{
    event.preventDefault();
    const type=source.value, chosen=candidates.find(row=>(row.id||row.field_id)===selection.value);
    const member=selected.find(row=>row.id===members.value);
    if(!chosen||type!=='target'&&!member)return;
    const row={id:newId(),kind:type,priority:Number($('wish-priority').value),name:member?.name||chosen.name};
    if(type==='project')Object.assign(row,{project:chosen.id,goal:member.id});
    else Object.assign(row,{target:member?.id||chosen.id,minutes:$('wish-minutes').valueAsNumber,
      filter:$('wish-filter').value||null,seconds:Number($('wish-seconds').value)||null});
    void change(rows=>{
      if(rows.some(previous=>identity(previous)===identity(row)))throw Error('This wish already exists for the selected filter.');
      if(rows.length>=12)throw Error('Keep up to 12 active wishes. Remove an intention before adding another.');
      rows.push(row);
    });
  };
  $('wish-programme').onclick=()=>{
    const form=$('wish-assess');
    if(!form.reportValidity())return;
    const input={...availability(),strict:$('wish-strict').checked,moon:$('wish-moon').checked};
    modal.close();
    document.querySelector('[data-desk-tool=desk-choreographer]')?.click();
    requestAnimationFrame(()=>document.dispatchEvent(new CustomEvent('asterielle:wish-programme',{detail:input})));
  };
  $('wish-weather').onclick=()=>{modal.close();document.querySelector('[data-desk-tool=desk-weather]')?.click();};

  function request() {
    const {nights,...window}=availability();
    return wishRequest(context(),window,nights,
      $('wish-strict').checked?'strict':'advisory',$('wish-moon').checked,readWishes());
  }
  const api=(body,signal)=>wishApi(csrf(),body,signal);
  function showAssessment(assessment) {
    const {data}=assessment, zone=data.timezone;
    const timestamp=siteClock(zone, {month:'short',day:'numeric',
      hour:'2-digit',minute:'2-digit',timeZoneName:'shortOffset'});
    results.replaceChildren(node('h3','Observing opportunities'),
      node('p',(data.mode==='simulator'?'Holodeck rehearsal · ':'')+data.site+' · '+zone+' · Forecast '+data.forecast_state+
        (data.forecast_source?' · '+data.forecast_source:''), 'small'),
      node('p','Visits can compete for the same time. SMART allocates time after handoff. Project goals advance through eligible acquisition evidence.'));
    for(const [index,night] of data.nights.entries()){
      const group=node('details',undefined,'wish-night');
      group.open=index===0;
      group.append(node('summary',timestamp.format(new Date(night.start))+' → '+timestamp.format(new Date(night.end))));
      const rows=node('ol'), choices=[];
      for(const row of night.rows){
        const item=node('li',undefined,'wish-objective'), title=node('strong',row.name+
          (row.kind==='project'?' · '+field(row):''));
        const sub=[priorities[row.priority]+' priority',sourceName(row),capture(row)];
        if(row.kind==='project'&&row.version)sub.push('Goals v'+row.version);
        item.append(title,node('p',sub.join(' · '),'small'));
        if(Number.isFinite(row.remaining)){
          const progress=row.kind==='project'?
            (row.accepted!==null?'Finalized '+(data.mode==='simulator'?'Holodeck':'physical')+' credit '+formatDuration(row.accepted):
              'Finalized project credit unavailable'):
            'Desired integration '+formatDuration(row.remaining)+' · no project tracking';
          item.append(node('p',row.kind==='project'?formatDuration(row.remaining)+' remaining · '+progress:progress,'small'));
        }
        if(row.problem){
          item.append(node('p',problems[row.problem]||('Opportunity unavailable · '+row.problem.replaceAll('_',' ')),'small'));
        }else{
          if(row.recommended_night) {
            const fit=row.favourable_seconds>=60?'Recommended night':
              row.uncertain_seconds>=60?'Best provisional night · weather unconfirmed':'Best geometric fit · forecast outside preferences';
            item.append(node('p',fit,'wish-recommended'));
          }else item.append(node('p','Preferred evening '+row.best_night,'small'));
          const reason=[formatDuration(row.longest_seconds)+' longest interval',
            row.later_nights===0?'No comparable later window':'Comparable later nights '+row.later_nights];
          if(!row.confirmed_clearance)reason.push('Obstruction clearance unverified');
          if(row.intervals.length>1)reason.push(row.intervals.length+' disjoint windows');
          item.append(node('p',reason.join(' · '),'small'));
          const pick=node('input');pick.type='checkbox';
          const label=node('label');
          label.append(pick,node('span','Select '+row.name+(row.kind==='project'?' '+field(row):'')+' · '+row.suggested_minutes+' min request'));
          item.append(label);choices.push({pick,row});
        }
        if(Number.isFinite(row.geometry_seconds)){
          const detail=node('details');
          detail.append(node('summary','Intervals and evidence'),node('p',[
            formatDuration(row.geometry_seconds)+' geometric',
            formatDuration(row.favourable_seconds)+' favourable',
            formatDuration(row.adverse_seconds)+' outside weather preferences',
            formatDuration(row.uncertain_seconds)+' weather uncertain'].join(' · '),'small'));
          if(row.blocked_seconds||row.unknown_clearance_seconds)detail.append(node('p',[
            formatDuration(row.blocked_seconds)+' blocked',formatDuration(row.unknown_clearance_seconds)+' unverified clearance'].join(' · '),'small'));
          if(row.weather_reasons.length)detail.append(node('p',row.weather_reasons.map(reason=>reason.replaceAll('_',' ')).join(' · '),'small'));
          if(Number.isFinite(row.peak_altitude))detail.append(node('p','Sampled altitude up to '+row.peak_altitude.toFixed(1)+'°','small'));
          if(row.moon_samples)detail.append(node('p',row.moon_separation===null?'Moon below the geometric horizon in these samples.':
            'Closest sampled separation with the Moon up '+row.moon_separation.toFixed(1)+'°. This describes geometry.','small'));
          for(const [a,b] of row.intervals)detail.append(node('p',timestamp.format(new Date(a))+' → '+timestamp.format(new Date(b)),'small'));
          item.append(detail);
        }
        rows.append(item);
      }
      const preview=node('div'), controls=node('div',undefined,'wish-toolbar');
      const reviewButton=button('Review selected visits',()=>{
        preview.replaceChildren();
        const selected=choices.filter(choice=>choice.pick.checked).map(choice=>choice.row);
        if(!selected.length){say('Select at least one objective for this night.');return;}
        const projects=new Set(selected.map(row=>row.project||null));
        if(projects.size!==1){say('Select ordinary wishes together or objectives from one project. Each linked project uses its own review.');return;}
        say('Review the window, visit identities and requests before creating the plan.');
        const list=node('ul');
        for(const row of selected)list.append(node('li',row.name+' · '+(row.kind==='project'?field(row)+' · ':'')+
          capture(row)+' · '+row.suggested_minutes+' min request'));
        const create=button(selected[0].project?'Create plan and review project links':'Create Mission Control plan',async ()=>{
          if(busy)return;
          if(choices.filter(choice=>choice.pick.checked).map(choice=>choice.row).some((row,i)=>row!==selected[i])||
             choices.filter(choice=>choice.pick.checked).length!==selected.length){
            say('Selection changed. Review selected visits again.');return;
          }
          busy=true;create.disabled=true;say('Checking the current site, survey, forecast and objectives…');
          const verify=async()=>{
            if(JSON.stringify(request())!==assessment.payload)
              throw Error('Wishes or preferences changed. Assess the nights again.');
            const ends=selected.map(row=>Date.parse(row.intervals.at(-1)[1]));
            await api({action:'verify',request:JSON.parse(assessment.payload),revision:data.revision,assessed_at:data.assessed_at,
              valid_before:new Date(Math.min(...ends)).toISOString()},AbortSignal.timeout(12000));
          };
          try{
            await verify();
            await transfer({selected,night,assessment:data,request:JSON.parse(assessment.payload),verify});
            clearReview();
          }catch(error){missing(error);}
          finally{busy=false;create.disabled=false;}
        });
        preview.append(node('h4','Proposed unscheduled visits'),list,node('p','This creates a separate plan for the selected night. Review and allocate the visits in Mission Control.'),create);
        create.focus();
      });
      reviewButton.disabled=!choices.length;
      controls.append(reviewButton);group.append(rows,controls,preview);results.append(group);
    }
  }
  $('wish-assess').onsubmit=async event=>{
    event.preventDefault();
    if(busy)return;
    try{
      const options=request(), payload=JSON.stringify(options);
      controller?.abort();controller=new AbortController();
      const active=controller;
      busy=true;currentList();clearReview();say('Assessing each night with the existing astronomy and site data…');
      const data=await api({action:'assess',request:options},AbortSignal.any([active.signal,AbortSignal.timeout(180000)]));
      if(active.signal.aborted)return;
      if(payload!==JSON.stringify(request()))throw Error('Wishes or preferences changed during assessment. Assess the nights again.');
      review={data,payload};showAssessment(review);say('Night assessment ready. Review opportunities before creating a plan.');
    }catch(error){if(error.name!=='AbortError')missing(error);}
    finally{busy=false;try{currentList();}catch(error){missing(error);}}
  };
  for(const id of ['wish-start','wish-end']){
    $(id).addEventListener('change',()=>{
      if($('wish-start').value && $('wish-end').value)
        $('wish-next-day').checked=$('wish-end').value<=$('wish-start').value;
    });
  }
  $('wish-assess').onchange=event=>{
    if(windowContext&&['wish-date','wish-start','wish-end','wish-next-day','wish-nights'].includes(event.target.id)){
      try{sessionStorage.setItem(windowKey,JSON.stringify({identity:windowContext,window:availability()}));}
      catch{/* Current entries stay available in the dialog. */}
    }
    if(review){clearReview();say('Observing preferences changed. Assess the nights again.');}
  };
  window.addEventListener('storage',event=>{
    if(event.key!==KEY)return;
    clearReview();
    try{currentList();say('Wishes changed in another tab. Assess the nights again.');}catch(error){missing(error);}
  });
  modal.addEventListener('close',()=>controller?.abort());
  new MutationObserver(()=>{
    if(!modal.open)return;
    try{
      const current=context(), {site}=current;
      loadAvailability(current);
      $('wish-site').textContent=site?site.name+' · '+site.timezone:'Choose an observing site in Mission Control.';
      currentList();
      if(source.value!=='target'&&!candidates.length)void choices();
    }catch(error){missing(error);}
  }).observe(modal,{attributes:true,attributeFilter:['open']});
  $('wish-add-button').disabled=true;
}
