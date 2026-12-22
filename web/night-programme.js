// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {acquisitionCadence,acquisitionCapacity,acquisitionWall} from '/acquisition-budget.js';
import {MIN_BLOCK,solveIntervals} from '/smart-intervals.js';
import {continuousIntervals,intersectIntervals,scheduleIntervals,scheduleStart} from '/planner-model.js';

export const PROGRAMME_VERSION=1;
const MIN=MIN_BLOCK, parse=Date.parse, utc=ms=>new Date(ms).toISOString();
const duration=([a,b])=>b-a;
const whenInPast=(visit,clock)=>parse(visit.end_utc)<=parse(clock);
const scheduled=visit=>[parse(visit.start_utc),parse(visit.end_utc)];
const sum=rows=>rows.reduce((total,row)=>total+duration(row),0);
const floor=value=>Math.floor(value/MIN)*MIN;
const isoIntervals=rows=>rows.map(([a,b])=>[utc(a),utc(b)]);
const toIntervals=rows=>scheduleIntervals(rows.map(([a,b])=>({start:{utc:a},end:{utc:b}})));

function subtract(base, cut) {
  let result=base;
  for(const [a,b] of cut)result=result.flatMap(([lo,hi])=>{
    if(hi<=a||b<=lo)return [[lo,hi]];
    return [[lo,Math.max(lo,a)],[Math.min(b,hi),hi]].filter(([s,e])=>s<e);
  });
  return result;
}

function transition(prior,next,estimates) {
  if(!prior||!next||prior.night!==next.night)return {target_ms:0,filter_ms:0};
  const target=prior.target!==next.target;
  const filter=prior.filter!==next.filter||((prior.filter===null||next.filter===null)&&prior.group!==next.group);
  return {target_ms:target?estimates.target*MIN:0,filter_ms:filter?estimates.filter*MIN:0};
}

function build(assessment,selectedNights,estimates,observing,prepared,defaultFilter) {
  if(!selectedNights.length||
    !Object.values(estimates).every(time=>Number.isInteger(time)&&time>=0&&time<=20))
    throw Error('Choose at least one evening and overhead estimates from 0 to 20 whole minutes.');
  const nights=assessment.nights.filter((_,i)=>selectedNights.includes(i)).map(night=>{
    const start=parse(night.start),end=parse(night.end);
    const setup_ms=prepared?.night===night.window.date?0:estimates.setup*MIN;
    return {...night,start,end,setup_ms,available_start:Math.max(observing,start)+setup_ms,
      available_end:end-estimates.finish*MIN,visits:[]};
  });
  const groups=new Map();
  const jobs=[];
  for(const night of nights){
    const band=[[night.available_start,night.available_end]];
    for(const [rank,row] of night.rows.entries()){
      const group=groups.get(row.id)||{row,night_count:0,candidates:[],eligible_ms:0};
      groups.set(row.id,group);
      const cadence=acquisitionCadence(assessment.mode,row.seconds);
      const sample=cadence ? cadence.sub*1000 : MIN;
      const budget=Math.floor(row.remaining*1000/sample)*sample;
      const minimum=Math.max(MIN,acquisitionWall(sample,cadence,MIN));
      if(row.problem||budget<sample)continue;
      const geometry=continuousIntervals(intersectIntervals(toIntervals(row.intervals),band));
      const split=state=>continuousIntervals(intersectIntervals(geometry,toIntervals(
        row.weather_intervals.filter(i=>i[2]===state).map(i=>i.slice(0,2)))));
      const good=split('favourable'), adverse=split('unfavourable');
      const eligible=[...good.map(span=>({span,weather:'favourable'})),
        ...subtract(subtract(geometry,good),adverse).map(span=>({span,weather:'unconfirmed'}))]
        .filter(({span})=>duration(span)>=minimum).sort((a,b)=>a.span[0]-b.span[0]);
      group.candidates.push({night:night.window.date,clearance:row.clearance,problem:null,
        intervals:eligible.map(({span,weather})=>[...isoIntervals([span])[0],weather])});
      if(!eligible.length)continue;
      group.night_count++;
      group.eligible_ms+=sum(eligible.map(({span})=>span));
      for(const {span,weather} of eligible){
        const wall=acquisitionWall(budget,cadence,MIN);
        jobs.push({id:row.id+'@'+night.window.date+':'+span[0],group:row.id,target:row.target,
          night:night.window.date,filter:row.filter??defaultFilter,goal:Math.min(wall,720*MIN,floor(duration(span))),
          budget,minimum,cadence,request:wall,windows:[span],peak:span[0],altitude:()=>0,
          moon:row.lunar_preference,peak_altitude:row.peak_altitude,clearance:row.clearance,
          priority:row.priority,rank,row,weather});
      }
    }
  }
  if(jobs.length>96)throw Error('There are more than 96 usable intervals. Choose fewer wishes or evenings.');
  for(const job of jobs){
    const {night_count,eligible_ms}=groups.get(job.group);
    job.scarce=night_count===1||eligible_ms<job.request*2;
  }
  return {nights,groups,jobs};
}

function scoring(estimates,prepared) {
  const gap=(a,b)=>Object.values(transition(a??prepared,b,estimates)).reduce((sum,v)=>sum+v,0);
  return {gap,wall:(job,left)=>acquisitionWall(left,job.cadence,MIN),
  spent:(job,wall,left)=>Math.min(left,acquisitionCapacity(wall,job.cadence)),
  longest:(job,cursor,budget)=>Math.min(budget,floor(Math.max(
    0,...job.windows.map(([a,b])=>b-Math.max(a,cursor))))),
  score(path){
    const priority=[0,0,0,0,0,0], used=new Map();
    let favourable=0, uncertainClearance=0,lunar=0,altitude=0,cost=0,switches=0,placement=0;
    for(const [index,{job,start,end}] of path.entries()){
      const time=end-start, tier=(3-job.priority)*2, prev=path[index-1]?.job;
      const prior=used.get(job.group)??0;
      const integrations=Math.min(job.budget-prior,acquisitionCapacity(time,job.cadence));
      used.set(job.group,prior+integrations);
      priority[tier+1]+=integrations;
      if(job.scarce)priority[tier]+=integrations;
      if(job.weather==='favourable')favourable+=time;
      if(job.clearance==='unknown')uncertainClearance+=time;
      lunar+=Math.round((job.moon??1)*100)*time;
      altitude+=Math.round(job.peak_altitude??0)*time;
      cost+=gap(prev,job);
      if(prev&&(prev.target!==job.target||prev.filter!==job.filter))switches++;
      placement+=Math.floor((start-path[0].start)/MIN);
    }
    return [...priority,favourable,-uncertainClearance,-cost,-switches,-path.length,-lunar,altitude,-placement];
  }};
}

function validate(blocks,jobs,policy,startFloor) {
  const seen=new Set(), usage=new Map(), canonical=new Map(jobs.map(job=>[job.id,job]));
  for(const [index,{job,start,end}] of blocks.entries()){
    const previous=usage.get(job.group)??0;
    const credit=policy.spent(job,end-start,job.budget-previous);
    const used=previous+credit;
    if(canonical.get(job.id)!==job||seen.has(job.id)||!Number.isSafeInteger(start)||
       !Number.isSafeInteger(end)||end-start<job.minimum||credit<=0||used>job.budget||
       !job.windows.some(([a,b])=>a<=start&&end<=b)||
       start<(blocks[index-1]?.end??startFloor)+policy.gap(blocks[index-1]?.job,job))
      throw Error('SMART returned an allocation outside a programme constraint.');
    seen.add(job.id);usage.set(job.group,used);
  }
  return usage;
}

function explainGaps(night,jobs,visits) {
  const alternatives=[];
  const reserved=visits.flatMap(visit=>[scheduled(visit),
    [parse(visit.preparation_start_utc),parse(visit.start_utc)]]);
  if(visits.length)reserved.push([parse(visits.at(-1).end_utc),parse(visits.at(-1).end_utc)+night.end-night.available_end]);
  const available=subtract([[night.available_start,night.available_end]].filter(([a,b])=>b>a),reserved);
  for(const [start,end] of available){
    const eligible=[...new Set(jobs.filter(job=>intersectIntervals(job.windows,[[start,end]])
      .some(span=>duration(span)>=job.minimum)).map(job=>job.group))];
    alternatives.push({start_utc:utc(start),end_utc:utc(end),eligible});
  }
  return alternatives;
}

export function optimizeProgramme(assessment,selectedNights,estimates,prepared=null,defaultFilter=null) {
  // MAGIC supplies its capture default. Manual proposals keep deferred filters unresolved.
  const observing=scheduleStart(assessment.observing_at);
  const {nights,groups,jobs}=build(assessment,selectedNights,estimates,observing,prepared,defaultFilter);
  const policy=scoring(estimates,prepared);
  const startFloor=Math.max(nights[0]?.start??0,observing);
  const result=solveIntervals(jobs,startFloor,false,policy);
  const usage=validate(result.blocks,jobs,policy,startFloor);
  const wallUsage=new Map(), assigned=new Map();
  const nightMap=new Map(nights.map(night=>[night.window.date,night]));
  for(const [index,{job,start,end}] of result.blocks.entries()){
    const prior=result.blocks[index-1], next=result.blocks[index+1], row=job.row;
    const budget=transition(prior?.job??prepared,job,estimates);
    const cost=Object.values(budget).reduce((sum,v)=>sum+v,0);
    const night=nightMap.get(job.night);
    const [min,max]=job.windows[0];
    const first=night.visits.length===0;
    const used=assigned.get(job.group)??0;
    const integration=policy.spent(job,end-start,job.budget-used);
    assigned.set(job.group,used+integration);
    wallUsage.set(job.group,(wallUsage.get(job.group)??0)+end-start);
    const earliest=Math.max(min,prior?.job.night===job.night?prior.end+cost:night.available_start+cost);
    const nextGap=next?.job.night===job.night?policy.gap(job,next.job):0;
    const latest=Math.min(max,next?.job.night===job.night?next.start-nextGap:max)-(end-start);
    night.visits.push({id:job.id,objective:job.group,name:row.name,target:row.target,centre:row.centre,
      project:row.project??null,goal:row.goal??null,objective_version:row.version??null,
      objective_generation:row.generation??null,composition_revision:row.revision??null,
      composition_digest:row.composition_digest??null,panel:row.panel??null,mode:assessment.mode,
      start_utc:utc(start),end_utc:utc(end),earliest_start_utc:utc(earliest),latest_start_utc:utc(latest),
      eligible_start_utc:utc(min),eligible_end_utc:utc(max),
      preparation_start_utc:utc(start-cost-(first?night.setup_ms:0)),
      transition:{...budget,estimate:true},filter:row.filter,seconds:row.seconds,weather:job.weather,
      clearance:row.clearance,scarce:job.scarce,remaining_seconds_at_review:row.remaining,
      wall_seconds:(end-start)/1000,expected_integration_seconds:null,
      integration_ceiling_seconds:row.seconds?integration/1000:null,
      ...(job.cadence ? {integration_goal_seconds:integration/1000} : {}),
      cadence:job.cadence,
      deferred_settings:[...(row.filter===null?['filter']:[]),...(row.seconds===null?['subexposure']:[])],
      completion:'Stop at the reviewed wall-time boundary or on a verified safety or acquisition stop. Use finalized eligible evidence to reassess.'});
  }
  return {schema_version:PROGRAMME_VERSION,mode:assessment.mode,timezone:assessment.timezone,site:assessment.site,
    estimates,execution_authorized:false,assessment_revision:assessment.revision,
    assessed_at:assessment.assessed_at??null,assessment_expires_at:assessment.expires_at??null,
    observing_at:assessment.observing_at,
    survey_revision:assessment.survey_revision,forecast_revision:assessment.forecast_revision,
    forecast_state:assessment.forecast_state,basis:assessment.basis,
    review_after:['forecast_change','survey_change','settings_change','composition_change','objective_change',
                  'finalized_acquisition','missed_visit','window_end'],
    search:{expanded:result.expanded,pruned:result.pruned,method:'SMART bounded coordination search'},
    objectives:[...groups.values()].map(({row,night_count,candidates,eligible_ms})=>({
      id:row.id,name:row.name,priority:row.priority,project:row.project??null,goal:row.goal??null,
      panel:row.panel??null,remaining_seconds:row.remaining??null,accepted_seconds:row.accepted??null,
      nominal_accepted_seconds:row.nominal??null,nominal_remaining_seconds:row.nominal_remaining??null,
      proposed_wall_seconds:(wallUsage.get(row.id)??0)/1000,
      proposed_integration_ceiling_seconds:(usage.get(row.id)??0)/1000,eligible_seconds:eligible_ms/1000,
      nights_available:night_count,candidates,
      by_night:nights.map(night=>{const detail=night.rows.find(item=>item.id===row.id);
        return {date:night.window.date,problem:detail?.problem??null,geometry_seconds:detail?.geometry_seconds??0,
          blocked_seconds:detail?.blocked_seconds??0,adverse_seconds:detail?.adverse_seconds??0,
          weather_reasons:detail?.weather_reasons??[]};}),
    })),
    nights:nights.map(night=>{
      const last=night.visits.at(-1);
      return {window:night.window,start_utc:utc(night.start),end_utc:utc(night.end),
        finalization_ms:last?estimates.finish*MIN:0,finalization_start_utc:last?.end_utc??null,
        finalization_end_utc:last?utc(parse(last.end_utc)+estimates.finish*MIN):null,visits:night.visits,
        idle:explainGaps(night,jobs.filter(job=>job.night===night.window.date),night.visits)};
    })};
}

export function compareProgrammes(prior,next) {
  if(!prior)return {reasons:[],changes:[]};
  const reasons=[];
  for(const [key,reason] of [
    ['weather','Weather forecast changed'],['survey','Obstruction survey changed'],['site','Observing site changed'],
    ['mode','Observatory mode changed'],['simulator_revision','Holodeck conditions changed'],
    ['fields','Catalogue or pinned composition evidence changed'],['projects','Project objectives or finalized integration changed'],
  ])if(JSON.stringify(prior.basis[key])!==JSON.stringify(next.basis[key]))reasons.push(reason);
  const priorities=programme=>programme.objectives.map(o=>[o.id,o.priority]).sort();
  if(JSON.stringify(priorities(prior))!==JSON.stringify(priorities(next)))
    reasons.push('Selected wishes or observer priorities changed');
  if(JSON.stringify(prior.constraints)!==JSON.stringify(next.constraints))reasons.push('Planning preferences changed');
  if(prior.nights.some(n=>n.visits.some(v=>whenInPast(v,next.observing_at))))
    reasons.push('The observing clock passed earlier planned windows');
  if(JSON.stringify(prior.estimates)!==JSON.stringify(next.estimates))reasons.push('Overhead preferences changed');
  if(JSON.stringify(prior.nights.map(n=>n.window))!==JSON.stringify(next.nights.map(n=>n.window)))
    reasons.push('Selected evenings or observing hours changed');
  const remaining=new Map(prior.objectives.map(row=>[row.id,row.remaining_seconds]));
  if(next.objectives.some(row=>remaining.get(row.id)!==row.remaining_seconds))reasons.push('Remaining work changed');
  const byObjective=programme=>{
    const visits=new Map();
    for(const night of programme.nights)for(const visit of night.visits){
      const key=visit.objective;
      const seq=visits.get(key)||[];
      seq.push([visit.start_utc,visit.end_utc]);visits.set(key,seq);
    }
    return visits;
  };
  const before=byObjective(prior), after=byObjective(next);
  const names=new Map([...prior.objectives,...next.objectives].map(row=>[row.id,row.name+
    (row.panel?' · Panel '+row.panel:'')]));
  const changes=[...new Set([...before.keys(),...after.keys()])].filter(id=>
    JSON.stringify(before.get(id))!==JSON.stringify(after.get(id))).map(id=>
      ({id,name:names.get(id),before:before.get(id)||[],after:after.get(id)||[]}));
  return {reasons,changes};
}

if(typeof WorkerGlobalScope!=='undefined'&&self instanceof WorkerGlobalScope)
  self.onmessage=event=>{
    try {self.postMessage({programme:optimizeProgramme(...event.data)});}
    catch(error){self.postMessage({error:error.message});}
  };
