# Asterielle — Beyond Light & Sky

![Asterielle — Beyond Light & Sky](web/branding/banner.webp)

**Your telescope. Your observatory. Your night sky.**

Asterielle is an open-source observatory experience for Seestar telescopes. Discover, connect, explore and capture the night sky. Runs on Linux or Raspberry Pi, accessible from any modern web browser.

From choosing tonight's target to revisiting the photons you collected, Asterielle brings the observing experience together in one place. Make your workspace your own, explore the sky before heading outdoors, or follow your session from your phone. Your observations stay under your control.

[Illustrated Quick Start](docs/quick-start.md) · [Download Alpha](https://github.com/lselinger/asterielle/releases) · [Explore features](docs/user-guide.md) · [Our story](docs/our-story.md)

## Your observatory. Your style.

No two observers are alike. Choose a theme, reveal its cinematic background with translucent panels, and arrange Workbench's instruments around the way you like to observe. The image can take centre stage, or you can keep a plan or live telemetry alongside it. Your browser remembers your layout.

![Deep Space Workbench with the Rosette Nebula filling the Picture Frame](docs/images/gallery-deep-space.webp)

*Deep Space opens onto a galactic canopy, with the Rosette Nebula from a completed Recorded Sky replay.*

![Workbench with the consolidated Equipment and integrated Remote Control instruments](docs/images/cohesion-workbench.webp)

*Recorded bench telemetry and an archived Rosette integration. Connect, check storage and steer directly from Workbench. Remote Control includes the camera viewfinder. Live Camera can display the same image in its own panel or window.*

[See all five themes in Asterielle in Pictures](docs/gallery.md) · [Make Workbench your own](docs/workbench.md)

**Pocket** brings the same observing session to your phone through secure, configured browser access. Keep an eye on progress and use available session controls without sitting at the observatory computer.

## Discover, plan and observe

- **Explore Sky & Catalogue:** Browse 133,103 plannable astronomical records offline, with credited reference imagery where available.
- **Night Planner & Night Choreographer:** Prepare targets, organize observing plans and refine your schedule.
- **Follow That Star:** Explore guided observing workflows that bring planning and observation together.
- **Observe:** Find and connect your telescope, select a target, acquire exposures and follow session progress.

## Every photon matters

Asterielle works with measured astronomical pixels. It registers and integrates exposures while keeping source frames separate from the displayed image. Revisit your observations in **Sessions & Images**, arrange independent **Picture Frames**, and export scientific FITS data or presentation JPEG and PNG products where available.

**Recorded Sky** lets you explore processing with genuine archived exposures. **Simulator** is available for exploring the interface without a telescope. It displays a global **Simulator active** indicator and an **Exit Simulator** control.

## Unpack. Launch. Observe.

Download the archive for Linux x86-64 or Linux ARM64 (64-bit Raspberry Pi OS), extract it and open **launch** as your normal user. Open the local address it displays in your browser. The bundle supplies Python. Standard local observing uses the telescope’s onboard Alpaca service and works without an Asterielle cloud account.

Choose **Find my telescope**, then **Connect**, or choose **Try Simulator** to explore without hardware. Follow the [illustrated Quick Start](docs/quick-start.md) for first-time telescope preparation and your first session.

## An early release, an open invitation

**v0.1.0-alpha.1.2** brings connection, arm control, the proportional joystick, focus, filter and camera preview together in Workbench. Equipment displays shared mount and camera readings and separates telescope storage, when the image share is available, from observatory storage. Closing the arm ends active preview automatically. Preview refreshes with individual exposures.

The current credential-free workflow has been exercised indoors with the Seestar S30 Pro in Alt/Az on Linux x86-64 and Raspberry Pi ARM64. Mechanical pointing, tracking initiation, acquisition, Abort and stow are distinct from optical verification. Earlier development builds recorded real-sky observations of the Cat’s Eye Nebula. The gallery shows completed Recorded Sky products from archived exposures.

Full real-sky qualification of the current release remains ongoing, including optical GoTo accuracy, stellar centring, stellar autofocus and sustained astronomical tracking. Independent EQ imaging is unqualified; existing EQ alignment is preserved and guided polar alignment is deferred.

Attend outdoor Alpha sessions and verify equipment clearance and closure.

See [Alpha.1.2 release notes and limitations](docs/alpha-1.2.md) before observing. Other telescope models are not qualified by this release.

Asterielle is independent and not affiliated with the telescope manufacturer. If you enjoy exploring new possibilities with your telescope, feedback, reproducible issue reports and contributions are welcome.
Asterielle began development under the original working name OpenSeestar. The `openseestar` package retained within the source code is Asterielle's own original backend, not a separate upstream project.

## Learn more

- [Asterielle in Pictures](docs/gallery.md)
- [User guide and feature showcase](docs/user-guide.md)
- [Make Workbench your own](docs/workbench.md)
- [Quick Start, troubleshooting and updates](docs/quick-start.md)
- [Private network access](docs/lan-access.md)
- [Independent telescope operation](docs/independent-observing.md)
- [Catalogue reference](docs/catalogue.md)
- [Build from source](docs/portable-release-build.md)
- [The story behind Asterielle](docs/our-story.md)

Created and maintained by Lonny Selinger.

## Supporting Asterielle

Asterielle is a passion project, freely available to everyone.

If you enjoy using Asterielle and would like to support its continued development, testing and maintenance, you're welcome to [buy me a coffee](https://buymeacoffee.com/asterielle).
Support is entirely optional and always appreciated. Simply using Asterielle and sharing your experiences is a wonderful contribution in itself.

Clear skies!

Asterielle is licensed under [GPL-3.0-or-later](LICENSE). Third-party software, catalogue data and reference imagery retain their own terms; see [notices and attribution](NOTICE.md) and the [branding policy](docs/branding.md).

Clear skies, and welcome to Asterielle.
