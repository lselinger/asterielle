# Night Choreographer

This guide covers the Alpha.4 workflow and identifies the unreleased cadence and nominal-progress changes below.

Night Choreographer turns a group of photographic wishes into a programme you can review before committing observing time. It is useful when your targets compete for the same part of the night, when an obstruction interrupts a field, or when a later night offers a better chance to finish a project panel.

## Propose a programme

1. In **Mission Control**, check the observatory mode and **Site & skyline**. Open **Plan controls → WISH** and add the desired targets, pinned fields or project objectives. Set their priorities. For a real-site forecast, use **Weather outlook** to read the cached result or explicitly request a refresh. [Set up WISH](wish.md) · [Review weather](weather-intelligence.md)
2. Choose **Plan controls → Night Choreographer**. Select the wishes to include. Enter the **First evening**, **Start time** and **End time**. Set **End the next day** for overnight availability. Select the evenings of interest, up to three within this date range.
3. Expand **Weather, Moon and overhead estimates** to review the limits. Known unfavourable hours are excluded from the coordinated plan. **Require favourable forecast hours** also excludes unconfirmed hours. The ordinary Mission Control planner remains available when you want to make a manual placement. The setup, target-change, filter-change and finalization values are editable estimates in minutes. These values reserve time and do not measure equipment readiness.
4. Choose **Propose programme**. Open each evening to review the timeline, field, capture settings and estimated transitions. Expand **Timing and completion criteria** for earliest and latest eligible starts at the proposed duration. Under **Idle intervals and alternative opportunities** inspect unallocated time and the applicable weather and survey limits. In Alpha.4, **Remaining objectives** shows proposed wall time and applicable finalized Holodeck credit. The unreleased development build also shows nominal progress for manual planning and device-verified physical integration where available.
5. Choose **Save reviewed programme** to retain this proposal in this browser. Under **Saved observing programme**, choose **Transfer [date] to Mission Control** to create a separate proposed plan for that evening. Its visits use SMART's reviewed allocations. In the unreleased development build, live visits retain separate reviewed integration goals and wall reservations that include estimated recurring acquisition overhead. Project associations are checked against existing project goals and pinned records. If confirmation is interrupted, use **Resume night handoff**. If the plan needs manual repair, **Keep any created plan for manual review** releases the pending handoff while retaining the plan.
6. In Mission Control inspect the transferred schedule and visit identities. Choose **Refresh observing windows** when prompted. Subsequent manual changes are under Mission Control's own review controls. Reassess the programme to obtain a fresh coordinated allocation before relying on estimates for a changed schedule.

The timeline shows favourable hours in blue, unconfirmed forecast conditions in sand, and estimated reservations in violet. An interval below an entered obstruction can still be usable when the survey establishes a clear gap. The solver can schedule another target in the intervening time. Where geometric visibility is available and clearance remains unknown, the visit shows the uncertainty. A modelled forecast does not provide physical clearance.

## Reassess after something changes

Return to **Night Choreographer → Saved observing programme → Reassess saved programme** after an updated forecast, survey, objective, missed window or finalized visit. Alternatively adjust the evenings and use **Propose programme**. **Changes from the saved programme** shows the updated timing and reasons. **Save reviewed programme** is the explicit replacement action. Earlier Mission Control plans and completed acquisition records remain available.

A project visit that stops early can still leave eligible finalized integration. Reassessment uses the project ledger's updated balance. Only qualified finalized Holodeck receipts contributed project integration in this scope. Holodeck creates simulated evidence. Recorded Sky can replay genuine archived exposures, with its own provenance, and does not turn those exposures into physical acquisition now. Ordinary wishes keep their requested integration until the observer revises them or uses a tracked project.

**Unreleased development build.** SMART compares opportunities using priority and scarcity, then forecast evidence, clearance, transition cost and geometric preferences. It accounts for a bounded set of alternative interval allocations. Proposed wall time is the scheduled interval available for the visit. The integration ceiling reflects whole subexposures at the estimated frame cadence. The 10-second S30 Pro estimate adds seven seconds per frame, rounded up from two indoor normal Observe cycles. This is an estimate, not a guarantee of accepted frames or field throughput. Other durations use an eight-second planning allowance. Deferred exposure settings reserve time on a 10-second assumption and still need review. Setup, target changes, filter changes and finalization retain their separate reserves. Expected accepted integration remains unknown. [SMART allocation](../smart-optimize.md) · [Photographic Projects](../user-guide/projects.md)

## Programme handoff

**Download programme JSON** exports the reviewed site and objective identities, WISH revision, estimates, candidate intervals, approved planning windows and ordered visits. Each visit carries its field centre, composition and objective revisions where applicable, earliest and latest starts, nominal settings, estimated transition requirements, and completion and reassessment information. Use the current authenticated WISH verification before converting a recommendation into a new plan. A saved programme can outlive its short-lived assessment, so re-assess after expiry.

The handoff carries `execution_authorized: false`. Use **Review programme in MAGIC** to inspect the capture settings, observing windows and mode before separately authorizing a run. See [MAGIC](magic.md) for Holodeck execution, Recorded Sky replay, attended physical review and the supervised physical qualification boundary.

![Two-visit Holodeck programme proposal](../images/showcase/alpha4-programme.png)

*Authenticated Holodeck rehearsal with simulated equipment and calculated windows. The zero transition estimates shown are test values.*
