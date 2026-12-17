# Holodeck · virtual observatory

> For the Alpha.3 candidate, start with the [Knowledge Base](index.md). This page includes earlier release context and may describe older controls.

Open **Observatory tools → Observatory Mode**, then choose **Enter Simulator**. Choose a model and site, then select **Connect Simulator** in Observe or Workbench. The global **Simulator active** badge follows you across the application. Finish or stop the current operation before exiting. Exit restores your live site and equipment selections without connecting to or moving a telescope.

![Virtual Wide Angle view, orientation readouts and steering controls over the prairie](images/holodeck-prairie.png)

![The virtual Seestar selector and First Virtual Night link in Observe](images/holodeck-equipment.webp)

Choose **First Virtual Night** to open the walkthrough from Observe or from the observatory status menu.

## Try an observation

1. In the observatory status menu, open **Virtual sky and equipment**. Choose clear sky and the Prairie observatory at **2026-10-15 05:00 UTC**.
2. In **Observe**, select Iris (NGC 7023). Set 30-second subexposures and a one-minute integration goal. Leave autofocus and subframe preservation enabled.
3. Select **Image Now**. Asterielle deploys the virtual mount, checks the simulated horizon, solves a synthetic catalogue field and measures the pointing correction. Watch the initial and corrected fields and the focus samples under the **Session** image. The same star measurement, focus fitting and registration routines then make a two-frame stack.
4. Download the synthetic exposure FITS files, integrated FITS and session report. Choose **Stow Simulator** to fold the virtual arm. The simulated exposure duration is accelerated and the integration counter reports equivalent simulated time.
5. To explore the terrain, use **Virtual sky and equipment** to set the Prairie observatory to **2026-10-15 18:00 UTC**. Open **Workbench → Remote Control**, open the virtual arm and start **Wide Angle** preview. Steer down and across to reveal ridges and trees, then release to stop. Try focus while previewing, or inspect the narrower Telephoto field and compare filter choices. The standalone Live Camera viewer shares the same buffer. **Close Arm** ends preview and stows the virtual instrument.

![Simulated Iris capture in Observe with the current stage and both times visible](images/holodeck-iris.png)

For an EQ rehearsal, choose **EQ** in Observe, measure polar alignment, select **Adjust virtual wedge**, then recheck. Repeating the measurement alone leaves the original alignment error in place.

## Rehearse an interruption

Select a scenario in **Virtual sky and equipment** before starting the observation or preview. The middle column shows when the fixture injects the condition.

| Scenario | Injection | Expected response |
| --- | --- | --- |
| Delayed camera response | A delayed second image response | The request completes within its normal virtual test deadline. |
| Transient connection loss | A reset before the second image response | Asterielle rechecks the completed buffer and retrieves it without a second Start Exposure. |
| Interrupted image transfer | The second image stops partway through the raster | The same buffer is retrieved and counted once. |
| Completed buffer changed | The completed exposure changes identity after an interrupted transfer | The replacement is excluded from the stack. Earlier products are retained. |
| Image transfer timeout | The second image exceeds its request deadline | One verified read retry. |
| Interrupted camera readback | A transient reset during the second completion check | One bounded read retry. |
| Camera readback unavailable | Two consecutive completion reads fail | The session stops with earlier products retained. The failed frame stays out of the stack. |
| Exposure command rejected | The virtual camera declines the next Start Exposure | The operation stops without replaying the command. |
| First solve fails, poor initial focus, passing clouds | Synthetic pixels and virtual focus conditions | Widen the pointing search, bracket the focus minimum or reject clouded frames. |
| Low battery, insufficient virtual storage | Virtual equipment resource state | Acquisition is blocked until the resource condition changes. |

The virtual camera passes framed JSON and ImageBytes through the Alpaca request scheduler, deadline reader and image decoder, then verifies the same completed buffer for a bounded retry. The fixture uses an in-memory socket with a fixed endpoint identity. It exercises the simulated retry path without reaching a device. Physical discovery, ownership and mount recovery are separate qualification areas.

The virtual clock affects sunlight and target visibility. The camera renders its rays through the same horizon profile used for visibility. Battery draw varies with motion, exposure and heater state, and the simulated temperature approaches ambient plus the active device load. Selecting external power enables charging.

## Profiles and image sources

Holodeck uses the published camera counts, image dimensions, field angles and storage capacities for the S30, S30 Plus, S30 Pro, S50 and S50 Pro. The S50 exposes a single virtual camera. Steering, temperature, battery drain and exposure time are training models shared across profiles. Synthetic preview and science rasters use compact rendering sizes. Where the published field of view is stated as a single angle, the preview treats it as the diagonal. The S50 diagonal is calculated from its published width and height angles. The astrometry rehearsal uses a catalogue-rendered S30 Pro–geometry frame and the actual HYG solver. It does not model the different optics or sensors of each profile. [S30](https://us.seestar.com/products/seestar-s30-all-in-one-smart-telescope) · [S30 Plus](https://us.seestar.com/collections/seestar/products/seestar-s30-plus-smart-telescope) · [S30 Pro](https://us.seestar.com/products/seestar-s30-pro) · [S50](https://us.seestar.com/products/seestar-s50) · [S50 Pro](https://www.seestar.com/collections/all-products/products/seestar-s50-pro-smart-telescope)

Virtual captures and session products are under `holodeck/` inside the observatory data directory. Synthetic FITS products carry `ORIGSRC=SYNTHETIC` and simulated exposure and clock provenance. Picture Frame and the image library use the active mode’s saved products. When a configured archive with a saved preview matches the selected target name or catalogue ID, **Reference imagery** offers that archive separately. Recorded Sky remains available to replay configured genuine exposures. The virtual camera continues to generate labelled synthetic frames. No private astronomical exposures are included with Holodeck.

The virtual instrument stays connected through normal navigation and browser reloads. Restarting the application preserves saved products, mode, model and site. It starts a fresh virtual instrument session.

## Explore the virtual sites

In **First Virtual Night** you can start with an astronomical observation or open **Terrestrial** and explore with the joystick. Saskatchewan prairie models shelterbelts and open farmland, the coastal site has open water and a headland, and the desert site has ridges and a plateau. The base landscapes were generated for this project with OpenAI ImageGen. The artwork’s keyed skyline was sampled and calibrated to illustrative altitude angles, then the terrain was wrapped for azimuth sampling. The exact same skyline samples determine where the renderer changes from sky to terrain and where the observing engine accepts a target. The bundled images and skyline data in `data/holodeck/` work offline. Virtual coordinates drive daylight and catalogue visibility. These are illustrative landscapes with synthetic horizon profiles, not surveys of the real sites.

In Remote Control and Live Camera, select **Orientation** to display the pose of the frame and the modelled horizon elevation at its centre bearing. The display uses virtual altitude and azimuth. It does not affect the joystick or any downloaded pixels. Fit is the default. Rotation, fill and zoom remain available in the toolbar.

The Observe sequence marks an action complete after its corresponding result. Holodeck verifies the requested IR/CUT or LP filter before virtual pointing and autofocus. Use the existing manual filter controls for a physical telescope.

The Observe viewport first shows the latest synthetic pointing or focus frame, then progressively displays the stack. Iris, Rosette and Cat’s Eye have illustrative synthetic emission on top of the training star fields. Other targets use synthetic stars. Exposure, focus, filter, cloud and registration affect the synthetic progression. The simulated integration counter and real elapsed capture time are shown separately.

Library and Picture Frame identify simulated, archived and telescope image products. Presentation exports include the provenance in the filename and a PNG description or JPEG comment. Asterielle-generated FITS products carry `ORIGSRC` and synthetic and replay downloads include a source marker in the name. Original imported exposures are exported unchanged. Recorded Sky replays a genuine archive in its own workflow. A target-matched archived reference, when configured, can be opened separately from a simulation.
