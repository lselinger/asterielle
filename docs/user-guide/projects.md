# Photographic Projects

[Knowledge Base](../index.md) · Alpha.7 guide

## What and why

A project keeps a photographic objective and its pinned composition available across nightly plans.

## How

1. Choose the intended observatory mode before creating the project. For a Holodeck project, in Workbench choose **Navigate → Observe**, open the status strip and select **Observatory Mode → Enter Holodeck**. Return to Workbench. Save a single-field or mosaic composition in Picture Perfect. To open an existing one, choose **Navigate → Picture Perfect**, then select its name under **Saved compositions**. The library lists the latest revision of each composition. The chart heading identifies that revision. Within an open chart the **Saved compositions** selector lists compositions for the current target. To recall an older revision pinned to a project, choose **Workbench → Navigate → Projects**, select the project and choose **Open framing**. The heading identifies the project and its pinned **Saved · R** revision. For a new field, follow [Picture Perfect](picture-perfect.md). Choose **Projects → Create from saved composition**.
2. In the project dialog enter a **Project name**. In the table enter positive **Requested minutes** for at least one field and filter, and choose its **Sub length**. Rows left at zero are omitted. If appropriate, check **Use the selected Personal FITS photograph as a reference**. A reference alone does not create an objective. Choose **Save project**. The project details show the composition revision, goals and remaining time. Continuing requires an active, unfinished project in the matching mode.
3. To reopen a project, choose **Workbench → Navigate → Projects**, then select the project name. Choose **Continue project**, review remaining goals and existing visits, select the work for tonight and choose **Add selected unscheduled visits**. In Mission Control choose **SMART Optimize**, review the result and choose **Apply Optimization** if a proposal is available, then **Save schedule**. For manual allocation, follow [the panel allocation steps](../workflows/larger-regions.md). An ordinary visit to the same panel is not automatically linked to this project. Expand the visit list and check its project, panel and filter before proceeding. A composition revision such as **R2** identifies the pinned geometry. **Goals v1** identifies the project objective version.
4. In Holodeck expand the acquisition visits for the intended panel, select the linked visit and choose **Observe visit in Holodeck**. In Observe, choose **Connect Simulator** if needed and wait for **Simulator connected**. Entering Holodeck alone does not connect it. Check the composition, panel and revision, then choose **Image Now**. After completion, choose **Workbench → Navigate → Projects**, select the project and choose **Refresh progress**. Use **Open framing** to recall the pinned geometry and **Observing sessions** to inspect the evidence.
5. To use changed geometry, save a new revision of the same composition, open it and choose **Projects**, select the project and choose **Adopt the open revision**. In **Adopt saved revision**, enter positive **Requested minutes** for at least one field/filter objective, choose its **Sub length**, then choose **Save project**. The project details identify the new composition revision and objectives. Existing history remains pinned to its earlier revision and new objectives start with zero credit.

![A Holodeck project continuation review. Choose objectives and add visits for scheduling.](../images/knowledge-base/continue.png)

*A Holodeck project continuation review. Choose objectives and add visits for scheduling.*

## What this makes possible

Separate panel and filter goals make a multi-night intention easier to resume. Holodeck progress is simulated and kept separate from physical evidence. Eligible, explicitly linked and finalized Holodeck receipts contribute simulated goal progress. Physical credit requires separately verified original exposure timing, filter and field evidence. Scheduled wall time and accepted exposure time are distinct from finalized project credit. Historical physical imports add zero goal credit. Physical project acquisition and credit remain unqualified.

### Project outlook

Open an active project and choose **Project outlook**. Select a site, a pinned field or mosaic panel objective, and the first evening in the site's time zone. Check seven consecutive nights or one night per week for seven weeks. The view uses the saved site window and applicable planning limits when available. The defaults are local noon to noon, 30° minimum altitude and all directions.

Planning calculations and displayed local clocks use the packaged IANA 2026f time-zone rules. The site list identifies the configured default from Settings and saved alternatives by source and coordinates. Choose a saved alternative deliberately to use its pinned location. A configured-site plan follows Settings. Changing its location invalidates prior windows and incompatible obstruction measurements. Review the new site and dates before continuing.

When an open review no longer matches its site or night, Outlook clears its visibility result and asks you to review the night again. Any saved visits remain in the plan with their saved UTC interval and original site context. This also applies if another browser changes the configured site. If a confirmation was interrupted, restore the original review inputs and reopen that review to confirm the saved link.

The outlook compares usable time under astronomical darkness with obstruction and uncertainty. Expand **Intervals and reasons** for the exact site-local boundaries and UTC offsets. Clearance can change when a survey expires or no longer applies to the site. The field centre is the reference for the calculation. A complete camera frame can encounter different obstructions. Review weather separately before observing.

The first and last instants of a night must both fall within the offline astronomy data range. Dates past its exclusive end show an unavailable result. The weekly option samples seven individual nights.

Choose **Review this night in planner** to open a separate plan and review the pinned objective with its saved filter and exposure. A night with unconfirmed clearance may offer **Review night with unknown clearance**. Check the latest evidence in Mission Control before allocating time. The handoff preserves existing plans and project goals. Visits remain unscheduled until reviewed, and adding them grants no device authority or integration credit.

### Physical integration in manual planning

**Alpha.5.** The nominal project estimate and its reviewed planning handoff were added after Alpha.4.

Projects shows nominal accepted integration alongside device-verified integration. Nominal time uses the requested durations of unique accepted originals from a finalized visit with matching field, panel and filter evidence. In **Continue project**, choose **Use nominal estimate** to prefill a request for the remaining time, or leave the objective out of this plan when nominal time meets it. Review the whole-minute request and add the selected visits before using SMART.

Projects can report eligible nominal progress from a finalized visit even when MAGIC holds for missing timing. Use **Refresh progress** to recheck retained evidence. The server checks the receipts for every goal that used an estimate, including goals left out. If it finds a changed balance during a save or a retry, reopen **Continue project** and review the current estimate. If it cannot finish checking the receipts, retry with the observation storage available or review a request using the verified balance. Any visits already saved stay in the plan. Review them in Mission Control before adding more.

MAGIC and automatic continuation still require verified evidence. Missing device exposure duration or start time supplies zero verified project credit. Previously saved visits without sufficient retained attribution evidence may have no nominal project progress. Observe and Sessions & Images show nominal time for identifiable accepted Camera 0 originals in the session, including sessions without a project.
