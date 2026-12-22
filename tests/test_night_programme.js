// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {compareProgrammes,optimizeProgramme} from '/night-programme.js';

const epoch=Date.parse('2026-12-17T02:00:00Z'), M=60000;
const at=minutes=>new Date(epoch+minutes*M).toISOString();
const indices=(rows,base)=>rows.map(([a,b])=>[at(base+a),at(base+b)]);
const assert=(value,message)=>{if(!value)throw Error(message);};
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
const overhead={setup:2,finish:2,target:2,filter:1};

function objective(id,base,windows,{priority=2,remaining=600,weather='favourable',filter='lp',
  seconds=10,panel=null,project=null,blocked=0,accepted=null}={}){
  const intervals=indices(windows,base);
  return {id,target:id,name:id,centre:[id,1,45,'ICRS'],problem:null,priority,remaining,filter,
    seconds,panel,project,version:project?2:null,generation:project?4:null,accepted,
    revision:panel?1:null,clearance:'survey',moon_separation:120,lunar_preference:.2,peak_altitude:67,
    weather_intervals:intervals.map(i=>[...i,weather]),weather_reasons:weather==='unfavourable'?['cloud']:[],
    geometry_seconds:windows.reduce((sum,[a,b])=>sum+(b-a)*60,0),
    blocked_seconds:blocked,adverse_seconds:weather==='unfavourable'?1200:0,intervals};
}
const night=(id,base,rows)=>({window:{date:id,time:'20:00',end_time:'21:00',end_next_day:false},start:at(base),end:at(base+60),rows});
const assessment=(...nights)=>({site:'Fixture',mode:'simulator',timezone:'America/Regina',revision:'authority-1',
  observing_at:at(-5),survey_revision:1,forecast_revision:'A',forecast_state:'available',
  basis:{survey:1,weather:['A','available'],site:[50,-104]},nights});

export function testNightProgramme(){
  const passed=[];
  function test(name,fn){fn();passed.push(name);}
  test('live programmes keep frame overhead distinct from night reserves and accepted evidence',()=>{
    const visitsFor=(row,options=overhead)=>optimizeProgramme(
      {...assessment(night('2026-12-16',0,[row])),mode:'live'},[0],options);
    const row=objective('A',0,[[2,3],[15,17]],{seconds:10,remaining:90});
    row.nominal=70;row.nominal_remaining=20;
    const result=visitsFor(row);
    const a=result.nights[0].visits;
    assert(a.length===2&&a[0].wall_seconds===60&&a[0].integration_ceiling_seconds===30,'partial one-minute visit');
    assert(a[1].wall_seconds===120&&a[1].integration_ceiling_seconds===60,'remaining frames use the next window');
    assert(result.nights[0].finalization_ms===2*M&&a[0].preparation_start_utc===at(0),'reserves separate');
    assert(a.every(row=>row.expected_integration_seconds===null)&&result.objectives[0].remaining_seconds===90,
      'nominal values leave the authoritative balance alone');
    for(const [seconds,ceiling] of [[20,40],[30,30],[60,0],[null,null]]){
      const next=visitsFor(objective('A',0,[[2,3]],{seconds})).nights[0].visits;
      if(ceiling===0)assert(next.length===0,'a 60 s sub and its overhead cannot fit in 60 s');
      else assert(next[0].cadence.source==='planning_default'&&next[0].integration_ceiling_seconds===ceiling,
        'fallback and deferred recipe for '+seconds);
    }
  });
  test('SMART places A then B then A around a disjoint obstruction with target and filter gaps',()=>{
    const a=objective('A',0,[[0,17],[32,50]],{priority:3,remaining:28*60,project:'A project',panel:1,blocked:15*60});
    const b=objective('B',0,[[17,32]],{priority:2,remaining:10*60,filter:'ircut'});
    const result=optimizeProgramme(assessment(night('2026-12-16',0,[a,b])),[0],overhead);
    const visits=result.nights[0].visits;
    assert(same(visits.map(v=>v.target),['A','B','A']),'interruption sequence');
    assert(visits[1].start_utc>=at(20)&&visits[2].start_utc>=at(33),'three minute change reservations');
    assert(visits[0].start_utc>=at(2)&&visits.every(v=>v.earliest_start_utc<=v.start_utc&&
      v.start_utc<=v.latest_start_utc),'readiness estimate and safe start limits');
    assert(same(result.objectives.map(x=>x.proposed_wall_seconds),[28*60,10*60]),'no integration overbudget');
    assert(visits.every(v=>v.expected_integration_seconds===null)&&result.execution_authorized===false,'intention only');
    assert(visits[0].objective_version===2&&visits[2].composition_revision===1,'pinned project readback');
  });
  test('the same objective defers across nights and unavailable weather stays provisional',()=>{
    const a=objective('A',0,[[3,28]],{priority:3,weather:'unfavourable',remaining:17*60});
    const b=objective('B',0,[[5,40]],{weather:'unavailable',filter:null,seconds:null,remaining:7*60});
    const later=objective('A',1440,[[20,40]],{priority:3,remaining:17*60});
    const result=optimizeProgramme(assessment(night('2026-12-16',0,[a,b]),night('2026-12-17',1440,[later])),[0,1],overhead);
    const [earlier,following]=result.nights.map(n=>n.visits[0]);
    assert(earlier.target==='B'&&earlier.weather==='unconfirmed'&&earlier.deferred_settings.length===2,'pending conditions and settings visible');
    assert(following.target==='A'&&following.weather==='favourable','bad forecast deferred to another night');
    assert(result.objectives.find(o=>o.id==='A').proposed_wall_seconds===17*60,'cross-night ceiling');
  });
  test('scarce high priority observations win competing time',()=>{
    const easy=objective('Easy',0,[[10,30]],{priority:1,remaining:18*60});
    const hard=objective('Scarce',0,[[10,30]],{priority:3,remaining:18*60});
    const result=optimizeProgramme(assessment(night('2026-12-16',0,[easy,hard])),[0],overhead);
    assert(result.nights[0].visits[0].target==='Scarce','high priority competes for the same window');
    assert(result.nights[0].finalization_ms===2*M,'finalization is a separate reserve');
  });
  test('reassessment after a missed window, changed forecast or credit preserves the reviewed snapshot',()=>{
    const initial=assessment(night('2026-12-16',0,[objective('A',0,[[12,40]],{remaining:18*60})]));
    const before=optimizeProgramme(initial,[0],overhead), bytes=JSON.stringify(before);
    const fresh=assessment(night('2026-12-16',0,[objective('A',0,[[24,28]],{remaining:120,accepted:960})]));
    fresh.observing_at=at(22);fresh.basis={...fresh.basis,weather:['B','available'],projects:{project:[2,5]}};
    const after=optimizeProgramme(fresh,[0],overhead);
    const differences=compareProgrammes(before,after);
    assert(after.nights[0].visits[0].start_utc>=at(24),'past start clipped and preparation included');
    assert(after.objectives[0].remaining_seconds===120&&after.objectives[0].proposed_wall_seconds===120,'remaining objective shrank');
    assert(differences.changes.length===1&&differences.reasons.includes('Remaining work changed')&&
      differences.reasons.includes('Weather forecast changed'),'explain proposal changes');
    assert(bytes===JSON.stringify(before),'reviewed programme untouched');
  });
  test('only the prepared night uses the measured starting target and filter',()=>{
    const date='2026-12-16';
    const prepared={night:date,target:'A',group:'A',filter:'ircut'};
    const estimates={setup:2,finish:2,target:1,filter:1};
    for(const [target,filter,gap] of [['A','ircut',0],['A','lp',1],['B','ircut',1],['B','lp',2]]){
      const a=objective(target,0,[[3,7]],{filter,remaining:60});
      const b={...objective(target,1440,[[0,4]],{filter,remaining:120}),id:'Following'};
      const input={...assessment(night(date,0,[a]),night('2026-12-17',1440,[b])),
        observing_at:at(3)};
      const build=continuation=>optimizeProgramme(input,[0,1],estimates,continuation);
      const first=build(prepared).nights[0].visits[0];
      const cold=build(null).nights[0].visits[0];
      assert(first.start_utc===at(3+gap)&&first.earliest_start_utc===first.start_utc&&
        first.preparation_start_utc===at(3),'first transition only once');
      assert(first.transition.target_ms===(target==='A'?0:M)&&
        first.transition.filter_ms===(filter==='ircut'?0:M),'transition labels match the first visit');
      assert(cold.start_utc===at(5)&&cold.preparation_start_utc===at(3),'cold start reserves full setup');
      const later=build(prepared).nights[1];
      assert(later.visits[0].start_utc===at(1442)&&later.finalization_ms===2*M,
        'another night still pays setup and finalization');
    }
  });
  test('programme reserves start on or after fractional observing timestamps',()=>{
    const date='2026-12-16';
    const row=objective('B',0,[[5,7]],{remaining:60});
    const prepared={night:date,target:'A',group:'A',filter:'ircut'};
    const estimates={setup:2,finish:2,target:1,filter:1};
    const input={...assessment(night(date,0,[row])),observing_at:at(3).replace('.000Z','.123456Z')};
    for(const continuation of [prepared,null]){
      const [visit]=optimizeProgramme(input,[0],estimates,continuation).nights[0].visits;
      assert(visit.start_utc===at(5).replace('.000Z','.124Z')&&
        visit.preparation_start_utc===at(3).replace('.000Z','.124Z'),'round the lower bound up');
    }
    row.intervals=indices([[5,6]],0);
    assert(optimizeProgramme(input,[0],estimates,prepared).nights[0].visits.length===0,
      'an expired fraction of a tight window cannot be recovered by rounding down');
  });
  test('resolved MAGIC defaults charge only effective filter changes',()=>{
    const date='2026-12-16';
    const first=objective('A',0,[[3,4]],{filter:null,remaining:60});
    const second=objective('A',0,[[4,5]],{filter:'ircut',remaining:60});
    second.id='Second objective';
    const input={...assessment(night(date,0,[first,second])),observing_at:at(3)};
    const estimates={setup:2,finish:2,target:1,filter:1};
    const prepared={night:date,target:'A',group:'Previous visit',filter:'ircut'};
    const visits=optimizeProgramme(input,[0],estimates,prepared,'ircut').nights[0].visits;
    assert(visits.length===2&&visits.every(v=>v.transition.filter_ms===0),'default and explicit IR/CUT agree');
    assert(visits[0].filter===null&&visits[0].deferred_settings.includes('filter'),'retain requested filter');
    const changed=optimizeProgramme(input,[0],estimates,{...prepared,filter:'lp'},'ircut').nights[0].visits;
    assert(changed.length===1&&changed[0].start_utc===at(4)&&changed[0].transition.filter_ms===M,
      'a known change from LP still costs time');
    const unresolved=optimizeProgramme(input,[0],estimates,prepared).nights[0].visits;
    assert(unresolved.length===1&&unresolved[0].objective===second.id,'manual planning retains unresolved filter reserve');
  });
  test('optional evenings and fractional balances preserve conservative limits',()=>{
    const a=objective('A',0,[[2,59]],{remaining:50});
    const b=objective('B',1440,[[2,59]],{remaining:300});
    const c=objective('C',2880,[[57,60]],{remaining:600});
    const r=optimizeProgramme(assessment(night('2026-12-16',0,[a]),night('2026-12-17',1440,[b]),
      night('2026-12-18',2880,[c])),[0,2],overhead);
    assert(r.nights.length===2&&r.nights[0].visits.length===0&&!r.objectives.some(item=>item.id==='B'),'whole-minute and selected evening policy');
    assert(r.nights[1].visits[0].end_utc===at(2938)&&r.nights[1].visits[0].wall_seconds===60,'end-of-night reserve cuts capture interval');
  });
  test('a long objective stays within the ordinary planner per-visit bound',()=>{
    const row=objective('Long',0,[[0,1200]],{remaining:900*60});
    const extended={...night('2026-12-16',0,[row]),end:at(1200)};
    const r=optimizeProgramme(assessment(extended),[0],overhead);
    assert(r.nights[0].visits[0].wall_seconds===720*60,'per-visit planner upper bound');
  });
  return passed;
}

export function programmeWorkload(){
  const nights=[0,1,2].map(index=>{
    const base=index*1440;
    return night('2026-12-'+(16+index),base,Array.from({length:12},(_,i)=>
      objective('Wish '+i,base,[[3+i,22+i],[30+i,45+i]],{
        priority:1+i%3,remaining:600,filter:i%2?'lp':'ircut'})));
  });
  const start=performance.now();
  const result=optimizeProgramme(assessment(...nights),[0,1,2],overhead);
  assert(result.objectives.every(o=>o.proposed_wall_seconds<=600),'crowded programme goal ceiling');
  return {intervals:72,wishes:12,nights:3,elapsed_ms:Math.round(performance.now()-start),
    visits:result.nights.reduce((total,n)=>total+n.visits.length,0),search:result.search};
}
