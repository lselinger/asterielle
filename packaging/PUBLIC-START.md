# Quick Start

Asterielle Alpha.6 is an experimental prerelease for supervised use on Linux x86-64 and 64-bit ARM. Previous supervised First Light produced genuine images and verified stow on the Seestar S30 Pro; repeatable field acceptance is still in progress. Read the [Alpha.6 release notes](docs/reference/alpha-6-release.md) and [equipment guide](docs/user-guide/equipment.md) before moving equipment.

## Start Asterielle

1. **Download and extract.** From [Releases](https://github.com/lselinger/asterielle/releases) choose the `linux-x86_64.tar.gz` archive for an x86-64 PC or the `linux-aarch64.tar.gz` archive for a Raspberry Pi running 64-bit Raspberry Pi OS. Compare the SHA-256 of the downloaded archive with its entry in `SHA256SUMS`. Extract the entire archive to a new folder. A terminal can run `tar -xzf` followed by the downloaded filename.

   ![Step 1 showing the Linux x86-64 and Raspberry Pi ARM64 archives and SHA256SUMS](docs/images/quick-download-assets.png)

   *Illustration from Alpha.1. Choose the archive for your architecture from the release you intend to install.*

2. **Launch and open the app.** Open the extracted `Asterielle` folder and run **launch** as your normal user. If the file manager does not run launchers, open a terminal in that folder and run `./launch`. Keep Asterielle running and open the displayed address, normally `http://127.0.0.1:8765/`. **Local Only** requires no access code or certificate. To sign in from another computer or a phone, follow [Private network access](docs/lan-access.md).

   ![Step 2 highlighting launch in the extracted Asterielle folder](docs/images/quick-extracted-launch.png)

   *Files from the extracted Alpha archive. Run **launch** from this folder.*

## Explore without a telescope

Follow [Your first night with Asterielle](docs/getting-started/first-night.md) to configure your observatory and rehearse an observation in Holodeck. The guide explains how to finish and leave the simulator.

## Prepare and connect

3. **Prepare the telescope once.** Use the Seestar mobile app for factory activation if required. If the onboard control service is off, enable **Seestar Alpaca** in **Me → Device Management → Assistive Features**. Close competing controllers and put the telescope and Asterielle computer on the same accessible network. Once the telescope is activated and its onboard service is enabled, Asterielle connects directly. [Seestar’s Device Management guide](https://www.seestar.com/blogs/tutorial/feature-navigation-on-the-me-page) shows where to find **Assistive Features**.
4. **Find and connect.** In Workbench choose **Find my telescope**, then **Find my telescope** in the guided setup. Select the matching device if several respond, then choose **Connect**. In Observe, confirm the source is **Telescope** and the expected device is selected in **Equipment**. If you enter Observe with remembered equipment, use **Connect** there. Wait for equipment state before selecting a hardware action.

   ![First-run telescope setup in a clean browser profile](docs/images/cohesion-welcome.webp)

   *First-run telescope setup in a clean profile. For the current Holodeck workflow, see [Your first night with Asterielle](docs/getting-started/first-night.md).*

5. **Set the observing site.** Follow [Understanding your observatory](docs/getting-started/observatory.md) to set and save the observatory identity and observing site. In Observe, **Use telescope’s saved location** is available if the telescope offers a location and the current site is missing.

   ![Observing site step in Settings](docs/images/quick-site.png)

   *Example settings form. Always enter your actual observing site.*

## Use Workbench controls

Open **Instruments → Remote Control** to connect and operate the telescope from Workbench. With the path clear, choose **Open Arm**. Select a camera. Verify that the telescope is pointed away from the Sun, check **The telescope is pointed away from the Sun**, then choose **Start Preview**. Hold the joystick farther from the centre to steer faster, and release to stop. Open **Camera settings** to adjust the exposure. **Save Frame** keeps a full-resolution capture.

Open **Equipment** to check the mount, tracking and storage. Add **Live Camera** for a second view of the same preview. Rotate or scale the image, or choose **Open in new window**. **Close Arm** ends the preview and stows the telescope. [Workbench guide](docs/workbench.md)

![Equipment and Remote Control side by side in Workbench](docs/images/cohesion-workbench.webp)

*Workbench showing recorded bench telemetry and an archived Rosette integration.*

## Observe and finish

6. **Search for a target.** In **Observe → Target**, use **Search the offline catalogue**, then select a result. Review target visibility and the reported equipment mode. For independent Alt/Az imaging, set up outdoors at the selected site, level the telescope, orient the base north, clear the entire motion path and remain in attendance. Confirm the clearance checkbox only after checking those conditions.
7. **Point or start imaging.** Use **Point at target** when the independent target panel offers it and you want GoTo only. Choose **Image Now** to point and start acquisition. Open **Capture settings** when you need to review exposure and focus options. Leave the equipment safe and stationary if a control is unavailable or the app reports uncertain status. For manufacturer-prepared EQ, retain the telescope's existing mode and alignment. Independent EQ imaging remains unqualified and guided polar alignment is outside this Alpha.
8. **Follow the session.** Watch **Session** in Observe for status, progress and previews. With configured secure access, **Pocket Observatory** shares session status on your phone. Find it in **Navigate** in Workbench. **Connect Phone** is in the same menu. For a hardware-free walkthrough with registered exposures, choose **Recorded Sky**, select a dataset and use **Start Replay**.
9. **Stop and put away.** Choose **Stop Imaging** in **Session** while capturing and wait for completion or idle. For a connected telescope use **Stow & disconnect**, wait for the equipment readback, then personally verify that the arm is closed and the motion path is clear before powering down or carrying it. **Stop Replay** affects only a Recorded Sky session. During preparation the action can appear as **Stop**.
10. **Open and export your results.** Use **Navigate → Sessions & Images**, select the observation and choose a product. Use **Export** for the formats that are available. **Scientific FITS** retains scientific pixel data; JPEG and PNG are presentation exports. If a session was interrupted, choose **Refine retained exposures** when offered to create a separate integration from the accepted originals, then use **Finish photograph** and **Export finished JPEG**. [Recovery and finishing](docs/user-guide/workbench.md#recover-retained-exposures).

## Troubleshooting

- **Prepare for wide pointing recovery.** If the bundle includes the offline engine, obtain the three verified indexes directly from the publisher and run the offline readiness check before going out. [Offline pointing support](docs/offline-pointing.md)
- **No telescope found.** Check power and the shared network, close other controllers, and confirm the onboard service is enabled. A guest network can isolate devices.
- **Pointing or imaging is unavailable.** Check saved location, mount mode, target visibility, physical clearance and the ongoing operation. Stop if movement or ownership is unclear.
- **Another observatory is already connected.** Disconnect it there first. Asterielle leaves an active controller in charge. If a link was interrupted, follow the offered **Recover Control** or **Check mount position** action after the telescope has stopped.
- **A capture was interrupted.** Open the session before restarting it. Inspect the camera and retained files, follow the displayed recovery guidance and preserve uncertain results. Eligible accepted exposures can be finalized separately without taking another exposure. [When things go wrong](docs/troubleshooting/recovery.md).
- **Package does not start.** Verify the architecture and extract the entire archive. Asterielle requires glibc 2.34 or newer and a current browser. The portable bundle supplies its own runtime.
- **Client cannot open HTTPS.** Compare the public CA fingerprint, verify the selected address and follow [Private network access](docs/lan-access.md). Treat certificate and address warnings as reasons to fix trust or renew the certificate.

## Plan and personalize

Search **Explore Sky** to discover an offline target, then choose **Add to Plan**. Open **Mission Control** to arrange the acquisition windows or preview a **SMART Optimize** proposal. [Plan Your First Observing Night](docs/plan-your-first-night.md) · [Picture Studio](docs/picture-studio.md)

## Update, roll back, or remove

1. Finish observing, stow and disconnect, then stop Asterielle. Keep the prior version and a backup of your profile.
2. [Back up the exact browser workspace](docs/open-skies.md#back-up-and-restore-the-planner-workspace). Follow the [Open Skies upgrade instructions](docs/open-skies.md#acquisition-centres-and-upgrade-behavior) for your version. Alpha.2.1 to Alpha.3 and Alpha.3 to Alpha.4 use unchanged catalogues, so launch the new version from a separate extraction without running the historical centre command. Keep the same profile and browser address so your saved settings and browser-local workspace remain available. Follow the [rollback procedure](docs/open-skies.md#back-up-and-restore-the-planner-workspace) if the older planner opens read-only.
3. To remove Asterielle, stop it and remove its extracted folder. Settings and observations stay in the user profile or the storage you chose unless you separately remove them.

See [LICENSE](LICENSE) and [notices and attribution](NOTICE.md).

See the [Alpha.6 release notes](docs/reference/alpha-6-release.md) for features and qualification limits.
