# Clean Slate preparation checkpoint

The historical Human acceptance plan contained **45 offline cases**
in seven practical sessions (about **170 minutes**), plus **three optional supervised
hardware cases** (20–30 minutes). Each has explicit starting state, labelled controls,
test values, expected visible/saved effects, verification, recovery and a result line.
Functional failure, usability, design decisions and missing capabilities are separate.
This is a baseline review, not a redesign or a claim of Human acceptance.

## Isolated launch

```sh
cd ~/Projects/openseestar
./scripts/acceptance.sh
```

Default URL: **http://127.0.0.1:8876/**, in the isolated Chrome/Chromium window the
launcher opens. This is intentionally a separate local-only HTTP instance, with no
access code and no certificate creation/import. The normal HTTPS backend is unchanged.
Each launch creates a new ignored `.acceptance-profiles/<run-id>` with separate
backend data, Chromium storage, downloads and fixture directories. It prints the
exact `./scripts/acceptance.sh --resume /absolute/profile/path` command. No profile
is reset, overwritten or automatically deleted. Resume retains its original port.
The existing project environment/installed browser are reused; no package installation.

`--developer` creates another empty profile on port **8877**, exposing the existing
developer model bench/reset UI. It does not mutate a normal acceptance profile.
`--port 18876` can select another port for a new run if the default is occupied.
`--no-browser` exists for independently isolated browser use; never use the ordinary
browser profile as a shortcut. `--resume PATH --fixtures` creates/checks small labelled
synthetic FITS and invalid-import fixtures without running another server. It never
seeds capture/session history or imports frames automatically.

## Containment and implementation scope

The launcher reuses the actual handlers, Settings, TelescopeService fixtures,
catalogue, acquisition simulation and scientific pipeline. Production startup is
unchanged. Its telescope-service subclass allows local inventory editing, simulated
discovery and simulated connect/disconnect only; every other action fails before
network/ownership/motion workers. External weather and certificate provisioning
are blocked too. Loopback and private browser storage avoid competing hardware
sessions. Symlink/marker validation and a per-profile process lock prevent accidentally
resuming normal storage or starting two backends for one test profile. Browser
downloads default to the test profile and prompt rather than silently mixing with
the Human's existing downloads. Existing browser preferences on resume are preserved.

No application control, theme, hardware path or scientific algorithm was redesigned.
The only generated images are explicitly synthetic Gaussian/CFA **test inputs**;
they are not artwork, measured S30 Pro samples, sky observations or real calibration
masters. The 13 input files total under 1 MiB; a fixed-checksum hash manifest supports
integrity checks. A two-light 192×160 colour integration checks fixture usability.

## Source audit and dry-run findings

The plan's audit table and control ledger explicitly distinguish working offline
software, hardware-dependent functions, simulation, partial workflows and placeholders.
Important usability limits remain visible for Human judgment:

- Three simulator concepts are separate: generic dashboard scenarios, Telescope
  Setup protocol fixtures and the developer model/artwork bench.
- Experience level changes navigation visibility; Diagnostics is an Expert path.
- Settings sites are backend data; Planner sites/plans/themes use browser storage.
- The quick capture workflow is not the durable session engine; quick gradients are
  unsuitable star-registration inputs. Durable fixtures contain actual synthetic stars.
- Raw FITS import and the derived-stack display picker are different workflows.
- Onboarding masks detailed search rejection with generic “Search could not start”
  text. In this harness it means intentional offline containment, not a telescope fault.
- Telescope Setup still has a model-art placeholder; the console/developer bench
  uses the canonical existing model illustrations.
- Network/certificate operations, real health/ownership and live captures require
  separate operational conditions. Arm opening, GoTo/tracking and hardware sequences
  remain unqualified. The prior physical Park/dual-camera evidence is not discarded.
- No consumer one-click corrupt-Planner repair wizard exists; the original is
  retained/read-only and can be downloaded. Existing Settings site deletion is absent.

Actual limited Chrome dry run confirmed fresh welcome with zero browser storage,
no sites/devices, invalid latitude rejection, explicit offline completion with fictional
site, Settings visibility/persistence, Expert level save, Planner plan creation,
theme selection, 320px reflow, and backend **and browser** restart preserving both
stores. A second new profile was empty and discovery was refused. No remote/device
requests were made. Test-only restart removes the disposable CDP debug-port file;
the launcher never deletes browser/user data. The browser initially exposed two
test-harness assumption errors (a stale CDP port file and expecting a telescope
service to exist after opening Planner); the tests were corrected to match reality.

## Focused validation

```sh
PYTHONPATH=tests .venv/bin/python -B -m unittest test_acceptance -v
PYTHONPATH=tests .venv/bin/python -B -m unittest acceptance_browser -v
sh -n scripts/acceptance.sh
./scripts/acceptance.sh --help
```

**6 focused unit/API/fixture tests passed** (about **0.4 s**); **2 limited Chrome
dry-run cases passed** (about **3.3 s**, disposable loopback only). Syntax/CLI and
documentation ID/coverage checks were also performed. The actual shell launcher
was smoke-tested on separate test port 18876: fresh Settings and empty telescope
inventory returned successfully, then that test process was stopped (a few seconds;
its ignored profile retained). No normal backend was restarted. No full regression/browser
suite, real FITS dataset integration or exhaustive automated acceptance run: the
changes are isolated new tooling and docs, and the Human must judge the full UI.

Existing normal configuration, browser profiles, certificates, private access codes,
captures, historical hardware evidence and live backend were untouched. The operator's
AGENTS.md testing-policy edit and five pre-existing untracked evidence artifacts are
outside this checkpoint. No push, history rewrite or destructive Git operation.

## Clean Slate installation and management

Keep versioned release directories under the user installation prefix, an optional systemd user unit under the XDG configuration directory, and an executable in the user’s PATH. The application keeps its configuration, state, logs and data in the existing XDG storage model. The per-profile storage manifest can retain external image locations.

The management command uses a Linux Unix socket tied to the configuration directory. The backend accepts requests from its own OS user and never writes the access code to its operational log. The management stop path closes admission to incoming browser requests before checking cached acquisition and telescope ownership. With an active or uncertain state, it asks the user to resolve that state from the application. The command does not control a telescope.

Standalone start runs in the current terminal. Stop can be requested in another terminal. Restart is supported for the configured systemd user service, which retains the configured launch arguments. Managed production migration retains the previous release and settings as rollback.
