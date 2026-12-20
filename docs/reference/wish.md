# WISH

WISH stands for Weather-informed Intelligent Sky Harvesting. It helps you decide which photographic intentions to bring into Mission Control. Keep a simple target on the list for several nights, or follow individual goals from a project with saved framing.

## Set up your intentions

1. In Workbench choose **Navigate → Mission Control**. Open **Site & skyline** and check the selected observing site. Use the configured default, an unchanged copy of a configured site, or a Holodeck site. For a new real site, save it under **Settings → Observing sites** first.
2. Choose **Make a WISH** or open **Plan controls → WISH**. Under **Source**, choose **Astronomical target**. Enter a name or designation, choose **Find targets**, and select the intended entry under **Target or saved source**.
3. Set **Desired integration (min)**. Expand **Priority and capture preferences** to adjust **Priority**, **Filter** and **Subexposure**. Choose **Add wish**. Each active intention has its own priority menu. An ordinary wish retains the desired time you entered. Use a project when you want to follow accepted integration automatically.
4. For pinned framing, choose **Saved composition or mosaic panel**, select the composition revision shown, then choose **Field or objective**. A project wish uses **Photographic project objective**, the project name and a particular unfinished field and filter. Add another wish for each panel or filter you want to compare. Your selections keep their pinned geometry. Saving a newer composition alone leaves earlier pinned wishes intact.

The WISH list stays in this browser for later nights. Removing an intention from WISH leaves its associated plan, composition and project in their existing workspaces.

## Request a coordinated programme

After adding wishes, enter your availability and choose **Recommend an observing programme**. Night Choreographer assesses those wishes with the selected nights and times. Inspect the result and **Save reviewed programme**. Expand **Wishes and observing preferences** to change the selections and **Propose programme** again. Use **Review programme in MAGIC** to review the execution mode and authorize it separately.

The start and end times suggest whether the end falls on the next day. Review **End the next day** when using an unusual observing window. Programme proposals use the existing site, weather, survey and planning settings. They do not authorize acquisition.

## Compare nights

1. Enter **First evening**, **Start time**, **End time**, and **Number of nights**. Leave **End the next day** selected for an overnight interval. Each night uses the selected site's local time and the same time range.
2. To obtain a fresh real-site forecast, expand **Weather and assessment preferences** and choose **Open Weather outlook**. Read the cached forecast or opt in to one fetch, then return to WISH. Select **Use only favourable forecast hours** to require forecast evidence. With that option off, an opportunity can still be reviewed when the weather is unknown or outside preferences.
3. Choose **Assess nights in detail**. Expand each evening to inspect the available opportunities in priority order. **Intervals and evidence** shows separate geometric, forecast and unknown time, measured obstruction where available, and sampled lunar geometry. Short and interrupted opportunities remain visible. **Preferred evening** points to an alternate night with a stronger fit.
4. Assess again if the list, site, survey, weather, priorities or project progress changes. Short-lived reviews expire, and WISH rechecks the underlying state before creating a plan.

WISH uses existing Mission Control altitude and compass settings, astronomical darkness, and Clear Horizon or the local skyline. An active survey can limit the usable windows to its confirmed clear intervals. Where geometry is available but no clearance measurement applies, the opportunity is marked unverified. Forecasts are site-wide model estimates. A favourable assessment supplies no physical readiness or equipment clearance.

Ranking uses observer priority and scarcity first within each night. It then considers favourable weather, established clearance, usable duration relative to the remaining goal, the optional sampled Moon preference and sampled altitude. Lunar geometry informs the recommendation without estimating sky brightness. Time bands can overlap across objectives. They describe choices for SMART to allocate.

## Take an opportunity into Mission Control

1. Select one or more rows under the intended evening and choose **Review selected visits**. You may group ordinary wishes or objectives from one photographic project. The preview shows the field, filter, subexposure, whole-minute request and night.
2. For ordinary wishes choose **Create Mission Control plan**. For a project choose **Create plan and review project links**, review the preselected objectives in **Continue project**, then choose **Add selected unscheduled visits**. A project with less than one minute remaining requires explicit permission to request the whole minute. If you close the project review, the new plan remains empty.
3. Back in Mission Control choose **Refresh observing windows** if the survey or observing windows need review. When the trajectories are available, choose **SMART Optimize**. Review the result before **Apply Optimization** and **Save schedule**. With the favourable-only option, the handoff loads the verified forecast into the active planner window. If it has changed, review Weather outlook and recalculate before allocating.

A plan records proposed wall time. Project goals advance only from eligible finalized integration evidence. In this qualification scope, finalized Holodeck credit is simulated and physical project credit remains unqualified. A WISH, recommendation, or saved plan supplies no permission to execute an acquisition. [Mission Control](../user-guide/mission-control.md) · [Weather outlook](weather-intelligence.md) · [Photographic Projects](../user-guide/projects.md)

## Planning interface

The authenticated `/api/wish/v1` route can assess up to 12 intentions across three consecutive local evenings. It returns separate UTC intervals per objective and evening, exact target and project identities where present, suggested whole-minute requests, a comparison of forecast evidence and geometric clearance, project objective versions, and a time-bounded revision. Verification re-reads current site, survey, weather and objective state. The handoff creates ordinary planner visit records and uses the existing Projects prepare and confirm workflow for linked visits.

Night Choreographer coordinates these opportunities with SMART. MAGIC requires a separate execution authorization. Holodeck can execute a reviewed simulated programme. Supervised physical MAGIC is implemented and awaits outdoor qualification. Attended Observe remains available for the first field session. MAGIC's automatic forecast refresh requires revocable per-site permission. See [Night Choreographer](night-choreographer.md) and [MAGIC](magic.md).
