#!/bin/sh
# Build the NANOCORE QEMU (qemu-system-riscv32 -M nanocore) into ~/.cache/nanocore-qemu/build:
# the XuanTie QEMU fork at its pinned commit plus patches/, riscv32 target only.
set -e
FORK=https://github.com/XUANTIE-RV/qemu
PIN=0258f62b
DIR=${NANOCORE_QEMU:-$HOME/.cache/nanocore-qemu}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DIR"
if [ ! -d "$DIR/xuantie-qemu" ]; then
    git clone -q "$FORK" "$DIR/xuantie-qemu"
    git -C "$DIR/xuantie-qemu" checkout -q -b nanocore "$PIN"
    git -C "$DIR/xuantie-qemu" am -q "$HERE"/patches/*.patch
fi
mkdir -p "$DIR/build"
cd "$DIR/build"
[ -f build.ninja ] || nice -n 19 ../xuantie-qemu/configure --target-list=riscv32-softmmu --disable-docs --disable-werror \
    --disable-tools --disable-guest-agent --disable-gtk --disable-sdl --disable-vnc --disable-opengl --disable-spice \
    --disable-xen --disable-kvm > configure.log
nice -n 19 ninja -j3 qemu-system-riscv32
