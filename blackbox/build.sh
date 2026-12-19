#!/bin/sh
# Build the BlackBox QEMU (qemu-system-pi32v2 -M blackbox) into ~/.cache/blackbox-qemu/build:
# the qemu-pi32v2 fork at its pinned commit plus patches/, pi32v2 target only.
set -e
FORK=https://github.com/ghhccghk/qemu-pi32v2
PIN=9d0e4ae2a9
DIR=$HOME/.cache/blackbox-qemu
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DIR"
STAMP=$({ echo "$PIN"; cat "$HERE"/patches/*.patch; } | sha256sum | cut -c1-16)
[ -d "$DIR/qemu" ] || git clone -q -b pi32v2 "$FORK" "$DIR/qemu"
if [ "$(cat "$DIR/patches.stamp" 2>/dev/null)" != "$STAMP" ]; then
    git -C "$DIR/qemu" am --abort 2>/dev/null || true
    git -C "$DIR/qemu" checkout -q -B blackbox "$PIN"
    git -C "$DIR/qemu" am -q "$HERE"/patches/*.patch
    echo "$STAMP" > "$DIR/patches.stamp"
fi
mkdir -p "$DIR/build"
cd "$DIR/build"
[ -f build.ninja ] || nice -n 19 ../qemu/configure --target-list=pi32v2-softmmu --without-default-features \
    --enable-tcg --disable-docs --disable-werror > configure.log
nice -n 19 ninja -j3 qemu-system-pi32v2
