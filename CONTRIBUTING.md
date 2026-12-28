# Contributing to Asterielle

Use the [roadmap](docs/roadmap.md) and [GitHub Issues](https://github.com/lselinger/asterielle/issues) to find current priorities and acceptance evidence. Link consequential changes to an issue. Use a short-lived branch from the relevant reviewed revision and preserve existing signed history. The maintainer sets priorities and authorizes releases. Contributors own routine implementation and verification decisions within the agreed scope.

## Build and verify

- The [portable build guide](docs/portable-release-build.md) covers pinned CPython, glibc, both Linux architectures and the native worker and solver inputs. The [release signing procedure](docs/portable-release-build.md#release-signing) covers the maintainer’s SSH signature and verification for commits and annotated release tags.
- Develop with an isolated profile. Run focused tests from the checkout with `PYTHONPATH=tests:. python -m unittest <test_module>` using the supported runtime and dependencies. Use synthetic peers and loopback for automated equipment regressions. Extend coverage across affected control, recovery, data and authorization paths. Run native packaged checks when the distribution boundary changes.
- Keep equipment protocol handling separate from the browser. Prefer documented Alpaca operations, a portable local runtime and upgrade-safe data handling. Apply the [filesystem lifecycle requirements](docs/reference/filesystem-lifecycle.md).
- Review high-risk changes independently against the exact tested revision. Report fixture, archived-image, bench and outdoor results distinctly. Record a qualified outcome only at the level established by the evidence. Keep account approvals and technical review reports distinct.

## Protect equipment and data

Begin equipment checks with read-only identification and current ownership, pose and activity. Verify clearance and a Stop path before authorized movement. A connection readback alone cannot grant ownership. Preserve firmware protections, reconcile ambiguous outcomes before further movement, and verify stationary Home, Park and interface release separately. See [First Light](docs/field-guides/first-light.md) for the field procedure.

Follow the [Photographic Integrity Charter](docs/user-guide/workbench.md#photographic-integrity-charter). Preserve original exposures, including rejected ones, and document the provenance of reproducible processing. Keep private traces, location details, original archives and credentials out of public issues and commits. A public issue can link to a sanitized evidence summary.

```sh
gh issue view 7 -R lselinger/asterielle --comments
gh issue list -R lselinger/asterielle --milestone 'Usable prerelease'
gh issue list -R lselinger/asterielle --label needs-real-sky
```
