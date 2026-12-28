# Your personal Workbench

[Knowledge Base](../index.md) · Alpha.7 guide

## What and why

Workbench brings the instruments you need for monitoring and interaction together. Pocket offers a compact view on a configured phone.

## How

1. Open **Workbench**. In the **Your instruments** rail choose instruments such as **Tonight’s plan**, **Equipment** and **Photographic Project** to add or restore them.
2. Drag an instrument by its dotted title handle to move it, or drag its interior-facing corner to resize it. Use **Min** or **Maximize** in the panel’s lower border as needed. Reload to return to the saved layout.
3. In **Photographic Project**, select an active project and use **Project details**, **Continue project** or **Open framing**. A separately linked active session is identified without silently changing your selected project.
4. In **Tonight’s plan**, inspect the composition, panel and revision alongside accepted frames and integration. The glowing marker requires verified session association. Internal field identifiers are available in Observe under **Technical diagnostics**.
5. After configuring private network access, open the observatory address on your phone and sign in. Choose **Navigate → Pocket Observatory** where offered, or open the Pocket address described in [Private network access](../lan-access.md). The phone view identifies the current operating mode and session. Choose **Night Vision** when appropriate.

![Workbench showing its project selector and synthetic image](../images/knowledge-base/workbench.png)

*Workbench in Holodeck, with a synthetic image and project selector.*

![Pocket in a phone-width Holodeck session. The image and device readings are simulated.](../images/knowledge-base/pocket.png)

*Pocket in a phone-width Holodeck session. The image and device readings are simulated.*

![Pocket showing a controlled physical-mode MAGIC fixture held for evidence review](../images/showcase/alpha4-pocket-held.png)

*Pocket displays a controlled physical-mode evidence fixture. No telescope was operated for this screenshot.*

## What this makes possible

A wider instrument can put a project photograph beside its progress while keeping the plan close at hand. [Workbench reference](../workbench.md) covers other instruments.


## View more than one photograph

In **Workbench**, choose the **+ Image viewer** control in **Your instruments** to add another Picture Frame. Use each frame's **Picture Frame controls → Image source** to choose a saved photograph or **Follow Observe**. Each frame keeps its own source and viewing settings. In a detached Picture Frame, the same **Image source** control lets you change that window's photograph.

## Recover retained exposures

An interrupted acquisition may already contain accepted original exposures. In **Navigate → Sessions & Images**, open the session in **Image Library**. If **Refine retained exposures** is offered, select it to create a separate recovered integration. This uses retained accepted exposures and their recorded registration; it does not take another exposure. Allow time and storage for finalization. Open the recovered integration and choose **Finish photograph**, then **Export finished JPEG** after the preview is ready.

Recovery is available when the retained evidence supports it. If it is unavailable, keep the original FITS and session files, check storage and follow the displayed status. A completed verified image remains valuable even if equipment ownership later changes. An uncertain camera or transfer outcome still needs inspection before another acquisition. [Equipment and connection state](equipment.md) · [When things go wrong](../troubleshooting/recovery.md).

Final integration can correct isolated persistent detector defects in the original Bayer coordinates before colour interpolation when the registered exposures support that distinction. It records processing provenance and retains the original FITS. The live mean and any earlier presentation remain separate. This reduces detector-origin trails in the tested Iris data; a variable residual and an uneven background remain under investigation.

![Recovered Iris integration open in Asterielle's finishing controls](../images/showcase/alpha6-iris-recovery.png)

*Offline recovery exercise using 23 genuine First Light Iris exposures, each requested at 10 seconds. The interrupted session was prepared in a disposable profile; the screenshot records recovery and finishing, not a new physical observation. [Capture provenance](../images/showcase/README.md#alpha6-iris-recovery).*

## Finish a completed photograph

In **Sessions & Images**, choose a completed Asterielle stack in **Image Library** and select **Finish photograph**. In a detached Picture Frame, open **Picture Frame controls → Finish photograph**. Wait for the finish preview. **Compare original** shows the saved presentation. **Show finish** returns to your current adjustments.

Use background, contrast, warmth, saturation, highlight restraint and noise reduction to refine the result. Colour in the preview is a photographic interpretation. **Star reduction** starts at **Original**. Move it to the right to reduce the prominence of fitted stellar profiles. The first adjustment estimates the stellar profiles and may take longer on slower hardware. The status beneath the controls reports when the finish is ready. Move the slider back to **Original** to restore the stars while keeping your other finishing adjustments. Clear **Crop to supported edges** to see the full grid with low-support pixels masked.

**Finishing style → Automatic** uses a soft photographic stretch, highlight restraint and local chroma noise treatment. **Finishing style → Classic (Alpha.4)** opens the earlier rendering on the same saved stack. Alpha.4 uses that earlier rendering and has no finishing-style selector. When supported sky samples agree on a broad tilt, Automatic applies bounded **Gradient correction**. The status reports when a correction is applied. Set it to zero to keep the measured background variation in the presentation.

![Photographic finishing controls on an archived Wizard Nebula integration](../images/showcase/develop-wizard-finish.png)

*Alpha.5 interface showing the 40-minute Wizard reference from genuine archived exposures integrated through Recorded Sky.*

**Palette → Natural** keeps the automatic colours. With a saved integration recorded using the LP dual-band filter, **HOO-inspired** maps red-rich and cool-rich structures to red and cyan. **Artistic SHO-inspired** maps the same two RGB estimates to gold, turquoise and blue. These are photographic interpretations of overlapping RGB response. The camera recorded no separate sulphur channel. Broadband data keeps Natural, and the status tells you when there is too little colour evidence to apply an artistic palette. Use **Cool emphasis** to vary the balance and **Star reduction** to draw attention away from stars.

Choose **Export finished JPEG** after the preview updates. It renders at the selected crop's native resolution and carries the algorithm versions, applied stellar strength, finishing parameters and source identity in its image comment. The comment also records gradient evidence and the applied palette when applicable. Picture Frame pan, zoom and rotation are viewing controls. **Reset finish** restores the saved rendering. The FITS and original exposures are separate downloads.

Preparation and export may take longer than the preview. Finish is available for completed local Asterielle RGB integrations with a supported contribution map. Finish can pause while observing is active. Preview settings are local to the open image and are recorded in the exported derivative.

## Photographic Integrity Charter

Asterielle's astrophotography processing is permanently non-generative and evidence-preserving. Original exposures, including rejected frames, remain available. Processing uses deterministic, documented and reproducible operations traceable to measured pixels or calibration inputs.

Measured, interpolated, corrected, calibrated and integrated values have distinct provenance. Asterielle prohibits generative reconstruction, hallucinated detail and unverified sensor assumptions. Synthetic fixtures are labelled tests, never evidence of the sky. Operations that might suppress real signal use conservative defaults.

Photographic finishing produces a separate presentation from the scientific integration. Artistic palettes interpret recorded RGB signal and do not establish independently measured emission channels. See [Projects](projects.md) for the distinction between nominal and verified integration.
