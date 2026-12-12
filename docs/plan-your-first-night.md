# Asterielle in Minutes · Plan Your First Observing Night

Open Asterielle and choose **Plan**. You can follow along in Holodeck without a telescope. The example below uses a simulated Saskatchewan prairie site and calculated positions for an October night.

![A five-target plan in the Mission Control Planning Desk](images/mission-control-five-2560.webp)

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

![Moving and resizing a proposed acquisition window](images/mission-control-adjust-window.gif)

*Holodeck simulation. Moving and resizing updates the trajectory overlay. The edited schedule is saved after the plan check.*

The thin rails show calculated opportunities. Solid blocks show proposed telescope occupancy. The integration goal is requested exposure time, so allow time for overhead and possible rejected frames.

## 4. Resolve a conflict

![SMART Correct suggests a shorter window in the acquisition editor](images/smart-correct.webp)

*In this Holodeck example, the requested block extends beyond the observing window. SMART Correct shows the suggested times and the effect on the integration goal.*

![SMART Correct suggests and applies an alternative for Rosette](images/mission-control-smart-correct.gif)

*Holodeck simulation. The suggested shorter window is applied to the draft, then the schedule is saved.*

If a window conflicts with another allocation or a calculated limit, read the message beside the editor. **SMART Correct** can apply the suggested alternative to your draft. You can also enter different times yourself. Review the plan check and choose **Save schedule** to keep the plan in this browser.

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

Planning Desk saves a proposed plan. Automatic execution of scheduled targets is a future capability. See the [Planning Desk guide](nightfall.md), [Holodeck guide](holodeck.md) and [release notes](alpha-1.2.2.md).

[Back to Asterielle](../README.md)
