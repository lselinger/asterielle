// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Single telescope, half-open integer UTC millisecond intervals. No astronomy,
// persistence, or device access. Fixed reservations have already been cut out.
export const MIN_BLOCK = 60000;
const EXACT_LIMIT = 12;
const BEAM_WIDTH = 128;

function firstFit(windows, cursor, duration) {
  for (const [lo, hi] of windows) {
    const start = Math.max(cursor, lo);
    if (start + duration <= hi) return start;
  }
  return null;
}

function better(a, b) {
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] > b[i];
  return false;
}

function metrics(blocks) {
  let full = 0, credit = 0, reserve = 0, switches = 0, altitude = 0, changes = 0;
  const targets = new Set();
  for (const [i, {job, start, end}] of blocks.entries()) {
    targets.add(job.target);
    const duration = end - start;
    full += Number(duration >= job.goal);
    credit += Math.min(duration, job.goal);
    reserve += Math.min(duration, job.request);
    if (i && blocks[i-1].job.target !== job.target) switches++;
    altitude += Math.round(job.altitude((start+end)/2) * 100) * duration;
    if (job.previous && (job.previous[0] !== start || job.previous[1] !== end)) changes++;
  }
  return [targets.size, blocks.length, full, credit, reserve, -switches, altitude, -changes];
}

// Preserve the sequence and its chosen opportunity islands. Compact towards
// one end, spend the freed slack in the opposite direction, then centre near
// culmination if possible. A fixed block is never moved or crossed.
function refine(blocks, reverse) {
  const rows = blocks.map(b => ({...b}));
  if (reverse) rows.reverse();
  for (const b of rows) {
    const span = b.job.windows.find(([a,z]) => a <= b.start && z >= b.end);
    [b.lo, b.hi] = b.job.fixed ? [b.start,b.end] : span;
  }
  function slide(b, start) {
    b.end += start - b.start;
    b.start = start;
  }
  for (let i = rows.length-1; i >= 0; i--) {
    const b = rows[i], next = rows[i+1];
    slide(b, reverse ? Math.max(b.lo, next?.end ?? b.lo)
                     : Math.min(b.hi, next?.start ?? b.hi) - (b.end-b.start));
  }
  // Give goals first call on slack. Extra wall time only restores an explicit
  // longer draft reservation, never an assumed slew or acceptance rate.
  for (const field of ['goal','request']) {
    for (let i = 0; i < rows.length; i++) {
      const b = rows[i], left = rows[i-1], right = rows[i+1];
      const lo = Math.max(b.lo, (reverse ? right : left)?.end ?? b.lo);
      const hi = Math.min(b.hi, (reverse ? left : right)?.start ?? b.hi);
      const duration = Math.min(hi-lo, Math.max(b.end-b.start, b.job[field]));
      b.start = reverse ? hi-duration : lo;
      b.end = b.start+duration;
    }
  }
  if (reverse) rows.reverse();
  for (const [i, b] of rows.entries()) {
    const duration = b.end-b.start;
    const lo = Math.max(b.lo, rows[i-1]?.end ?? b.lo);
    const hi = Math.min(b.hi, rows[i+1]?.start ?? b.hi)-duration;
    const preferred = b.job.previous?.[0] ?? b.start;
    const starts = [preferred, b.start, lo, hi, b.job.peak - Math.floor(duration/2)];
    let score = -Infinity, best = b.start;
    for (const value of starts) {
      const at = Math.min(hi, Math.max(lo,value));
      const quality = Math.round(b.job.altitude(at+duration/2)*100);
      if (quality > score) { score = quality; best = at; }
    }
    slide(b, best);
  }
  return rows;
}

// For any given set of entries and count of full goals, an earlier finish
// dominates a later one for all future feasibility decisions. Partial visits
// can be shrunk to the editor minimum for this proof. Geometry and partial
// duration are secondary heuristics, never part of the proof.
function frontier(jobs, fixedTargets, start, consider) {
  const ids = new Map([...fixedTargets].map((id,i) => [id,i]));
  const bit = i => 1n << BigInt(i);
  const keys = jobs.map((job,i) => {
    if (!ids.has(job.target)) ids.set(job.target, ids.size);
    return {job, entry:bit(i), target:bit(ids.get(job.target))};
  });
  let states = [{mask:0n, targets:bit(fixedTargets.size)-1n, distinct:0, full:0, end:start}];
  let expanded = 0, pruned = 0;
  for (let depth = 1; depth <= jobs.length && states.length; depth++) {
    const next = new Map();
    for (const state of states) {
      expanded++;
      for (const {job,entry,target} of keys) {
        if (state.mask & entry) continue;
        const mask = state.mask | entry;
        for (const duration of job.goal === MIN_BLOCK ? [MIN_BLOCK] : [job.goal,MIN_BLOCK]) {
          const a = firstFit(job.windows, state.end, duration);
          if (a === null) continue;
          const end = a + duration, full = state.full + Number(duration === job.goal);
          const key = (mask << 7n) | BigInt(full); // planner admits at most 100 entries
          const prior = next.get(key);
          if (prior && prior.end <= end) continue;
          next.set(key, {mask,full,end,targets:state.targets|target,
            distinct:state.distinct+Number(!(state.targets & target)), prev:state, job, start:a});
        }
      }
    }
    states = [...next.values()];
    const rank = (a,b) => b.distinct-a.distinct || b.full-a.full || a.end-b.end;
    if (jobs.length > EXACT_LIMIT && states.length > BEAM_WIDTH) {
      // Preserve both quick-finishing and full-goal paths on crowded nights.
      const half = BEAM_WIDTH/2;
      const keep = new Set(states.sort(rank).slice(0,half));
      for (const s of states.sort((a,b) => a.end-b.end || rank(a,b))) {
        if (keep.size === BEAM_WIDTH) break;
        keep.add(s);
      }
      pruned += states.length-keep.size;
      states = [...keep];
    }
    if (!states.length) break;
    // Materialize a few tied witnesses, not every subset.
    const ranked = [...states].sort(rank);
    for (const best of ranked.slice(0,6)) {
      const path = [];
      for (let s=best; s.prev; s=s.prev) path.push({job:s.job,start:s.start,end:s.end});
      consider(path.reverse());
    }
  }
  return {expanded,pruned};
}

// Earlier finish proves counts, but discards paths with more usable slack.
// Revisit tied orders on small crowded plans. Enumerate minimum/full visits
// and each distinct island, then refine lengths. Stop at the duration bound
// or deterministic work budget. No exhaustive claim about tie breakers.
function recoverSlack(jobs, fixed, start, score, consider) {
  if (!jobs.length || jobs.length>6) return 0;
  const needed=score()[1]-fixed.length;
  const fullNeeded=score()[2]-fixed.filter(b=>b.end-b.start>=b.job.goal).length;
  let ceiling=0, cursor=start;
  for (const [a,b] of jobs.flatMap(j=>j.windows).sort((x,y)=>x[0]-y[0])) {
    ceiling+=Math.max(0,b-Math.max(a,cursor));
    cursor=Math.max(cursor,b);
  }
  ceiling=Math.min(ceiling, jobs.reduce((sum,j)=>sum+
    Math.min(j.goal,Math.max(...j.windows.map(([a,b])=>b-a))),0));
  ceiling+=fixed.reduce((sum,b)=>sum+Math.min(b.end-b.start,b.job.goal),0);
  let visited=0;
  const path=[];
  function visit(mask,time,full) {
    if (visited>=20000 || score()[3]>=ceiling) return;
    visited++;
    if (path.length===needed) { consider(path); return; }
    for (const [i,job] of jobs.entries()) {
      if (mask & (1<<i)) continue;
      for (const [a,b] of job.windows) {
        const next=Math.max(a,time);
        for (const duration of job.goal===MIN_BLOCK?[job.goal]:[job.goal,MIN_BLOCK]) {
          const count=full+Number(duration===job.goal);
          if (count>fullNeeded || count+needed-path.length-1<fullNeeded || next+duration>b) continue;
          path.push({job,start:next,end:next+duration});
          visit(mask | (1<<i),next+duration,count);
          path.pop();
        }
      }
    }
  }
  visit(0,start,0);
  return visited;
}

export function solveIntervals(entries, start, validDraft) {
  const prior = entries.filter(j=>j.previous).map(job =>
    ({job,start:job.previous[0],end:job.previous[1]})).sort((a,b)=>a.start-b.start);
  const fixed = prior.filter(b=>b.job.fixed);
  const jobs = entries.filter(j=>!j.fixed && j.windows.some(([a,b])=>b-a>=MIN_BLOCK));
  let best = validDraft ? prior : fixed, score = metrics(best);
  const done = () => score[2] === entries.length;
  const result = proof => ({blocks:best, metrics:score, ...proof});
  if (done()) return result({expanded:0,pruned:0,unchanged:true});

  function assess(rows) {
    const value = metrics(rows);
    if (better(value,score)) { best=rows; score=value; }
  }
  function consider(path) {
    const rows = [...fixed,...path].sort((a,b)=>a.start-b.start);
    if (rows.length < score[0]) return;
    assess(rows);
    assess(refine(rows,false));
    assess(refine(rows,true));
  }
  // Deterministic incumbents. If any witness meets every goal, the primary
  // upper bound has already been reached, independent of target count.
  if (validDraft) consider(prior.filter(b=>!b.job.fixed));
  const indices = new Map(jobs.map((j,i)=>[j,i]));
  const grouped=new Map([...new Set(jobs.map(j=>j.target))].map((id,i)=>[id,i]));
  const orders = [
    j=>indices.get(j), j=>j.windows.at(-1)[1], j=>j.peak,
    j=>j.previous?.[0] ?? Infinity, j=>grouped.get(j.target),
    j=>Math.max(...j.windows.map(([a,b])=>b-a))-j.goal,
  ];
  const tried=new Set();
  for (const key of orders) {
    const order = [...jobs].sort((a,b)=>key(a)-key(b));
    const sequence=order.map(j=>indices.get(j)).join(',');
    if (tried.has(sequence)) continue;
    tried.add(sequence);
    for (const mode of ['full','minimum','longest']) {
      const path = [];
      let cursor=start;
      for (const job of order) {
        let duration=mode==='minimum' ? MIN_BLOCK : job.goal;
        if (mode==='longest') {
          duration=Math.min(job.goal,Math.max(0,...job.windows.map(([a,b])=>b-Math.max(a,cursor))));
          if (duration<MIN_BLOCK) continue;
        }
        const a=firstFit(job.windows,cursor,duration);
        if (a!==null) {
          cursor=a+duration;
          path.push({job,start:a,end:cursor});
        }
      }
      consider(path);
    }
  }
  if (done()) return result({expanded:0,pruned:0});
  const proof = frontier(jobs,new Set(fixed.map(b=>b.job.target)),start,consider);
  proof.refinements=recoverSlack(jobs,fixed,start,()=>score,consider);
  return result(proof);
}
