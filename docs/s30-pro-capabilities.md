# Seestar S30 Pro capability register

This register covers the physical S30 Pro tested on 8 December 2026. The
onboard Alpaca driver reported **1.3.4** and API version 1. The Switch
interface independently reported version 0.4. The current telescope firmware
build was unavailable through the supported readback. Firmware 9.75
(identifier 2975) and driver 1.3.1-1 belong to an earlier qualification.

Verified means there is physical readback or a measured operation. Some
entries are limited to the tested mode or revision. Partially supported means
some of the required behaviour was established. Unavailable means the
tested standard workflow has no verified source for the value or operation.
Unverified means the driver advertises it or an external project describes it,
and Asterielle still needs applicable device evidence.

## Onboard Alpaca

| Capability | Interface and physical evidence | Classification and application use |
| --- | --- | --- |
| Discover and enumerate equipment | Standard Alpaca discovery and Management API. The current unit lists Telescope 0, Cameras 0 and 1, Focusers 0 and 1, FilterWheel 0 and Switch 0. Device and management replies were checked separately. | Verified. Remember and use the driver's equipment identities. |
| Mount mode, activity and angles | Telescope 0 `AlignmentMode`, `Altitude`, `Azimuth`, `AtHome`, `AtPark`, `Tracking`, `Slewing`, RA/Dec and `EquatorialSystem`. Alt/Az and topocentric coordinates were observed. | Verified for tested mode. Preserve configured alignment and observe readback freshness. |
| Arm opening and closure | Telescope 0 `MoveAxis`, Stop via zero rate, and `Park` with two settled encoder readings. The physical 42895ea0a94b baseline recorded Open Arm in 29.81 seconds on x86-64 and 30.68 seconds on ARM64. | Verified in upright Alt/Az. Keep the existing movement profile and limit-aware approach. |
| Proportional steering | `CanMoveAxis` and `AxisRates` reported a continuous 0–6°/s on azimuth and altitude, with no third axis. Baseline Workbench input reached 6°/s on both axes, with measured travel and stationary readback after release. | Verified under healthy driver 1.3.4 transport. The command scheduler prioritizes Stop. Stop during complete mount service failure remains unverified. |
| GoTo, tracking and positioning | Driver 1.3.4 completed an indoor async RA/Dec GoTo from Home and sustained three minutes of firmware tracking. Encoder travel followed the expected bench trajectory. `CanSlewAltAz` and `CanSlewAltAzAsync` were false. | Verified for that indoor mechanical trajectory. Sky accuracy, closed-loop centring and prepared EQ movement require separate qualification. |
| Guiding and synchronization | `CanPulseGuide`, `CanSetGuideRates` and `CanSync` were true. Alt/Az sync, side-of-pier changes, custom RA/Dec rate setters and setting the park position were not advertised. | Optional dithering uses `PulseGuide` and waits for two tracking and guide-idle readings. The command path and interrupted-reply handling were tested with a synthetic peer. Optical displacement and settling still require outdoor qualification. |
| Telephoto exposure, Stop, Abort and transfer | Camera 0 `StartExposure`, `CameraState`, `ImageReady`, `ImageArray` and Abort. The 42895ea0a94b baseline had real Workbench snapshots and FITS export on both hosts. A new credential-free binary readback returned 2,160 × 3,840 16-bit samples and 16,588,800 payload bytes in 1.71 seconds. The 44-byte header and transaction ID matched the Alpaca ImageBytes response. | Verified for the supported acquisition workflow. Preserve recorded source pixels. An Asterielle FITS container holds camera-originated pixels and is distinct from an original telescope-written FITS. |
| Wide-angle capture | Camera 1 has a separate reported identity. On driver 1.3.4, full-size ImageBytes exposures can refresh the Workbench preview while the telescope and idle Telephoto Camera 0 remain locally owned. Stop drains the current exposure and releases Camera 1. | Verified for indoor single-camera preview on the tested S30 Pro. Preview frames are discrete exposures kept in memory. The displayed frame can be saved at full resolution. |
| Exposure ranges, gains, offsets, binning and subframes | Connected camera properties report 0.00003–2,000 s on Camera 0 and 0.00003–60 s on Camera 1, with 1 µs resolution. Both report gain 0–600, MaxADU 65,535, max binning 1 × 1, current 2,160 × 3,840 subframe and one readout mode. Offset and adjustable subframe semantics still require setter evidence. | Partially supported. Use fresh connected readings, validate range and shape, and qualify actual pixel-format and metadata changes before adding setters. |
| Camera temperature and cooling | Connected Camera 0 reported 28.1875 °C. Camera 1 reported a zero that was not established as a real sensor measurement. Both cameras advertised false for active setpoint and cooler-power capabilities. | Partially supported. Label sensor temperature explicitly. Ambient temperature and cooling controls are unavailable in the supported workflow. |
| Camera actions | Both cameras advertise fan, dew-heater, exposure, gain, ADC size, serial-number and offset actions. With an empty parameter string, the Camera interfaces returned false for heater support and enabled, zero for fan/exposure/default offset and 16 for ADC size. `GetLMHGain` returned 1279. No setter or sensor response was inferred. | Unverified. Keep actions out of ordinary controls pending manufacturer semantics and observed device behaviour. |
| Focusers | Both interfaces enumerate. Manual Telephoto position and adjustment have earlier real readback evidence. The connected Telephoto and Wide Angle focusers returned positions 1,352 and 340. The Wide Angle focuser returned 1279 for some disconnected reads. MaxStep of zero does not establish a usable travel range. | Partially supported. Use the verified Telephoto range and follow-up position. Qualify wide focus and any temperature semantics separately. |
| Filter selection | FilterWheel 0 advertised Dark, IR and LP. Mechanical selection and readback were verified in earlier physical qualification. | Verified for the supported Telephoto workflow. Use runtime filter names. |
| Switch and heater | Switch 0 advertises `OCHTestPowerReport`, an action also associated with ASCOM simulator code. When connected, it exposed one writable channel named and described as Dew heater, reporting false and zero. This establishes a driver report. Physical heater response and the apparent disagreement with the camera action still require independent confirmation. | Unverified. Do not translate channel names or simulated values into battery, external power, dew heater or ambient telemetry. |
| Battery, power, compass and location | No supported battery percentage, charging, external power, magnetic compass or automatic location source was established by this sweep. Alpaca site coordinates are observing settings. | Unavailable as live sensor values in the supported workflow. Hide unsupported indicators and retain configured observing sites. |

The 240-line at-rest record contains the bounded property sweep, exact Alpaca
error codes and timings. A separate connected-device sweep recorded 191 interface connection, property and
action results, including confirmed release of every interface. A successful
envelope, a capability flag and an observed actuator result are separate evidence.

The Clean Horizon browser candidate reached a verified folded-at-home state
after each physical workflow. The laptop and Raspberry Pi connected directly
from Workbench in 1.29 and 2.08 seconds. Open Arm took 29.50 and 29.82 seconds,
respectively. Half azimuth deflection produced 2.89°/s and full deflection
produced 6°/s on both axes. Stop dispatch followed release within 6–83 ms.
The settled encoder readings verified physical stopping. Camera 0 snapshots
and FITS exports succeeded on both hosts. These were isolated clean profiles.

## Passive interfaces

| Capability | Evidence and dependency | Classification and application use |
| --- | --- | --- |
| RTSP | The manufacturer documents station-mode viewing after obtaining the stream address in the Seestar app, in Scenery or Solar System mode. UFODAS independently documents the same mode dependency and separate mount control. | Partially supported as a manufacturer-documented passive workflow. A passive probe of the published `/stream` path on port 4554 was refused with the telescope at rest. Credential-free stream startup and continued live video under Alpaca remain unverified. |
| RTMP and other camera streams | No documented independently accessible endpoint or successful passive capture was established for this firmware. | Unverified. Keep Workbench's saved Telephoto snapshot as the available terrestrial preview. |
| Original FITS by SMB | Earlier laptop qualification retrieved the original Cat's Eye FITS through the owner-enabled guest image share and matched the preserved original. The earlier Pi configuration lacked an available mounted share or SMB reader. | Partially supported. Preserve owner-enabled read-only import and verify paths and original bytes. |
| Telescope filesystem capacity | The guest `EMMC Images` share reported 102.6 GiB total and 88.8 GiB available by SMB block counts. | Verified for that share, with guest file sharing and a supported SMB client. During an existing Storage discovery, cache the recent reading for the selected telescope. Label it as the image share and measure observatory storage separately. |

## Asterielle-owned processing

- Photon Engine already evaluates and stacks preserved individual exposures on
  the observatory. Acquisition and host processing are independently
  identifiable in the evidence.
- Workbench refreshes its preview with periodic exposures from either
  camera. Steering pauses fresh exposures and the selected preview resumes
  after the mount settles. Stop the preview to change focus.
- Plate solving, closed-loop centring and image-based focus can use acquired
  pixels and standard mount and focuser commands. Archived-data and indoor
  proofs do not qualify optical closed-loop operation under the sky.
- Mosaic planning, wide-angle obstruction mapping and automated scheduling
  can reuse the existing acquisition and orientation data. This register
  does not add them to the qualified hardware workflow.

## References and manufacturer follow-up

[ASCOM interface contracts](https://www.ascom-standards.org/newdocs/index.html)
and the [Alpaca API reference](https://ascom-standards.org/AlpacaDeveloper/ASCOMAlpacaAPIReference.html)
define standard member and binary image semantics.
[N.I.N.A.](https://nina.seedll.com/docs/develop/site/requirements.html),
[ARGOS](https://perretjules.com/argos/docs/ARCHITECTURE.html) and
[SeeStarDirect](https://github.com/MBoerlage/SeeStarDirect) provide reference
implementations of equipment discovery, camera access and host workflows.
[UFODAS](https://img1.wsimg.com/blobby/go/3ce70b16-7a5f-4151-a86b-b4e11efe8275/downloads/b5e479d1-7692-4272-a4a0-ce1c93af5316/UFODAS%20User%20Guide%20V1.34.pdf?ver=1791085190001#page=178)
and [Seestar's RTSP guide](https://www.seestar.com/blogs/tutorial/seestar-rtsp-stream-address-tutorial)
describe passive video. No reference application is a runtime dependency.

Potential vendor feedback includes read-only power and storage values,
documented camera action arguments, independent preview initiation,
and defined motor stopping behaviour during a shared service outage.
