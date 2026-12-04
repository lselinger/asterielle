#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Lonny Selinger
set -euo pipefail

source_dir=$(realpath "$1")
build_dir=$(realpath -m "$2")
runtime=$(realpath "$3")
numpy_include=$(realpath "$4")
cmake=${CMAKE:-cmake}
python=${PYTHON_FOR_BUILD:-"$runtime/bin/python3.14"}
toolchain=()
if [[ -n ${TOOLCHAIN_FILE:-} ]]; then
  toolchain=("-DCMAKE_TOOLCHAIN_FILE=$(realpath "$TOOLCHAIN_FILE")")
fi

"$cmake" -S "$source_dir" -B "$build_dir" "${toolchain[@]}" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$build_dir/install" \
  -DCMAKE_SKIP_RPATH=ON -DBUILD_INFO_SKIP_TIMESTAMP=ON \
  -DCMAKE_C_FLAGS="-ffile-prefix-map=$source_dir=opencv" \
  -DCMAKE_CXX_FLAGS="-ffile-prefix-map=$source_dir=opencv -ffile-prefix-map=$build_dir=opencv-build" \
  -DCMAKE_C_FLAGS_RELEASE="-O2 -DNDEBUG" -DCMAKE_CXX_FLAGS_RELEASE="-O2 -DNDEBUG" \
  -DBUILD_LIST=core,imgproc,imgcodecs,calib3d,features2d,flann,python3 \
  -DBUILD_SHARED_LIBS=OFF -DBUILD_opencv_python3=ON \
  -DPYTHON3_EXECUTABLE="$python" \
  -DPYTHON3_INCLUDE_DIR="$runtime/include/python3.14" \
  -DPYTHON3_LIBRARY="$runtime/lib/libpython3.14.so" \
  -DPYTHON3_NUMPY_INCLUDE_DIRS="$numpy_include" \
  -DBUILD_TESTS=OFF -DBUILD_PERF_TESTS=OFF -DBUILD_EXAMPLES=OFF \
  -DBUILD_opencv_apps=OFF -DBUILD_JAVA=OFF \
  -DWITH_FFMPEG=OFF -DWITH_GSTREAMER=OFF -DWITH_V4L=OFF \
  -DWITH_IPP=OFF -DWITH_LAPACK=OFF -DWITH_OPENCL=OFF \
  -DWITH_OPENEXR=OFF -DWITH_TIFF=OFF -DWITH_WEBP=OFF \
  -DWITH_AVIF=OFF -DWITH_JASPER=OFF -DWITH_OPENJPEG=OFF \
  -DWITH_ITT=OFF -DWITH_PROTOBUF=OFF -DWITH_TBB=OFF \
  -DWITH_OBSENSOR=OFF -DWITH_KLEIDICV=OFF \
  -DBUILD_JPEG=ON -DBUILD_PNG=ON -DBUILD_ZLIB=ON \
  -DOPENCV_DOWNLOAD_PATH="$build_dir/empty-download-cache"
"$python" -IB - "$build_dir" <<'PY'
from pathlib import Path
import re
import sys

build = Path(sys.argv[1])
path = build / 'modules/core/version_string.inc'
data = path.read_text()
fields = r'Interpreter|Libraries|numpy|Python \(for build\)|Install to|C(?:\+\+)? (?:Compiler|flags \((?:Debug|Release)\))'
public = re.sub(rf'^(" +(?:{fields}):).*$',
                lambda match: match[1] + r'                  release build\n"', data, flags=re.M)
if public != data:
    path.write_text(public)

path = build / 'opencv_data_config.hpp'
data = path.read_text()
# The portable extension ships no OpenCV sample data or build-directory lookup.
public = re.sub(r'^#define OPENCV_INSTALL_PREFIX .*\n', '', data, flags=re.M)
public = re.sub(r'^#define OPENCV_BUILD_DIR .*$', '#define OPENCV_BUILD_DIR ""', public, flags=re.M)
public = re.sub(r'^#define OPENCV_DATA_BUILD_DIR_SEARCH_PATHS \\\n\s*"[^\n]*"$',
                '#define OPENCV_DATA_BUILD_DIR_SEARCH_PATHS ""', public, flags=re.M)
if public != data:
    path.write_text(public)
PY
"$cmake" --build "$build_dir" --target opencv_python3 --parallel "${JOBS:-2}"
