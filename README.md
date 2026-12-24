# Asterielle — Beyond Light & Sky

![Asterielle — Beyond Light & Sky](web/branding/banner.webp)

Asterielle is a local, open-source observatory for Seestar smart telescopes. Explore the sky, compose a photograph, plan an observing session and follow it from a computer or phone. It runs on Linux and opens in your browser.

[Get started](docs/getting-started/first-night.md) · [Knowledge Base](docs/index.md) · [Asterielle in Pictures](docs/gallery.md) · [Downloads](https://github.com/lselinger/asterielle/releases) · [Alpha.5 notes](https://github.com/lselinger/asterielle/blob/bb50bafd57edeae7ac7e9c573ebc300a82df295b/docs/reference/alpha-5-release.md)

> Asterielle is in active alpha development. The latest public prerelease is [v0.1.0-alpha.5 — Photographic Intelligence](https://github.com/lselinger/asterielle/releases/tag/v0.1.0-alpha.5). This build is experimental. Physical pointing remains on hold, supervised field qualification remains open, and unattended outdoor operation remains unqualified. See the [approved Alpha.5 notes](https://github.com/lselinger/asterielle/blob/bb50bafd57edeae7ac7e9c573ebc300a82df295b/docs/reference/alpha-5-release.md).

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

## Discover, observe and follow along

Explore Sky searches **133,447 actionable astronomical identities** offline by common name, designation and alias. **145 targets** have credited reference photographs. Inspect a target, explore its surrounding sky or add it to a plan.

![Explore Sky with photographic results and a target inspector](docs/images/convergence-explore-sky.webp)

*Reference photographs retain their credits. [Explore Sky guide](docs/user-guide/explore.md) · [Image provenance](docs/images/README.md).*

In Workbench, arrange instruments around your observing session. Tonight's Plan places verified session progress alongside the schedule and calculated trajectories. Pocket provides a phone-sized view of the shared session after private network access is configured.

![Tonight’s Plan during a simulated Iris observation](docs/images/cohesion-plan-active.webp)

*Holodeck acquisition with synthetic exposures. The marker and accepted integration reflect simulated session readbacks. [Workbench guide](docs/user-guide/workbench.md).*

## Your photographs

Finish a completed integration in Picture Frame using reversible presentation controls, including star reduction, comparison and native-resolution JPEG export. Originals and linear scientific products remain available.

![Andromeda Galaxy integrated and finished in Asterielle](docs/images/showcase/alpha4-andromeda.jpg)

*Recorded Sky replay of 72 genuine archived 20-second IR/CUT exposures, 24 minutes accepted. Integrated and finished in Asterielle. [More photographs and provenance](docs/gallery.md#photographs-finished-in-asterielle). This does not establish outdoor acquisition by Asterielle.*

## Explore before going outdoors

Holodeck provides simulated equipment and observing conditions for practicing workflows without a telescope. Its landscapes are generated environment artwork and its simulated exposures are synthetic. Recorded Sky separately replays archived telescope data.

![The five-target plan switching between trajectories and allocated sky](docs/images/cohesion-trajectory-views.gif)

*Holodeck plan with calculated target paths and proposed windows. [Still view](docs/images/cohesion-grouped.webp) · [Holodeck guide](docs/user-guide/holodeck.md).*

![Observe replaying archived Andromeda exposures](docs/images/showcase/develop-andromeda-replay.png)

*An Alpha.5 development build replaying genuine archived Andromeda exposures through Recorded Sky. Asterielle integrates the recorded data without a telescope connection. See the [image provenance](docs/images/showcase/README.md#alpha5-imagery-review) for capture and processing context.*

[See the five cinematic environments and more application views](docs/gallery.md).

## Unpack. Launch. Observe.

Download the Linux x86-64 or Linux ARM64 archive for your machine, verify its checksum, extract it and run **launch**. The portable bundle supplies its runtime. Open the displayed address in a browser and follow the first-night guide to configure your observatory or enter Holodeck.

- [Downloads and published releases](https://github.com/lselinger/asterielle/releases)
- [Installation and your first night](docs/getting-started/first-night.md)
- [Private network access](docs/lan-access.md)
- [Upgrade and rollback](docs/open-skies.md#back-up-and-restore-the-planner-workspace)

The supported telescope path uses the owner-enabled onboard Alpaca service. Alpha.1.2.2 indoor qualification covered the Seestar S30 Pro in Alt/Az on Linux x86-64 and Raspberry Pi ARM64. Repeatable outdoor acquisition, physical continuation, verified physical project attribution and independent EQ target imaging remain unqualified. Driver 1.3.4 did not supply the measured timing needed for verified physical credit. Nominal integration can inform explicitly reviewed manual plans. Automatic continuation that depends on verified credit remains restricted. Follow the [equipment limits](docs/alpha-1.2.2.md) and [outdoor preparation guide](docs/field-guides/prepare-observe.md).

## Learn and contribute

**Development is under feature lock.** See the [qualification roadmap](https://github.com/lselinger/asterielle/blob/develop/docs/roadmap.md) and [engineering workflow](https://github.com/lselinger/asterielle/blob/develop/CONTRIBUTING.md). The development branch includes unqualified work. Use the [published prereleases](https://github.com/lselinger/asterielle/releases) for release snapshots.

The [Knowledge Base](docs/index.md) is the authoritative collection of observer guides, photographic workflows and field preparation. It is available with the source documentation for offline reading. The [GitHub Wiki](https://github.com/lselinger/asterielle/wiki) is a controlled derivative of the versioned guides and may describe an earlier release.

Asterielle began under the working name OpenSeestar and is independent of the telescope manufacturer. Created and maintained by **Lonny Selinger**. Asterielle is pronounced approximately “uh-STAIR-ee-ul.”

[Build from source](docs/portable-release-build.md) · [Project story](docs/our-story.md) · [Changelog](CHANGELOG.md) · [Support Asterielle](https://buymeacoffee.com/asterielle)

Asterielle is licensed under [GPL-3.0-or-later](LICENSE). Third-party software, catalogue data and reference imagery retain their own terms. See [notices and attribution](NOTICE.md) and the [branding policy](docs/branding.md).
