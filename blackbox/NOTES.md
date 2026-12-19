# BlackBox on QEMU

`blackbox/build.sh` builds `~/.cache/blackbox-qemu/build/qemu-system-pi32v2` (fork pinned at 9d0e4ae2a9 plus
`patches/`). `tools/simulate.py --pedal blackbox IMAGE.fwsc --in x.wav --out y.wav --shots DIR` runs a package;
`blackbox/check_passthrough.py BUILD_DIR` is the end-to-end check with Disposition's passthrough build.

## A second QEMU machine on the same link

1. Copy `hw/pi32v2/pedal-link.{c,h}` (patch 0002) into the other QEMU tree unchanged and add it to that machine's meson list.
2. In the machine: `pedal_link_new(link_path, n_in, n_out, control_fn, s)` at init (a `link` machine property), `pedal_link_screen(l, fb, bytes)` once.
3. From the codec model's block timer on `QEMU_CLOCK_VIRTUAL`, call `pedal_link_exchange(l, out, in, frames, late)` every block, also while the guest is not playing; run with `-icount` so a block is a fixed number of instructions.
4. Host: a file `platform/host/<pedal>/<pedal>.c` with `pedal_describe()` and `const struct qemu_pedal qemu_pedal` (binary, QEMU args, instructions per block, pixel format); link it with `qemu_pedal.c`.
5. `tools/simulate.py`: one `QemuPedal("<pedal>")` entry in `PEDALS`; `<pedal>/fwsc.py`-style converter turns the update file into what `-kernel` takes.

## Learned while emulating (not in the survey)

- The fork's decoder lists instructions one encoding at a time; Disposition's builds need parallel pairs in general
  (`C000..DFFF` and `F000..F7FF` first words plus a 16-bit load/store), `dbnz` (`EA0r`), the if-compare-immediate
  block family (`E820` mask `F860`, condition in bits 10..7), long compare branches (`FF0x`/`FF2x`), `ldm`/`stm`
  pre/post variants (`EB0r..EB7r`), `st.h.pre`, `flushinv`, `trigger`, `push.srmask`, and `mov` to/from
  `reti`/`usp`/`ssp`. All from pi32v2-isa's table; condition codes share one numbering:
  0 eq, 1 ne, 2 >=u, 3 <u, 8 >u, 9 <=u, 10 >=, 11 <, 12 >, 13 <=.
- The SFC cipher key for the app area is `0x980F ^ (offset_in_area >> 2)` per 32-byte block, offset from the
  app base, same on V17 and V23.
- Disposition's passthrough is bit-exact: output = input delayed by 256 frames (two DMA halves) at MASTER 1023.
- With the codec model taking each half exactly at 128 x 544 crystal ticks, the passthrough ISR takes 22 us
  (firmware `audio_max`), about 5,500 instructions at 4 ns each.
- The stock V23 image boots on both cores at `-icount shift=1` (2 ns an instruction, shared by the two cores in turn:
  about 250 MIPS each, near the chip's 240 MHz). A one-core image such as Disposition then runs twice as fast as the
  chip, so its timing numbers are optimistic. Stock uses 64-frame audio halves; the codec model hands them to the host
  in 128-frame blocks, one block of input latency.
- `-machine trace=on -d guest_errors -D log`: every register access with guest time, runs of polling over 1 ms, both
  cores' pc every 100 ms, watchdog resets. `-machine deaf=PART` (lcd, alnk, adc, p33, radio, trim, cache, core1,
  tick, timers, usb, nor) makes one part never answer, for the hang table in blackbox-hardware.md.
  `QEMU_PEDAL_ARGS="..." tools/simulate.py ...` passes these through.
