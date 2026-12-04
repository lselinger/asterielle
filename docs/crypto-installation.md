# Cryptography in portable installations

The portable archive includes its cryptography dependencies. Run `./launch --check`
from the extracted folder to check the bundle and profile before startup. If the
bundle fails integrity checks, compare the archive against the release checksums
and extract a fresh copy. For HTTPS setup, see [Network Access](lan-access.md).

## Build inputs and verification

The [portable release builder](portable-release-build.md) uses reviewed wheel
inventories for [x86-64](https://github.com/lselinger/asterielle/blob/v0.1.0-alpha.1/data/installation/wheels-x86_64.json) and
[arm64](https://github.com/lselinger/asterielle/blob/v0.1.0-alpha.1/data/installation/wheels-aarch64.json). The inventories pin platform
artifacts for `cryptography`, `cffi` and `pycparser`. The builder validates wheel
hashes before installation and records file hashes for the packaged cryptography
modules in `portable-release.json`. The portable launcher checks the packaged
runtime against that manifest. Bundled third-party notices are kept with the
distribution as described in [NOTICE.md](../NOTICE.md).

For source development, [cryptography-runtime.in](https://github.com/lselinger/asterielle/blob/v0.1.0-alpha.1/requirements/cryptography-runtime.in)
lists the expected dependency versions. The older
[cryptography.lock](https://github.com/lselinger/asterielle/blob/v0.1.0-alpha.1/requirements/cryptography.lock) records hashes for a
reviewed development environment. Use the architecture-specific wheel inventory
for release builds. The released app does not download or install dependencies
automatically.
