# Explore Asterielle

> For the Alpha.3 candidate, start with the [Knowledge Base](index.md). This page includes earlier release context and may describe older controls.

Your observatory can be as individual as the sky you choose to explore. Start with the [Quick Start](quick-start.md), or explore without hardware using Simulator.

## Discover and plan
[Explore Sky and Mission Control](convergence.md) covers photographic discovery, personal framing and the shared observing plan.
[Picture Perfect](picture-perfect.md) covers interactive celestial framing and saved compositions.

Explore Sky brings offline target browsing and credited reference imagery together. Mission Control stores your observing plans and uses bundled astronomical tables to calculate opportunities for the selected site. Follow That Star provides guided hand-off and progress. Scheduled windows are planning intent. [Nightfall planning guide](nightfall.md)

The screenshots below document earlier Asterielle releases.

![Explore Sky results and credited reference art for a Rosette search](images/explore-sky.webp)

*Catalogue reference image, “The Rosette Nebula: a cosmic rose,” by ESO/S. Brunier. Screenshot crops the display. [Original image](https://www.eso.org/public/images/b12/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).*
![Night Planner showing the Andromeda altitude curve for an example site](images/night-planner.webp)

*Calculated visibility for a demonstration site.*
![Night Choreographer with a planned Andromeda observing block](images/night-choreographer.webp)

*A proposed allocation in the editable schedule. Planning does not start a telescope.*
![Follow That Star guide card open in the planning workspace](images/follow-that-star.webp)

*The in-app guide shows the next action in a sample plan.*

## Observe and capture

Observe brings target selection, equipment connection and session progress together. The supported S30 Pro uses its onboard Alpaca service for standard Alt/Az controls, including Open and Close Arm, fine steering, focus, filter selection, capture, stopping and stow in the qualified envelope. The originating observatory releases control before another takes over. When a link drops, watch the session for recovery or an equipment check. Completed frames remain available.

Remote Control shows the controls available for the current mode and equipment state. Connect directly from Workbench Remote Control or Observe. The [independent observing guide](independent-observing.md) explains the standard workflow, and the [release notes](alpha-release.md) describe physical evidence and the remaining sky and EQ checks.

![Observe with a running Rosette Recorded Sky replay and progress](images/observe-session.webp)

*Recorded Sky replay of genuine archived Rosette exposures.*

## Make the workspace yours

[Workbench](workbench.md) saves your arrangement and theme in the current browser. Pocket shares observing state and available phone controls through configured [private network access](lan-access.md). Night Vision supports low-light presentation. Pulse exposes observed acquisition, transfer, host and runtime activity. Available metrics depend on the host and equipment. Optional weather depends on site configuration, consent and provider availability.

![Portrait Pocket view showing the Rosette replay and observing controls](images/cohesion-pocket.webp)

*Pocket shows the completed Rosette integration in a phone-width browser.*
![Pulse dashboard showing the Recorded Sky session and measured local performance](images/pulse.webp)

*Observed local metrics and the Rosette replay’s session state.*

## Revisit your night

Sessions & Images groups observations for viewing and export. Picture Frame supports independent and detached views, including Actual and Artistic presentation. FITS preserves scientific data; JPEG and PNG are presentation products. Available exports depend on the source and existing product. Native originals retain their bytes; automatic native sync after new outdoor acquisition and live destination loss remain field checks.

![Sessions and Images listing the Rosette replay with the Export menu open](images/sessions-images.webp)

*Library export choices for a stopped Recorded Sky session.*
![Picture Frame controls open beside the Rosette image](images/picture-frame.webp)

*Actual and Artistic controls on a saved Recorded Sky view.*

## Explore without hardware

Simulator provides an offline experience. Recorded Sky uses genuine archived exposures to exercise registration, qualification, integration and preview. Neither is evidence of live telescope pointing. Reference images are credited and distinct from your acquired images.

In **Sessions & Images** or **Observe**, choose a registered collection. If you start in the library, choose **Replay Acquisition** to open Observe with the collection selected. Choose a replay speed and select **Start Replay**. In **Session**, choose **Stop Replay** to end it and retain the available partial stack.

![Recorded Sky source with a Rosette collection selected and the Start Replay control](images/quick-replay.webp)

*Recorded Sky controls before processing starts.*

![Rosette replay progress and the independent live stack in Observe](images/recorded-sky.webp)

*Processed archive footage from the running Rosette replay.*

![Recorded Sky session after Stop Replay with the partial stack still visible](images/quick-stop.webp)

*Stopped replay from the same archived Rosette collection. The partial image remains available in Sessions & Images.*

[Asterielle in Pictures](gallery.md) · [Back to Asterielle](../README.md)

### Storage during observing

Observe, Workbench Equipment, Pocket and Pulse show observatory storage separately from
telescope storage. The observatory reading covers the configured capture volume
and identifies a separate scientific-products volume when one is in use.
The available figure excludes filesystem reserves. The capacity bar turns
amber below 10% usable space and red below 3%. The capture minimum is checked
separately before acquiring. Observe shows a conservative camera integration
finalization allowance based on the supported maximum image size. The actual
finalization check also accounts for each destination and available file slots.
After a matching independent exposure has been saved, the estimate uses the
measured size of the camera original, display preview and preserved FITS copy.
Exposure duration is shown with the estimate. Leave room for final products and
other applications. Low space can stop further acquisition while preserving
files already saved.

Telescope capacity requires a fresh reading from a supported, authorized
telescope. An expired or unavailable reading means capacity needs to be checked.
It does not indicate an empty drive.

### Terrestrial viewing

In Workbench, add **Live Camera** for preview and capture and **Remote
Control** for steering, arm, focus and filter controls. Connect from
Remote Control and open the arm in Alt/Az with tracking off. Finish any
active observation first, check clearance, and confirm the telescope is
pointed away from the Sun.

Choose **Telephoto** or **Wide Angle**, select an exposure and press
**Start Preview**. The viewfinder shows the number of fresh frames and the age
of the displayed image. A stalled viewfinder keeps the last verified image
while waiting for a fresh exposure. The latest frame stays in memory. To keep it, choose
**Save Full-Resolution Frame** and then **Download Original** or **Download
FITS**. When you steer, the last image stays visible while Asterielle
finishes a transfer or stops a preview exposure, moves the mount and
resumes the selected preview after it settles. Use **Stop Preview** before changing
focus or switching cameras. The telescope stays connected. Open **Camera settings** and choose **Take Wide Angle Snapshot** or **Take Telephoto Snapshot**, depending on the selected camera. The supported preview and snapshot requests are 0.05 s, 0.2 s and 1 s. Focus controls in this panel address Telephoto. Select **Read focus** while the camera is idle to see which ten-step adjustments the reported travel limits allow. Read focus again after autofocus or a change in equipment ownership. Return to Observe after stopping preview. Review angular obstructions separately in [Clear Horizon](reference/clear-horizon.md).
