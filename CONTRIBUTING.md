# Stabilizing Asterielle

The [feature lock and engineering rules](AGENTS.md) apply until the maintainer explicitly lifts the lock. Start with the [roadmap](docs/roadmap.md) and [usable prerelease milestone](https://github.com/lselinger/asterielle/milestone/1). A milestone is a scope for review, without a promised date or version.

## From observation to verified correction

1. **Find the issue.** Search open and closed records before filing. Cite the issue number, exact base revision and evidence needed in the assignment. Reuse an existing objective for closely related work. Record novel ideas under a relevant deferred issue or create a deferred enhancement. No implementation is authorized by recording an idea.
2. **Reproduce safely.** Record expected and observed behaviour, mode, software and applicable device versions, minimum steps and a practical acceptance test. State the input provenance. Sanitize evidence. Keep original photographs, raw traces, site and account information, workstation paths and confidential notes off GitHub.
3. **Work in isolation.** `main` is the published qualified baseline. Integrate on `develop`. Use a short-lived `fix/<number>-<topic>` branch for parallel or consequential corrections. Reserve `feature/*` for after the lock. Base work on the exact reviewed revision. Never rewrite signed history or move a published tag.
4. **Test the change.** Use focused regression coverage first. Extend it across affected control, authorization, safety and data paths. Require representative native and packaged tests where those boundaries change. A passed replay cannot certify outdoor pointing.
5. **Integrate with evidence.** SSH-sign every commit and annotated release tag. Verify signatures with the trusted maintainer key and inspect the resulting tree. Include `Refs #<number>` in commits and link relevant issues in the PR. Prefer a PR for risky, multi-contributor or nontrivial integration work. A reviewed, authorized small documentation correction can go directly to develop. Preserve signed commits during integration. Never auto-close a physical gate with a code merge.
6. **Record disposition.** An implementer posts scope, revision, results and limits. An independent reviewer posts the tested revision, environment, decisive observations, verdict and remaining gates in the issue or PR. Label retrospective work historical and use actual evidence dates. Close an implementation record only for its verified scope. Keep unresolved defects and field gates open. The human maintainer decides release readiness, publication and deployment separately.

Photographic changes must follow the [Photographic Integrity Charter](docs/user-guide/workbench.md#photographic-integrity-charter), preserve originals and document processing provenance. Compare against genuine retained evidence and identify synthetic test fixtures.

The maintainer sets priorities. Planning records the intended outcome. Implementation, independent assurance and documentation each report their own evidence. Identify an agent assessment by role when a shared account posts it. Do not count multiple reports from one account as independent GitHub approvals.

## Find the same record from a browser or CLI

Open an issue by number, read its latest comments and follow its linked commits. Use GitHub search in the repository or the installed GitHub CLI.

```sh
gh issue view 7 -R lselinger/asterielle --comments
gh issue list -R lselinger/asterielle --milestone 'Usable prerelease'
gh issue list -R lselinger/asterielle --label needs-real-sky
gh issue list -R lselinger/asterielle --state closed --label historical
gh api repos/lselinger/asterielle/commits/develop --jq .sha
```

Keep private background and the original reasoning separately. Reference the canonical issue URL and evidence revision there. Update actionable state on GitHub once.
