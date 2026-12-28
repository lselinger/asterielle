# Asterielle — Beyond Light & Sky

![Asterielle — Beyond Light & Sky](web/branding/banner.webp)

Asterielle is a local, open-source observatory for Seestar smart telescopes. Explore the sky, compose a photograph, plan an observing session and follow it from a computer or phone. It runs on Linux and opens in your browser.

[Get started](docs/getting-started/first-night.md) · [Knowledge Base](docs/index.md) · [Asterielle in Pictures](docs/gallery.md) · [Downloads](https://github.com/lselinger/asterielle/releases) · [Alpha.7 notes](docs/reference/alpha-7-release.md)

> **Alpha.7 is an experimental prerelease.** Stay with the equipment during operation and review the [supported equipment and field limits](docs/user-guide/equipment.md) before observing. A Telephoto connection stall on firmware 10.26 remains under investigation. Prior First Light used an earlier setup. See the [Alpha.7 notes](docs/reference/alpha-7-release.md).

## From a wish to an observing programme

Choose targets, saved compositions or project objectives in WISH. Night Choreographer combines observing windows with SMART, weather preferences and Clear Horizon. Review the programme before separately authorizing MAGIC. Holodeck provides a simulated rehearsal, while supervised physical execution awaits outdoor qualification. [WISH](docs/reference/wish.md) · [Night Choreographer](docs/reference/night-choreographer.md) · [MAGIC](docs/reference/magic.md).

![A Holodeck programme proposal with two visits](docs/images/showcase/alpha4-programme.png)

*Simulated observing programme in an authenticated browser. Allocated time is not accepted integration.*

## Compose your photograph

Picture Perfect puts a movable camera field on a navigable sky. Explore neighbouring objects, position and rotate a composition, then save its exact intended centre and orientation. The catalogue chart works offline. Eligible survey imagery and registered personal FITS images can provide photographic context.

![Picture Perfect field moving and rotating on the catalogue sky chart](docs/images/showcase/picture-perfect-framing.gif)

*An authenticated Alpha.3 browser session using the offline catalogue chart. The requested angle describes the composition and does not command physical camera rotation. [Still image](docs/images/showcase/picture-perfect-field.webp) · [Picture Perfect guide](docs/user-guide/picture-perfect.md).*

Expand the region into a mosaic to review calculated panels and overlap. Add selected panels to Mission Control as individually manageable visits. A photographic project can retain a pinned composition, panel and filter goals, and reviewed history across nights.

![A calculated mosaic in Picture Perfect with panel controls](docs/images/knowledge-base/mosaic.png)

*Calculated panel geometry. Physical optical coverage and real-sky continuation remain subject to qualification. [Larger regions](docs/workflows/larger-regions.md) · [Photographic Projects](docs/user-guide/projects.md).*

## Plan the night with Asterielle SMART

**SMART — Stellar Management and Acquisition Recommendation Tool** helps arrange the targets you want to observe. In Mission Control, compare trajectories and acquisition windows, then use **SMART Optimize** to review a whole-night proposal. Preview, apply, undo and save your plan when it suits you.

![SMART Optimize reviewing and saving a five-target observing plan](docs/images/convergence-smart-optimize.gif)

*Holodeck planning demonstration. The proposal resolves one scheduling issue and allocates 6 h 35 min of observing time across five targets. Allocated wall time is separate from accepted photographic integration. [Still comparison](docs/images/convergence-smart-comparison.webp) · [Mission Control guide](docs/user-guide/mission-control.md).*

## See your observing site

In Mission Control, Clear Horizon combines your reviewed clear and obstructed sky measurements with target paths and observing windows. Open the Sky Dome to rotate and tilt the view with a mouse, touch or keyboard; **Overhead** restores the view. Project Outlook compares opportunities for a selected site and night and asks for a fresh review when the context changes. These are planning views, not permission to move equipment. [Sky Dome and Clear Horizon](docs/reference/clear-horizon.md) · [Project Outlook](docs/user-guide/projects.md#project-outlook).

## Discover, observe and follow along

Explore Sky searches **133,447 actionable astronomical identities** offline by common name, designation and alias. **145 targets** have credited reference photographs. Inspect a target, explore its surrounding sky or add it to a plan.

![Explore Sky with photographic results and a target inspector](docs/images/convergence-explore-sky.webp)

*Reference photographs retain their credits. [Explore Sky guide](docs/user-guide/explore.md) · [Image provenance](docs/images/README.md).*

In Workbench, arrange instruments around your observing session. Tonight's Plan places verified session progress alongside the schedule and calculated trajectories. Pocket provides a phone-sized view of the shared session after private network access is configured.

![Tonight’s Plan during a simulated Iris observation](docs/images/cohesion-plan-active.webp)

*Holodeck acquisition with synthetic exposures. The marker and accepted integration reflect simulated session readbacks. [Workbench guide](docs/user-guide/workbench.md).*

## Your photographs

Finish a completed integration in Picture Frame using reversible presentation controls, including star reduction, comparison and native-resolution JPEG export. If acquisition was interrupted, **Refine retained exposures** can create a separate integration from eligible saved originals without another capture. Isolated persistent detector defects can be corrected in detector coordinates before demosaicing when the data support it. Original FITS and scientific products remain available.

![Asterielle finishing a recovered Iris integration](docs/images/showcase/alpha6-iris-recovery.png)

*Genuine Asterielle screenshot from an offline recovery exercise using 23 First Light Iris exposures requested at 10 seconds each. The interruption was reproduced in a disposable profile; no new telescope exposure was made for this illustration. [Recovery and photographic provenance](docs/user-guide/workbench.md#recover-retained-exposures).*

![Andromeda Galaxy integrated and finished in Asterielle](docs/images/showcase/alpha4-andromeda.jpg)

*Recorded Sky replay of 72 genuine archived 20-second IR/CUT exposures, 24 minutes accepted. Integrated and finished in Asterielle. [More photographs and provenance](docs/gallery.md#photographs-finished-in-asterielle). This does not establish outdoor acquisition by Asterielle.*

## Explore before going outdoors

Holodeck provides simulated equipment and observing conditions for practicing workflows without a telescope. Its landscapes are generated environment artwork and its simulated exposures are synthetic. Recorded Sky separately replays archived telescope data.

![The five-target plan switching between trajectories and allocated sky](docs/images/cohesion-trajectory-views.gif)

*Holodeck plan with calculated target paths and proposed windows. [Still view](docs/images/cohesion-grouped.webp) · [Holodeck guide](docs/user-guide/holodeck.md).*

![Observe replaying archived Andromeda exposures](docs/images/showcase/develop-andromeda-replay.png)

*A development build replaying genuine archived Andromeda exposures through Recorded Sky. Asterielle integrates the recorded data without a telescope connection. See the [image provenance](docs/images/showcase/README.md#alpha5-imagery-review) for capture and processing context.*

[See the five cinematic environments and more application views](docs/gallery.md).

## Unpack. Launch. Observe.

Download the Linux x86-64 or Linux ARM64 archive for your machine, verify its checksum, extract it and run **launch**. The portable bundle supplies its runtime. Open the displayed address in a browser and follow the first-night guide to configure your observatory or enter Holodeck.

- [Downloads and published releases](https://github.com/lselinger/asterielle/releases)
- [Installation and your first night](docs/getting-started/first-night.md)
- [Private network access](docs/lan-access.md)
- [Upgrade and rollback](docs/open-skies.md#back-up-and-restore-the-planner-workspace)

The supported telescope path uses the owner-enabled onboard Alpaca service. Supervised field commissioning demonstrated optically verified Alt/Az acquisition, tracked imaging and stow on a Seestar S30 Pro with an earlier experimental build. Repeatable ordinary observing, independent EQ acquisition, supervised physical programmes and unattended operation remain unqualified. A previous driver did not supply the device timing required for verified project credit; check the driver installed at the telescope. Review the [Alpha.7 release notes](docs/reference/alpha-7-release.md), [equipment guide](docs/user-guide/equipment.md) and [outdoor preparation guide](docs/field-guides/prepare-observe.md).

## Learn and contribute

See the [qualification roadmap](docs/roadmap.md) and [contributor guide](CONTRIBUTING.md). Development includes work at different stages of qualification. Use the [published prereleases](https://github.com/lselinger/asterielle/releases) for release snapshots.

The [Knowledge Base](docs/index.md) is the authoritative collection of observer guides, photographic workflows and field preparation. It is available with the source documentation for offline reading. The [GitHub Wiki](https://github.com/lselinger/asterielle/wiki) is a controlled derivative of the versioned guides and may describe an earlier release.

Asterielle began under the working name OpenSeestar and is independent of the telescope manufacturer. Created and maintained by **Lonny Selinger**, with AI-assisted engineering and human-led decisions and review. Photographic processing follows the [Photographic Integrity Charter](docs/user-guide/workbench.md#photographic-integrity-charter). Asterielle is pronounced approximately “uh-STAIR-ee-ul.”

[Build from source](docs/portable-release-build.md) · [Project story](docs/our-story.md) · [Changelog](CHANGELOG.md) · [Support Asterielle](https://buymeacoffee.com/asterielle)

Asterielle is licensed under [GPL-3.0-or-later](LICENSE). Third-party software, catalogue data and reference imagery retain their own terms. See [notices and attribution](NOTICE.md) and the [branding policy](docs/branding.md).
