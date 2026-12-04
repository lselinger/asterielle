> Phase 1AK uses the existing reviewed cryptography runtime/closure for local X.509
> provisioning. The current project environment has version 46.0.5; no dependency installation
> was performed for this phase. End-user TLS setup is in [Network Access](lan-access.md),
> without manual OpenSSL commands. The Phase 1Q.1 artifact-acquisition notes below are historical;
> current closure records are `data/cryptography/bundle.json` and `requirements/cryptography.lock`.

# Reproducible project-local cryptography — Phase 1Q.1

**Not installed.** One local cryptography wheel now passes offline review. The cffi
and pycparser wheels, independently reviewed artifact provenance and complete hash
lock are still missing. No downloads or installations were performed in this phase.
Base-system cryptography is test-only, never copied or used as a runtime fallback.

## Current artifact and compatibility

The historical local inspection recorded:

- `cryptography-46.0.5-cp311-abi3-manylinux_2_34_x86_64.whl`, 4,456,482 bytes.
- SHA-256 `4c3341037c136030cb46e4b1e17b7418ea4cbd9dd207e4a6f3b2b24e0d4ac731`.
  Matches operator-reported digest; **not independently authenticated publisher provenance**.
- Python `>=3.8, !=3.9.0, !=3.9.1`; compatible tag on current CPython 3.14.4,
  Linux x86_64/glibc 2.43. Stable ABI cp311 permits later compatible CPython;
  it does not require a cp314-specific cryptography wheel. Actual older-Linux release
  testing is outstanding; manylinux_2_34 indicates a glibc 2.34 baseline.
- Apache-2.0 OR BSD-3-Clause. All three declared notices (`LICENSE`,
  `LICENSE.APACHE`, `LICENSE.BSD`) found beneath `.dist-info/licenses/`.
- Active requirement: `cffi>=2.0.0; python_full_version >= "3.9" and
  platform_python_implementation != "PyPy"` on this host.

Review selections in [cryptography-runtime.in](https://github.com/lselinger/asterielle/blob/65fecef5d8b667301265f6834025c0b1be93c3f6/requirements/cryptography-runtime.in):
cryptography 46.0.5, cffi 2.0.0, pycparser 2.23. These are **not an installation lock**.
pycparser is the expected cffi dependency; actual supplied wheel metadata must establish
that closure. cffi/pycparser licences/notices, tags, Python requirements and hashes
remain to be inspected from their artifacts. Any unexpected dependency fails closed,
requiring explicit pin/review changes rather than implicit installation.

## Offline validation and diagnostics

The historical wheel reviewer (`scripts/review_crypto_wheel.py`) checked the same bounded byte snapshot
for SHA-256, filename/pin/host tags, matching WHEEL tags, Python requirements, active
runtime requirements and declared notices. Modern PEP 639 `.dist-info/licenses/` and
legacy `.dist-info/` paths are supported; ambiguous dual locations are rejected.
Traversal, noncanonical paths, backslashes, duplicate archive members/declarations,
symlinks, encrypted/oversized archives, missing/empty/binary notices and invalid ZIPs
are rejected. Fixed validation reasons are shown without dumping metadata or code.
No wheel code is executed/imported or extracted to arbitrary paths.

```sh
.venv/bin/python -B scripts/review_crypto_wheel.py --wheelhouse .wheelhouse
```

The historical bundle reviewer (`scripts/review_crypto_bundle.py`) applied these checks independently
to all pinned distributions, verifies supplied SHA-256/source records, recursively
checks the full active dependency graph and rejects missing, incompatible, extra,
duplicate, URL-based or extras-based dependencies. No source builds or transitive
unpinned resolution. Export writes `requirements/cryptography.lock`,
`data/cryptography/bundle.json` and each package's notices under `data/licenses/`.
All outputs are reviewed together; existing files/symlink parents are never overwritten.
A failed write rolls back only newly created files. Trusted local output directories
are required; this is not protection against concurrent same-user filesystem races.

The earlier single-wheel exporter remains compatible for zero-dependency fixtures,
but correctly refuses this wheel's active dependency. Use the bundle workflow below.

## Exact acquisition and provenance procedure — separate approval required

These commands are **not executed** and do not grant download/install permission.
After acquisition authorization, obtain only these exact remaining distributions:

```sh
.venv/bin/python -I -m pip --isolated --disable-pip-version-check download \
  --index-url https://pypi.org/simple --only-binary=:all: --no-deps \
  --no-cache-dir --retries 0 --timeout 15 --dest .wheelhouse \
  'cffi==2.0.0' 'pycparser==2.23'
```

If binary wheels are unavailable, stop; do not build from source, substitute versions
or borrow distro libraries. For another target, acquire the complete exact selection
from `requirements/cryptography-runtime.in` on a compatible interpreter/platform.

After separate network approval, this explicit PyPI reference lookup produces candidate
records for the **three actual local filenames** and compares local SHA-256 with index
metadata. It does not execute wheel code or install anything. TLS/index agreement is
provenance evidence, not a cryptographic publisher signature or licence approval.
Review the URLs, hashes, licences and artifacts before authorizing export.

```sh
.venv/bin/python -B - <<'PY'
import hashlib, json, urllib.request
from pathlib import Path
pins={'cryptography':'46.0.5','cffi':'2.0.0','pycparser':'2.23'}
records=[]
for name,version in pins.items():
    wheels=list(Path('.wheelhouse').glob(f'{name}-{version}-*.whl'))
    if len(wheels)!=1:raise SystemExit('Exactly one target wheel required per pin')
    path=wheels[0]
    with urllib.request.urlopen(f'https://pypi.org/pypi/{name}/{version}/json',timeout=15) as response:
        release=json.load(response)
    matches=[item for item in release['urls'] if item['filename']==path.name and item['packagetype']=='bdist_wheel']
    if len(matches)!=1:raise SystemExit('Exact reference artifact missing/ambiguous')
    item=matches[0];digest=hashlib.sha256(path.read_bytes()).hexdigest()
    if digest!=item['digests']['sha256']:raise SystemExit('Reference hash mismatch')
    records.append({'wheel':path.name,'sha256':digest,'source_url':item['url']})
with Path('crypto-artifacts.review.json').open('x') as stream:
    json.dump(records,stream,indent=2);stream.write('\n')
PY
```

No upstream URL/digest for missing wheels is supplied or invented in this repository.
The candidate file contains public artifact metadata only, not credentials; preserve
reviewed provenance in the exported bundle, and do not commit disposable download logs.

## Review, lock and install — offline steps

First read-only review (no permission to install implied):

```sh
.venv/bin/python -B -m scripts.review_crypto_bundle \
  --wheelhouse .wheelhouse --records crypto-artifacts.review.json
```

After human approval of artifacts, active closure, licence notices and provenance:

```sh
.venv/bin/python -B -m scripts.review_crypto_bundle \
  --wheelhouse .wheelhouse --records crypto-artifacts.review.json --export-reviewed
git diff -- requirements/cryptography.lock data/cryptography data/licenses
```

Then, only after separate installation approval:

```sh
.venv/bin/python -I -m pip --isolated --disable-pip-version-check install \
  --no-index --only-binary=:all: --find-links .wheelhouse --require-hashes \
  --no-cache-dir -r requirements/cryptography.lock
.venv/bin/python -I -m pip --isolated check
.venv/bin/python -B scripts/review_crypto_wheel.py --check-environment
PYTHONPATH=tests .venv/bin/python -B -m unittest test_rsa_signer test_native_authentication test_authenticated_session test_native_transport -q
```

Never use system-site-packages, unverified --no-deps installation, global installs,
editable distro copying or amend astronomy.lock. End users should ultimately receive
a separately qualified portable runtime/bundle, not reproduce developer provisioning.

The operator readiness gate now supports full bundle manifests: rechecks artifact
hashes/active closure and exact lock plus installed package versions/origins inside the
project environment. This verifies provenance inputs and local versions, not every
installed byte or publisher identity. Missing crypto remains crypto_backend_unavailable;
missing/mismatched bundle remains reviewed_crypto_bundle_required. Legacy reviewed
zero-dependency manifests retain compatibility. The native authentication operator guide was part of the earlier development checkout.
