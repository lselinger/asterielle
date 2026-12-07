# Quick Start

Asterielle v0.1.0-alpha.1.1 runs locally on Linux. The independently qualified telescope is the Seestar S30 Pro in Alt/Az with firmware 9.75 (2975) and onboard driver 1.3.1-1. Read the [Alpha limits](docs/alpha-release.md) before moving equipment.

## Start Asterielle

1. **Download and extract.** From [Releases](https://github.com/lselinger/asterielle/releases) choose the `linux-x86_64.tar.gz` archive for an x86-64 PC or the `linux-aarch64.tar.gz` archive for a Raspberry Pi running 64-bit Raspberry Pi OS. Compare the SHA-256 of the downloaded archive with its entry in `SHA256SUMS`. Extract the entire archive to a new folder. A terminal can run `tar -xzf` followed by the downloaded filename.

   ![Step 1 showing the Linux x86-64 and Raspberry Pi ARM64 archives and SHA256SUMS](docs/images/quick-download-assets.png)

   *Illustration from Alpha.1. Choose the archive for your architecture from the release you intend to install.*

2. **Launch and open the app.** Open the extracted `Asterielle` folder and run **launch** as your normal user. If the file manager does not run launchers, open a terminal in that folder and run `./launch`. Keep Asterielle running and open the displayed address, normally `http://127.0.0.1:8765/`. **Local Only** requires no access code or certificate. To sign in from another computer or a phone, follow [Private network access](docs/lan-access.md).

   ![Step 2 highlighting launch in the extracted Asterielle folder](docs/images/quick-extracted-launch.png)

   *Files from the extracted Alpha archive. Run **launch** from this folder.*

   ![Workbench first-run card with Find my telescope and Try Simulator](docs/images/quick-welcome.png)

   *Clean first-run profile. Choose **Try Simulator** to explore without equipment.*

## Prepare and connect

3. **Prepare the telescope once.** Use the Seestar mobile app for factory activation if required. If the onboard control service is off, enable **Seestar Alpaca** in **Me → Device Management → Assistive Features**. Close competing controllers and put the telescope and Asterielle computer on the same accessible network. Once the telescope is activated and its onboard service is enabled, Asterielle connects directly. Standard observing needs no native authorization. [Seestar’s Device Management guide](https://www.seestar.com/blogs/tutorial/feature-navigation-on-the-me-page) shows where to find **Assistive Features**.
4. **Find and connect.** In Workbench choose **Find my telescope**, then **Find my telescope** in the guided setup. Select the matching device if several respond, then choose **Connect**. In Observe, confirm the source is **Telescope** and the expected device is selected in **Equipment**. If you enter Observe with remembered equipment, use **Connect** there. Wait for equipment state before selecting a hardware action.

   ![Find my telescope and Connect on two screens of the guided setup](docs/images/quick-find-connect.png)

   *The discovery screen and a simulated discovery result. The example did not connect to a physical instrument.*

5. **Set the observing site.** In **Settings**, open the local setup below **Network Access**. Enter an observatory name, choose **Continue**, then supply site name, latitude, longitude and timezone. Confirm the timezone, choose **Continue**, and select **Save local settings**. In Observe, **Use telescope’s saved location** is available if the telescope offers a location and the current site is missing.

   ![Observing site step in Settings](docs/images/quick-site.png)

   *Example settings form. Always enter your actual observing site.*

## Observe and finish

6. **Search for a target.** In **Observe → Target**, use **Search the offline catalogue**, then select a result. Review target visibility and the reported equipment mode. For independent Alt/Az imaging, set up outdoors at the selected site, level the telescope, orient the base north, clear the entire motion path and remain in attendance. Confirm the clearance checkbox only after checking those conditions.
7. **Point or start imaging.** Use **Point at target** when the independent target panel offers it and you want GoTo only. Choose **Image Now** to point and start acquisition. Open **Capture settings** when you need to review exposure and focus options. Leave the equipment safe and stationary if a control is unavailable or the app reports uncertain status. For manufacturer-prepared EQ, retain the telescope's existing mode and alignment. Independent EQ imaging remains unqualified and guided polar alignment is outside this Alpha.

   ![Observe has the outdoor clearance checkbox, Image Now and Point at target](docs/images/quick-point.png)

   *Released controls with an emulated telescope. The callouts identify the review and action steps.*

8. **Follow the session.** Watch **Session** in Observe for status, progress and previews. With configured secure access, **Pocket Observatory** shares session status on your phone. For a hardware-free walkthrough with registered exposures, choose **Recorded Sky**, select a dataset and use **Start Replay**.

   ![Observe Session showing progress and Stop Imaging](docs/images/quick-progress.png)

   *An emulated telescope session. The workflow used genuine archived sensor frames. Indoor physical tests separately verified movement, tracking initiation, acquisition, Abort and return home. Optical GoTo accuracy, stellar centring, stellar autofocus and astronomical tracking accuracy still need real-sky verification.*

9. **Stop and put away.** Choose **Stop Imaging** in **Session** while capturing and wait for completion or idle. For a connected telescope use **Stow & disconnect**, wait for the equipment readback, then personally verify that the arm is closed and the motion path is clear before powering down or carrying it. **Stop Replay** affects only a Recorded Sky session. During preparation the action can appear as **Stop**.

   ![Camera panel with Stow and disconnect](docs/images/quick-stow.png)

   *Emulated telescope panel. Physical closure requires an observer at the instrument.*

10. **Open and export your results.** Use **Navigate → Sessions & Images**, select the observation and choose a product. Use **Export** for the formats that are available. **Scientific FITS** retains scientific pixel data; JPEG and PNG are presentation exports.

   ![Sessions and Images library with the Export options in view](docs/images/quick-export.png)

   *Library view with an archived Rosette replay and available products.*

## Troubleshooting

- **No telescope found.** Check power and the shared network, close other controllers, and confirm the onboard service is enabled. A guest network can isolate devices.
- **Pointing or imaging is unavailable.** Check saved location, mount mode, target visibility, physical clearance and the ongoing operation. Stop if movement or ownership is unclear.
- **Another observatory is already connected.** Disconnect it there first. Asterielle leaves an active controller in charge. If a link was interrupted, follow the offered **Recover Control** or **Check mount position** action after the telescope has stopped.
- **A capture was interrupted.** Open the session before restarting it. Asterielle checks the camera and storage, preserves completed exposures and reports any remaining uncertainty.
- **Native authorization is requested.** This applies to optional enhancements. Continue with standard controls, or use the file from your authorized issuer in **Telescope Setup**. See [release notes and limits](docs/alpha-release.md).
- **Package does not start.** Verify the architecture and extract the entire archive. Asterielle requires glibc 2.34 or newer and a current browser. The portable bundle supplies its own runtime.
- **Client cannot open HTTPS.** Compare the public CA fingerprint, verify the selected address and follow [Private network access](docs/lan-access.md). Treat certificate and address warnings as reasons to fix trust or renew the certificate.

## Update, roll back, or remove

1. Finish observing, stow and disconnect, then stop Asterielle. Keep the prior version and a backup of your profile.
2. Extract the new archive to a separate directory and run its **launch**. Keep the same profile and browser address so your saved settings and browser-local workspace remain available. To roll back, stop the idle application and launch the previous version.
3. To remove Asterielle, stop it and remove its extracted folder. Settings and observations stay in the user profile or the storage you chose unless you separately remove them.

See [LICENSE](LICENSE) and [notices and attribution](NOTICE.md).
