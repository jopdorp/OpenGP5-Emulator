#!/bin/sh
# Build the NANOCORE QEMU (qemu-system-riscv32 -M nanocore) into ~/.cache/nanocore-qemu/build:
# the XuanTie QEMU fork at its pinned commit plus patches/, riscv32 target only.
set -e
FORK=https://github.com/XUANTIE-RV/qemu
PIN=0258f62b
DIR=${NANOCORE_QEMU:-$HOME/.cache/nanocore-qemu}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$DIR"
STAMP=$(cat "$HERE"/patches/*.patch | sha256sum | cut -c1-16)
[ -d "$DIR/xuantie-qemu" ] || git clone -q "$FORK" "$DIR/xuantie-qemu"
if [ "$(cat "$DIR/patches.stamp" 2>/dev/null)" != "$STAMP" ]; then
    git -C "$DIR/xuantie-qemu" checkout -q -B nanocore "$PIN"
    git -C "$DIR/xuantie-qemu" am -q "$HERE"/patches/*.patch
    echo "$STAMP" > "$DIR/patches.stamp"
fi
mkdir -p "$DIR/build"
cd "$DIR/build"
[ -f build.ninja ] || nice -n 19 ../xuantie-qemu/configure --target-list=riscv32-softmmu --disable-docs --disable-werror \
    --disable-tools --disable-guest-agent --disable-gtk --disable-sdl --disable-vnc --disable-opengl --disable-spice \
    --disable-xen --disable-kvm > configure.log
nice -n 19 ninja -j3 qemu-system-riscv32

# The first stage: the luban-lite SDK's tinySPL at the commit stock 1.2 was matched against, built with the SDK's own
# toolchain (git LFS) and scons, the pedal's partition table (spl/image_cfg.json), only NOR boot and USB upgrade
# (spl/defconfig) and spl/boot.c as its NOR boot command. bootloader.bin and the SDK's d13x.pbp go to $DIR/sdk/out.
SDK=$DIR/sdk
LL=$SDK/luban-lite
GCC=Xuantie-900-gcc-elf-newlib-x86_64-V2.6.1-20220906.tar.gz
SDK_PIN=77fbe30dd2de366fae702ece84e1694153d94591
if [ ! -d "$LL" ]; then
    git clone -q --filter=blob:none --no-checkout https://github.com/artinchip/luban-lite "$LL"
    git -C "$LL" sparse-checkout set --cone application/baremetal/bootloader bsp kernel/baremetal kernel/common \
        kernel/rt-thread/tools packages/third-party/fdtlib packages/artinchip/env target/d13x target/configs tools/scripts
    git -C "$LL" checkout -q "$SDK_PIN"
fi
if [ ! -d "$SDK/toolchain" ]; then
    curl -sL -o "$SDK/$GCC" "https://media.githubusercontent.com/media/artinchip/luban-lite/$SDK_PIN/tools/toolchain/$GCC"
    echo "cdff169b09e9424f127a71300ce2e62ab059291a1b3fbc56c115dfb91c29b991  $SDK/$GCC" | sha256sum -c --quiet
    mkdir "$SDK/toolchain" && tar -xzf "$SDK/$GCC" -C "$SDK/toolchain" && rm "$SDK/$GCC"
fi
[ -x "$SDK/venv/bin/scons" ] || { python3 -m venv "$SDK/venv" && "$SDK/venv/bin/pip" -q install scons; }
if [ ! -f "$SDK/out/bootloader.bin" ] || [ -n "$(find "$HERE/spl" -newer "$SDK/out/bootloader.bin")" ]; then
    cd "$LL"
    git checkout -q -- .
    cp "$HERE/spl/image_cfg.json" target/d13x/demo88-nor/pack/image_cfg.json
    cp "$HERE/spl/boot.c" application/baremetal/bootloader/cmd/nanocore_boot.c
    sed -i "/^src     = Glob('run.c')/a src     += Glob('nanocore_boot.c')" application/baremetal/bootloader/cmd/SConscript
    sed -i 's/console_set_bootcmd("nor_boot")/console_set_bootcmd("nanocore_boot")/' application/baremetal/bootloader/main.c
    grep -o 'CONFIG_[A-Z0-9_]*' "$HERE/spl/defconfig" | sed 's/$/[= ]/' > .nanocore-syms
    { grep -v -f .nanocore-syms target/configs/d13x_demo88-nor_baremetal_bootloader_defconfig; cat "$HERE/spl/defconfig"; } \
        > target/configs/d13x_nanocore_baremetal_bootloader_defconfig
    export RTT_EXEC_PATH="$SDK/toolchain/Xuantie-900-gcc-elf-newlib-x86_64-V2.6.1/bin" PATH="$SDK/venv/bin:$PATH"
    rm -rf output .config
    nice -n 19 scons --apply-def=d13x_nanocore_baremetal_bootloader_defconfig > /dev/null
    nice -n 19 scons -j3 > "$SDK/build.log"
    mkdir -p "$SDK/out"
    cp output/d13x_nanocore_baremetal_bootloader/images/d13x.bin "$SDK/out/bootloader.bin"
    cp bsp/artinchip/sys/d13x/d13x.pbp "$SDK/out/d13x.pbp"
fi
