#!/usr/bin/env bash
set -euo pipefail

output="$(mkdir -p "${1:?Usage: bash scripts/build-ffmpeg.sh OUTPUT_DIRECTORY}" && cd "$1" && pwd)"
recipe="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

version=9.1
archive="ffmpeg-$version.tar.xz"
sha256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
cd "$work"
curl --fail --location --retry 3 --output "$archive" "https://ffmpeg.org/releases/$archive"
printf '%s  %s\n' "$sha256" "$archive" | sha256sum --check
tar -xf "$archive"

dav1d_version=1.5.3
dav1d_archive="dav1d-$dav1d_version.tar.xz"
dav1d_sha256=732010aa5ef461fa93355ed2c6c5fedb48ddc4b74e697eaabe8907eaeb943011
curl --fail --location --retry 3 --output "$dav1d_archive" "https://download.videolan.org/pub/videolan/dav1d/$dav1d_version/$dav1d_archive"
printf '%s  %s\n' "$dav1d_sha256" "$dav1d_archive" | sha256sum --check
tar -xf "$dav1d_archive"
meson setup "$work/dav1d-build" "$work/dav1d-$dav1d_version" \
    --cross-file="$work/dav1d-$dav1d_version/package/crossfiles/x86_64-w64-mingw32.meson" \
    --prefix="$work/dependencies" --libdir=lib --buildtype=release \
    --default-library=static -Denable_tools=false -Denable_tests=false
meson compile -C "$work/dav1d-build"
meson install -C "$work/dav1d-build"
export PKG_CONFIG=pkg-config
export PKG_CONFIG_LIBDIR="$work/dependencies/lib/pkgconfig"
export PKG_CONFIG_PATH=
pkg-config --modversion dav1d

cd "ffmpeg-$version"

./configure \
    --arch=x86_64 --target-os=mingw32 --cross-prefix=x86_64-w64-mingw32- \
    --cc=x86_64-w64-mingw32-gcc-win32 --enable-cross-compile \
    --enable-static --disable-shared --disable-autodetect --enable-schannel \
    --enable-w32threads --disable-pthreads --disable-ffplay --disable-doc \
    --disable-debug --enable-libdav1d --pkg-config=pkg-config --pkg-config-flags=--static --extra-ldflags=-static
make -j"$(nproc)" ffmpeg.exe ffprobe.exe
for program in ffmpeg.exe ffprobe.exe; do
    x86_64-w64-mingw32-strip "$program"
    imports="$(x86_64-w64-mingw32-objdump -p "$program")"
    if grep -Eiq 'DLL Name: (libgcc|libstdc|libwinpthread)' <<< "$imports"; then
        printf 'Unexpected runtime DLL in %s\n' "$program" >&2
        exit 1
    fi
    cp "$program" "$output/"
done

mkdir -p "$output/source"
cp "$work/$archive" "$work/$dav1d_archive" "$recipe" COPYING.LGPLv2.1 LICENSE.md config.h "$output/source/"
cp "$work/dav1d-$dav1d_version/COPYING" "$output/source/dav1d-COPYING"
dpkg-query -W gcc-mingw-w64-x86-64-win32 mingw-w64-x86-64-dev nasm meson ninja-build pkg-config > "$output/source/toolchain.txt"
(
    cd "$output"
    sha256sum ffmpeg.exe ffprobe.exe "source/$archive" "source/$dav1d_archive" > SHA256SUMS
)
