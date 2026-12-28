// SPDX-License-Identifier: GPL-3.0-or-later
import {previewOptimization} from '/smart-optimize.js';
import {siteClock} from '/observing-time.js';
import {scheduleZones,validateSchedule,validateState,emptyState,createStore,mergeImport,STORAGE_KEY,observingObjectives,programmePlanItem,splitVisit,appendVisit,acceptedVisits,acquisitionTargetId,planWithAcquisitionTargets,scheduleIntervals,reviewAcquisitionWindow} from '/planner-model.js';
import {coversOpportunity} from '/celestial-trajectory.js';
import sky from '/sky.js';
import {imagingGuide,reconcileImaging} from '/guided-workflows.js';
import {guidePlan} from '/observatory-preferences.js';

const M=60000, epoch=Date.parse('2026-12-11T00:00:00Z');
const stamp=ms=>new Date(ms).toISOString();
const at=m=>stamp(epoch+Math.round(m*M));
const id=n=>'00000000-0000-4000-8000-'+String(n).padStart(12,'0');
const spans=rows=>rows.map(([a,b])=>({start:{utc:at(a)},end:{utc:at(b)}}));
const block=(i,a,b)=>({entry_id:id(i),start_utc:at(a),end_utc:at(b)});
const assert=(ok,why)=>{if (!ok) throw new Error(why);};
function rejects(job, code) {
  try { job(); } catch(e) { if (e.message.includes(code)) return; throw e; }
  throw new Error('Expected rejection: '+code);
}
function request(site,session,horizon,centres,data,goals,blocks=[],fixed=[]) {
  const items=goals.map((g,i)=>({id:id(i),target_id:centres[i][0],duration_minutes:g,notes:'',assignment:null}));
  const plan={id:id(110),name:'Offline plan',site_id:null,items};
  const context={site,start_utc:stamp(Date.parse(data.start_utc)),end_utc:stamp(Date.parse(data.end_utc)),
    minimum_altitude:session.minimum_altitude,sectors:session.sectors};
  const unique=[...new Map(centres.map(c=>[c[0],c])).values()].sort();
  const inputs=JSON.stringify([plan.id,[site.latitude,site.longitude,site.timezone,site.elevation_m??0,
    horizon?.simulation_site??null],session,horizon,unique]);
  const projection={inputs,results:new Map(data.targets.map(row=>[row.id,row])),
    darknessIntervals:data.astronomical_darkness};
  return {plan,context,draft:{version:1,context,blocks},inputs,projection,revision:3,draftVersion:4,
    fixedEntryIds:fixed.map(id)};
}

// Synthetic interval tests only. No synthetic rows are used in the sky benchmarks.
function example(goals, minutes, options={}) {
  const {windows,blocks,fixed,names}=options;
  const all=[[0,minutes]], empty=[];
  const centres=goals.map((g,i)=>[names?.[i]??'T'+i,1,47,'ICRS']);
  const rows=centres.map(([target],i)=>({id:target,status:'calculated',intervals:spans(windows?.[i]??all),
    opportunity:{clearance:'unknown',intervals:spans(windows?.[i]??all)},samples:empty}));
  return request({latitude:50,longitude:-104,timezone:'America/Regina'},
    {minimum_altitude:15,sectors:['N']},null,centres,
    {start_utc:at(0),end_utc:at(minutes),targets:rows,astronomical_darkness:spans(all)},goals,blocks,fixed);
}

function validateAccepted(input, handle) {
  const schedule=handle.draft;
  validateSchedule(schedule,input.plan.items);
  const targets=[...input.projection.results.values()];
  const state={...emptyState(),plans:[{...input.plan,schedule}],selected_plan_id:input.plan.id};
  validateState(state,targets);
  for (const b of schedule.blocks) {
    const item=input.plan.items.find(e=>e.id===b.entry_id);
    assert(coversOpportunity(input.projection.results.get(item.target_id),
      Date.parse(b.start_utc),Date.parse(b.end_utc)),'outside authoritative opportunity');
  }
  const updated={...input,draft:schedule,draftVersion:input.draftVersion+1};
  assert(JSON.stringify(handle.validateForSave(updated))===JSON.stringify(schedule),'save');
  return updated;
}
function checked(input) {
  const preview=previewOptimization(input);
  if (preview.report.proposal) validateAccepted(input,preview.accept(input));
  return preview.report;
}

function cases() {
  const passed=[];
  const test=(name,fn)=>{fn();passed.push(name);};
  test('the observing axis follows the current window while saved allocations keep their zone',()=>{
    const retained={site:{timezone:'America/Edmonton'}}, active={site:{timezone:'America/Toronto'}};
    const zones=scheduleZones(active,retained);
    const local=(zone,instant)=>siteClock(zone,{hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'shortOffset'}).format(new Date(instant));
    assert(local(zones.axis,'2027-03-14T01:00Z')==='20:00 UTC−5','Toronto start');
    assert(local(zones.axis,'2027-03-14T08:00Z')==='04:00 UTC−4','Toronto DST end of window');
    assert(local(zones.allocation,'2027-03-14T09:15Z')==='03:15 UTC−6','Edmonton allocation');
    assert(scheduleZones(null,retained).axis===retained.site.timezone,'unresolved current window');
    assert(scheduleZones(active,null).axis===active.site.timezone,'first window');
  });
  test('live SMART budgets complete frames using measured and fallback cadence',()=>{
    for(const [seconds,ceiling,overhead] of [[10,30,7],[20,40,8],[30,30,8],[60,0,8],[null,30,8]]){
      const input=example([2],1);
      input.mode='live';
      input.plan.items[0].capture={filter:'lp',seconds};
      const report=checked(input);
      assert(report.after.goal_coverage_ceiling_ms===ceiling*1000,'whole-frame ceiling for '+seconds);
      assert(report.entries[0].cadence.overhead===overhead,'cadence basis for '+seconds);
      assert(report.after.accepted_integration_ms===null,'a schedule carries no accepted integration');
    }
    const input=example([2],6);
    input.mode='live';
    input.plan.items[0].capture={filter:'lp',seconds:10};
    let report=checked(input);
    assert(report.after.occupied_ms===204000&&report.after.goal_coverage_ceiling_ms===120000,'12 frames × 17 s');
    input.plan.items[0].wall_budget=true;
    report=checked(input);
    assert(report.after.occupied_ms===120000&&report.after.goal_coverage_ceiling_ms===70000,'transferred wall budget is not padded twice');
  });
  test('programme transfer and split keep reviewed goals separate from wall minutes',()=>{
    const input=example([2],10,{names:['A'],blocks:[block(0,0,2)]});
    const item=programmePlanItem({target:'A',wall_seconds:120,filter:'lp',seconds:10,
      integration_ceiling_seconds:60,cadence:{overhead:7}});
    input.mode='live';
    input.plan.items=[{...item,id:id(0)}];
    const state={...emptyState(),plans:[{...input.plan,schedule:input.draft}],selected_plan_id:input.plan.id};
    const restored=validateState(JSON.parse(JSON.stringify(state)),[{id:'A'}]).plans[0];
    const report=checked(input);
    assert(report.after.goal_ms===60000&&report.after.goal_coverage_ceiling_ms===60000&&
      report.after.occupied_ms===120000,'rounded reservation grew or was padded twice');
    assert(observingObjectives(restored)[0].requested===60,'reviewed seconds lost after save');
    const extra=splitVisit(restored,id(0),1);
    assert(restored.items[0].integration_goal_seconds===30&&extra.integration_goal_seconds===30&&
      observingObjectives(restored)[0].requested===60,'split lost complete exposures');
    const newVisit=appendVisit(restored,extra,30);
    assert(!newVisit.wall_budget&&!newVisit.integration_goal_seconds,'manual request inherited programme wall units');

    const blocked={items:[{...item,capture:{filter:'lp',seconds:60}}]};
    const before=JSON.stringify(blocked);
    rejects(()=>splitVisit(blocked,item.id,1),'cannot fit');
    assert(JSON.stringify(blocked)===before,'impossible split changed the plan');

    for(const [seconds,goal] of [[10,10],[null,20]]){
      const visit=programmePlanItem({target:'A',wall_seconds:60,filter:'lp',seconds,
        integration_ceiling_seconds:null,integration_goal_seconds:goal,cadence:{overhead:8}});
      const plan=example([1],10,{names:['A'],blocks:[block(0,0,1)]});
      plan.mode='live';
      plan.plan.items=[{...visit,id:id(0)}];
      assert(checked(plan).after.goal_ms===goal*1000,'sub-minute or deferred goal changed');
    }
  });
  test('capture guide accepts exact programme goals through the review',()=>{
    const target={id:'A',ra_hours:1,dec_degrees:47,frame:'ICRS'};
    for(const goal of [10,30,60,90,120]){
      const item=programmePlanItem({target:target.id,wall_seconds:240,filter:'lp',seconds:10,
        integration_goal_seconds:goal,cadence:{overhead:7}});
      const plan=guidePlan({id:id(99),name:'Programme',items:[item]});
      const initial={step:0,goal:null,entryId:null,planId:null,targetId:null,configuration:null,review:null};
      const state={route:{task:'plan',path:'/planner'},planner:{plan,ready:true,selectedTarget:target}};
      const goalStep=reconcileImaging(initial,state,'plan-kept');
      assert(imagingGuide.steps[3].confirm.available(goalStep,state),'goal unavailable: '+goal);
      const confirmed=reconcileImaging(goalStep,state,'goal-kept');
      assert(confirmed.step===4&&confirmed.goal===goal/60,'wrong goal: '+goal);
      const restored=JSON.parse(JSON.stringify(confirmed));
      const capture={target,origin:{planId:plan.id,entryId:item.id},minutes:goal/60,
        mode:'deep_sky',durationApplied:true,limitsAvailable:true,exposure:10,review:{valid:true}};
      const checked=reconcileImaging(restored,{...state,capture,route:{path:'/imaging',task:'capture'}},'configuration-checked');
      assert(checked.step===7&&checked.review.minutes===goal/60,'review stalled: '+goal);
    }
  });
  test('forecasts intersect each panel opportunity without changing goal credit',()=>{
    const input=example([6,9],60,{names:['East panel','West panel'],windows:[[[0,16]],[[25,60]]]});
    const east=input.projection.results.get('East panel');
    east.opportunity={clearance:'survey',intervals:spans([[0,4],[11,16]])};
    east.obstruction={intervals:spans([[0,4],[11,16]]).map(row=>({...row,state:'clear'}))};
    input.weather={revision:'forecast-a',intervals:[[epoch+4*M,epoch+22*M],[epoch+34*M,epoch+54*M]]};
    const result=previewOptimization(input);
    assert(result.report.entries[0].opportunity_ms===5*M,'survey and weather exclude different intervals');
    assert(result.report.entries[1].opportunity_ms===20*M,'later panel retains its favourable window');
    assert(result.report.entries[0].goal_ms===6*M&&result.report.after.accepted_integration_ms===null,'goal and integration evidence unchanged');
    rejects(()=>result.accept({...input,weather:{...input.weather,revision:'forecast-b'}}),'stale_proposal');
    const accepted=result.accept(input);
    const later={...input,draft:accepted.draft,draftVersion:5,weather:{...input.weather,revision:'forecast-c'}};
    rejects(()=>accepted.validateForSave(later),'stale_proposal');
    const review=reviewAcquisitionWindow(input.draft,id(1),epoch+26*M,epoch+32*M,{
      opportunity:[[epoch+25*M,epoch+60*M]],darkness:[[epoch,epoch+60*M]],weather:input.weather.intervals,
    });
    assert(review.issues[0].kind==='weather'&&review.correction.start===epoch+34*M,'manual allocation explains weather');
    rejects(()=>previewOptimization({...input,weather:{...input.weather,revision:null}}),'weather_unavailable');
    assert(previewOptimization({...input,weather:null}).report.proposal,'geometry remains available');
  });
  test('angular survey keeps blocked and unknown gaps out of SMART proposals',()=>{
    const input=example([4],40,{});
    const row=input.projection.results.values().next().value;
    row.opportunity={clearance:'survey',intervals:spans([[0,6],[28,38]])};
    row.obstruction={profile_state:'measured',intervals:spans([[0,6],[6,12],[12,28],[28,38],[38,40]])
      .map((span,i)=>({...span,state:['clear','obstructed','unknown','clear','unknown'][i]}))};
    const proposal=previewOptimization(input);
    assert(proposal.report.proposal,'one clear island can hold the objective');
    validateAccepted(input,proposal.accept(input));
    row.opportunity.intervals=[];
    row.obstruction.intervals=[{...spans([[0,40]])[0],state:'unknown',reason:'stale_measurement'}];
    assert(!previewOptimization(input).report.proposal,'stale survey cannot supply time');
  });
  test('objective projection preserves historical centres, settings and exact visit windows',()=>{
    const x=example([4,6,5,7],40,{names:['Crab','Crab','Crab','CUSTOM:east'],blocks:[block(0,0,5),block(2,6,12)]});
    const {plan}=x;
    plan.schedule=x.draft;
    plan.items[1].catalogue_centre='previous';
    plan.items[0].capture={filter:'ircut',seconds:20};
    plan.items[2].capture={filter:'lp',seconds:30};
    const original=JSON.stringify(plan);
    const groups=observingObjectives(planWithAcquisitionTargets(plan));
    assert(groups.length===3&&groups[0].requested===540&&groups[0].allocated===660&&groups[0].visits.length===2,'group or sums');
    assert(groups[1].id==='previous:Crab'&&groups[2].id==='CUSTOM:east','composition split');
    assert(JSON.stringify(plan)===original,'projection mutated persisted plan');
    const added=splitVisit(plan,id(2),2);
    assert(plan.items.find(i=>i.id===id(2)).duration_minutes===2&&added.duration_minutes===3&&added.capture.filter==='lp','split goal or settings');
    assert(plan.schedule.blocks.length===2&&!plan.schedule.blocks.some(b=>b.entry_id===added.id),'split changed occupancy');
  });
  test('credit counts verified distinct sessions and rejects other visits, modes and centres',()=>{
    const {plan}=example([4,5],40,{names:['Crab','Crab']});
    plan.items[0].capture={filter:'lp',seconds:20};
    const field=['Crab',1,47,'ICRS'],target={id:field[0],ra_hours:1,dec_degrees:47,frame:'ICRS'};
    const receipt=(session,entry,seconds,changes={})=>({id:session,source:'synthetic_fixture',
      plan_visit:{plan:plan.id,entry,session,field,filter:'lp',seconds:20,mode:'simulator',...changes},
      stats:{integration_seconds:seconds,accepted:seconds/20}});
    const active=receipt('active',id(0),20),done=receipt('done',id(0),60);
    const state={...active,source:'simulator',operating_context:{mode:'simulator'},
      recorded_history:[done,done,receipt('other',id(1),40),receipt('wrong',id(0),100,{field:['Crab',1.01,47,'ICRS']}),
        receipt('filter',id(0),100,{filter:'ircut'}),receipt('unknown',id(6),100),{...receipt('replay',id(0),100),source:'recorded'}]};
    const actual=acceptedVisits(plan,state,()=>target);
    assert(actual.get(id(0)).seconds===80&&actual.get(id(1)).seconds===40,'verified accounting');
    assert(!acceptedVisits(plan,{...state,operating_context:{mode:'live'}},()=>target).size,'mode isolation');
  });
  test('satisfactory schedule with buffer retained',()=>{
    const r=checked(example([10,10],60,{blocks:[block(0,8,23),block(1,25,35)]}));
    assert(!r.proposal && r.status==='already_satisfactory' && r.after.occupied_ms===25*M,'churn');
  });
  test('recover gap by moving flexible entry after scarce entry',()=>{
    const r=checked(example([20,10],30,{windows:[[[0,30]],[[0,10]]],blocks:[block(0,0,20)]}));
    assert(r.after.occupied_ms===30*M && r.after.goals_covered_by_wall_time===2,'recovery');
    assert(r.proposal.blocks[0].entry_id===id(1) && r.previously_idle_now_allocated_ms===10*M,'order');
  });
  test('overlap, unchanged notes, explicit undo and cancellation',()=>{
    const x=example([12,10],40,{blocks:[block(0,0,15),block(1,8,18)]});
    x.plan.items[0].notes='Keep';
    const original=JSON.stringify(x), p=previewOptimization(x);
    assert(p.report.issues[0].kind==='overlap' && p.report.before.occupied_ms===null,'overlap');
    const h=p.accept(x), y=validateAccepted(x,h);
    assert(JSON.stringify(h.undo(y))===JSON.stringify(x.draft) && JSON.stringify(x)===original,'undo');
    rejects(()=>p.accept(x),'no_actionable');
    const cancelled=previewOptimization(x);cancelled.cancel();rejects(()=>cancelled.accept(x),'no_actionable');
  });
  test('repeated identity, two entries in separate islands',()=>{
    const x=example([8,10],30,{names:['A','A'],windows:[[[0,8],[20,30]],[[0,8],[20,30]]]});
    const r=checked(x);
    assert(r.after.occupied_ms===18*M && r.search.target_changes===0 && r.unavoidable_idle_ms===12*M,'repeat');
  });
  test('reduce transitions and retain distinct targets when capacity runs out',()=>{
    const options={names:['A','B','A']};
    const group=checked(example([3,3,3],12,options));
    assert(group.search.target_changes===1,'unnecessary transition');
    const r=checked(example([1,1,1],2,{names:['A','A','B']}));
    assert(r.after.blocks===2 && r.entries[2].allocated_ms===M,'starved distinct target');
  });
  test('skyline cut, unknown clearance and duration shortfall',()=>{
    const x=example([12],20), row=x.projection.results.get('T0');
    row.obstruction={intervals:spans([[0,5],[10,20]]).map(i=>({...i,state:'clear'}))};
    row.opportunity={clearance:'measured',intervals:spans([[0,5],[10,20]])};
    const r=checked(x);
    assert(r.entries[0].losses[0].constraint==='skyline'&&r.entries[0].shortfall_ms===2*M,'skyline');
    assert(r.entries[0].reasons.includes('fragmented_opportunity') && r.usable_unallocated_ms===5*M,'disjoint');
    assert(checked(example([1],1)).entries[0].clearance==='unknown','clearance');
  });
  test('darkness, outside limits, unavailable geometry',()=>{
    const x=example([1],10);
    x.projection.darknessIntervals=[];
    const r=checked(x);
    assert(!r.proposal && r.goal_assessment==='infeasible' && r.gaps[0].kind==='darkness_required','darkness');
    const y=example([1],10,{windows:[[]]});
    assert(checked(y).entries[0].reasons.includes('visibility'),'sectors');
    y.projection.results.clear();rejects(()=>previewOptimization(y),'wrong_identity');
  });
  test('sub-millisecond start and exact adjacent end',()=>{
    const x=example([2],3), row=x.projection.results.get('T0');
    const interval=row.opportunity.intervals[0];
    interval.start.utc=at(1).replace('.000Z','.000001Z');
    interval.end.utc=at(3).replace('.000Z','.000999Z');
    const r=checked(x);
    assert(r.after.occupied_ms===2*M-1 && r.entries[0].proposed[0]===stamp(epoch+M+1),'precision');
  });
  test('fixed blocks and incompatible locks',()=>{
    const x=example([5,10],20,{blocks:[block(0,0,5)],fixed:[0]});
    assert(checked(x).entries[0].proposed[0]===at(0),'fixed');
    x.draft.blocks.push(block(1,2,12));x.fixedEntryIds.push(id(1));
    const r=checked(x);assert(!r.proposal&&r.status==='blocked'&&r.lockedErrors[0].kind==='overlap','blocked');
  });
  test('split around a fixed reservation and recover out-of-window draft',()=>{
    const x=example([4,7,7],18,{blocks:[block(0,7,11),block(1,-2,5)],fixed:[0]});
    const r=checked(x);
    assert(r.issues[0].kind==='outside_window' && r.after.occupied_ms===18*M &&
      r.entries[0].proposed[0]===at(7),'fixed reservation');
    const v=example([5],10,{blocks:[block(0,0,5)]});
    v.draft.blocks[0].start_utc=at(0).replace('.000Z','Z');
    assert(!checked(v).changed.length,'equivalent timestamps');
  });
  test('infeasible capacity, competing visits and no fabricated integration',()=>{
    const r=checked(example([7,7,7],12));
    assert(r.after.blocks===3 && r.after.goals_covered_by_wall_time===1 && r.capacity_shortfall_ms===9*M &&
      r.after.goal_coverage_ceiling_ms===12*M && r.after.accepted_integration_ms===null,'capacity');
    assert(r.entries.some(e=>e.tradeoff?.requires_replanning.length>0),'named tradeoff');
    const x=checked(example([2,2,2],2));
    assert(x.after.blocks===2&&x.entries.length===3&&x.entries.some(e=>!e.proposed),'dropped entry');
  });
  test('framing identity and stale draft, context, horizon, and stored revision',()=>{
    const x=example([5],10,{names:['personal:framed-field']});
    const p=previewOptimization(x);
    assert(p.report.entries[0].centre[0]==='personal:framed-field','frame');
    for(const edit of [y=>y.revision++,y=>y.draftVersion++,y=>y.plan.items[0].duration_minutes++,
      y=>y.inputs+=' stale',y=>y.projection.darknessIntervals=[],y=>y.externalPending=true,
      y=>y.projection.results.get('personal:framed-field').opportunity.intervals=[],
      y=>y.draft.blocks.push(block(0,4,9)),y=>y.context.minimum_altitude++]){
      const y=structuredClone(x);edit(y);rejects(()=>p.accept(y),'stale');
    }
    p.report.proposal.blocks.length=0;
    const h=p.accept(x), y=validateAccepted(x,h);
    assert(y.draft.blocks.length===1,'tamper');
    y.draft.blocks[0].start_utc=at(8);
    rejects(()=>h.undo(y),'stale');rejects(()=>h.validateForSave(y),'stale');
  });
  test('applied draft remains saveable and undoable after local metadata changes',()=>{
    const x=example([5],10), h=previewOptimization(x).accept(x);
    const y=validateAccepted(x,h);
    y.plan=structuredClone(x.plan);
    y.plan.items[0].notes='New note';
    y.plan.name='New title';
    y.revision++;
    assert(JSON.stringify(h.validateForSave(y))===JSON.stringify(h.draft),'metadata save');
    assert(JSON.stringify(h.undo(y))===JSON.stringify(x.draft),'metadata undo');
    assert(y.plan.items[0].notes==='New note','metadata retained');
    for(const change of [z=>z.externalPending=true,z=>z.plan.items[0].duration_minutes++,
      z=>z.plan.schedule=h.draft,z=>z.windowRevision='changed']){
      const z=structuredClone(y);change(z);
      rejects(()=>h.validateForSave(z),'stale');
      rejects(()=>h.undo(z),'stale');
    }
  });
  test('fractional darkness starts round inward after joining adjacent intervals',()=>{
    const now='2026-12-11T00:00:00', start=Date.parse(now+'.210Z'), end=Date.parse(now+'.211Z')+5*M;
    const x=example([5],10,{blocks:[block(0,.210/M,5+.210/M)]});
    const boundary=stamp(start).replace('.210Z','.210938Z');
    const join=at(2).replace('.000Z','.000400Z');
    const rows=[{start:{utc:boundary},end:{utc:join}},
                {start:{utc:join},end:{utc:at(10).replace('.000Z','.000900Z')}}];
    const expected=[[start+1,Date.parse(at(10))]];
    assert(JSON.stringify(scheduleIntervals(rows))===JSON.stringify(expected),'rounded shared interval');
    const row=x.projection.results.get('T0');
    row.opportunity.intervals=rows;
    x.projection.darknessIntervals=rows;
    assert(!coversOpportunity(row,start,end-1) && coversOpportunity(row,start+1,end),'authoritative coverage');
    const t=reviewAcquisitionWindow(x.draft,id(0),start,end-1,{
      opportunity:scheduleIntervals(rows),darkness:scheduleIntervals(rows)});
    assert(t.issues.some(i=>i.kind==='darkness') && t.correction.start===start+1 &&
      t.correction.end===end,'SMART Correct');
    const r=checked(x);
    assert(r.proposal.blocks[0].start_utc===stamp(start+1),'optimizer starts on same millisecond');
  });
  test('real planner storage refuses concurrent overwrite',()=>{
    const x=example([3],10);
    x.plan.items[0].visit_revision=id(200);
    const preview=previewOptimization(x), h=preview.accept(x);
    const y=validateAccepted(x,h);
    const data={...emptyState(),revision:x.revision,plans:[x.plan],selected_plan_id:x.plan.id};
    const memory=new Map([[STORAGE_KEY,JSON.stringify(data)]]);
    const storage={getItem:k=>memory.get(k)??null,setItem:(k,v)=>memory.set(k,v)};
    const store=createStore(storage,[{id:'T0'}]), other=createStore(storage,[{id:'T0'}]);
    const update=other.state;update.plans[0].name='Newer';other.save(update);
    const stale=store.state;stale.plans[0].schedule=h.validateForSave(y);
    rejects(()=>store.save(stale),'another tab');
    const latest=other.state;
    assert(latest.plans[0].name==='Newer'&&latest.plans[0].items[0].visit_revision===id(200),'concurrency or revision');
    const copied=mergeImport(emptyState(),latest,[{id:'T0'}]).plans[0].items[0];
    assert(!('visit_revision' in copied)&&copied.id!==x.plan.items[0].id,'copy inherited server revision');
  });
  return passed;
}

// Independent enumeration of every integer-minute start and length (including
// omission) on tiny nights. Occupancy bitmap, no solver interval operations.
function exhaustive(goals, windows) {
  let best=[0,0,0];
  function visit(i,mask,served,full,credit) {
    if (i===goals.length) {
      if (served>best[0] || served===best[0] && (full>best[1] ||
          full===best[1] && credit>best[2])) best=[served,full,credit];
      return;
    }
    visit(i+1,mask,served,full,credit);
    for (const [a,z] of windows[i]) for (let t=a;t<z;t++) {
      for (let len=1;len<=goals[i]&&t+len<=z;len++) {
        const bits=((1<<len)-1)<<t;
        if (bits&mask) break;
        visit(i+1,mask|bits,served+1,full+Number(len===goals[i]),credit+len);
      }
    }
  }
  visit(0,0,0,0,0);
  return best;
}
function compare() {
  let seed=4966, exactCredit=0, worst=0, count=240;
  const pick=n=>{seed=(Math.imul(1664525,seed)+1013904223)>>>0;return Math.floor(n*seed/2**32);};
  for(let sample=0;sample<count;sample++){
    const n=2+pick(4), minutes=4+pick(6);
    const goals=Array.from({length:n},()=>1+pick(5));
    const windows=goals.map(()=>{
      const a=pick(minutes), z=a+1+pick(minutes-a);
      return a>1&&pick(2) ? [[0,a-1],[a,z]] : [[a,z]];
    });
    const optimal=exhaustive(goals,windows), r=checked(example(goals,minutes,{windows}));
    const actual=[r.after.blocks,r.after.goals_covered_by_wall_time,r.after.goal_coverage_ceiling_ms/M];
    assert(actual[0]===optimal[0] && actual[1]===optimal[1] && actual[2]<=optimal[2],
      JSON.stringify({goals,windows,actual,optimal}));
    if (actual[2]===optimal[2]) exactCredit++;
    worst=Math.max(worst,optimal[2]-actual[2]);
  }
  assert(exactCredit===count,'unexpected partial coverage regression in reference set');
  return {count,primary_matches:count,credit_matches:exactCredit,worst_credit_gap_min:worst};
}

function scenario(f,n,repeat=false) {
  const centres=f.centres.slice(0,n);
  if (repeat) centres[n-1]=centres[2];
  const goals=Array.from({length:n},(_,i)=>n<=5?[110,90,120,90,120][i]:n<=10?75:40);
  const blocks=goals.map((g,i)=>block(i,60+i*20,60+i*20+Math.floor(g/2)));
  return request(f.site,f.session,f.horizon,centres,{...f.data,targets:
    f.data.targets.filter(t=>centres.some(c=>c[0]===t.id))},goals,blocks);
}

function benchmark(x) {
  const first=previewOptimization(x);
  const expected=JSON.stringify(first.report);
  if (first.report.proposal) validateAccepted(x,first.accept(x));
  const times=[];
  for (let i=0;i<11;i++) {
    const start=performance.now();
    const p=previewOptimization(x);
    times.push(performance.now()-start);
    assert(expected===JSON.stringify(p.report),'non-deterministic');
  }
  times.sort((a,b)=>a-b);
  return {median_ms:+times[5].toFixed(2),max_ms:+times.at(-1).toFixed(2),report:first.report};
}

export function run() {
  const tests=cases(), oracle=compare(), timings={};
  if (sky.length) {
    const [winter,fragmented,skyline,summer]=sky;
    for (const n of [1,3,5,10,20]) timings['winter'+n]=benchmark(scenario(winter,n));
    timings.fragmented10=benchmark(scenario(fragmented,10,true));
    assert(timings.fragmented10.report.entries.filter(e=>e.target_id==='NGC1976' && e.allocated_ms).length===2,
      'repeated Orion visits');
    assert(timings.winter20.report.entries.at(-1).reasons.includes('outside_opportunity'),
      'never-visible target');
    assert(timings.winter20.report.search.pruned && !timings.winter20.report.search.coverage_counts_proven,
      'bounded search disclosure');
    const low=scenario(skyline,5);
    timings.skyline5=benchmark(low);
    const field=timings.skyline5.report;
    assert(field.entries.some(e=>e.losses.some(l=>l.constraint==='skyline')),'real modelled obstruction');
    assert(field.entries[4].centre[1]===skyline.centres[4][1] &&
      field.entries[0].centre[1]!==field.entries[4].centre[1] && field.entries[4].allocated_ms>0,
      'independent offset acquisition centre');
    const shifted=structuredClone(low);
    shifted.context.end_utc=at(700);
    rejects(()=>previewOptimization(shifted),'projection_window_mismatch');
    const tooLight=scenario(summer,1);
    tooLight.draft.blocks=[];
    timings.summer=benchmark(tooLight);
    assert(timings.summer.report.after.blocks===0 && timings.summer.report.unavoidable_idle_ms===480*M,'summer');
    const five=timings.winter5.report;
    assert(five.after.goals_covered_by_wall_time===5 && five.usable_unallocated_ms>0,'winter five');
    assert(five.issues.some(e=>e.kind==='visibility') &&
      !five.issues.some(e=>e.kind==='skyline'),'do not confuse elevation and obstruction');
  }
  return {tests,oracle,timings};
}


// Exercise the same module worker as Mission Control, with a fresh worker for
// each preview. Time starts before construction and includes clone and reply.
export async function checkWorker(timings) {
  if (!sky.length) return {};
  const cases = [
    ['winter1',scenario(sky[0],1)], ['winter5',scenario(sky[0],5)],
    ['winter20',scenario(sky[0],20)], ['fragmented10',scenario(sky[1],10,true)],
  ];
  const result = {};
  for (const [name,input] of cases) {
    const measured = [];
    for (let sample=0;sample<5;sample++) {
      const start=performance.now();
      const worker=new Worker('/smart-worker.js',{type:'module'});
      try {
        const reply=await new Promise((resolve,reject)=>{
          worker.onmessage=event=>resolve(event.data);
          worker.onerror=reject;
          worker.postMessage(input);
        });
        measured.push(performance.now()-start);
        assert(!reply.error && JSON.stringify(reply.report)===JSON.stringify(timings[name].report),
          'worker report changed: '+name);
      } finally {
        worker.terminate();
      }
    }
    measured.sort((a,b)=>a-b);
    result[name]={median_ms:+measured[2].toFixed(2),max_ms:+measured.at(-1).toFixed(2)};
  }
  return result;
}

// The pure transport test holds the same request through contention and checks
// that stale and permanent failures cannot enter the retry loop.
export async function checkVisibilityRetry() {
    const {requestVisibility}=await import('/planner-window.js');
    const original=globalThis.fetch;
    let attempts=0;
    const stub=(status, data)=>new Response(JSON.stringify(data),{status});
    const busy=()=>stub(503,{code:'calculation_busy'});
    try {
        const payload={target_ids:['NGC7000']};
        globalThis.fetch=async(url,options)=>{
            assert(url==='/api/visibility/v1/calculate','calculation route changed');
            assert(options.body===JSON.stringify(payload),'retry changed the geometry inputs');
            return ++attempts===1?busy():stub(200,{source:'calculated',physical_control:false,targets:[]});
        };
        let waiting=0;
        await requestVisibility('calculate',payload,new AbortController().signal,()=>waiting++);
        assert(attempts===2&&waiting===1,'busy geometry did not recover');
        attempts=0;
        const controller=new AbortController();
        globalThis.fetch=async()=>{attempts++;return busy();};
        try {
            await requestVisibility('solar',{},controller.signal,()=>controller.abort());
            throw Error('cancelled calculation succeeded');
        } catch(error) {
            assert(error.name==='AbortError'&&attempts===1,'cancelled calculation retried');
        }
        attempts=0;
        globalThis.fetch=async()=>{attempts++;return stub(503,{error:'Offline astronomy data unavailable'});};
        try {
            await requestVisibility('solar',{},new AbortController().signal);
            throw Error('permanent error succeeded');
        } catch(error) {
            assert(error.message.includes('Offline astronomy')&&attempts===1,'permanent calculation error retried');
        }
        return 'Transient retry, cancellation and permanent-error handling passed';
    } finally {
        globalThis.fetch=original;
    }
}
