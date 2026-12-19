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

## Learned while emulating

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
- `-machine trace=on -d unimp -D log`: every register write, accesses outside known blocks with guest time, runs of polling over 1 ms, both
  cores' pc every 100 ms, watchdog resets. `-machine deaf=PART` (lcd, alnk, adc, p33, radio, trim, cache, core1,
  tick, timers, usb, nor) makes one part never answer, to find which part a hang waits on.
  `QEMU_PEDAL_ARGS="..." tools/simulate.py ...` passes these through.
- In a parallel pair that writes one register twice, the first instruction's result stays (a half write keeps the
  load's other half), as recorded on the chip for one-register writers and `li.half`. Stock V23 depends on it: with the
  load winning, opening the DLY page stored 0 into the output volume byte and the pedal went silent for good. "Writes"
  goes by what the first slot really writes (none for stores, branches and `cc.set`; both halves of a register pair
  for the pair writers). The recordings only load into the first slot's own destination: a first slot with no
  destination, or a pair writer against a load into its second register, is not recorded. On the chip `li.byte` and
  `mov.half` are half writers too (pi32v2-isa hw/smk37-2026-12-10-fp-pairs); this machine has neither.
- Recorded on the chip and now followed: `fmin`/`fmax` set the compare flags and pick a number over NaN, -0 below +0;
  `ftof` of a NaN gives a quiet NaN with its sign; `rmw` register shifts use the count's low 8 bits; one `rep` runs at
  most 32 times on a register count (from 32 up `(count & 31) + 1`, the rest stays in the register; `rep.i` takes
  1..32 as it is); `pop.srmask` (`E950`) decodes.
- The firmware sign-extends the 24-bit RX word itself (`sextra` at `0x01C06F70` and `0x02028738`, read from the code,
  not recorded), so the codec model leaves the top byte zero.
- Against the chip records in pi32v2-isa `hw/` (14,209 cases, 1,377 block/setup records not replayable): 6,491 agree;
  7,698 are encodings the decoder rejects (DSP lanes and `copex` most), 16 are unmodelled special registers
  in `push.srmask`/`pop.rets_*`, 4 are `mov.r_sr` reading `reti`; no wrong result or flag in an implemented form. No
  rejected form is one the ISA's compiler notes say the compiler emits, and every instruction of our C player built
  with the vendor clang (`-target pi32v2 -mcpu=r3`) decodes.
- Not backed by any chip recording: `ldm`/`stm` register order, and a pair whose load post-increments a base register
  the first slot also writes.
- AMP and CAB on stock V23 are model data in the USR flash bank (flash 0xBF000..0xFF000, magic
  `AM2`/`AM3`/`AM4`/`CAB`/`LMT`); the update package does not carry them, so with that bank erased the AMP slot passes
  the signal through unchanged and its Gain does nothing.
- MASTER on V23 (ADC channel 2) sets the output level linearly; the VOL figure on the home page is the preset volume
  and does not follow it. Before the pair fix it did nothing.
- MW-OCD measures as a pass-through too (the MW drives probably also come from the USR bank); Compress, Chorus and
  the Analog delay act. With the Analog delay on the dry part is about +5 dB louder, not explained yet.

## Sources

- Fork: https://github.com/ghhccghk/qemu-pi32v2 (branch pi32v2).
- Instruction table and the chip recordings (`hw/`): https://github.com/jvitkauskas/pi32v2-isa.
- Disposition, the open BlackBox firmware, its board code and the package tools:
  https://github.com/guysoft/disposition-mvave-blackbox-pedal. The chip key `0x980F` is in its
  `vendor/platform/tools/blackbox_pkg.py`.
- FM-1 emulator: https://github.com/joakimeriksson/fm1-emu. The boot trim `0xF80A` next to the chip key is in its
  `crates/fm1-soc/src/fwsc.rs`.
- felucca BSP (AC79 registers): https://github.com/hugelton/felucca-bsp.
