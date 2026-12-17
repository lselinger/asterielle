# Continuing an existing photograph

[Knowledge Base](../index.md) · Alpha.3 candidate guide

## What and why

A registered personal FITS photograph can help you return to its measured celestial framing.

## How

1. In Workbench choose **Navigate → Explore Sky**, search for the target and select its card. Choose **Frame this field**. In Picture Perfect, open **Background → Personal FITS… → Import or link a FITS**. Choose a suitable local file with **Upload FITS**, or choose an existing configured archive and image under **Or link from Recorded Sky**.
2. For a FITS with valid celestial WCS, choose **Register image**. For an image missing WCS, first enable the initially unchecked **Try the local S30 Pro solver if WCS is missing**, then choose **Register image**. The local solver supports compatible full-size S30 Pro telephoto exposures and supported stacks with approximate J2000 pointing in their FITS metadata. A successful solution is not guaranteed. After registration, the dialog identifies the registered image. If registration fails, the image is not added to the selectable Personal FITS library. Preserve the original separately and use the catalogue chart or another registered image.
3. Choose the registered file under **Saved image**, then choose **Use image**. Check the displayed source and choose **Match photo framing**. Review the centre and angle, enter a name and choose **Save composition**. The heading shows the saved revision.
4. To keep the image associated with a project, choose **Projects → Create from saved composition**, enter a **Project name**, check **Use the selected Personal FITS photograph as a reference**, and enter positive **Requested minutes** for at least one field/filter row. Choose its **Sub length**, then **Save project**. Selecting a reference alone does not create an objective. The project details show the pinned revision and goals. To return later, choose **Workbench → Navigate → Projects**, select the project and choose **Open framing**.

![Select a registered FITS and choose Use image. This test file is synthetic and is not an astronomical photograph.](../images/knowledge-base/photo-library.png)

*Select a registered FITS and choose Use image. This test file is synthetic and is not an astronomical photograph.*

![A synthetic WCS test image under the registered canvas. Its coverage and appearance are examples, not real-sky evidence.](../images/knowledge-base/coverage-canvas.png)

*A synthetic WCS test image under the registered canvas. Its coverage and appearance are examples, not real-sky evidence.*

## What this makes possible

A cropped stack can guide your next composition without changing the telescope’s native field size. Measured past orientation, requested composition orientation and future physical camera roll are different things. A reference image by itself does not prove historical integration.
