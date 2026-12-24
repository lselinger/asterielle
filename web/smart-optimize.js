// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// A pure Plan Check operation. It neither writes storage nor controls hardware.
import {intersectIntervals, reviewAcquisitionWindow, scheduleConflicts, scheduleGaps,
        validateSchedule, visitGoalSeconds, continuousIntervals as union, scheduleIntervals as intervals} from '/planner-model.js';
import {coversOpportunity} from '/celestial-trajectory.js';
import {acquisitionCadence, acquisitionCapacity, acquisitionWall} from '/acquisition-budget.js';
import {MIN_BLOCK, solveIntervals} from '/smart-intervals.js';

const utc = t => new Date(t).toISOString();
const range = b => [Date.parse(b.start_utc),Date.parse(b.end_utc)];
const length = rows => rows.reduce((sum,[a,b])=>sum+b-a,0);
const contains = (rows,a,b) => rows.some(([lo,hi])=>lo<=a && b<=hi);
const same = (a,b) => JSON.stringify(a)===JSON.stringify(b);
function requireInput(ok, code) {
  if (!ok) throw new Error(code);
}
// Interpolate the calculated altitude samples only for preference scoring.
// Constraints always come from qualified scientific intervals.
function altitudeReader(samples) {
  const points=samples.map(s=>[Date.parse(s.utc),s.altitude_degrees]);
  requireInput(points.every(([t,h],i)=>Number.isFinite(t)&&Number.isFinite(h)&&
    (!i||t>points[i-1][0])),'invalid_altitude_track');
  return time=>{
    if (!points.length || time<points[0][0] || time>points.at(-1)[0]) return 0;
    let left=0, right=points.length-1;
    while (right-left>1) {
      const mid=(left+right)>>1;
      if (points[mid][0]<=time) left=mid;
      else right=mid;
    }
    const [a,h]=points[left], [b,k]=points[right];
    return a===b ? h : h+(k-h)*(time-a)/(b-a);
  };
}

function science(row, window, darkness, weather) {
  requireInput(row?.status==='calculated' && row.opportunity,'projection_unavailable');
  if (row.samples?.length) {
    requireInput(Date.parse(row.samples[0].utc)===window[0] &&
      Date.parse(row.samples.at(-1).utc)===window[1],'projection_window_mismatch');
  }
  const clearance=row.opportunity.clearance;
  requireInput(['unknown','measured','simulated','survey'].includes(clearance),'invalid_clearance');
  const visibility=intervals(row.intervals);
  const skyline=clearance==='unknown' ? null :
    intervals(row.obstruction.intervals.filter(i=>i.state==='clear'));
  const opportunity=intervals(row.opportunity.intervals);
  const limits={darkness,visibility,skyline,opportunity,weather};
  let windows=[window];
  const losses=[];
  for (const [constraint,allowed] of Object.entries(limits)) {
    if (!allowed) continue;
    const remaining=intersectIntervals(windows,allowed);
    if (length(remaining)<length(windows)) losses.push({constraint,excluded_ms:length(windows)-length(remaining)});
    windows=remaining;
  }
  return {row,limits,clearance,losses,available:windows,altitude:altitudeReader(row.samples),
    peak:row.peak_time ? Date.parse(row.peak_time.utc) : window[0]};
}

function prepare(input) {
  const {plan,draft,context,projection,inputs,revision,draftVersion,fixedEntryIds=[]}=input;
  requireInput(Number.isSafeInteger(revision)&&Number.isSafeInteger(draftVersion)&&
    !input.externalPending && !input.gesture,'stale_or_busy');
  requireInput(plan?.items?.length && plan.items.length<=100,'select_targets');
  requireInput(context?.site && same(draft?.context,context),'review_context');
  requireInput(inputs && inputs===projection?.inputs,'stale_projection');
  const [planId,site,session,,centres]=JSON.parse(inputs);
  const s=context.site;
  requireInput(planId===plan.id && same(site.slice(0,4),[s.latitude,s.longitude,s.timezone,s.elevation_m??0]) &&
    context.minimum_altitude===session.minimum_altitude && same(context.sectors,session.sectors),'projection_context_mismatch');
  const frame=new Map(centres.map(c=>[c[0],c]));
  requireInput(frame.size===centres.length,'ambiguous_centre');
  const base={...draft,blocks:[]};
  validateSchedule(base,plan.items);
  const window=range(context), darkness=intervals(projection.darknessIntervals);
  const weather=input.weather;
  if(weather)requireInput(weather.revision&&Array.isArray(weather.intervals)&&
    weather.intervals.length<=72&&weather.intervals.every(([a,b])=>Number.isSafeInteger(a)&&Number.isSafeInteger(b)&&a<b),
    'weather_unavailable');
  const entries=new Set(plan.items.map(item=>item.id));
  requireInput(entries.size===plan.items.length && Array.isArray(draft.blocks),'invalid_entries');
  const blocks=new Map(draft.blocks.map(b=>[b.entry_id,b]));
  requireInput(blocks.size===draft.blocks.length && draft.blocks.every(b=>{
    const [a,z]=range(b);
    return entries.has(b.entry_id)&&Number.isFinite(a)&&Number.isFinite(z)&&z-a>=MIN_BLOCK;
  }),'invalid_draft');
  const fixed=new Set(fixedEntryIds);
  requireInput([...fixed].every(id=>blocks.has(id)),'missing_fixed_block');
  const locked={...draft,blocks:draft.blocks.filter(b=>fixed.has(b.entry_id))};
  const free=scheduleGaps(locked), byTarget=new Map(), issues=scheduleConflicts(draft);
  const jobs=plan.items.map(item=>{
    const id=item.id, target=item.target_id, centre=frame.get(target);
    requireInput(centre && Number.isFinite(centre[1]) && Number.isFinite(centre[2]) &&
      centre[1]>=0 && centre[1]<24 && Math.abs(centre[2])<=90 &&
      ['ICRS','J2000','FK5'].includes(centre[3]) &&
      Number.isInteger(item.duration_minutes) && item.duration_minutes>=1 && item.duration_minutes<=720,
      'invalid_entry_or_centre');
    if (!byTarget.has(target)) {
      const row=projection.results.get(target);
      requireInput(row?.id===target,'wrong_identity');
      byTarget.set(target,science(row,window,darkness,weather?.intervals));
    }
    const data=byTarget.get(target), requested=item.duration_minutes*MIN_BLOCK;
    const cadence=acquisitionCadence(item.wall_budget?'live':input.mode,item.capture?.seconds);
    const integrationGoal=visitGoalSeconds(item)*1000;
    const goal=item.wall_budget ? requested : acquisitionWall(integrationGoal,cadence);
    const minimum=Math.max(MIN_BLOCK,acquisitionWall(1,cadence));
    const capacity=wall=>acquisitionCapacity(wall,cadence);
    const previous=blocks.has(id) ? range(blocks.get(id)) : null;
    const request=Math.max(goal,previous ? previous[1]-previous[0] : 0);
    if (previous && contains([window],...previous) && !contains(data.available,...previous)) {
      // Report only the incremental loss at each gate. An altitude failure
      // already classified as outside_limits is not a skyline obstruction.
      let remainder=[previous];
      for (const [kind,spans] of Object.entries(data.limits)) {
        if (!spans) continue;
        const next=intersectIntervals(remainder,spans);
        const excluded_ms=length(remainder)-length(next);
        if (excluded_ms) issues.push({kind,entries:[id],excluded_ms});
        remainder=next;
      }
    }
    const windows=fixed.has(id) ? [previous] : intersectIntervals(data.available,free);
    return {...data,id,target,centre,goal,integrationGoal,minimum,capacity,cadence,request,previous,fixed:fixed.has(id),windows};
  });
  const lockedErrors=issues.filter(e=>e.entries.every(id=>fixed.has(id)));
  return {draft,plan,jobs,window,darkness,issues,lockedErrors,blocks,weather};
}

function validate(problem, draft) {
  const {plan,jobs,blocks}=problem;
  validateSchedule(draft,plan.items);
  const byEntry=new Map(draft.blocks.map(b=>[b.entry_id,b]));
  for (const j of jobs) {
    const b=byEntry.get(j.id);
    if (j.fixed) requireInput(same(b,blocks.get(j.id)),'fixed_block_changed');
    if (!b) continue;
    const [a,z]=range(b);
    const check=reviewAcquisitionWindow(draft,j.id,a,z,j.limits);
    requireInput(!check.unavailable && !check.issues.length &&
      coversOpportunity(j.row,a,z) && contains(j.available,a,z),'invalid_proposal');
  }
}

function summary(jobs, draft, valid) {
  const byId=new Map(draft.blocks.map(b=>[b.entry_id,range(b)]));
  let raw=0, credit=0, requested=0, covered=0;
  for (const j of jobs) {
    const [a,z]=byId.get(j.id)??[0,0];
    raw+=z-a;
    requested+=j.integrationGoal;
    credit+=Math.min(j.capacity(z-a),j.integrationGoal);
    if (j.integrationGoal>0 && j.capacity(z-a)>=j.integrationGoal) covered++;
  }
  return {valid,blocks:draft.blocks.length,goal_ms:requested,sum_block_ms:raw,
    occupied_ms:valid?raw:null,goal_coverage_ceiling_ms:valid?credit:null,
    goals_covered_by_wall_time:valid?covered:null,accepted_integration_ms:null};
}

// Split gaps at real changes in eligibility. "Usable" is an opportunity,
// not a claim that a new block can be inserted under the v1 entry contract.
function describeGaps(problem, draft) {
  const {jobs,darkness}=problem;
  const gaps=[];
  const occupancy=new Map(draft.blocks.map(b=>[b.entry_id,range(b)]));
  for (const [a,b] of scheduleGaps(draft)) {
    const points=new Set([a,b]);
    for (const spans of [darkness,...jobs.map(j=>j.available)]) {
      for (const pair of spans) for (const t of pair) if (a<t && t<b) points.add(t);
    }
    const times=[...points].sort((x,y)=>x-y);
    for (let i=1; i<times.length; i++) {
      const lo=times[i-1],hi=times[i];
      const eligible=jobs.filter(j=>contains(j.available,lo,hi));
      const open=eligible.filter(j=>{
        const period=occupancy.get(j.id);
        return !j.fixed && (!period || period[1]-period[0]<j.goal);
      });
      const kind=eligible.length ? 'usable_unallocated' :
        !contains(darkness,lo,hi) ? 'darkness_required' : 'no_target_opportunity';
      gaps.push({start_utc:utc(lo),end_utc:utc(hi),duration_ms:hi-lo,kind,
        eligible:eligible.map(j=>j.id),unmet_movable:open.map(j=>j.id)});
    }
  }
  return gaps;
}

function explain(job, block, allocations) {
  const allocated=block ? range(block)[1]-range(block)[0] : 0;
  const short=Math.max(0,job.integrationGoal-job.capacity(allocated));
  const longest=Math.max(0,...job.windows.map(([a,b])=>b-a));
  const reasons=[];
  if (short) {
    if (job.fixed) reasons.push('fixed_duration');
    else if (!job.available.length) reasons.push('outside_opportunity',job.losses.at(-1).constraint);
    else if (longest<job.goal) {
      if (length(job.windows)<length(job.available)) reasons.push('fixed_occupancy');
      reasons.push(length(job.windows)<job.goal ? 'insufficient_time' : 'fragmented_opportunity');
    } else reasons.push('competing_allocations');
  }
  // A counterfactual, never a second schedule: name what would have to
  // move to give this entry more time. Exclude all fixed reservations.
  let tradeoff=null;
  if (short && !job.fixed && longest>=job.minimum && longest>allocated) {
    const duration=Math.min(job.goal,longest);
    const [start]=job.windows.find(([a,b])=>b-a>=duration);
    const end=start+duration;
    const displaced=allocations.filter(b=>b.entry_id!==job.id &&
      Date.parse(b.start_utc)<end && Date.parse(b.end_utc)>start);
    tradeoff={start_utc:utc(start),end_utc:utc(end),
      requires_replanning:displaced.map(b=>b.entry_id),additional_ms:duration-allocated};
  }
  return {entry_id:job.id,target_id:job.target,centre:job.centre,fixed:job.fixed,
    clearance:job.clearance,opportunity_ms:length(job.available),losses:job.losses,
    longest_after_locks_ms:longest,goal_ms:job.goal,allocated_ms:allocated,cadence:job.cadence,
    shortfall_ms:short,reasons,tradeoff,previous:job.previous?.map(utc)??null,
    proposed:block?range(block).map(utc):null,
    alternatives:!short ? [] : job.fixed ? ['review_reservation'] :
      ['review_another_window',...(allocated?['retain_goal_with_partial_coverage']:['retain_unscheduled'])]};
}

function calculate(problem) {
  const {jobs,draft,window,issues,blocks,lockedErrors}=problem;
  const valid=!issues.length;
  const before=summary(jobs,draft,valid);
  if (lockedErrors.length) return {status:'blocked',before,issues,lockedErrors,
    alternatives:['review_fixed_allocations'],proposal:null};
  if (valid) validate(problem,draft);
  const solution=solveIntervals(jobs,window[0],valid);
  const proposed={...draft,blocks:solution.blocks.map(({job,start,end})=>
    job.previous && same(job.previous,[start,end]) ? blocks.get(job.id) :
      {entry_id:job.id,start_utc:utc(start),end_utc:utc(end)})};
  validate(problem,proposed);
  const after=summary(jobs,proposed,true);
  const gaps=describeGaps(problem,proposed);
  const byId=new Map(proposed.blocks.map(b=>[b.entry_id,b]));
  const entries=jobs.map(j=>explain(j,byId.get(j.id),proposed.blocks));
  const changed=entries.filter(e=>!same(e.previous,e.proposed)).map(e=>e.entry_id);
  const complete=after.goals_covered_by_wall_time===jobs.length;
  const capacity=length(union(jobs.flatMap(j=>j.available)));
  const shortage=Math.max(0,jobs.reduce((sum,j)=>sum+j.goal,0)-capacity);
  const proof=complete || solution.pruned===0;
  const impossible=shortage>0 || proof || entries.some(e=>e.longest_after_locks_ms<e.goal_ms);
  const recovered=intersectIntervals(scheduleGaps(draft),proposed.blocks.map(range));
  const satisfied=valid && before.goals_covered_by_wall_time===jobs.length;
  const status=satisfied?'already_satisfactory':!changed.length?'no_improvement_found':
    !proposed.blocks.length?'no_allocation':'feasible_proposal';
  return {status,before,after,changed,issues,entries,gaps,opportunity_union_ms:capacity,
    unavoidable_idle_ms:length(gaps.filter(g=>!g.eligible.length).map(range)),
    usable_unallocated_ms:length(gaps.filter(g=>g.eligible.length).map(range)),
    previously_idle_now_allocated_ms:length(recovered),
    capacity_shortfall_ms:shortage,
    goal_assessment:complete?'covered_at_estimated_cadence':impossible?'infeasible':'not_proven',
    search:{expanded:solution.expanded,pruned:solution.pruned,refinements:solution.refinements??0,coverage_counts_proven:proof,
      secondary_objectives:'best_found',target_changes:-solution.metrics[5]},
    unmodelled:['slew_and_settle',...(problem.weather?[]:['weather']),'rejection','equipment_readiness'],
    proposal:status==='feasible_proposal'?proposed:null};
}

// Before Apply, bind the preview to the exact plan and revision. After Apply,
// local notes and title edits may advance that revision without changing the
// draft. The store still enforces its revision and cross-window checks.
function token(input, applied=false) {
  const plan=input.plan;
  const scope=applied ? [plan.id,plan.site_id,plan.schedule,
    plan.items.map(({id,target_id,duration_minutes,assignment,capture,wall_budget,integration_goal_seconds})=>[id,target_id,duration_minutes,assignment,capture,wall_budget,integration_goal_seconds])]
    : [input.revision,plan];
  return JSON.stringify([scope,input.draftVersion,input.windowRevision,input.draft,
    input.context,input.inputs,input.mode,input.fixedEntryIds,input.weather,input.projection.inputs,
    input.projection.darknessIntervals,[...input.projection.results]]);
}
function current(input,expected,applied=false) {
  requireInput(!input.externalPending && !input.gesture && input.projection &&
    token(input,applied)===expected,'stale_proposal');
  return prepare(input);
}

export function previewOptimization(input) {
  return bindOptimizationReport(input,calculate(prepare(input)));
}

// The controller binds a report from its own worker to the originating snapshot.
// Both acceptance and saving still run the authoritative validators on this thread.
export function bindOptimizationReport(input, report) {
  const snapshot=token(input), original=structuredClone(input.draft);
  const schedule=structuredClone(report.proposal);
  let closed=false;
  return {
    report:structuredClone(report),
    cancel(){closed=true;},
    check(now) {
      requireInput(!closed,'stale_proposal');
      current(now,snapshot);
    },
    accept(now) {
      requireInput(!closed && schedule,'no_actionable_proposal');
      const checked=current(now,snapshot);
      validate(checked,schedule);
      const accepted=token({...now,draft:schedule,draftVersion:now.draftVersion+1},true);
      closed=true;
      return {
        draft:structuredClone(schedule),
        undo(latest) {
          current(latest,accepted,true);
          return structuredClone(original);
        },
        validateForSave(latest) {
          validate(current(latest,accepted,true),latest.draft);
          return structuredClone(latest.draft);
        }
      };
    }
  };
}
