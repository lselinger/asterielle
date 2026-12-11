# Asterielle Alpha.1.2.2 · Mission Control

Planning Desk puts the target list, night summary, Celestial Trajectory and acquisition timeline in one workspace. Open **Plan** from the main application. Set a site and observing window, add targets, then allocate time by dragging a block or entering precise times. **Fit to viewport** adapts the desk to a smaller display. Use **Pop out** and **Fullscreen** to keep the plan visible beside Workbench.

**SMART Correct** explains the limiting condition and offers a preview of a valid alternative when one can be calculated. It tries to keep the requested duration, then offers a shorter block if needed. Review the suggested times and save the schedule when ready. Integration goals and other allocations remain unchanged.

Add **Celestial Trajectory** to Workbench to follow an active observation. The instrument uses confirmed observing state for its active target and shows accepted integration when the observation reports it.

Holodeck lets you try the same tools against the prairie, coastal and desert planning sites. Its equipment and images are simulated. Astronomical timing is calculated for the selected site and date. Unknown skyline clearance, weather and equipment readiness remain outside the planning estimate.

## Compatibility and limits

- Plan data and saved layouts stay local to the browser profile. Main and detached windows share saved plans. Concurrent saves may require loading the newer version and reviewing your draft.
- The Workbench upgrade keeps the existing layout and viewer settings. The previous Workbench layout remains available to Alpha.1.2.1 on rollback.
- Scheduled wall time, requested integration and actual accepted integration are separate. Mission Control creates a plan for review. SMART Night and Night Choreographer execution remain future work.
- Alpha.1.2.2 adds planning and presentation to the Alpha.1.2.1 telescope baseline. Physical acceptance from that release applies to its existing S30 Pro Alt/Az workflows. This release adds no outdoor optical, EQ or hardware qualification.

See the [Planning Desk guide](nightfall.md), [Holodeck guide](holodeck.md) and [Alpha.1.2.1 notes](alpha-1.2.1.md).
