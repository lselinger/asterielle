# Building the portable Alpha

The release packages include the application’s Python and web sources. The release tag also provides the packaging scripts and metadata. This page is for distributors and contributors. Telescope owners can start with [Quick Start](quick-start.md).

The selected CPython archive and wheel digests are recorded under `packaging/` and `data/installation/`. The still-image OpenCV build uses the source in `packaging/public-opencv.json`. Build from that source with `scripts/build-alpha-opencv.sh`. Pass the source directory, a new build directory, the extracted target CPython runtime with its headers, and the NumPy `_core/include` directory from the target wheel. The OpenCV extension is under `lib/python3` in the build directory.

The portable SMART worker embeds QuickJS. Obtain the MIT-licensed archive listed in `packaging/smart-runtime.json` and place it unchanged in the reviewed runtime input directory. The builder verifies its SHA-256 and compiles `scripts/smart-runtime.c` alongside the QuickJS core. Use the target toolchain described below for both OpenCV and SMART. Set `--smart-cc` to its C compiler and use `--runner` for the target binary probe when cross-building. The build records the binary hash, linked libraries and source identity and ships the QuickJS and Unicode data notices. Keep those notices with redistributed binaries.

The supported Linux baseline is glibc 2.34. The OpenCV binaries use Bootlin’s GCC 10.3 glibc toolchains `x86-64--glibc--stable-2021.11-5` and `aarch64--glibc--stable-2021.11-1`. The toolchain archive links and integrity files are on the official [x86-64](https://toolchains.bootlin.com/releases_x86-64.html) and [ARM64](https://toolchains.bootlin.com/releases_aarch64.html) lists. Set `TOOLCHAIN_FILE` to the unpacked SDK’s `share/buildroot/toolchainfile.cmake`. A cross-build also sets `PYTHON_FOR_BUILD` to a runnable CPython 3.14 for the build machine. The target headers and libraries still come from the selected target runtime.

Use `scripts/build_portable.py --help` for the archive builder. Pass the tag, Alpha version, architecture, reviewed runtime and wheel directories, and the built module and OpenCV source archive via `--opencv` and `--opencv-source`. The builder checks the platform, approved hashes and dependencies before it creates the archive. Use a target build machine or provide the matching emulator using `--runner`. If you modify the OpenCV build, update the corresponding digest in your release tree. Keep the application’s LICENSE and NOTICE, and offer the corresponding source with the archives you distribute.

## Filesystem lifecycle checks

Apply the [filesystem lifecycle requirements](reference/filesystem-lifecycle.md) to new writers and the extracted release.

The installed worker runs the same SMART JavaScript as Night Choreographer. It loads no OS or network modules and uses no browser, Node.js or host JavaScriptCore. Portable preflight verifies the worker hash and runs a small probe. A source checkout without a built worker can review and execute fixed programmes. For development with automatic reassessment, use a portable build or place a locally built worker at `runtime/bin/asterielle-smart`.
