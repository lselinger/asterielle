# Quick Start

> For the Alpha.3 candidate, use the [first-night guide](getting-started/first-night.md). The installation section below remains useful. Later workflow controls on this page describe earlier releases.

Asterielle runs locally on Linux. See [Convergence release notes](convergence-release.md) for what changed. Alpha.1.2.2 indoor qualification covered the Seestar S30 Pro in Alt/Az on firmware 9.75 (2975) and onboard Alpaca driver 1.3.4. Read the [Alpha.1.2 limits](alpha-1.2.md) before moving equipment.

## Start Asterielle

1. **Download and extract.** From [Releases](https://github.com/lselinger/asterielle/releases) choose the `linux-x86_64.tar.gz` archive for an x86-64 PC or the `linux-aarch64.tar.gz` archive for a Raspberry Pi running 64-bit Raspberry Pi OS. Compare the SHA-256 of the downloaded archive with its entry in `SHA256SUMS`. Extract the entire archive to a new folder. A terminal can run `tar -xzf` followed by the downloaded filename.

   ![Step 1 showing the Linux x86-64 and Raspberry Pi ARM64 archives and SHA256SUMS](images/quick-download-assets.png)

   *Illustration from Alpha.1. Choose the archive for your architecture from the release you intend to install.*

2. **Launch and open the app.** Open the extracted `Asterielle` folder and run **launch** as your normal user. If the file manager does not run launchers, open a terminal in that folder and run `./launch`. Keep Asterielle running and open the displayed address, normally `http://127.0.0.1:8765/`. **Local Only** requires no access code or certificate. To sign in from another computer or a phone, follow [Private network access](lan-access.md).

   ![Step 2 highlighting launch in the extracted Asterielle folder](images/quick-extracted-launch.png)

   *Files from the extracted Alpha archive. Run **launch** from this folder.*

## Explore without a telescope

Choose **Try Simulator** on the welcome screen or **Observatory tools → Observatory Mode → Enter Simulator**. Open **First Virtual Night** in Observe. Select **Simulator active**, then choose **Exit Simulator** to restore your saved live context. [Illustrated Holodeck guide](holodeck.md)

## Prepare and connect

3. **Prepare the telescope once.** Use the Seestar mobile app for factory activation if required. If the onboard control service is off, enable **Seestar Alpaca** in **Me → Device Management → Assistive Features**. Close competing controllers and put the telescope and Asterielle computer on the same accessible network. Once the telescope is activated and its onboard service is enabled, Asterielle connects directly. [Seestar’s Device Management guide](https://www.seestar.com/blogs/tutorial/feature-navigation-on-the-me-page) shows where to find **Assistive Features**.
4. **Find and connect.** In Workbench choose **Find my telescope**, then **Find my telescope** in the guided setup. Select the matching device if several respond, then choose **Connect**. In Observe, confirm the source is **Telescope** and the expected device is selected in **Equipment**. If you enter Observe with remembered equipment, use **Connect** there. Wait for equipment state before selecting a hardware action.

   ![First-run telescope setup in a clean browser profile](images/cohesion-welcome.webp)

   *First-run telescope setup in a clean profile. If you enter Simulator, **Exit Simulator** takes you back to your saved live observatory.*

5. **Set the observing site.** In **Settings**, open the local setup below **Network Access**. Enter an observatory name, choose **Continue**, then supply site name, latitude, longitude and timezone. Confirm the timezone, choose **Continue**, and select **Save local settings**. In Observe, **Use telescope’s saved location** is available if the telescope offers a location and the current site is missing.

   ![Observing site step in Settings](images/quick-site.png)

   *Example settings form. Always enter your actual observing site.*

## Use Workbench controls

Open **Instruments → Remote Control** to connect and operate the telescope from Workbench. With the path clear, choose **Open Arm**. Select a camera. Verify that the telescope is pointed away from the Sun, check **The telescope is pointed away from the Sun**, then choose **Start Preview**. Hold the joystick farther from the centre to steer faster, and release to stop. Open **Camera settings** to adjust the exposure. **Save Frame** keeps a full-resolution capture.

Open **Equipment** to check the mount, tracking and storage. Add **Live Camera** for a second view of the same preview. Rotate or scale the image, or choose **Open in new window**. **Close Arm** ends the preview and stows the telescope. [Workbench guide](workbench.md)

![Equipment and Remote Control side by side in Workbench](images/cohesion-workbench.webp)

*Workbench showing recorded bench telemetry and an archived Rosette integration.*

## Observe and finish

6. **Search for a target.** In **Observe → Target**, use **Search the offline catalogue**, then select a result. Review target visibility and the reported equipment mode. For independent Alt/Az imaging, set up outdoors at the selected site, level the telescope, orient the base north, clear the entire motion path and remain in attendance. Confirm the clearance checkbox only after checking those conditions.
7. **Point or start imaging.** Use **Point at target** when the independent target panel offers it and you want GoTo only. Choose **Image Now** to point and start acquisition. Open **Capture settings** when you need to review exposure and focus options. Leave the equipment safe and stationary if a control is unavailable or the app reports uncertain status. For manufacturer-prepared EQ, retain the telescope's existing mode and alignment. Independent EQ imaging remains unqualified and guided polar alignment is outside this Alpha.
8. **Follow the session.** Watch **Session** in Observe for status, progress and previews. With configured secure access, **Pocket Observatory** shares session status on your phone. Find it in **Navigate** in Workbench. **Connect Phone** is in the same menu. For a hardware-free walkthrough with registered exposures, choose **Recorded Sky**, select a dataset and use **Start Replay**.
9. **Stop and put away.** Choose **Stop Imaging** in **Session** while capturing and wait for completion or idle. For a connected telescope use **Stow & disconnect**, wait for the equipment readback, then personally verify that the arm is closed and the motion path is clear before powering down or carrying it. **Stop Replay** affects only a Recorded Sky session. During preparation the action can appear as **Stop**.
10. **Open and export your results.** Use **Navigate → Sessions & Images**, select the observation and choose a product. Use **Export** for the formats that are available. **Scientific FITS** retains scientific pixel data; JPEG and PNG are presentation exports.

## Troubleshooting

- **No telescope found.** Check power and the shared network, close other controllers, and confirm the onboard service is enabled. A guest network can isolate devices.
- **Pointing or imaging is unavailable.** Check saved location, mount mode, target visibility, physical clearance and the ongoing operation. Stop if movement or ownership is unclear.
- **Another observatory is already connected.** Disconnect it there first. Asterielle leaves an active controller in charge. If a link was interrupted, follow the offered **Recover Control** or **Check mount position** action after the telescope has stopped.
- **A capture was interrupted.** Open the session before restarting it. Asterielle checks the camera and storage, preserves completed exposures and reports any remaining uncertainty.
- **Package does not start.** Verify the architecture and extract the entire archive. Asterielle requires glibc 2.34 or newer and a current browser. The portable bundle supplies its own runtime.
- **Client cannot open HTTPS.** Compare the public CA fingerprint, verify the selected address and follow [Private network access](lan-access.md). Treat certificate and address warnings as reasons to fix trust or renew the certificate.

## Explore, plan and personalize

Open **Explore Sky** to find a target by name or designation. Choose **Add to Plan** and open **Mission Control** to compare target trajectories and propose acquisition windows. Try **SMART Optimize** in **Plan check**. Review the proposal, apply it if it suits the night, then save the schedule. See [Plan Your First Observing Night](plan-your-first-night.md).

Open [Picture Studio](picture-studio.md) from a target's picture options to prepare a crop and choose a preferred photo for your private gallery.

## Update, roll back, or remove

1. Finish observing, stow and disconnect, then stop Asterielle. Keep the prior version and a backup of your profile.
2. Save the [pre-upgrade browser workspace snapshot](open-skies.md#back-up-and-restore-the-planner-workspace). Follow the [Open Skies upgrade instructions](open-skies.md#acquisition-centres-and-upgrade-behavior) for your version. Alpha.2.1 to Alpha.3 and Alpha.3 to Alpha.4 use unchanged catalogues, so launch the new version from a separate extraction without running the historical centre command. Keep the same profile and browser address so your saved settings and browser-local workspace remain available. For rollback, [restore the original browser workspace](open-skies.md#back-up-and-restore-the-planner-workspace) if newer plan entries are incompatible with the previous version.
3. To remove Asterielle, stop it and remove its extracted folder. Settings and observations stay in the user profile or the storage you chose unless you separately remove them.

See [LICENSE](../LICENSE) and [notices and attribution](../NOTICE.md).

## Plan a night

Open **Plan** to compare targets, arrange acquisition windows and save an observing plan. Follow [Plan Your First Observing Night](plan-your-first-night.md) for an illustrated walkthrough.


### Follow your plan in Workbench

Add **Tonight’s Plan** from the Workbench instrument drawer to see the current session beside your observing windows. Accepted integration comes from session readbacks. Open Mission Control when you want to add, split or allocate a visit. [Plan your first observing night](plan-your-first-night.md) · [See the Cohesion gallery](gallery.md#cohesion).
