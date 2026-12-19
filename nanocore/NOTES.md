# NANOCORE machine — running notes

## Build and run

    nanocore/build.sh                                   # XuanTie QEMU 0258f62b + patches/ (re-applied when they change) -> ~/.cache/nanocore-qemu/build
    python3 -I nanocore/flash.py default.uia1 flash.bin # erased 2 MiB NOR with the UI theme (from ToneCommand's host.dat)
    python3 tools/simulate.py --pedal nanocore nanocore-1.2.fmu --store flash.bin --in di.wav --out y.wav --shots DIR --script s.txt
    python3 nanocore/check_passthrough.py nanocore-1.2.fmu flash.bin   # the audio end-to-end check
    python3 nanocore/check_update.py flash.bin other-os.itb            # the update end-to-end check (flash with a first stage)
    NANOCORE_TRACE=FILE ...                             # bring-up log: every IO write with pc, panel commands, codec registers, NOR commands, DMA tasks

Controls in scripts: `master turn N`, `master click | hold | down | up` (hold = 0.8 s, the firmware's long press is
0.6 s), `selector ...` the same, `power click | down | up`, `battery V` (raw 12-bit GPAI). Positive turns are
clockwise: the UI steps forward and values rise. NANOCORE_ABSENT=part,... makes parts never answer (hang study).

## M0

XUANTIE-RV/qemu at 0258f62b (QEMU 8.2.94): the only QEMU with the E907's XThead extensions and the legacy P
(packed-SIMD) extension the 1.2 audio code uses; CPU `e907fdp` plus `xtheadmempair`/`xtheadfmemidx`. Stock 1.2
runs unpatched from 0x40000000 on it.

## What the machine models (hw/riscv/nanocore.c in patches/0002)

Memory: SRAM 1 MiB at 0x30040000 with ITCM/DTCM aliases at 0/128 KiB, PSRAM at 0x40000000 (8 MiB mapped), SYSMAP.
CLIC at 0x20800000, CORET (CLINT-style) at 0x20000000 counting 4 MHz. DMA v1.x task lists (memcpy, memset,
peripheral ports SPI0/I2S0/UART5), QSPI0 + SPI_ENC (identity cipher, empty detect) + W25Q16 NOR as a persistent
file with erase/program/WEL semantics, the W25Q16JV datasheet's typical busy times (page 0.4 ms, 4/32/64 KiB erase
45/120/150 ms, chip 5 s, status write 10 ms; only status reads answer meanwhile) and its status-register block
protection. During an operation the file holds a fixed scatter of old and new bits, which is what a power cut (the
process killed) leaves; the full result lands when the busy time ends. DE UI layer + vblank, LCD DBI with an ST7789 command decoder into a 320x240
frame. I2C2 + NAU88L21 register file; I2S0 moved 8 frames a step at 48 kHz; the codec's volumes, mutes and
enables applied to the outputs. GPIO with edge interrupts (encoders, buttons, power key), GPAI channel 4 battery,
SID/efuse, the USB device controller (below), UART5 BLE module answering the version query.

Synthesised, not from the pedal: the NOR JEDEC id (W25Q16, size from the firmware's partition table ending at
2 MiB), the BLE module's name string, battery 3400 raw, the 2 s power-key hold at power-on.

## USB

The device controller (0x10200000, IRQ 34, DWC2-derived and compacted, driven by cherryusb's usb_dc_aic.c in DMA
mode) is modelled at packet level, split from its host face as QEMU's aspeed-udc is. The host face is a socket
(`-machine usb-socket=PATH`, NANOCORE_USB with simulate.py) instead of a QEMU USB bus: there is no guest host
controller to put on that bus, and a socket lets tools/usbhost.py, a pedal-agnostic Python host, script the transfers
(like Zephyr's virtual host on its virtual bus). Requests are taken once a guest millisecond (one USB frame); which
millisecond a request lands in depends on the host's wall clock, so runs with a host are not reproducible to the
millisecond. A packet longer than the endpoint's max packet size, a request over 1024 bytes or an unknown op is
answered STALL; a host that closes the socket is a cable unplug, and the next one connects afresh. Stock 1.2 enumerates as 33c3:1301 "Ember" "Nanocore": UAC1 with 2-channel 16-bit 48 kHz
playback (iso 0x02, async, feedback 0x82) and recording (iso 0x81), and USB MIDI on bulk 0x03/0x83.

USB MIDI reaches the application: CC80 opens and closes the tuner, CC26 0 turns the DEL block off. Program change
and CC82 change nothing on a fresh store (it holds only preset 01). The SysEx F0 7D 44 46 55 01 F7 makes the
application read the SPL partition (0x000000-0x025fff), write 0x50 to the RTC register 0x19030100 and reset itself
through the watchdog 14 ms later: the update entry is a reboot with a reason, not a jump.

## Boot ROM and first stage

    python3 -I nanocore/fmu.py nanocore-1.2.fmu os.itb      # the plaintext FIT the os partition holds
    python3 -I nanocore/flash.py default.uia1 flash.bin ~/.cache/nanocore-qemu/sdk/out/{bootloader.bin,d13x.pbp} os.itb

The machine always boots ROM stub -> first stage -> application from the flash. Only `-machine direct=on` starts the
-kernel application at every reset instead, as if a first stage had; simulate.py sets it when the flash has no boot
image (audio checks on a plain flash), and no update run uses it, so a dead first stage stays dead. There is no
second boot copy: NOR slot 1 at 0x20000 lies across spl, env and os. The RTC block is
kept in FLASH.rtc, as the pedal's battery keeps the RTC domain (INFERRED: the public "power-cycle three times"
recovery needs a counter that survives a power cycle).

First stage: the SDK's tinySPL built from source (build.sh, luban-lite 77fbe30 on GitHub, the SDK's own Xuantie
toolchain from its git LFS), not the prebuilt `target/d13x/demo88-nor/pack/bootloader.bin`. Why: the prebuilt one is
128.5 KiB, so with the PBP it overflows the ROM's 128 KiB NOR boot slot (d13x-doc ic/brom/spi_nor_boot), its compiled
partition table is the demo's 16 MiB one with os at 0x40000, and this SDK version's `nor_boot` passes the
application no a1 while stock 1.2 reads its boot resource from a1 (it faults on the stale register). The build keeps
the SDK sources and adds three things of ours: `spl/image_cfg.json` (the pedal's six partitions, the SDK's own
gen_partition_table.py turns it into the compiled table), `spl/defconfig` (SD card, USB host, FAT and the shell
commands off: 82 KiB), and `spl/boot.c` as the NOR boot command (see its header: reboot reason 5 and the boot counter,
a1). The image is 108 KiB with the PBP.

Boot ROM stub (nanocore_reset, brom_nor_boot), following the chip manual's boot chapter (d13x-doc ic/brom:
boot_flow, spi_nor_boot, boot_image_format): slot 0 then slot 1 (128 KiB each); an image counts when it starts "AIC ",
its 32-bit sum is 0xffffffff and the MD5 over HEAD2+DATA1+DATA2 matches the SIGN area; it is copied whole to its load
address and entered at its entry point with a0 = BD_SPINOR | BC_SPI0 << 4 | warm << 8 (SDK boot_param.h). Deviations,
each a choice: the PBP is not run (it trains PSRAM, which the machine maps as RAM); the private data goes to the first
16 KiB of SRAM, which the manual reserves for the ROM (in the image it lies where the SDK loader's BSS begins), and a1
points there; no valid image, or reboot reason 4 (UPGRADE, what the SDK's `aicupg brom` sets before a watchdog reset,
cmd/aicupg.c), is the ROM's own USB/UART upgrade mode, which is not modelled: the CPU waits in a two-instruction ROM at
0x30000000. That ROM is zeros otherwise, so the SDK's version byte at 0x30000066 (boot_rom.c) matches no ROM and
`jump_to_rom_upgmode_entry` returns; stock 1.2 never reads it.

Registers the first stage needed: none beyond the application's. It writes the CMU (0x18020000-0x18020904), SYSCFG
0x18000020/28 and reads SID 0x1901001c, but waits fixed delays instead of polling (PLL lock is a 200 us delay in
hal/cmu/aic_hal_pll_clk.c); its QSPI driver reads NOR through the same CPU FIFO and DMA paths stock 1.2 uses. Cold
boot (trace): ROM 0 ms, banner, SFUD JEDEC and SFDP probes, FIT config read at 3.6 ms, the four segments by DMA,
application entry at 4.25 ms, boot counter 1 written at 3.5 ms and cleared by the application at 5777 ms. The
passthrough check passes booted this way (delay 160, gain 0.499999, error 1 LSB).

Reset: a watchdog reset is a system reset, not an exit. It restarts at the ROM stub with a0 marked warm, WRI
RST_FLAG bit 10 set (write 1 to clear; a power-on leaves it 0, which hal_wri reads as POR), the RTC page kept, every
other register page zeroed, the CPU through its own reset (the machine calls it: the CPU sits on no bus) and the CLIC
through the reset patches/0007 gives it (the fork's CLIC had none; left alone, the application's enabled USB
interrupt traps the first stage at its first USB event). RTC writes only land behind the key 0xac at +0xfc. RAM
keeps its contents, as on the chip, where only the power cut loses it; the ROM stub reloads the first stage over it.
A power cut is the emulator process ending: NOR and FLASH.rtc keep what was written, byte by byte.

Observed vs stand-in: from stock 1.2 itself we observe only the restart (SysEx -> SPL partition read -> RTC 0x50 ->
watchdog reset). Everything after the reset, from the reason-5 check on, is our SDK first stage standing in for the
pedal's unpublished one: marked [stand-in] below.

Restart into update (run 2026-12-19): [observed] stock 1.2 enumerates as 33c3:1301 'Ember' 'Nanocore'; the SysEx on its MIDI OUT
endpoint 3 at 7035 ms gives a watchdog reset at 7041 ms; [stand-in] the first stage prints "nanocore: reboot reason 5, USB
upgrade" and tools/usbhost.py then sees 33c3:6677 'Artinchip Device', one vendor interface ff/ff with bulk 0x81 and
0x02 (512 bytes). The first stage's USB driver runs the controller in slave mode (CPU FIFOs, INIT bit 11 clear), which
the machine now models next to the application's DMA mode: one packet in the RX FIFO, a TX FIFO per IN endpoint
(by the window written, a packet taking whole words and leaving the rest), GRXSTSP pops the RX status and
raises that endpoint's OUT interrupt, an IN token with the TX FIFO empty NAKs and sets ITTXFE (the driver waits for
it), RXFLVL and NPTXFE follow the FIFOs.

Boot counter, who does what: [stand-in] our first stage adds one at every start (cold or warm) before it loads os, and the
application clears it once the boot is confirmed (5777 ms) and on a deliberate power-off; it never adds. A start that
finds three unconfirmed starts runs the upgrade instead and resets the count. Run: three power-ons cut at 40 s
real (about 1 s guest) left the count at 1, 2, 3; the fourth printed "nanocore: three unconfirmed starts, USB upgrade"
and went into the upgrade loop. So three interrupted starts end in update mode at the next power-on. The counting is
ours, inferred from the application's side of it (magic, check byte, two-bit count); the pedal's first stage may
count differently.

Host client [stand-in protocol]: tools/aicupg.py speaks the SDK's upgrade protocol (generic: any first stage built from this SDK), and
nanocore/update.py adds the NANOCORE part (the restart SysEx, the 33c3:1301 and 33c3:6677 ids, spi-nor, a lone file
goes to os). Precedent: the prior-art sweep found no open host source (AiBurn is a Windows binary), so it follows
the SDK's device side; its transport is USB mass storage's bulk-only CBW/CSW, packet level like the rest of the
model. The device takes a command header alone in one transport round and the command's data in the next. A burn of
the 760 KB os FIT, read-back included, takes about 14 s of guest time with the datasheet's busy times (upgrade mode at
3.0 s, read back at 17.2 s): the window a power cut can land in. The SDK's NOR path keeps no CRC (GET_FWC_CRC answers
0 whatever arrived), so the client reads every partition back with READ_FWC_DATA and stops with UpgradeError on a
difference, checks each response's command byte and checksum, and ends with SET_UPG_END. The first stage's FIT loader
checks no hashes either: a byte changed inside seg3, so its crc32 and md5 in the FIT no longer match, loaded and
booted (run 2026-12-19); lib/fitimage/fitimage.c only prints a crc32 under the debug define CRC32_MTD_READ.

Failure cases [stand-in first stage] (2026-12-19, one run each, os-b written over os-a so a cut leaves a real mix, cuts
landing while the NOR is busy, each cut once with FLASH.rtc kept and once deleted before every power-on): a cut before
the first erase or after the last block boots. A cut in the erase of the FIT header gives "Not found FIT" and the
console, USB silent; a cut mid-write or a short file leaves a mix the first stage loads without a hash check, and the
application dies at 15 ms, before it arms the watchdog. Both come back over USB only through the boot counter: with
the RTC kept the fourth power-on enters upgrade, with it lost the counter reads 1 at every start and the pedal never
gets there. A bad CRC faults into watchdog resets and reaches upgrade within one power-on. So recovery holds only for
our first stage with a kept RTC. A cut in the application's first-boot settings format leaves a half-programmed page
that the application neither repairs nor minds.

## Bring-up order the machine has to satisfy (stock 1.2, guest time)

1. 3 ms: ADC calibration (ADCIM CALCSR busy must clear; no timeout, the watchdog is not armed yet), then the SID/eFuse
   read (busy must clear; gives up after 12 ms).
2. 23 ms: watchdog armed at 60 s; 26 ms: GPAI battery channel.
3. 190 ms: USB core soft reset and AHB idle handshakes (each waits up to 2.4 ms, then gives up).
4. 196 ms: codec on I2C2 0x1B must ACK and read back; then its reset, FLL lock and I2S0 start with TX and RX DMA.
5. 217 ms: first audio block (the DMA task interrupt); BLE version query on UART5, three tries 250 ms apart.
6. 400 ms on: DBI panel commands (each waits for the LCD's not-busy status), DE UI layer RGB565, vblank interrupt;
   settings store read through QSPI DMA and SPI_ENC, formatted when erased.
7. 675 ms: codec unmuted, PD16 set (backlight, inferred); first frame at 1.17 s; main screen before 6 s.
8. 5.77 s: watchdog fed every 250 ms from then on, RTC boot counter (0x19030108) cleared.

## What hangs when a part does not answer (NANOCORE_ABSENT=part, 65 s runs)

| part | result |
|---|---|
| adcim | hangs for ever at 3 ms, black, before the watchdog: no reset |
| flash | the firmware sets the watchdog to 0 at 76 ms and resets: boot loop |
| dma | every QSPI read times out (100 ms), the settings retry never ends: boot animation for ever, watchdog fed |
| lcd | each panel command waits about 1 s: main screen only after about 20 s |
| codec | audio init stops at the readback: silent, no battery ADC; UI and BLE run |
| i2s | the audio thread waits for ever: silent, backlight never set; UI runs |
| spienc, vblank, gpai, usb, sid | short waits or none, main screen |
| ble | "NO BT" popup over the main screen |

No run reached the watchdog's 60 s.

## Log

- 2026-12-19: boot reaches the main screen. Fixes on the way, all from firmware evidence: CORET at 4 MHz
  (0x40043790 returns 4000000, tick reload = that / 1000; at 480 MHz the 100 ms vsync waits timed out and the stale
  RT-Thread wait-queue node crashed the vblank ISR); DMA PKG_NUM counts tasks; SPI_ENC ISR done/all-empty bits (the
  settings store at 0x114000 looped erase/write/verify forever without them because the read path filled 0xff).
- The TX ring is two 8-frame tasks (64 B), the RX ring two 64-frame tasks (512 B): the CPU refills TX per task
  interrupt, so the machine moves I2S data 8 frames a step. Moving 64 at once replayed one 16-frame ring 4 times.
- 48 kHz, not the manual's 44.1: codec FLL integer ratio 8 from 24.576 MHz, MCLK 256 fs.
- "NO BT" popup: the firmware asks the BLE module for its version (frame a5 03 0100 0000 12 crc) three times and
  shows NO BT without an answer. The module now answers 13, the expected version (read from 0x301139b5), a name.
- Default preset: AMP "No Profile", CAB "No IR", FX2 slots "Empty": those need amp/IR/pedal data that ToneCommand
  writes into the presets partition over USB; the .fmu has none. Without it they pass the signal unchanged.
  FX1 (gate/compressor), MOD, DEL, REV, EQ are firmware DSP and work from the pedal's own controls.
- Bypass/default preset: every output = input x 0.5 (-6.02 dB, the firmware's fixed 0.5 before master), delay
  160 frames including the link's block, residual at the 24-bit floor; overrun counter 0x3008aa00 stays 0.
- Doc conflicts, observation wins: system.md §5.1 says a 128-frame TX ring; observed TX is 16 frames (above).
- On a fresh store an effect only processes after its ON switch is toggled off and on (click the switch, turn back,
  turn forward, click), although the UI shows every module ON. Where the firmware keeps that flag is not known.
- Watchdog modelled (60 s, fed every 250 ms from 5.77 s); the main screen is up before 6 s.
