# Nightfall · choose what to observe

**SMART Optimize** previews a whole-plan proposal using current calculated opportunities. Use **SMART Correct** for individual windows. A block reserves wall time, an integration goal requests exposure time, and accepted integration is measured by an observing session. See [the illustrated workflow](plan-your-first-night.md#optimize-the-whole-night).

Open **Plan** to use the Planning Desk. Choose **Add target** to open the catalogue without moving the dashboard. Select a target name in the observing list to open its inspector. Use **Site & skyline** and **Observing window** to set your site, local start and end, minimum altitude and directions. Select **Next day** for an overnight session. Twilight suggestions use the selected site's local date and may be unavailable when the Sun never reaches that boundary.

To compare candidates, open **Explore Sky**, search for a target, then expand **Filter & visibility tools → Visibility and ranking tools** and calculate the current page. Rank by dark opportunity, continuous clear and dark time, or geometric altitude and duration. Use **Only targets with a dark opportunity** to narrow the results. Select **Add to plan** to keep the target in your list.

- **Usable dark windows** lists the intervals that satisfy astronomical darkness, minimum altitude and selected directions. Where a skyline is available, the calculation also checks clearance. Where it is unavailable, the results are geometric estimates with unconfirmed clearance.
- The integration ceiling adds those intervals before exposure overhead, rejected frames, or scheduling competition. The continuous duration helps judge whether a single uninterrupted block can fit.
- **Visibility intervals & sampled track** shows rise, upper transit and set when they fall inside the selected window. It also shows the catalogue track, topocentric Moon position and separation, and the estimated illuminated fraction of the lunar disc. Lunar proximity is an advisory reading. It does not predict sky brightness.
- Live skyline measurements belong to their site. Unmeasured bearings remain unknown. Weather, seeing and hardware readiness are outside the calculation.

Choose **Fit to viewport** to fit the desktop instruments to your available height. The fitted desk keeps the time plot and acquisition lanes together while secondary panels can scroll. Choose **Standard view** to return to the roomier layout.

**Pop out** opens the desk in its own browser window with a **Fullscreen** control. Within the same browser profile, saved plan edits and selection follow across windows. Schedule drafts are local until saved. If another window changes the saved plan while you have a draft, the desk retains your local entries and blocks saving until you load the latest version.

## Allocate telescope time

The trajectory chart and timeline share one time axis. The side instruments show the planning site, calculated lunar readings and schedule checks. Weather and equipment readiness are outside the plan check. Thin target-coloured rails show calculated dark opportunity. Solid blocks and translucent chart shading show proposed telescope occupancy. Striped target segments mark obstructions calculated for that target's changing direction. The minimum-elevation line is a separate constraint.

Select **Allocate** on an unscheduled lane, or open **Edit windows** in either workspace. Review the calculated limits beside the start offset and duration. The editor keeps entered values while new targets are being calculated. **Find suitable slot** drafts a full-length block when it can. You can also drag a block or its edges on the timeline, or use the arrow keys.

If a window overlaps another target or falls outside calculated limits, the editor identifies the constraint and previews the nearest full-length alternative. When a full-length slot will not fit, it shows the longest available shorter window and the effect on the unchanged integration goal. **SMART Correct** applies the preview to this target’s draft. You can enter your own times instead. The proposal uses the calculated boundaries without rounding them to whole minutes. **Scientific diagnostics** provides the detailed context. Choose **Save schedule** to keep the validated draft in this browser.

Choose **SMART Optimize** in **Plan check** to review the whole night. SMART uses
the current visibility calculation and shows which acquisition windows could move,
which goals the available time can cover, and why some time may remain idle.
The preview keeps the working plan unchanged. Choose **Apply Optimization** to
edit the draft, **Undo Optimization** to restore the prior draft, or **Cancel**
to close the preview. Choose **Save schedule** to keep your changes. If another
window changes the plan, load the latest plan before applying a new proposal.
SMART Optimize works alongside **SMART Correct** for individual allocations.

Integration goals are requested exposure time. Scheduled wall time includes any overhead you reserve. Actual integration appears only when an observation reports accepted exposures. No schedule executes telescope commands.

Open **Celestial Trajectory** from the Workbench tools to follow an observation. **Active target** focuses on the observed target. **Whole night** adds planned target curves. The clock cursor follows real or virtual observing time. A symbol distinguishes a commanded slew, acquisition and verified tracking. Its position is calculated from the observing site and target. If tracking or target identity cannot be verified, the instrument clears the active tracking marker.

Future SMART recommendations and observing execution will consume the same stored plan.

## Compare with Holodeck

Enter Simulator and open the planner. Open **Observing window** and use the **Virtual observing site** selector to compare the prairie, coast and desert with the same target and local window. Changing the planning site does not move or reconfigure the simulator. The first virtual planning date uses the Holodeck clock, then the window remains editable and fixed during calculation. Identical local clock entries resolve to different UTC instants at different sites. The skyline uses a conservative envelope sampled from the virtual panorama on a 5° azimuth grid. Virtual window preferences are stored separately from live windows.

Try Iris (NGC 7023) from 20:00 to 04:00 on 10 December 2026 at a minimum elevation of 15°. Iris stays above the prairie horizon and has several hours of dark opportunity. The same target stays below the desert site's geometric horizon. With 21 June 2026 at Saskatchewan prairie, the Sun never reaches astronomical darkness in that window.

## Planning API

The read-only `POST /api/visibility/v1/calculate` result supplies session-wide astronomical-darkness intervals and, per fixed catalogue target, `track_events`, lunar samples, and `opportunity` intervals with a clearance classification, total integration ceiling and longest continuous interval in seconds. Intervals include ISO UTC and local endpoints. This result can be consumed by Night Choreographer as planning input. Nightfall does not assign an observing sequence or execute equipment commands.

Calculations use the application's pinned offline Earth-orientation data and stop at its accuracy and validity boundaries. Transits are geometric upper culminations for the fixed catalogue coordinates and are reported within the selected time span. The planner does not rate the sky or qualify telescope operation.

## One composition, multiple visits

Mission Control groups visits that use the same acquisition centre under one observing objective. The card shows the sum of their integration requests and the wall time reserved for their windows. Expand **Acquisition visits** to edit a specific goal, review its window or add a 30-minute unscheduled visit. A personal framing and a preserved historical centre have their own objectives. On Explore Sky, **In plan** opens the existing objective.

To divide a request, open its visit inspector and choose **Split acquisition visit**. Enter the minutes for the existing visit and check both goals before choosing **Confirm split and save**. For example, splitting 60 minutes at 15 leaves 15 minutes on the existing visit and requests 45 on the new one. The first visit keeps its identifier and window. The second starts unscheduled. Use **Allocate** in the expanded card or beside the acquisition timeline to set its window, or preview proposed times with **SMART Optimize**. Splitting keeps the chosen filter, exposure and assignment on both visits. Leave filter or exposure unset to choose it during acquisition. **Remove visit** and **Remove objective** ask for confirmation before saving the change and removing the corresponding allocations. **Unschedule** clears only the window.

The observatory records a committed split before the browser saves the updated plan. If a connection or local save fails during confirmation, reopen the original visit and confirm the same split to recover the recorded result. Open a copy of the updated browser workspace before starting a linked session from another device.

The trajectory and opportunity rail describe the composition. Choose **Trajectories & timeline** or **Allocated sky** to view the same schedule in either presentation. The same target colours appear in both views. Each numbered block reserves time for one visit. SMART Correct reviews that visit against all other blocks, including its siblings. SMART Optimize considers each visit's independent request. A long window for one visit cannot fulfil a different visit's request.

In Holodeck, choose **Observe visit in Holodeck** in the inspector and start an observation in Observe. When the session verifies its selected field and filter, Mission Control can credit its accepted exposures to that visit. Multiple verified runs can contribute. An ordinary Observe session, a live observation or a replay can report session statistics separately. A window running on the clock does not establish acquisition credit. Acquisition credit does not establish scientific compatibility for stacking.

Opening existing plans derives the grouped presentation in memory. Saving an optional planned filter or exposure adds visit metadata understood by this version. Keep a pre-upgrade workspace export to restore the previous version if it cannot read those newer entries.
