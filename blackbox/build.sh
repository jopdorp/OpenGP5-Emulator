#!/bin/sh
# Build the BlackBox QEMU (qemu-system-pi32v2 -M blackbox) into ~/.cache/blackbox-qemu/build:
# the qemu-pi32v2 fork at its pinned commit plus patches/, pi32v2 target only.
set -e
FORK=https://github.com/ghhccghk/qemu-pi32v2
PIN=9d0e4ae2a9
DIR=${BLACKBOX_QEMU:-$HOME/.cache/blackbox-qemu}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DIR"
if [ ! -d "$DIR/qemu" ]; then
    git clone -q -b pi32v2 "$FORK" "$DIR/qemu"
    git -C "$DIR/qemu" checkout -q -b blackbox "$PIN"
    git -C "$DIR/qemu" am -q "$HERE"/patches/*.patch
fi
mkdir -p "$DIR/build"
cd "$DIR/build"
[ -f build.ninja ] || nice -n 19 ../qemu/configure --target-list=pi32v2-softmmu --without-default-features \
    --enable-tcg --disable-docs --disable-werror > configure.log
nice -n 19 ninja -j3 qemu-system-pi32v2
