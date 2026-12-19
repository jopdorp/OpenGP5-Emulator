/*
 * NANOCORE boot, added to the luban-lite tinySPL by nanocore/build.sh as its SPI NOR boot command. The pedal's own
 * first stage is not public; this one does what the stock 1.2 application expects of it:
 * - Reboot reason 5 in RTC SYSBAK bits 7:4 is how the application leaves for the updater, and it clears a boot
 *   counter in RTC 0x104/0x108/0x10c (magic 0xb7, count in bits 1:0, check byte = count ^ 0xed) only once a boot is
 *   confirmed. So reason 5, or three starts in a row that were never confirmed, run the SDK's USB upgrade; any other
 *   start counts itself and boots "os". Entering the upgrade clears the count, so a finished update boots the new
 *   application.
 * - The application takes a1 as the boot resource (the boot image's private data, sections up to 0x4149ffff): it
 *   copies it at once and reads its partition table from it. The ROM's copy lies where the application loads, so it
 *   moves to the heap first. The SDK's nor_boot of this version passes no a1.
 *
 * boot_os follows the SDK's cmd/nor_boot.c, so this file keeps its licence: Copyright (c) 2023, Artinchip Technology
 * Co., Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <aic_common.h>
#include <aic_core.h>
#include <aic_soc.h>
#include <boot_param.h>
#include <console.h>
#include <mtd.h>
#include <fitimage.h>

#define RTC(r) (*(volatile u8 *)(RTC_BASE + (r)))

static void rtc_write(u32 r, u8 v)
{
    RTC(0xfc) = 0xac;
    RTC(r) = v;
    RTC(0xfc) = 0;
}

static void set_count(u8 n)
{
    rtc_write(0x104, 0xb7);
    rtc_write(0x108, n);
    rtc_write(0x10c, n ^ 0xed);
}

static int boot_os(void)
{
    struct spl_load_info info = { .bl_len = 1, .dev_type = DEVICE_SPINOR };
    u32 *res = aic_get_boot_resource(), *copy = malloc(1024);
    ulong entry;
    int i = 0;

    do
        copy[i] = res[i];
    while (res[i++] != 0x4149ffff && i < 256);
    mtd_probe();
    info.dev = mtd_get_device("os");
    if (!info.dev || spl_load_simple_fit(&info, &entry) < 0)
        return -1;
    aicos_dcache_clean();
    aicos_icache_invalid();
    ((void (*)(int, void *))entry)(aic_get_boot_device(), copy);
    return 0;
}

static int do_nanocore_boot(int argc, char *argv[])
{
    u8 sysbak = RTC(0x100), n = RTC(0x108);

    if (RTC(0x104) != 0xb7 || RTC(0x10c) != (n ^ 0xed))
        n = 0;
    if (sysbak >> 4 == 5 || (n & 3) == 3) {
        printf("nanocore: %s, USB upgrade\n", sysbak >> 4 == 5 ? "reboot reason 5" : "three unconfirmed starts");
        rtc_write(0x100, sysbak & 0xf);
        set_count(n & ~3);
        return console_run_cmd("aicupg usb 0");
    }
    set_count((n & ~3) | ((n & 3) + 1));
    return boot_os();
}

CONSOLE_CMD(nanocore_boot, do_nanocore_boot, "NANOCORE: USB upgrade or boot os");
