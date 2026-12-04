# v0.1.0-alpha.1

Asterielle is maintained by Lonny Selinger. It runs locally and talks directly to the onboard control service of an owner-enabled Seestar. The public Alpha concentrates on the independent Alt/Az Observe path.

The application is licensed under **GPL-3.0-or-later**. The repository provides its source and build instructions. Included third-party software and separately inventoried catalogue data and reference imagery retain the licenses and notices described in `NOTICE.md`.

## Verified scope

- Offline, unprivileged packages target x86-64 Linux and 64-bit ARM Raspberry Pi OS with glibc 2.34 or newer. Use a current desktop browser. Plan for about 1 GB free space to extract, plus space for exposures and scientific exports.
- Equipment qualification uses the S30 Pro, firmware 9.75 (2975), onboard driver 1.3.1-1. It includes physical indoor departure from home, tracking initiation, genuine full-frame acquisitions, Abort, return home and equipment release. The telescope is prepared once in the Seestar app if needed. There is no vendor app dependency during an ordinary independent session.
- Rendered workflow checks use simulated motion and focus responses with genuine archived astronomical frames to verify target selection, controls, integration, monitoring, stop, preview and export. Real-sky optical GoTo accuracy, closed-loop stellar centring, autofocus and astronomical tracking accuracy have not been qualified.
- Existing EQ alignment is preserved. Guided EQ setup and polar alignment are deferred. Preparing an EQ wedge and alignment in the vendor app does not establish verified Alpha EQ astronomy; the independent target workflow remains limited to the qualified Alt/Az mode.
- Release styling includes the Asterielle banner and icons, project material themes and the attributed reference-image library. The five Illustrated Workbench scenes and four shared-page panoramas are included as decorative project artwork. The Alpha does not bundle the standalone RTSP scenery-video decoder. Native credentials and private observatory data are excluded.

## Profile and security

General settings follow the user's XDG configuration directory (normally `~/.config/asterielle`), observations follow the user data directory (normally `~/.local/share/asterielle`), and custom storage selections stay authoritative. Keep these outside the application folder. The local interface binds to loopback by default. Optional HTTPS uses one-time account-local provisioning and browser trust; the package contains no private certificate. Do not expose telescope controls to the public internet.

Do not interrupt power while equipment is moving. Use the app's Stop and Stow controls before shutting down. Asterielle retains uncertain operation records for recovery.

See the Quick Start for installation, recovery, update and removal. See the release checksums and third-party source companions alongside the downloads.
