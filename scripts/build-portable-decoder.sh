#!/bin/sh
# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
# Build the private Linux decoder from the exact reviewed release archive.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "Usage: $0 ffmpeg-8.0.1.tar.xz new-build-directory [zlib-1.3.1.tar.gz]" >&2; exit 2
fi
src=$(realpath -- "$1")
build=$(realpath -m -- "$2")
expected=05ee0b03119b45c0bdb4df654b96802e909e0a752f72e4fe3794f487229e5a41
actual=$(sha256sum "$src")
[ "${actual%% *}" = "$expected" ] || { echo 'FFmpeg source SHA-256 mismatch' >&2; exit 1; }
umask 077
mkdir -- "$build"
tar -xJf "$src" -C "$build"
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=1763606371
jobs=${OSS_BUILD_JOBS:-4}
cppflags=''
ldflags='-static'
if [ "$#" -eq 3 ]; then
    zlib=$(realpath -- "$3")
    zlib_hash=$(sha256sum "$zlib")
    [ "${zlib_hash%% *}" = 9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23 ] || {
        echo 'zlib source SHA-256 mismatch' >&2; exit 1;
    }
    tar -xzf "$zlib" -C "$build"
    (
        cd "$build/zlib-1.3.1"
        CC="${OSS_CROSS_PREFIX:-}gcc" AR="${OSS_CROSS_PREFIX:-}ar" \
            RANLIB="${OSS_CROSS_PREFIX:-}ranlib" LDFLAGS=-static ./configure --static
        if grep -q 'falling back to vsprintf' configure.log; then
            echo 'zlib could not link a bounded formatting probe. Check the target sysroot.' >&2
            exit 1
        fi
        make -j "$jobs" libz.a
    )
    cppflags='-I../zlib-1.3.1'
    ldflags='-static -L../zlib-1.3.1'
fi
set --
case ${OSS_CROSS_PREFIX:-} in
    '') ;;
    aarch64-linux-gnu-)
        set -- --enable-cross-compile --target-os=linux --arch=aarch64 --cross-prefix=aarch64-linux-gnu-
        ;;
    *) echo 'Unsupported portable decoder cross-compiler prefix' >&2; exit 1 ;;
esac
cd "$build/ffmpeg-8.0.1"
./configure "$@" --disable-autodetect --disable-everything --disable-doc --disable-ffplay \
    --disable-ffprobe --disable-avdevice --disable-swresample \
    --disable-x86asm --disable-debug --enable-small --enable-zlib \
    --extra-cflags="$cppflags" --extra-ldflags="$ldflags" \
    --enable-protocol=file,pipe,tcp,rtp,udp --enable-demuxer=rtsp,h264,hevc \
    --enable-parser=h264,hevc --enable-decoder=h264,hevc --enable-encoder=png \
    --enable-muxer=image2pipe --enable-filter=select,scale,format,trim,atrim,null,anull
make -j "$jobs" ffmpeg
"${OSS_CROSS_PREFIX:-}strip" ffmpeg
