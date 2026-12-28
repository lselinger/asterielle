// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {formatDuration,newId,withPlanWrite} from '/planner-model.js';
import {readWishes,wishApi,wishRequest} from '/wish.js';
import {acquisitionCadenceLabel} from '/acquisition-budget.js';
import {compareProgrammes,PROGRAMME_VERSION} from '/night-programme.js';

const KEY='asterielle.night-programme.v1';
const WISHES='asterielle.wishes.v1';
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
const when=Date.parse;
const name=row=>row.name+(row.panel&&row.project?' · Panel '+row.panel:'');
const capture=row=>[({lp:'LP',ircut:'IR/CUT'})[row.filter]||'Filter to review',
  row.seconds?row.seconds+' s subs':'Subexposure to review'].join(' · ');
const rawSaved=()=>localStorage.getItem(KEY);

function saved() {
  const raw=rawSaved();
  if(!raw)return null;
  if(raw.length>240000)throw Error('The saved programme exceeds its storage bound. Its contents were preserved.');
  const record=JSON.parse(raw);
  if(record?.version!==PROGRAMME_VERSION||!Array.isArray(record.programme?.nights)||
     !Array.isArray(record.input?.request?.wishes)||typeof record.handoffs!=='object'||!record.handoffs)
    throw Error('The saved programme could not be read. Its contents were preserved.');
  return record;
}

async function save(record,expected){
  return withPlanWrite(()=>{
    if(rawSaved()!==expected)throw Error('The saved programme changed in another browser tab. Review it before continuing.');
    const raw=JSON.stringify(record);
    if(raw.length>240000)throw Error('The reviewed programme is too large to save in this browser.');
    localStorage.setItem(KEY,raw);
    return raw;
  });
}
function allocate(input,signal) {
  return new Promise((resolve,reject)=>{
    signal.throwIfAborted();
    const worker=new Worker('/night-programme.js',{type:'module'});
    const timer=setTimeout(()=>finish(reject,Error('SMART ran out of review time. Choose fewer wishes or evenings.')),45000);
    const cancel=()=>finish(reject,signal.reason);
    function finish(callback,value){
      clearTimeout(timer);worker.terminate();signal.removeEventListener('abort',cancel);callback(value);
    }
    signal.addEventListener('abort',cancel,{once:true});
    worker.onmessage=({data})=>data.error?finish(reject,Error(data.error)):finish(resolve,data.programme);
    worker.onerror=()=>finish(reject,Error('The SMART programme worker could not complete the assessment.'));
    worker.postMessage(input);
  });
}
function diagram(night,stamp){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg');
  svg.classList.add('choreo-timeline');
  svg.setAttribute('viewBox','0 0 680 75');
  svg.setAttribute('role','img');
  svg.setAttribute('aria-label','Chronological night preview. Visits and estimated overhead are listed below.');
  const start=when(night.start_utc),end=when(night.end_utc);
  const x=time=>12+656*(when(time)-start)/(end-start);
  function shape(tag,attrs,text){
    const item=document.createElementNS(ns,tag);
    for(const [key,value] of Object.entries(attrs))item.setAttribute(key,value);
    if(text)item.textContent=text;
    svg.append(item);
    return item;
  }
  shape('rect',{x:12,y:21,width:656,height:24,rx:4,class:'choreo-track'});
  for(const [i,visit] of night.visits.entries()){
    const prefix=x(visit.preparation_start_utc), left=x(visit.start_utc),right=x(visit.end_utc);
    if(left>prefix)shape('rect',{x:prefix,y:23,width:left-prefix,height:20,class:'choreo-overhead'});
    const block=shape('rect',{x:left,y:23,width:right-left,height:20,
      class:visit.weather==='favourable'?'choreo-window':'choreo-provisional'});
    const title=document.createElementNS(ns,'title');
    title.textContent=name(visit)+' · '+stamp(visit.start_utc)+' → '+stamp(visit.end_utc);block.append(title);
    if(right-left>15)shape('text',{x:(left+right)/2,y:16,'text-anchor':'middle'},String(i+1));
  }
  if(night.finalization_ms){
    const finish=x(night.finalization_start_utc||night.visits.at(-1).end_utc);
    shape('rect',{x:finish,y:23,width:656*night.finalization_ms/(end-start),height:20,class:'choreo-overhead'});
  }
  shape('text',{x:12,y:66},stamp(night.start_utc));
  shape('text',{x:668,y:66,'text-anchor':'end'},stamp(night.end_utc));
  return svg;
}

export function installChoreographer({context,csrf,handoff}) {
  const modal=$('desk-choreographer'), draftHost=$('choreo-review'), savedHost=$('choreo-saved');
  const status=$('choreo-status'), choices=$('choreo-wishes'), form=$('choreo-form');
  const evenings=[...form.querySelectorAll('[data-choreo-night]')];
  const estimates=[...form.querySelectorAll('[data-choreo-estimate]')];
  const windowFields=['choreo-date','choreo-start','choreo-end','choreo-late'];
  let proposal, controller, busy=false, loaded=false, windowOverride=false, inheritedRevision;
  function windowRevision({site,planId,planWindow}){
    const {simulated_at,...siteIdentity}=site||{};
    return JSON.stringify([planId,siteIdentity,planWindow]);
  }
  function showWindow({date,time,end_time,end_next_day}){
    $('choreo-date').value=date;
    $('choreo-start').value=time;
    $('choreo-end').value=end_time;
    $('choreo-late').checked=end_next_day;
  }
  function syncWindow(current){
    const revision=windowRevision(current);
    if(revision===inheritedRevision)return;
    const changed=inheritedRevision!==undefined;
    inheritedRevision=revision;
    clearProposal();
    if(!windowOverride&&current.planWindow?.date){
      showWindow(current.planWindow);
      if(!changed)for(const option of evenings)option.checked=option.dataset.choreoNight==='0';
    }
    if(changed)say(windowOverride
      ? 'Mission Control changed. Your chosen availability is retained. Review it before proposing again.'
      : 'Mission Control changed. Availability refreshed. Propose the programme again.');
  }
  function report(error){status.textContent=error.name==='TimeoutError'?'Local assessment timed out. Try fewer wishes or evenings.':error.message;}
  const say=text=>{status.textContent=text;};
  const localTime=zone=>{
    const formatter=siteClock(zone, {month:'short',day:'numeric',
      hour:'2-digit',minute:'2-digit',timeZoneName:'shortOffset'});
    return instant=>formatter.format(new Date(instant));
  };
  function paintWishes(selected) {
    const old=[...choices.querySelectorAll('input')];
    const picks=selected||old.filter(item=>item.checked).map(item=>item.value);
    const ought=readWishes();
    choices.replaceChildren(...ought.map(row=>{
      const label=node('label',undefined,'check-label'),input=node('input');
      input.type='checkbox';input.value=row.id;input.checked=(selected||old.length)?picks.includes(row.id):true;
      label.append(input,' ',row.name+' · '+({1:'Flexible',2:'Normal',3:'High'})[row.priority]);return label;
    }));
    if(!ought.length)choices.append(node('p','Add an intention in WISH before proposing a programme.'));
    $('choreo-assess').disabled=!ought.length||busy;
  }
  function currentInput() {
    const selected=[...choices.querySelectorAll('input:checked')].map(input=>input.value);
    const selectedNights=evenings.filter(input=>input.checked).map(input=>Number(input.dataset.choreoNight));
    if(!selectedNights.length)throw Error('Select at least one evening.');
    const window={date:$('choreo-date').value,time:$('choreo-start').value,end_time:$('choreo-end').value,
      end_next_day:$('choreo-late').checked};
    const policy=$('choreo-strict').checked?'strict':'advisory';
    return {request:wishRequest(context(),window,Math.max(...selectedNights)+1,policy,$('choreo-moon').checked,
      readWishes().filter(row=>selected.includes(row.id))),selectedNights,
      estimates:Object.fromEntries(estimates.map(input=>[input.dataset.choreoEstimate,input.valueAsNumber]))};
  }
  function loadInputs(input) {
    const {request}=input;
    windowOverride=true;
    showWindow(request.window);
    $('choreo-moon').checked=request.moon;
    $('choreo-strict').checked=request.policy==='strict';
    for(const option of evenings)option.checked=input.selectedNights.includes(Number(option.dataset.choreoNight));
    for(const field of estimates)field.value=input.estimates[field.dataset.choreoEstimate];
    paintWishes(request.wishes.map(row=>row.id));
  }
  function withStatus(action) {
    return async event=>{
      if(busy)return;
      const button=event.currentTarget;
      button.disabled=true;busy=true;
      try{await action();}
      catch(error){report(error);}
      finally{busy=false;button.disabled=false;}
    };
  }
  function clearProposal() {proposal=null;draftHost.replaceChildren();}

  async function verify(record,visits) {
    const original=record.input.request;
    const selected=readWishes().filter(row=>original.wishes.some(intention=>intention.id===row.id));
    const fresh=wishRequest(context(),original.window,original.nights,original.policy,original.moon,selected);
    if(JSON.stringify(fresh)!==JSON.stringify(original))
      throw Error('The selected wishes, site or planning preferences changed. Reassess the programme.');
    const first=Math.min(...visits.map(visit=>when(visit.start_utc)));
    if(!Number.isFinite(first))throw Error('This programme has no visit ready for review.');
    await wishApi(csrf(),{action:'verify',request:original,revision:record.programme.assessment_revision,
      assessed_at:record.assessed_at,valid_before:new Date(first+60000).toISOString()},AbortSignal.timeout(12000));
  }
  function changesPanel(previous,programme,stamp) {
    const {reasons,changes}=compareProgrammes(previous,programme);
    if(!previous)return;
    const details=node('details');
    details.open=changes.length>0;
    details.append(node('summary','Changes from the saved programme · '+changes.length));
    if(reasons.length)details.append(node('p',reasons.join(' · '),'choreo-note'));
    if(!changes.length)details.append(node('p','The refreshed allocation matches the saved programme.'));
    const list=node('ul');
    for(const row of changes){
      const times=intervals=>intervals.map(([a,b])=>stamp(a)+' → '+stamp(b)).join(', ')||'Unassigned';
      list.append(node('li',row.name+' · '+times(row.before)+' → '+times(row.after)));
    }
    details.append(list);return details;
  }
  function present(programme,host) {
    const stamp=localTime(programme.timezone);
    host.append(node('p',[(programme.mode==='simulator'?'Holodeck rehearsal':null),programme.site,
      programme.timezone,'Forecast '+programme.forecast_state].filter(Boolean).join(' · '),'small'));
    const goals=new Map(programme.objectives.map(row=>[row.id,row]));
    for(const [index,night] of programme.nights.entries()){
      const card=node('details',undefined,'choreo-night');
      card.open=index===0;
      const wall=night.visits.reduce((sum,visit)=>sum+visit.wall_seconds,0);
      card.append(node('summary',stamp(night.start_utc)+' · '+night.visits.length+
        (night.visits.length===1?' visit · ':' visits · ')+formatDuration(wall)+' wall time'));
      if(!night.visits.length)card.append(node('p','No visits meet the selected limits and available time for this evening.','choreo-empty'));
      else {
        card.append(diagram(night,stamp),node('p','Blue · favourable forecast. Sand · forecast unconfirmed. Violet · estimated overhead.','small'));
        const list=node('ol',undefined,'choreo-table');
        for(const visit of night.visits){
          const item=node('li',undefined,'choreo-visit'), project=visit.project?
            ' · Goals v'+visit.objective_version:'';
          const overhead=Object.values(visit.transition).filter(value=>Number.isFinite(value)).reduce((sum,v)=>sum+v,0);
          item.append(node('strong',name(visit)),node('p',stamp(visit.start_utc)+' → '+stamp(visit.end_utc)+
            ' · '+formatDuration(visit.wall_seconds)+' wall time · '+capture(visit)+
            (visit.composition_revision?' · Composition R'+visit.composition_revision:'')+project,'small'));
          const reasons=[visit.scarce?'Scarce opportunity':null,visit.weather==='favourable'?'Favourable forecast':'Weather unconfirmed',
            visit.clearance==='unknown'?'Clearance unverified':null,overhead?'Transition estimate '+formatDuration(overhead/1000):null,
            visit.cadence?acquisitionCadenceLabel(visit.cadence):null,
            visit.deferred_settings.length?'Settings to review before execution readiness':null].filter(Boolean);
          item.append(node('p',reasons.join(' · '),'small'));
          const limits=node('details');
          limits.append(node('summary','Timing and completion criteria'),node('p',
            'Eligible start '+stamp(visit.earliest_start_utc)+' through '+stamp(visit.latest_start_utc)+
            ' at this duration. Estimated preparation starts '+stamp(visit.preparation_start_utc)+'.','small'));
          if(visit.integration_ceiling_seconds!==null)limits.append(node('p','Estimated integration ceiling '+
            formatDuration(visit.integration_ceiling_seconds)+'. Expected accepted integration is unknown.','small'));
          limits.append(node('p',visit.completion,'small'));item.append(limits);list.append(item);
        }
        card.append(list,node('p','Finalization reserve '+formatDuration(night.finalization_ms/1000),'small'));
      }
      const idle=node('details');
      idle.append(node('summary','Idle intervals and alternative opportunities'));
      for(const gap of night.idle){
        const names=gap.eligible.map(id=>name(goals.get(id))).join(', ');
        idle.append(node('p',stamp(gap.start_utc)+' → '+stamp(gap.end_utc)+' · '+
          (names?'Review '+names:'No selected opportunity of a whole minute'),'small'));
      }
      const affected=programme.objectives.filter(row=>row.by_night.some(e=>e.date===night.window.date&&
        (e.blocked_seconds||e.adverse_seconds||e.problem)));
      for(const row of affected){
        const detail=row.by_night.find(e=>e.date===night.window.date);
        idle.append(node('p',[name(row),detail.problem?.replaceAll('_',' '),
          detail.blocked_seconds?formatDuration(detail.blocked_seconds)+' obstructed':null,
          detail.adverse_seconds?formatDuration(detail.adverse_seconds)+' outside weather limits':null,
          ...detail.weather_reasons.map(reason=>reason.replaceAll('_',' '))].filter(Boolean).join(' · '),'small'));
      }
      card.append(idle);host.append(card);
    }
    const goalsPanel=node('details');
    goalsPanel.append(node('summary','Remaining objectives'));
    for(const row of programme.objectives){
      const remainder=row.remaining_seconds===null?'Remaining time unavailable':formatDuration(row.remaining_seconds)+' remaining';
      const credit=row.accepted_seconds===null?'':(' · '+formatDuration(row.accepted_seconds)+
        (programme.mode==='simulator'?' finalized Holodeck credit':' device-verified integration'));
      const nominal=Number.isFinite(row.nominal_accepted_seconds)?
        ' · '+formatDuration(row.nominal_accepted_seconds)+' nominal accepted · '+
        formatDuration(row.nominal_remaining_seconds)+' nominal remaining for manual planning':'';

      const reason=!row.remaining_seconds?'':row.remaining_seconds<60&&programme.mode==='simulator'?' · Below the whole-minute allocation minimum':
        !row.eligible_seconds?' · No compatible time in the selected windows':
        (row.proposed_integration_ceiling_seconds??row.proposed_wall_seconds)<row.remaining_seconds?' · Some work remains after the proposed allocations':'';
      goalsPanel.append(node('p',name(row)+' · '+remainder+credit+nominal+' · '+formatDuration(row.proposed_wall_seconds)+' proposed wall time'+reason,'small'));
    }
    host.append(goalsPanel);
  }

  function download(record){
    const blob=new Blob([JSON.stringify(record.programme,null,2)+'\n'],{type:'application/json'});
    const url=URL.createObjectURL(blob),link=node('a');link.href=url;link.download='asterielle-observing-programme.json';
    link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function paintSaved(){
    const record=saved(), expected=rawSaved();
    savedHost.replaceChildren();
    if(!record)return;
    const panel=node('details');panel.open=!proposal;
    panel.append(node('summary','Saved observing programme'));
    present(record.programme,panel);
    const actions=node('div',undefined,'wish-toolbar');
    actions.append(button('Reassess saved programme',()=>{loadInputs(record.input);form.requestSubmit();}),
      button('Download programme JSON',()=>download(record)));
    const magic=node('a','Review programme in MAGIC');
    magic.href='/magic';actions.append(magic);
    panel.append(actions);
    for(const night of record.programme.nights.filter(n=>n.visits.length)){
      const date=night.window.date, previous=record.handoffs[date];
      const row=node('div',undefined,'wish-toolbar');
      row.append(node('span',date+(previous?.complete?' · Transferred to Mission Control':previous?' · Project links awaiting confirmation':'')));
      const title=previous?.complete?'Open Mission Control plan':previous?'Resume night handoff':'Transfer '+date+' to Mission Control';
      row.append(button(title,withStatus(async()=>{
        if(rawSaved()!==expected)throw Error('The saved programme changed. Reopen Night Choreographer.');
        if(previous?.complete){await handoff.open(previous.plan.id);modal.close();return;}
        let pending=previous, current=record, raw=expected;
        const verifyNight=async()=>{
          if(rawSaved()!==raw)throw Error('The saved programme changed during the handoff.');
          await verify(record,night.visits);
          if(rawSaved()!==raw)throw Error('The saved programme changed during the handoff.');
        };
        if(!pending){
          await verifyNight();
          pending=await handoff.prepare(record,night);
          current={...record,handoffs:{...record.handoffs,[date]:pending}};
          raw=await save(current,expected);
        }
        try{
          const check=()=>{if(rawSaved()!==raw)throw Error('The saved programme changed during the handoff.');};
          await handoff.apply(pending,record,night,verifyNight,check);
          current={...current,handoffs:{...current.handoffs,[date]:{complete:true,plan:{id:pending.plan.id}}}};
          await save(current,raw);
          modal.close();
        }catch(error){
          paintSaved();throw error;
        }
      })));
      if(previous&&!previous.complete)row.append(button('Keep any created plan for manual review',withStatus(async()=>{
        const handoffs={...record.handoffs};
        delete handoffs[date];
        await save({...record,handoffs},expected);
        paintSaved();
        say('The programme handoff was released. Any created Mission Control plan and linked records were retained.');
      })));
      panel.append(row);
    }
    savedHost.append(panel);
  }

  function paintProposal(record,base,previous,revision) {
    draftHost.replaceChildren(node('h3','Proposed observing programme'));
    const stamp=localTime(record.programme.timezone);
    const changes=changesPanel(previous?.programme,record.programme,stamp);
    if(changes)draftHost.append(changes);
    present(record.programme,draftHost);
    const approve=button('Save reviewed programme',withStatus(async()=>{
      if(windowRevision(context())!==revision||JSON.stringify(currentInput())!==JSON.stringify(record.input))
        throw Error('Observer preferences changed. Propose the programme again.');
      if(previous&&Object.values(previous.handoffs).some(h=>!h.complete))
        throw Error('Resume or release the pending handoff before replacing the saved programme.');
      await verify(record,record.programme.nights.flatMap(night=>night.visits));
      if(windowRevision(context())!==revision||JSON.stringify(currentInput())!==JSON.stringify(record.input))
        throw Error('Observer preferences changed during review.');
      await save(record,base);clearProposal();paintSaved();
      say('Reviewed programme saved in this browser. Transfer an evening when ready.');
    }));
    approve.disabled=!record.programme.nights.some(night=>night.visits.length);
    draftHost.append(approve);
  }
  form.onsubmit=async event=>{
    event.preventDefault();
    if(busy)return;
    try{
      const current=context();
      syncWindow(current);
      const revision=windowRevision(current);
      const input=currentInput(), previous=saved(), base=rawSaved();
      busy=true;$('choreo-assess').disabled=true;clearProposal();
      controller?.abort();const active=controller=new AbortController();
      say('Calculating WISH opportunities and coordinating visits with SMART…');
      const data=await wishApi(csrf(),{action:'assess',request:input.request},
        AbortSignal.any([active.signal,AbortSignal.timeout(180000)]));
      const programme=await allocate([data,input.selectedNights,input.estimates],active.signal);
      const {policy,limits,moon,minimum_altitude,sectors}=input.request;
      programme.constraints={weather_policy:policy,weather_limits:limits,moon_preference:moon,minimum_altitude,sectors};
      if(windowRevision(context())!==revision||JSON.stringify(currentInput())!==JSON.stringify(input)||base!==rawSaved())
        throw Error('Wishes, preferences or the saved programme changed during assessment. Propose it again.');
      proposal={version:PROGRAMME_VERSION,id:newId(),input,programme,assessed_at:data.assessed_at,handoffs:{}};
      paintProposal(proposal,base,previous,revision);paintSaved();
      $('choreo-options').open=false;
      say('Proposal ready. Review the nights and save when satisfied.');
    }catch(error){
      if(error.name!=='AbortError'){$('choreo-options').open=true;report(error);}
    }
    finally{busy=false;$('choreo-assess').disabled=!choices.querySelector('input');}
  };
  form.onchange=event=>{
    if(windowFields.includes(event.target.id))windowOverride=true;
    if(proposal){clearProposal();say('Preferences changed. Propose the programme again.');}
  };
  $('choreo-use-plan-window').onclick=()=>{
    const current=context();
    if(!current.planWindow?.date){say('Choose an observing window in Mission Control first.');return;}
    windowOverride=false;
    inheritedRevision=windowRevision(current);
    showWindow(current.planWindow);
    clearProposal();
    say('Using the Mission Control observing window.');
  };
  document.addEventListener('asterielle:wish-programme',event=>{
    const input=event.detail;
    clearProposal();
    windowOverride=true;
    showWindow(input);
    $('choreo-strict').checked=input.strict;
    $('choreo-moon').checked=input.moon;
    for(const option of evenings)option.checked=Number(option.dataset.choreoNight)<input.nights;
    paintWishes(readWishes().map(row=>row.id));
    say('Assessing your wishes and availability.');
    form.requestSubmit();
  });
  $('choreo-wish').onclick=()=>{modal.close();document.querySelector('[data-desk-tool=desk-wish]')?.click();};
  $('choreo-weather').onclick=()=>{modal.close();document.querySelector('[data-desk-tool=desk-weather]')?.click();};
  modal.addEventListener('close',()=>controller?.abort());
  new MutationObserver(()=>{
    if(!modal.open)return;
    try{
      const current=context(), {site}=current;
      $('choreo-site').textContent=site?site.name+' · '+site.timezone:'Choose an observing site in Mission Control.';
      const record=saved();
      if(!loaded&&record)loadInputs(record.input);
      else paintWishes();
      syncWindow(current);
      paintSaved();loaded=true;
    }catch(error){report(error);}
  }).observe(modal,{attributes:true,attributeFilter:['open']});
  window.addEventListener('storage',event=>{
    if(![KEY,WISHES].includes(event.key))return;
    clearProposal();
    if(!modal.open)return;
    try{paintWishes();paintSaved();say('The wishes or saved programme changed in another tab. Review the current version.');}
    catch(error){report(error);}
  });
}
