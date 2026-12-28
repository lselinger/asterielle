# Alpha.6

**Experimental prerelease for supervised evaluation.** Asterielle runs locally on Linux x86-64 and ARM64. Holodeck rehearses observing with simulated equipment. Recorded Sky processes archived exposures. Supervised field acceptance remains in progress.

## Observing and planning

- **Supported equipment.** The guarded observing path uses the owner-enabled onboard Seestar Alpaca service on upright Alt/Az equipment. It checks current connection authority, and verifies the optical field before recovery movement. Use the ordinary controls to stop, stow and release verified interfaces. Follow the [First Light playbook](../field-guides/first-light.md) and the [equipment and mode boundaries](../independent-observing.md#equipment-and-mode-boundaries). Keep direct control attended and check mechanical clearance yourself.
- **Interrupted transfers.** Complete verified images can be preserved after a connection change. An uncertain camera outcome holds recovery for supported evidence. Inspect the saved result before repeating an interrupted operation. Displayed or requested exposure time stays distinct from measured shutter time. [Equipment and recovery](../user-guide/equipment.md).
- **Equipment inspection.** Late disconnect evidence shows the connection as uncertain. Earlier readings keep their timestamps, and the complete inspection remains available. Controls depend on current evidence and connection authority.
- **Night planning.** Clear Horizon combines reviewed obstruction measurements with target trajectories; Project Outlook compares opportunities over nights. Planning calculations and clocks use packaged IANA 2026f rules. An alternate site's resolved window shows its own time and UTC offset. A saved allocation keeps its UTC interval and original site. Project Outlook requires review again after relevant site or observing-context changes.
- **Sky Dome.** Drag with a mouse or one finger to rotate and tilt. Choose **Overhead**, or press **Home** with the dome focused, to reset. Arrow keys, explicit buttons and numerical direction inspection remain available. [Clear Horizon and Sky Dome](clear-horizon.md)

## Recover an unfinished photograph

In **Sessions & Images**, select the interrupted acquisition and choose **Refine retained exposures** when offered. The library creates a separate integration from the confirmed originals and their recorded registration. Open **Finish photograph** to preview and export a JPEG.

Final integration can correct isolated persistent detector defects before demosaicing when the registered inputs support that distinction. The live mean, original FITS and prior photographs remain available. The Iris replay reduced measured detector-origin trails. A variable residual and uneven background remain under study. A matched native reference is still needed. [Workbench and finishing](../user-guide/workbench.md)

## Field qualification

Prior supervised Christmas First Light on the S30 Pro demonstrated centred fields, genuine tracked Iris exposures and verified physical stow and interface release on its recorded engineering baseline. Alpha.6 replay and package checks establish software behaviour offline.

Repeatable ordinary Alt/Az setup and acquisition, stellar autofocus, actual slow-transfer recovery, on-sky survey and framing validation, and the complete fresh-and-returning observer walkthrough still need field results. Optical dither, settling and Wide Angle focus also require measurements. First-pointing behaviour, reliable driver timing and some capability readbacks depend on the onboard driver. Independent EQ acquisition and unattended operation remain outside qualified scope.

The reported current S30 Pro baseline for future qualification is Seestar application 3.6.0-Beta1 and firmware 10.26, with native Telephoto and Wide Angle hot-pixel correction completed on December 28, 2026. Verify the installed onboard Alpaca version at the next supervised session. Preserve the versions recorded in earlier evidence when comparing results.

## Install

Use a new extraction and keep your existing observer profile. The public archives include the offline pointing engine and its notices. Obtain the pinned index files directly from their publisher when you need broad optical identification. [Offline pointing](../offline-pointing.md) · [Portable build and signing](../portable-release-build.md) · [Alpha.5 release](alpha-5-release.md)
