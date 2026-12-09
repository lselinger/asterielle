# Asterielle v0.1.0-alpha.1.2

## Workbench and Pocket

- **Equipment** brings telescope identity, connection, arm position, mount and tracking status, supported readings and storage together. Telescope storage uses the read-only image share when available. Observatory storage refers to the filesystem where Asterielle saves observations.
- **Remote Control** brings connection, arm, proportional joystick, focus, filter, camera selection and the viewfinder into one instrument. **Close Arm** and **Stow & disconnect** stop a running preview before stowing.
- **Live Camera** displays the same preview in a minimal panel or separate window. Rotation, scaling and zoom change how you see a frame. They leave saved pixels and steering directions intact.
- **Navigate** in Workbench and **Observatory tools** on the main pages group Guides and Connect Phone. The observatory mode follows you across Workbench, Observe, Equipment and Pocket. **Simulator active** and **Exit Simulator** are visible while using Simulator.

## Qualification and limits

The indoor candidate runs on Linux x86-64 and Raspberry Pi ARM64. The Seestar S30 Pro in Alt/Az, firmware 9.75 (2975) and onboard driver 1.3.4, is the current physical test configuration. Preview refreshes with individual exposures from one camera at a time. Asterielle uses onboard Alpaca for telescope control. Initial activation and enabling Alpaca can require the manufacturer’s app.

Indoor acceptance covers connection, deployment, encoder progress, storage, preview, display rotation, proportional steering and stowing during preview. Optical GoTo accuracy, stellar centring, stellar autofocus and astronomical tracking accuracy still need current outdoor qualification. Independent EQ imaging remains unqualified and guided polar alignment is outside this release. Simulator is an interface preview. The Rosette Nebula and Cat’s Eye astrophotography in the gallery comes from archived observations.

[Quick Start](quick-start.md) · [Workbench](workbench.md) · [Asterielle in Pictures](gallery.md) · [Notices and attribution](../NOTICE.md) · [Alpha.1.1 release](https://github.com/lselinger/asterielle/releases/tag/v0.1.0-alpha.1.1)
