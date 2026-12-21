# Engineering roadmap and qualification

**Stabilization under feature lock** · 21 December 2026

The [published Alpha.4 snapshot](https://github.com/lselinger/asterielle/releases/tag/v0.1.0-alpha.4) is the release baseline. Development builds include additional work and are unqualified for release. Follow the [development rules](../AGENTS.md) and [contribution guide](../CONTRIBUTING.md). Use the linked issues for current status.

| Area | Established evidence | Next decision |
|---|---|---|
| Portable observatory | [Linux builds](https://github.com/lselinger/asterielle/issues/34) on x86-64 and ARM64, local browser interface, configurable network access, settings and upgrade preservation | Verify the exact [packaged candidate](https://github.com/lselinger/asterielle/issues/26) and offline dependencies. |
| Pointing | Indoor S30 Pro camera, motion and stow controls. Outdoor pointing frames showed large optical misses despite reported arrival. Development adds guarded optical recovery and fresh field checks. | **Physical acquisition on HOLD.** Resolve [Sync eligibility](https://github.com/lselinger/asterielle/issues/8) and [offline solver provisioning](https://github.com/lselinger/asterielle/issues/9), then [repeat optical recovery tests](https://github.com/lselinger/asterielle/issues/10). |
| Field operation | [Replayed Iris frames](https://github.com/lselinger/asterielle/issues/11) verified the small-correction logic against a simulated mount. Home, Park and control release have separate evidence. | Require [independent outdoor setups](https://github.com/lselinger/asterielle/issues/15), [stellar focus and tracking](https://github.com/lselinger/asterielle/issues/16) and correct recovery before advancing. [EQ](https://github.com/lselinger/asterielle/issues/19) remains unqualified. |
| Observing intelligence | Explore, [framing and projects](user-guide/projects.md), Clear Horizon and weather feed [WISH](reference/wish.md), Night Choreographer and SMART. [MAGIC](reference/magic.md) ran coordinated Holodeck programmes with Pocket controls. | [Outdoor mapping](https://github.com/lselinger/asterielle/issues/21) and [supervised physical execution](https://github.com/lselinger/asterielle/issues/18) require their own evidence. A forecast cannot establish equipment safety. Unattended outdoor execution is unqualified. |
| Photographic evidence | Recorded Sky processes archived photons. Original exposures, scientific integrations, support maps and photographic derivatives are distinct. | [Physical project credit](https://github.com/lselinger/asterielle/issues/17) stays zero without verified timing and attribution. Scheduled time and replay supply no physical credit. |
| Presentation | Alpha.4 includes independent Picture Frames and reversible Photon Finish. Development adds exposure diagnostics, CPU improvements, adaptive finishing and optional LP colour interpretations. | [Independent photographic review](https://github.com/lselinger/asterielle/issues/24) is pending. Artistic palettes supply no independent sulphur measurement. A [matched native comparison](https://github.com/lselinger/asterielle/issues/25) still needs verified inputs. |

## Stabilization sequence

Start with [repeatable target acquisition](https://github.com/lselinger/asterielle/issues/7). Qualify ordinary imaging before programme transitions. Resolve [field feedback](https://github.com/lselinger/asterielle/issues/20), then demonstrate a [complete observer workflow](https://github.com/lselinger/asterielle/issues/28) and confirm release guidance against the actual builds. The maintainer decides whether the evidence supports a usable prerelease. Only an explicit maintainer decision ends the feature lock.

## Working views

[Stabilization](https://github.com/lselinger/asterielle/issues?q=is%3Aissue+is%3Aopen+milestone%3A%22Usable+prerelease%22) · [Blockers](https://github.com/lselinger/asterielle/issues?q=is%3Aissue+is%3Aopen+label%3Ablocker) · [Needs real sky](https://github.com/lselinger/asterielle/issues?q=is%3Aissue+is%3Aopen+label%3Aneeds-real-sky) · [Deferred proposals](https://github.com/lselinger/asterielle/issues?q=is%3Aissue+is%3Aopen+label%3Adeferred) · [Completed engineering history](https://github.com/lselinger/asterielle/issues?q=is%3Aissue+is%3Aclosed+label%3Ahistorical)
