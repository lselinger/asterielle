# Alpha.5 — Photographic Intelligence

**Experimental public prerelease.** See the [announcement and downloads](https://github.com/lselinger/asterielle/releases/tag/v0.1.0-alpha.5) and the [approved release notes as reviewed](https://github.com/lselinger/asterielle/blob/bb50bafd57edeae7ac7e9c573ebc300a82df295b/docs/reference/alpha-5-release.md). Supervised field acceptance is still pending.

## Photographs

Photon assesses and integrates individual exposures while preserving original files, scientific integration products and provenance. Development adds exposure diagnostics and more efficient CPU processing. Photon Finish offers an automatic presentation with restrained gradient correction when supported by the image, colour and noise adjustments, reversible stellar reduction, comparison and full-resolution export.

Natural preserves the recorded colour interpretation. HOO-inspired and artistic SHO-inspired palettes are available for eligible LP-filtered integrations. They transform estimates derived from the recorded RGB data. The camera did not independently measure sulphur, hydrogen and oxygen channels. Finishing is a photographic presentation and does not replace the linear scientific integration. See [Workbench and finishing](../user-guide/workbench.md) and the [Photographic Integrity Charter](../user-guide/workbench.md#photographic-integrity-charter).

The [gallery](../gallery.md) includes genuine archived Seestar exposures replayed, integrated and finished in Asterielle. Recorded Sky demonstrates processing of archived photons. Replay integration is not physical project credit. A matched native Seestar comparison remains outstanding.

## Equipment and observing

- **Pointing recovery.** A development build with the bundled offline engine can use [observer-supplied indexes](../offline-pointing.md) to identify a field beyond the near-target search. Fresh optical evidence, supported Sync and bounded reslews can recover from an inaccurate initial field. A new pointing exposure verifies arrival. Repeatable outdoor acquisition remains on hold pending field qualification.
- **Arm and recovery.** Open Arm and Close Arm show progress and prevent competing ordinary arm commands during their transition. A safety interruption remains available while the arm moves. Unexpected partial deployment or uncertain communication requires the offered recovery path, fresh clearance and verified stationary stow.
- **Heater and filter.** With an idle owned connection, Observe and Workbench offer an explicit dew-heater check and ON/OFF control. Pocket shows the age of the device readback. For physical target imaging with an explicit filter recipe, Asterielle verifies the wheel before and after each science exposure. A failed post-capture verification preserves the original and excludes the frame from integration. See [independent observing](../independent-observing.md).
- **Planning and project progress.** SMART and Night Choreographer account for recurring exposure overhead as well as applicable preparation and transitions. [Projects](../user-guide/projects.md#physical-integration-in-manual-planning) distinguishes nominal accepted time from device-verified time. A nominal estimate can inform a manually reviewed plan. Verified-credit-dependent automatic continuation remains gated when the required evidence is absent.
- **MAGIC.** The coordinator enforces the authorized programme and current environmental and project evidence at dispatch. A reviewed programme still requires the appropriate explicit authorization. Interrupted or invalidated physical evidence requires review. See [MAGIC](magic.md).

## Qualification and limits

Independent checks covered the reviewed photographic workflows, software recovery paths and private x86-64 and ARM64 distributions. Indoor S30 Pro tests established specific equipment movements, filter selection and heater switch readback. The tested Alpaca driver 1.3.4 did not provide measured exposure duration or device start time. Missing timing supplies zero verified physical project credit, while correctly attributed accepted originals may support nominal manual planning.

Outdoor optical acquisition, repeatability across setups, stellar autofocus, astronomical tracking, calibrated survey alignment, physical MAGIC transitions and physical project attribution remain unqualified. Unattended outdoor operation remains unqualified. The [First Light playbook](../field-guides/first-light.md) describes the supervised qualification sequence.

The portable SMART worker includes QuickJS under the MIT licence. Portable pointing support includes the solver and its notices. The observer obtains the three pinned indexes directly from their publisher; the reviewed archives do not redistribute those index files. See [offline pointing](../offline-pointing.md) and [portable build details](../portable-release-build.md).
