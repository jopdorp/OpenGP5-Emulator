# NANOCORE machine — running notes

## Build and run

    nanocore/build.sh                                   # XuanTie QEMU 0258f62b + patches/ -> ~/.cache/nanocore-qemu/build
    python3 -I nanocore/flash.py default.uia1 flash.bin # erased 2 MiB NOR with the UI theme (from ToneCommand's host.dat)
    python3 tools/simulate.py --pedal nanocore nanocore-1.2.fmu --store flash.bin --in di.wav --out y.wav --shots DIR --script s.txt
    python3 nanocore/check_passthrough.py nanocore-1.2.fmu flash.bin   # the one end-to-end check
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
file with erase/program/WEL semantics. DE UI layer + vblank, LCD DBI with an ST7789 command decoder into a 320x240
frame. I2C2 + NAU88L21 register file; I2S0 moved 8 frames a step at 48 kHz; the codec's volumes, mutes and
enables applied to the outputs. GPIO with edge interrupts (encoders, buttons, power key), GPAI channel 4 battery,
SID/efuse, USB device reset handshakes (no host), UART5 BLE module answering the version query.

Synthesised, not from the pedal: the NOR JEDEC id (W25Q16, size from the firmware's partition table ending at
2 MiB), the BLE module's name string, battery 3400 raw, the 2 s power-key hold at power-on.

## USB

The device controller (0x10200000, IRQ 34, DWC2-derived and compacted, driven by cherryusb's usb_dc_aic.c in DMA
mode) is modelled at packet level, split from its host face as QEMU's aspeed-udc is. The host face is a socket
(`-machine usb-socket=PATH`, NANOCORE_USB with simulate.py) instead of a QEMU USB bus: there is no guest host
controller to put on that bus, and a socket lets tools/usbhost.py, a pedal-agnostic Python host, script the transfers
(like Zephyr's virtual host on its virtual bus). Requests are taken once a guest millisecond (one USB frame), so runs
stay reproducible. Stock 1.2 enumerates as 33c3:1301 "Ember" "Nanocore": UAC1 with 2-channel 16-bit 48 kHz
playback (iso 0x02, async, feedback 0x82) and recording (iso 0x81), and USB MIDI on bulk 0x03/0x83.

USB MIDI reaches the application: CC80 opens and closes the tuner, CC26 0 turns the DEL block off. Program change
and CC82 change nothing on a fresh store (it holds only preset 01). The SysEx F0 7D 44 46 55 01 F7 makes the
application read the SPL partition (0x000000-0x025fff), write 0x50 to the RTC register 0x19030100 and reset itself
through the watchdog 14 ms later: the update entry is a reboot with a reason, not a jump.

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
- USB audio (UAC1, 2x24-bit at 44.1 kHz) and MIDI are in the descriptors but not runnable: no host side.
