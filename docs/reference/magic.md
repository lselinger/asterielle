# MAGIC

MAGIC can run a reviewed observing programme in Holodeck, replay a registered Recorded Sky collection, or manage a separately authorized supervised physical programme. Physical execution awaits outdoor First Light qualification. Start a run from the browser, then check its state in MAGIC or Pocket. The coordinator runs on the observatory while the application is running.

## Run a programme in Holodeck

1. In **Observe**, open the observatory status strip, choose **Observatory Mode**, then **Enter Holodeck**. Under **Virtual sky and equipment**, set the site, time and scenario for the exercise. If a previous operation is connected, use **Disconnect** and wait for **Disconnected** first. Leave **Connect Simulator** to MAGIC for this workflow.
2. Open **Mission Control** and select **WISH**. Add the intended targets or Holodeck project objectives. Open **Night Choreographer**, select the wishes and observing evenings, then choose **Propose programme**. Review the proposal and choose **Save reviewed programme**. Use a future observing window on the Holodeck clock.
3. Choose **Review programme in MAGIC**. Select **Holodeck** and check the visit sequence, site, window and capture settings. Alpha.4 displays times in UTC. Alpha.5 displays the programme site time with its UTC offset. MAGIC uses 10-second IR/CUT exposures for any deferred filter and exposure settings. Choose whether to autofocus before imaging and whether to allow the listed adjustments within the reviewed windows.
4. Confirm **I authorize the reviewed activity in this mode** and choose **Start**. **Observing programme** shows the next visit and why MAGIC is waiting. During acquisition it shows the target, live stack and accepted integration. **Visit results** lists finalized simulated integration and skipped or interrupted visits.
5. Use **Pause** to stop and preserve the current operation before releasing the virtual equipment. **Resume** checks the remaining reviewed visits. Use **Stop programme** to revoke execution and finalize eligible work. These controls are available in Pocket while the run is active.

MAGIC uses the saved exposure recipe and pinned project geometry. For a project visit, eligible finalized Holodeck evidence is accounted for by Projects. For a wish without a project, the MAGIC run tracks accepted exposure time for that wish. A completed visit can still leave an objective unfinished. When an updated survey or objective invalidates the programme, review retained results and reassess in Night Choreographer.

## Replay original exposures

With the Real observatory mode selected, no telescope operation active and Observe disconnected, open MAGIC and select **Recorded Sky replay**. Choose a registered dataset and replay speed, confirm the authorization and choose **Start**. The live stack uses the registered original exposures. Time in **Visit results** measures the accepted replayed signal and contributes zero project goal credit. After it completes, open **Observe** and select the replay under **Previous Recorded Sky sessions**, or choose **Back to Image Library**.

## Review a physical programme

Use **Attended Observe review** with a programme assessed for the Real observatory and its configured site. Open **Review in attended Observe** to prepare and supervise operations in the established Observe workflow. The review does not send equipment commands or verify physical geometry and project attribution for you. In Alpha.5, MAGIC and Pocket distinguish the open review window, the next window and elapsed windows. They describe a reviewed schedule. Use Observe to verify any actual acquisition.

For an authorized field qualification, select **Supervised physical programme** and the verified S30 Pro profile. Review the saved programme, 10-second capture settings, site and forecast, then confirm the outdoor and supervision acknowledgement and **I authorize the reviewed activity in this mode** before **Start**. The [First Light playbook](../field-guides/first-light.md) describes the prerequisites and manual observing route. Physical operation requires ongoing supervision and independent checks of actual conditions, clearance and solar safety. Outdoor execution and physical project attribution remain unqualified.

**Automatic forecast refresh** grants or revokes permission for the selected site. The grant is stored locally and tied to that site’s location. With SMART reassessment explicitly allowed, MAGIC can adjust remaining allocations within the authorized objectives and nights. A changed or unavailable essential input can require review. Forecast suitability is not physical safety evidence. The portable SMART worker uses QuickJS and runs the same SMART implementation as Night Choreographer.

## Recover an interrupted run

Open MAGIC after relaunching Asterielle and inspect **Visit results** and the saved Observe session. A final receipt can recover eligible integration. An unknown outcome gets no credit and the interrupted visit is not automatically retried. For a verified ordinary pause, explicitly **Resume** after reviewing the remaining schedule, or choose **Stop programme** and reassess. An interrupted physical run, unverified physical receipt or withdrawn project credit requires equipment and evidence review and a newly authorized programme. In the published Alpha.4 release, a paused MAGIC total can lag a withdrawal until its next evidence check. In Alpha.5, MAGIC reconciles the display with available project evidence across the session lifecycle. If ledger evidence is unavailable, the total is unavailable until it can be checked. Revoked authorization stays revoked. Consult Projects for the current balance. Original frames and scientific results remain under the normal Observe lifecycle.
