# Asterielle in Minutes · Plan Your First Observing Night

> For the Alpha.3 candidate, start with the [Knowledge Base](index.md). This page includes earlier release context and may describe older controls.

Open Asterielle and choose **Plan**. You can follow along in Holodeck without a telescope. The example below uses a simulated Saskatchewan prairie site and calculated positions for a December night.

![A five-target plan in the Mission Control Planning Desk](images/convergence-mission-control-night.webp)

*Holodeck simulation. The coloured curves show calculated target altitude. The blocks are proposed observing windows.*

## 1. Choose your site and night

Open **Manage plans** to create or select a plan. Open **Site & skyline** to choose a location and set your minimum altitude. In Holodeck, choose a virtual site. Open **Observing window** and enter your start and end times. Use **Next day** when your night crosses midnight.

The site timezone controls how the entered times are interpreted. Twilight and Moon information update with the selected night. Unmeasured obstructions and unavailable weather remain uncertain.

## 2. Add targets

Choose **Add target**, search the offline catalogue and add a target to the observing list. A new target can remain unscheduled while you compare its trajectory and observing opportunities. Select its card to see its details and integration goal.

![Adding the Rosette Nebula and allocating an acquisition window](images/mission-control-add-target.gif)

*Holodeck simulation. Rosette is added to the plan and the valid acquisition window remains a draft until you save the schedule.*

## 3. Allocate time

Select **Edit windows** or choose an unscheduled target’s **Allocate** action. Use **Find suitable slot**, enter a start and duration, or drag a block and its edges on the acquisition timeline. Each target keeps its own colour across the card, curve and timeline.

![Resizing the end of a proposed acquisition window and saving the schedule](images/convergence-adjust-window.gif)

*Holodeck simulation. Resizing updates the trajectory overlay before the edited schedule is saved.*

The thin rails show calculated opportunities. Solid blocks show proposed telescope occupancy. The integration goal is requested exposure time, so allow time for overhead and possible rejected frames.

## 4. Resolve a conflict

![SMART Correct suggests a shorter window in the acquisition editor](images/smart-correct.webp)

*In this Holodeck example, the requested block extends beyond the observing window. SMART Correct shows the suggested times and the effect on the integration goal.*

![SMART Correct suggests and applies an alternative for Rosette](images/mission-control-smart-correct.gif)

*Holodeck simulation. The suggested shorter window is applied to the draft, then the schedule is saved.*

If a window conflicts with another allocation or a calculated limit, read the message beside the editor. **SMART Correct** can apply the suggested alternative to your draft. You can also enter different times yourself. Review the plan check and choose **Save schedule** to keep the plan in this browser.

## Optimize the whole night

In **Plan check**, choose **SMART Optimize** once target geometry has been calculated. Compare the proposed blocks with the earlier draft and review remaining idle time, constraints and any goals without enough allocated time. Choose **Apply Optimization** to update the draft or **Cancel** to close the preview. **Undo Optimization** restores the prior draft. Choose **Save schedule** once the plan is ready.

![SMART Optimize compares the invalid draft with a valid five-target proposal](images/convergence-smart-comparison.webp)

*Holodeck on a calculated December night. Outlines show the earlier blocks and solid blocks show the proposed schedule. The comparison measures allocation and goal coverage by wall time.*

The illustrated proposal resolves one overlap and allocates 6 h 35 min across all five targets, enough wall time to cover all five requested goals before overhead and frame losses. The initial draft was invalid. The 5 h 25 min shown as newly allocated compares proposed occupancy with the earlier draft’s occupied time.

[Watch the full conflict, preview, apply, undo and save sequence](images/convergence-smart-optimize.gif) · [How SMART Optimize chooses windows](smart-optimize.md).

## 5. Keep the night in view

Choose **Pop out** to open Planning Desk in a separate window. Its **Fullscreen** control gives the plan more room. Saved plans are shared with the main window in the same browser profile. If another window changes a plan while you have a draft, review the latest version before saving.

![Detached Planning Desk and Workbench shown side by side](images/mission-control-detached.webp)

*Two genuine Holodeck browser viewport captures are joined side by side to illustrate a multi-window arrangement.*

In Workbench, add **Celestial Trajectory** from the instrument drawer. Choose the active target view or the whole night. During an observation, the illuminated marker follows the target reported by the observing session. Accepted integration appears when session data is available.

![The whole-night trajectory marker moves from Iris to Andromeda as simulated sessions change](images/mission-control-trajectory.gif)

*Holodeck simulation. The active marker follows the reported target as separate observing sessions change.*

![Celestial Trajectory instrument tracking a simulated target in Workbench](images/trajectory.webp)

*Holodeck tracking of a simulated Iris observation. The instrument identifies the active session and its source.*

![A phone-width acquisition window editor](images/mobile-editor.webp)

*Use the acquisition editor on a phone to enter the start and duration.*

Planning Desk saves a proposed plan. Automatic execution of scheduled targets is a future capability. See the [Planning Desk guide](nightfall.md), [Holodeck guide](holodeck.md) and [release notes](convergence-release.md).

[Back to Asterielle](../README.md)

## Plan a return visit

Expand a target’s acquisition visits in Mission Control to add another visit or split an existing integration request. The split preview shows the goal for each visit and the unchanged total. Allocate an unscheduled visit from its card or timeline, or ask SMART Optimize for a proposal. Review the proposal and save the schedule when it suits your night.

Open **Tonight’s Plan** in Workbench to follow the saved plan alongside verified session progress. [See the Cohesion gallery](gallery.md#cohesion) · [Read the planning guide](nightfall.md#one-composition-multiple-visits).
