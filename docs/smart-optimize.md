# SMART Optimize • whole-night scheduling engine

Open **SMART Optimize** from **Plan check** in Mission Control. Review its comparison, then apply or cancel the proposal. You can undo an applied proposal until you save or make another relevant schedule edit. [Illustrated walkthrough](plan-your-first-night.md#optimize-the-whole-night).

The published Alpha.4 release provides SMART planning. The recurring acquisition overhead described in the planning contract below is an unreleased development change.

The browser uses the current plan and calculated observing opportunities. SMART preserves the requested targets and goals. Each block proposes telescope occupancy. Your integration goal is a request, and accepted integration is measured during observation. SMART Correct reviews an individual window.

## Scientific and planning contract

- One telescope, half-open UTC intervals. A shared endpoint is legal. Resolve
  dates, timezone transitions, altitude, selected compass sectors, astronomical
  darkness and skyline in the existing calculator. Use the resolved UTC endpoints,
  never the rounded display duration. Merge touching intervals before rounding a
  microsecond **start up** and an **end down** to schedule v1 milliseconds.
- For entry *i*, form the intersection of the observing window, darkness,
  altitude/direction intervals, known clear skyline segments and the authoritative
  opportunity. A partially measured skyline contributes only confirmed clear
  segments. A missing skyline retains Nightfall's geometric estimate and explicit
  unknown clearance. A Holodeck horizon is simulated. No assumptions about weather,
  power, seeing, guiding, Moon avoidance or equipment readiness.
- Bind the effective acquisition centre [target ID, RA hours, Dec degrees, frame]
  used for that calculation. A personal framing ID remains independent of its
  catalogue parent. Never resolve by name. Deduplicate geometry by identity while
  scheduling every plan **entry** independently. Existing v1 plans support up to
  100 entries, one contiguous block per entry, including repeats of the same
  target. Keep the one-minute minimum. An unscheduled entry retains its goal.
  Never turn one goal into several new entries or duplicate its exposure request.
- A fixed entry reserves its original interval. Subtract all fixed occupancy before
  solving for flexible entries. Reject incompatible locks. Version 1 has no stored
  priority or lock field. The caller can supply explicit fixed IDs without changing
  the schema. Never infer a hard lock, priority or overhead from notes or order.
- A goal is desired accepted exposure time. Live planning estimates how many
  whole exposures fit within the wall interval using exposure duration plus
  recurring acquisition overhead. The estimate uses seven seconds of overhead
  for a 10-second S30 Pro recipe, rounded up from the indoor normal Observe
  measurements in [#17](https://github.com/lselinger/asterielle/issues/17).
  Use eight seconds when a comparable measurement is unavailable, including
  deferred settings that use a 10-second estimate. A transferred Night
  Choreographer visit keeps separate integration and wall-time values. Its
  reservation already includes recurring overhead. A split must fit the whole
  exposures for the original goal in both new reservations. Holodeck
  uses its simulated timing. SMART leaves setup, transitions, finalization and
  rejection for review. Actual integration remains unset in a proposal.

## Why this search

Single-window nearest-fit correction cannot move a flexible visit out of another
target's only viable period. A uniform minute grid can lose a valid boundary,
and a dense millisecond grid would need 172.8 million time points for 48 hours.
A general-purpose constraint solver adds runtime, packaging and platform work.
The following interval algorithm uses no external solver or new dependencies.

1. Admit only scientifically feasible, nonoverlapping candidates respecting locks.
   Preserve a valid plan that already covers every goal. Otherwise compare the
   valid current schedule, several deterministic whole-plan orders and search
   witnesses. Use earliest eligible starts, scarce/deadline-first orders, grouped
   identities, peak and prior ordering as candidates. Never use these alone to
   assert infeasibility.
2. Compare lexicographically by distinct identities served, entries served, goals
   covered by wall time, total capped credit, preservation of explicitly requested
   extra time, fewer target switches, higher duration-weighted midpoint altitude,
   then fewer changes to existing blocks. Keep the incumbent on an exact tie.
   This chooses broad coverage over sacrificing a selected visit for a long one.
   It can leave a short visit, including one minute, on a crowded night. Make
   these compromises explicit in the preview. There is no promise of usable frames.
3. For flexible entries keep the earliest finish F(S,k) for the set S served with
   k full goals. Start with the empty set at the window start. For each unused
   entry try the earliest feasible block of its goal length or one minute in any
   remaining island, update k, and retain the earliest finish of each successor.
   A shorter-than-goal visit can always be shortened to the minimum for these
   count objectives. An earlier finish for the same S and k can realize every
   feasible suffix of a later one. Locks are already removed. The set determines
   both distinct identity and entry counts. This proves the first three counts
   when unpruned, including fixed contributions. A full witness also attains their
   joint upper bound. This proof does not cover partial minutes or geometry.
4. Up to 12 movable, eligible entries use the unpruned frontier. Worst case
   O(n² 2ⁿ w) time for w islands per entry, O(n 2ⁿ) retained states including
   predecessor chains. For more entries, retain up to 128 states per depth,
   balancing coverage and early finish. Deterministic input order breaks ties,
   with no wall-clock timeout or randomness. Report pruned counts. A feasible
   schedule is the best found unless independently certified. Failure under
   pruning alone never proves impossibility.
5. Compact witnesses in both directions, expand into slack up to goals then
   existing reservations, and slide towards favourable altitude within each
   island. Use linear interpolation of preindexed scientific samples only to
   rank alternatives. At most six flexible entries get an additional search of
   tied orders and islands, bounded by 20,000 nodes or a duration upper bound.
   Secondary criteria always report best found. No implicit SMART Fill after
   goals are covered.

## Mission Control integration

1. The planner static assets include the worker, preview controller, adapter and
   interval search. Find the adapter in
   [smart-optimize.js](../web/smart-optimize.js) and the pure interval search in
   [smart-intervals.js](../web/smart-intervals.js). Other recommendation producers
   can consume the same interval search and validation. Do not fork the planner.
2. Plan check enables preview for a nonempty plan with current geometry and a
   matching observing context. It uses committed draft blocks. Precise editor
   fields stay separate until the user applies them. Gestures, pending writes
   and concurrent changes prevent acceptance. Use the bound draft, or
   {version: 1, context, blocks: []} before any allocation. Get the active
   projection from planned() in planner-visibility.js. Its inputs are the existing
   serialized inputKey(plannedTargets()), including site, simulator, time intent,
   horizon and centres. Supply the freshly evaluated key separately. Never adapt a
   stale cached page or supply a catalogue parent in place of a framing ID.
3. Run preview on demand. The worker receives a cloned snapshot, including the
   geometry Map. The preview controller binds its report to the originating
   snapshot and revalidates on the main thread. Closing or invalidating the
   preview terminates the worker. No API or server-side state is required.

```js
const request = {
  plan, draft, context, revision: state.revision, draftVersion,
  projection: planned(), inputs: inputKey(plannedTargets()),
  externalPending, gesture: Boolean(gesture), fixedEntryIds: []
};
const preview = previewOptimization(request);
const {report} = preview;
// On cancellation call preview.cancel() and leave the draft alone.
// Only on explicit acceptance, with a newly collected snapshot
const edit = preview.accept(snapshot());
draft = edit.draft;
draftVersion++;  // one mutation, clear obsolete numeric fields and mark dirty
// Before saving, inside the existing coordinated write, with a fresh snapshot
const validated = edit.validateForSave(snapshot());
// Use the normal store.save and preserve the current active plan identity.
// Alternatively, before saving or making another change
draft = edit.undo(snapshot()); // original draft, which may itself need repairs
```

4. The handle has a private deep copy. It compares plan, revision, draft,
   draft generation, effective centres, context, locks, current geometry and
   limits on acceptance, undo and save. Busy or stale snapshots fail closed.
   Undo restores the original **draft**. The caller restores its prior dirty flag
   and order. Discard this undo handle after any subsequent edit or save.
   A valid subsequent manual edit follows normal validation. Never restore old
   storage. In planner.js run the save guard in the existing withPlanWrite
   callback before mutating the plan, keep createStore's raw-value check, and
   reject pending external updates. Do not nest the same browser lock. Preserve
   chronological sorting and every unscheduled entry. Report exceptions without
   dropping user input. Preview acceptance alone never saves.
5. The adapter independently reruns validateSchedule, reviewAcquisitionWindow
   and coversOpportunity. The integration still owns whole-workspace validation
   through validateState, including catalogue membership and the persisted size
   limit. Keep save/undo in one coordinated editor. Test simultaneous main and
   detached edits when wiring the interface.

## Reading the JSON

- Only feasible_proposal includes an actionable schedule. already_satisfactory,
  no_improvement_found, no_allocation and blocked are non-actionable. Missing
  geometry, malformed entries, stale state and context mismatches fail before
  offering any proposal.
- before and after distinguish raw sum_block_ms from valid occupied_ms and
  goal_coverage_ceiling_ms. Invalid drafts receive no occupancy or integration
  credit. issues names the affected entries. Constraint losses are incremental
  in darkness, visibility, skyline and opportunity order to avoid double counting.
- entries compares original and proposed UTC ranges, retains centres, clearance,
  goal and shortfall, and indicates alternatives. A tradeoff describes what could
  fit **if** specified other visits were replanned. It is never an applicable
  schedule. Review all shortened, moved and unallocated entries before accepting.
- capacity_shortfall_ms is a lower bound from the union of eligible time.
  goal_assessment is covered_at_estimated_cadence, infeasible when proven by the
  union bound, individual contiguous limits or complete search, or not_proven.
  search.coverage_counts_proven applies only to the leading coverage counts.
- previously_idle_now_allocated_ms is the intersection of old free time and new
  occupancy. It is gross reclaimed time. Gaps with no eligible targets are
  unavoidable for the current selection and constraints. usable_unallocated
  means at least one target could see that time. It can be surplus after all
  goals, a sub-minute fragment or time needing reallocation. unmet_movable lists
  candidates with remaining goals, without promising that a new block will fit.
  Sum only the union across targets.

## Reproduce

Use the existing scientific Python environment including the Holodeck terrain
reader. Run from the isolated source root. The native browser harness serves
only test modules and projections on loopback, in a disposable profile.

```sh
PYTHONPATH=. python3 -B scripts/smart_fixtures.py > /tmp/smart-sky.json
python3 -B scripts/run_smart.py /tmp/smart-sky.json > /tmp/smart-results.json
PYTHONPATH=. python3 -B -m unittest discover -s tests -p 'test_nightfall*.py'
```

For engine-only tests omit the JSON argument. For an independent hardware
comparison reuse the exact same projection JSON on both CPUs. Times cover
preview generation and its validators, excluding initial astronomy, rendering,
browser startup and persistence. Tests also use the actual planner store with a
memory backing, compare small cases against exhaustive enumeration and check
each proposed schedule against the application validators. They do not qualify
a future UI, multi-window event delivery or any physical operation.
