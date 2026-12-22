# Independent observing on the S30 Pro

## First connection

1. **Factory-new telescope.** Complete activation in the Seestar mobile app in the supported purchase region with internet access. Keep the app open while activation runs. ZWO documents this flow and its region restriction. [ZWO first-activation FAQ](https://helpdesk.zwoastro.com/hc/en-us/articles/45339871550349-Seestar-Series-FAQ).
2. **Previously activated telescope.** Put the telescope and Asterielle computer on the same accessible network. If needed, enable the onboard Alpaca service in the Seestar app under **Me → Device Management → Assistive Features**, then close any other controller. [Seestar onboard Alpaca](https://www.seestar.com/products/seestar-s30-pro#).
3. **Fresh Asterielle installation.** Choose **Find my telescope** and use the guided connection flow. In **Observe**, select **Telescope** as the source and your device as **Equipment**. Choose **Connect** if it is available. **Telescope Setup** offers detailed discovery and manual address verification. The Telescope source uses the owner-enabled onboard Alpaca service. You can also connect directly from Workbench Remote Control. Confirm your observing site in **Settings** or use **Use telescope’s saved location** when offered.

On the supported Alt/Az driver, choose a catalogue target and confirm the actual outdoor setup and movement path are clear. **Point at target** starts GoTo without starting the imaging series. **Image Now** also acquires the series from **Capture settings**, runs optional automatic focus and presents the independently integrated stack. Field verification uses catalogue stars. A bounded centring correction is permitted when the measured field supports it. The initial centring tolerance is three arcminutes. The outdoor optical workflow still needs sky qualification. Existing manufacturer-prepared EQ alignment is respected. Independent EQ target imaging and guided polar alignment remain outside the qualified Alpha workflow.

In **Capture settings**, enter **0** exposures to continue until you select
**Stop**, storage is low, or the target leaves the safe observing window.
When the mount reports pulse guiding, **Dither every 3 exposures** requests a
small shift and waits for mount settling before the next exposure. Guide-pulse
sequencing has been exercised with an Alpaca test peer. Optical displacement
and settling under the sky still require verification.

If a connection survives a restart, select the independent source and use **Recover Control** with the arm at home and all other controllers closed. Recovery verifies the stationary Alt/Az home signature, matches the saved local endpoint to the surviving idle connections, releases the verified residual and reconnects the supported equipment. Tracking, slewing, an active exposure or uncertain equipment state prevent this recovery. It issues no motion command.

Open **Capture without moving** and select **Capture current field** for one to twelve Camera 0 exposures at the selected requested duration. The camera reports a 2160 × 3840 unsigned 16-bit plane on the qualified S30 Pro. Asterielle preserves that array, writes its own lossless FITS container and sends it to the same quality, registration, integration and display services that handle Recorded Sky. The exposure data come from the telescope. The resulting FITS container and integrated stack come from Asterielle. No target or sky coordinates are assigned to a stationary field capture.

Open **Filter and manual focus** for the filter names and absolute focus position reported by the instrument. Focus adjustments are limited to ten steps, checked against both advertised limits and verified by position readback. The session's **Stop Imaging** control stops scheduling frames and preserves an exposure already in flight. **Abort active exposure**, when available, uses a separate verified driver operation. An uncertain command retains the ownership guard and requires equipment inspection.

**Disconnect** releases a stationary owned camera where offered. **Stow & disconnect** requires attendance, clearance, idle equipment and a known Alt/Az encoder signature. From a qualified away-from-home pose the backend releases the camera, obtains a separate mount lease, dispatches one Park, and checks the home switch and altitude twice. A stationary home reading avoids redundant motion. These signatures are qualified on the S30 Pro with driver 1.3.1-1. Wait for the readback and verify physical closure yourself before powering down. **Refresh equipment** refreshes the timestamped readings where available. Current-field capture requires a stationary mount with tracking off and no owned peer interface. Target imaging verifies mount and camera ownership and tracking for every tracked exposure.

The [ASCOM camera interface](https://ascom-standards.org/library/html/T_ASCOM_Common_DeviceInterfaces_ICameraV3.htm) defines `LastExposureDuration` as measured shutter time and `LastExposureStartTime` as a UTC FITS timestamp. The S30 Pro onboard Alpaca driver 1.3.4 returned error 1024 for both. Asterielle preserves the raster, requested duration (`REQEXPT`) and host command and receipt times (`CMDSTART` and `DATE-REC`). Those host times can rule out inconsistent device timing. They include readout and transfer and cannot measure the shutter.

Field exposures record `EXPTIME` and `DATE-OBS` when the device timing matches the capture. Whole-second timestamps identify a start in the stated second. Fractional timestamps must agree with the host interval at the precision Asterielle can preserve. A finalized linked visit earns project credit only when its original files, field geometry, filter, accepted journal and serial exposure timing agree. Driver 1.3.4 earns zero credit when it cannot report timing. A frame with unverified timing can still contribute to the image.

The profile records which detector samples supplied physical credit. New visits and project revisions cannot count those samples again. The claim remains in the audit history if credit is withdrawn. A repeated claim goes to review and both sets of files are preserved. Existing credited visits are rechecked from retained evidence before new claims are accepted.

Native telescope originals retain their original filenames and bytes. If smbclient is absent, GDTP can read the selected telescope’s guest image share through an existing Linux user-session GIO/GVfs SMB installation.

Standard **Open Arm** and **Close Arm** in Remote Control use the onboard service on supported upright Alt/Az equipment. The manual joystick requires a deployed, idle mount with tracking off. Release it or select **Stop Motion** to stop. Deflection controls speed up to the supported rate reported by the mount. Where the mount reports an uncertain result, use **Check mount position** once it is stationary. Keep the motion path clear. If the same device service stops responding altogether, a software Stop may be unavailable.

See [release notes and limits](alpha-release.md) for authorization and safety coverage. Firmware tracking initiation and tracked indoor sensor capture do not measure astronomical tracking accuracy. Opening a camera leaves the mount in its present position.

After a sky capture or replay finishes, open **Session → Verify sky pointing → Check saved exposure**. A native telephoto light can supply the approximate search position from its FITS header. Enter a fixed catalogue ID such as NGC6543 for a camera field without that header. Asterielle checks the first accepted exposure against the bundled HYG v4.1 J2000 catalogue. It reports the measured centre, separation from the search position, matched stars and residual. This check reads existing pixels and never commands a mount.

The local solver searches within two degrees of the hint at the S30 Pro telephoto scale. Bright-star pairs propose positions in both image orientations. Mutually matching stars must span the sensor, pass an independent held-out fit and agree with the measured optical scale. Crowded, ambiguous, sparse or off-target fields can remain unverified. An encoder position alone never satisfies this check.


### Inspecting a frame journal

An integration's `frames.jsonl` lists the accepted exposures and the reason for each rejected exposure. The astronomical stack records green-channel background, stellar width and median stellar eccentricity when the frame contains enough measured stars. With enough matched stars for aperture photometry, it also records a green-channel flux ratio to the first accepted frame and the number of stars used. The ratio describes this session's relative signal. A low value can have several causes, including variable illumination, focus and cloud. The configured frame checks determine acceptance. The original exposures remain available.
