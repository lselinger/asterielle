# When things go wrong

[Knowledge Base](../index.md) · Alpha.7 guide

## What and why

Keep the current draft, observing evidence and equipment state visible while you decide how to recover.

## How

1. If a save says it **could not be confirmed**, keep the draft. The request may have been saved even though the reply was lost. In another tab open **Workbench → Navigate → Picture Perfect**. Under **Saved compositions**, select the name and revision and check whether the intended save appears before retrying. Do the same for a first save or **Save as copy** to avoid making an unintended duplicate.
2. If a newer revision is confirmed, open it or save your draft as a copy. Do not discard the draft until you have checked the result.
3. If a photograph or assessment is unavailable, select an accessible registered reference or the catalogue chart. A changed geometry draft can make a saved assessment inapplicable; use **Open assessed revision** to return.
4. If telescope status or motion is uncertain, stop the operation, wait for a trustworthy readback and use the offered recovery actions. Inspect the equipment and clearance before further commands. Preserve completed files and session records.
5. If a browser on a new address shows an empty plan, open the previous browser address and recover using the documented export or backup process. [Upgrade and rollback](../open-skies.md#back-up-and-restore-the-planner-workspace).

![The browser connection was unavailable when Save was attempted in a disposable demonstration. The notice says the outcome could not be confirmed and the draft is still present.](../images/knowledge-base/save-uncertain.png)

*The browser connection was unavailable when Save was attempted in a disposable demonstration. The notice says the outcome could not be confirmed and the draft is still present.*

## Equipment and saved photographs

**Connection uncertain** means a current connection could not be established from the available readbacks. Earlier timestamped readings may still help you understand the sequence, but do not establish current state. Open **Equipment → Technical equipment details → Inspect equipment** or the offered read-only connection check. Wait for current evidence; check the physical equipment and clearance before proceeding. If another application owns a connection, release it through that application. Asterielle does not assume a connected interface belongs to it. [Equipment guide](../user-guide/equipment.md).

A lost acknowledgement does not prove that the command failed. Check the current mount, camera and stored result before deciding on another operation. If a camera transfer is unresolved, follow the recovery hold and avoid repeating an exposure whose outcome is unknown.

If live tracking or camera readings stall while **Connected** remains visible, pause observing. Check current readings and the last completed operation. A fresh check can restore control under an existing valid connection. Use **Recover Control** only when offered, with stationary equipment, physical supervision and no competing controller. A lost connection can invalidate pointing. Verify the field before continuing.

If **Disconnect** reports that an image still needs saving, keep the camera connected. Check storage and communication. Retry **Disconnect** in Observe when the camera is idle and responding. Check the actual result before moving or powering down equipment. A camera or service reset can discard the only unread copy. If readings stay unavailable, inspect the equipment locally before attempting any intervention.

For an interrupted session, preserve all original FITS and session files. When **Refine retained exposures** is offered in **Sessions & Images**, it creates a separate integration from eligible accepted exposures without a new capture. If recovery is unavailable, check storage and the displayed explanation. [Recover retained exposures](../user-guide/workbench.md#recover-retained-exposures).

## What this makes possible

An unconfirmed reply is a reason to inspect saved work, not evidence that the server rejected it.
