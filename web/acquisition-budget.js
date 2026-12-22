// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Keep in step with acquisition_budget.py, which verifies physical programme
// allocations on the server. Setup, transitions and finalization are separate.
export function acquisitionCadence(mode, seconds) {
  if (mode !== 'live') return null;
  const known = seconds === 10;
  const sub = seconds ?? 10;
  return {sub, overhead:known ? 7 : 8, source:known ? 'observe_10s_bench' : 'planning_default',
    deferred:seconds == null};
}
export function acquisitionCapacity(wall, cadence) {
  if (!cadence) return wall;
  return 1000*cadence.sub*Math.floor(wall/(1000*(cadence.sub+cadence.overhead)));
}
export function acquisitionWall(goal, cadence, quantum=1) {
  if (!cadence) return goal;
  const frames=Math.ceil(goal/(1000*cadence.sub));
  return quantum*Math.ceil(frames*1000*(cadence.sub+cadence.overhead)/quantum);
}
export function acquisitionCadenceLabel(cadence) {
  if (!cadence) return 'Simulated cadence';
  const evidence=cadence.source==='observe_10s_bench' ? 'rounded from indoor 10 s S30 Pro Observe cadence' : 'planning default';
  return cadence.overhead+' s per frame · '+evidence+(cadence.deferred?' · assumes 10 s until exposure is chosen':'');
}
