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

Build a pointing-enabled development archive with `--pointing-indexes /absolute/path/to/indexes` in addition to the usual portable build arguments. Put the pinned Astrometry.net 4108–4110 Tycho-2 FITS indexes in that input directory. Add the matching native wheel to the wheel directory and its corresponding source archive to the runtime input directory. Use the exact artifact names, sizes and SHA-256 digests in [the pointing support manifest](../data/installation/pointing-support.json). The source and wheel are available from [PyPI](https://pypi.org/project/astrometry-net-engine/1.0.0/#files). Obtain the three data files directly from the [index publisher](https://data.astrometry.net/4100/).

The builder verifies the corresponding source, three indexes and the wheel for the selected architecture. It stages the engine, its wheel notices and corresponding source, and the three indexes. No network or system install is required to build from reviewed local inputs or to use the resulting archive. On the target architecture, run `./launch --check-pointing` with the intended profile to verify the index contents and engine startup. A regular bundle without the extra inputs still supports near-target catalogue verification.

The engine is GPL-3.0-only. Its wheel carries the component notices under its distribution metadata, and the archive carries matching corresponding source under `data/licenses/portable-pointing/`. Astrometry.net applies [separate terms to the index files](https://astrometry.net/doc/readme.html#license). The build recipe accepts operator-supplied copies for local use. Confirm the terms for the exact 4100-series artifacts before any redistribution.
