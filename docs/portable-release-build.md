# Building the portable Alpha

The release packages include the application’s Python and web sources. The release tag also provides the packaging scripts and metadata. This page is for distributors and contributors. Telescope owners can start with [Quick Start](quick-start.md).

The selected CPython archive and wheel digests are recorded under `packaging/` and `data/installation/`. The still-image OpenCV build uses the source in `packaging/public-opencv.json`. Build from that source with `scripts/build-alpha-opencv.sh`. Pass the source directory, a new build directory, the extracted target CPython runtime with its headers, and the NumPy `_core/include` directory from the target wheel. The OpenCV extension is under `lib/python3` in the build directory.

The portable SMART worker embeds QuickJS. Obtain the MIT-licensed archive listed in `packaging/smart-runtime.json` and place it unchanged in the reviewed runtime input directory. The builder verifies its SHA-256 and compiles `scripts/smart-runtime.c` alongside the QuickJS core. Use the target toolchain described below for both OpenCV and SMART. Set `--smart-cc` to its C compiler and use `--runner` for the target binary probe when cross-building. The build records the binary hash, linked libraries and source identity and ships the QuickJS and Unicode data notices. Keep those notices with redistributed binaries.

The supported Linux baseline is glibc 2.34. The OpenCV binaries use Bootlin’s GCC 10.3 glibc toolchains `x86-64--glibc--stable-2021.11-5` and `aarch64--glibc--stable-2021.11-1`. The toolchain archive links and integrity files are on the official [x86-64](https://toolchains.bootlin.com/releases_x86-64.html) and [ARM64](https://toolchains.bootlin.com/releases_aarch64.html) lists. Set `TOOLCHAIN_FILE` to the unpacked SDK’s `share/buildroot/toolchainfile.cmake`. A cross-build also sets `PYTHON_FOR_BUILD` to a runnable CPython 3.14 for the build machine. The target headers and libraries still come from the selected target runtime.

Use `scripts/build_portable.py --help` for the archive builder. Pass the tag, Alpha version, architecture, reviewed runtime and wheel directories, and the built module and OpenCV source archive via `--opencv` and `--opencv-source`. The builder checks the platform, approved hashes and dependencies before it creates the archive. Use a target build machine or provide the matching emulator using `--runner`. If you modify the OpenCV build, update the corresponding digest in your release tree. Keep the application’s LICENSE and NOTICE, and offer the corresponding source with the archives you distribute.

## Filesystem lifecycle checks

Apply the [filesystem lifecycle requirements](reference/filesystem-lifecycle.md) to new writers and the extracted release.

The installed worker runs the same SMART JavaScript as Night Choreographer. It loads no OS or network modules and uses no browser, Node.js or host JavaScriptCore. Portable preflight verifies the worker hash and runs a small probe. A source checkout without a built worker can review and execute fixed programmes. For development with automatic reassessment, use a portable build or place a locally built worker at `runtime/bin/asterielle-smart`.


## Offline pointing support

For a redistributable archive with the offline engine, add `--pointing-engine` to the usual portable build arguments. Place the matching native wheel in the wheel directory and its corresponding source in the runtime input directory. Use the filenames, sizes and SHA-256 digests in the [pointing support manifest](../data/installation/pointing-support.json). Both engine artifacts are available from [PyPI](https://pypi.org/project/astrometry-net-engine/1.0.0/#files).

The build stages the GPL-3.0-only engine and wheel notices and includes matching source under `data/licenses/portable-pointing/`. The three Tycho-2 FITS indexes come under [separate terms](https://astrometry.net/doc/readme.html#license). Public builds refuse `--pointing-indexes`. Observers obtain the data directly from the [index publisher](https://data.astrometry.net/4100/). See [observer setup](offline-pointing.md) for the index directory and readiness check. Before publication, inspect both native archives for the engine notices and matching source and confirm that the index FITS are absent.

For private local qualification, `--pointing-indexes /absolute/path/to/indexes` stages the exact three verified files in addition to the engine and source. Keep those local archives private unless applicable rights for the data have been established. The package still supports near-target catalogue verification when the offline inputs are absent. Both build modes use local inputs and require no network during the build.

## Release signing

Sign Asterielle commits and annotated release tags with the maintainer's dedicated SSH signing identity. Configure the repository with Git's SSH signature format and the pinned public signing key. Use an allowed-signers file that binds the public key to the maintainer identity and Git namespace. Keep signing material outside the tree and release archives. Verify the key offered by the active SSH agent with `ssh-add -l` and use the reviewed signing identity for each separate checkout.

Create commits with `git commit -S` and check them with `git verify-commit <revision>`. Assemble archives from the final signed revision. Create the release tag with `git tag -s <tag> <approved-revision> -F <message-file>`. Use `git verify-tag <tag>` and `git rev-parse '<tag>^{commit}'` before publication. Verify the published branch, tag object and peeled revision again after publication.

## Required native connection check

Keep each candidate in a new private directory. Use the reviewed commit’s checkout, Python 3.12 or newer and Bubblewrap with unprivileged namespaces. A native public build checks the finished archive before writing its checksum. A cross-build leaves this check pending. For each pending architecture, copy the exact archive and the same qualification script to a native host and run the first command below. Bring its JSON receipt back alongside the unchanged archive. Run the second command once on the combined set.

```sh
python3 scripts/qualify_portable.py run "$PACKAGES" "$FULL_COMMIT" "$VERSION"
python3 scripts/qualify_portable.py pair "$PACKAGES" "$FULL_COMMIT" "$VERSION"
```

The check extracts the archive into temporary storage and launches the shipping server in a loopback-only namespace with a disposable profile. An independent HTTP peer must receive and verify the connection forms in order. It interrupts tracking readbacks, restores them and drops one release reply. The server must distinguish health from connection state, recover by reading, verify release without repeating the setter, and open and close the camera independently.

A release needs a successful pair check. It prints the two qualified archive digests only after matching both receipts to the commit, version, check script and file bytes. Retain native logs and verify signed provenance and source correspondence separately. The receipts are test records. Release signatures remain a separate step. A simulator run, replay, cross-build or successful preflight alone leaves production dispatch unverified.
