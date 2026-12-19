#!/usr/bin/env python3
"""Run a whole firmware on the computer, on an emulated pedal: its code, its audio, the screen, the controls.
No pedal needed (docs/platform/simulator.md).

  python3 tools/simulate.py <firmware> [--pedal NAME] [--in guitar.wav | --tone] [--out out.wav] [--script controls.txt]
                            [--seconds S] [--shots DIR] [--control ACTION] [--store FILE] [--files DIR]

<firmware> is what the pedal runs: for gp5 and gp50 a folder under opengp5/firmwares/, or the path of a firmware
folder elsewhere (it needs a firmware.json).
  --in WAV        the guitar (16 or 24-bit PCM at the pedal's rate, first channel, into the first input);
                  --tone: a plucked test tone instead (default)
  --out WAV       what the pedal puts out, 24-bit, one channel per output jack (default build/sim/<firmware>.wav)
  --script FILE   what you do, one line each, a time in seconds first (# starts a comment):
                      0.5  foot                  press and let go of the foot switch (foot down / foot up: one edge)
                      1.0  para turn -2          turn PARA two clicks back
                      1.5  para click            push and let go (para hold: held 0.8 s; para down / para up)
                      2.0  knob 128              the volume knob, 0..255
                      2.2  left turn 2           any control the pedal has, by its name (--pedal NAME --controls):
                                                 NAME turn N, NAME click | hold | down | up, NAME VALUE
                      2.5  set Rate 800          a parameter, as a computer sets it: by the name shown (Loop_level for
                                                 "Loop level") or params.h's; a choice by name: set Shape Square
                      3.0  preset load 2         presets as on the pedal, from 1 (preset save 2)
                      3.5  shot after-load       the screen now, as <shots>/after-load.png
  --seconds S     how long (default: the input's length; 4 s for the tone)
  --shots DIR     where screens go (default build/sim/<firmware>/); the screen at the end is end.png
  --control ACTION  a script action at the start, e.g. --control "knob 128" (the volume knob; it starts at 255)
  --store FILE    gp5, gp50, nanocore: keep the firmware's saved settings in FILE between runs (default: start empty every time)
  --files DIR     gp5, gp50: the firmware's files (gp5_file): every file in DIR, by its name
  --check         build with the address and undefined-behaviour checkers: a crash or a bad memory access stops
                  with the line it happened on (slower)
  --pedal NAME    which pedal: gp5 (default) or gp50 (--gp50 is short for --pedal gp50)
  --controls      list the pedal's jacks and controls, then stop
  --live          open the pedal's window with JACK audio ports
  --demo WAV      add a playable demo clip to the live window
The log (gp5_log on either processor) and the LEDs print as the run goes. The timing is the pedal's: 64-sample
blocks, fw_tick every 10 ms, the PARA hold at 0.6 s, the audio link's words three blocks on. The arithmetic is the
pedal's maths code compiled for the computer; cycle counts are not simulated (gp5_link.py status on the pedal).
Needs a C compiler (cc); Pillow for PNG screens (else they stay .ppm).
"""
import argparse, array, math, os, pathlib, re, shlex, struct, subprocess, sys, tempfile, wave

from sdk import HOST, PLATFORM, ROOT, SDK
import manifest
from run_effect import read_pcm_wav, tone


def firmware_dir(name):
    p = pathlib.Path(name)
    return p if (p / "firmware.json").exists() else SDK / "firmwares" / name


def param_names(fw):
    """params.h: names in order (their ids) and each choice's names"""
    if not (fw / "params.h").exists(): return [], {}, {}
    t = (fw / "params.h").read_text()
    entries = re.findall(r'\b[PC]\(\s*([A-Z0-9_]+)\s*,\s*"([^"]*)"', t)
    names = [k for k, _ in entries]
    shown = {d.upper().replace(" ", "_"): k for k, d in entries}       # "Loop level" -> LOOP_LEVEL
    choices = {k: c.split("|") for k, c in re.findall(r'\bC\(\s*([A-Z0-9_]+)\s*,\s*"[^"]*"\s*,\s*"[^"]*"\s*,\s*\d+\s*,\s*"([^"]*)"', t)}
    return names, choices, shown


def describe(exe):
    """the backend's pedal_describe(): rate, outputs, controls [(name, kind, min, max)]"""
    d = {"control": []}
    for line in subprocess.check_output([str(exe), "--describe"], text=True).splitlines():
        k, _, v = line.partition(" ")
        if k == "control": d["control"].append((v.split()[0], v.split()[1], *map(int, v.split()[2:4])))
        else: d[k] = v
    return d


def events(script, controls, pedal_script):
    """the script's lines -> (ms, event) pairs, sorted"""
    out = []
    for n, raw in enumerate(script.splitlines(), 1):
        line = raw.split("#", 1)[0].split()
        if not line: continue
        def bad(why): sys.exit(f"script line {n}: {why}: {raw.strip()}")
        try: t = round(float(line[0]) * 1000)
        except ValueError: bad("starts with a time in seconds")
        w = [x.lower() for x in line[1:]]
        kind = {k: i for i, (name, k, _, _) in enumerate(controls) if w[:1] == [name]}
        if "button" in kind and w[1:] in ([], ["click"], ["hold"], ["down"], ["up"]):
            b = kind["button"]
            if w[1:] in ([], ["click"], ["hold"]): out += [(t, f"control {b} 1"), (t + (800 if w[1:] == ["hold"] else 100), f"control {b} 0")]
            else: out.append((t, f"control {b} {int(w[1] == 'down')}"))
        elif "encoder" in kind and len(w) == 3 and w[1] == "turn" and re.fullmatch(r"[+-]?\d+", w[2]):
            out.append((t, f"control {kind['encoder']} {int(w[2])}"))
        elif "knob" in kind and len(w) == 2 and re.fullmatch(r"[+-]?\d+", w[1]): out.append((t, f"control {kind['knob']} {int(w[1])}"))
        elif kind: bad(f"{w[0]} " + " | ".join({"button": "click | hold | down | up", "encoder": "turn N", "knob": "VALUE"}[k] for k in kind))
        elif w[:1] == ["shot"] and len(w) == 2 and re.match(r"^[A-Za-z0-9_.-]+$", line[2]): out.append((t, f"shot {line[2]}"))
        elif (command := pedal_script(w, line, bad)): out.append((t, command))
        else: bad("not understood (--controls lists this pedal's)")
    return sorted(out, key=lambda e: e[0])


def front_end(live):
    """the shared front end a backend is linked with: its sources, -D/-I flags and libraries"""
    if not live: return [str(HOST / "run.c")], [f"-I{HOST}"], []
    try:
        libraries = shlex.split(subprocess.check_output(["pkg-config", "--cflags", "--libs", "jack", "samplerate", "sdl2"], text=True))
    except (FileNotFoundError, subprocess.CalledProcessError):
        sys.exit("live mode needs pkg-config and the JACK, libsamplerate, and SDL2 development libraries")
    return [str(HOST / "live.c"), str(HOST / "live_ui.c")], [f"-I{HOST}", f"-I{PLATFORM / 'nds32'}", "-DSIM_LIVE"], libraries + ["-lpthread"]


def build(fw, m, d, check=False, pedal="gp5", live=False):
    """the DSP library (pedal_create's image) and the program: the gp5 backend (sim.c) with a front end"""
    plat = PLATFORM
    sources, front_flags, libraries = front_end(live)
    flags = manifest.flags(m, fw) + (["-DGP50_BOARD=1"] if pedal == "gp50" else []) + front_flags
    lib, exe = d / "sim_dsp.so", d / "sim"
    cc = ["cc", "-std=gnu11" if live else "-std=gnu99", "-Wall", "-Wno-unused-function", "-Werror=implicit-function-declaration", "-fno-builtin", "-g", *flags,
          *(["-fsanitize=address,undefined", "-fno-sanitize=shift-base", "-fno-omit-frame-pointer"] if check else [])]
    subprocess.run([*cc, "-O2", "-fPIC", "-shared", "-fvisibility=hidden", "-DGP5_HOST", f"-I{fw / 'dsp'}", f"-I{fw}",
                    f"-I{plat / 'dsp'}", str(HOST / "sim_dsp.c"), str(plat / "dsp/gp5_math.c"), "-o", str(lib)], check=True)
    ctl = sorted((fw / "nds32").glob("*.c"))
    math_inline = any('#include "gp5_math.c"' in c.read_text(errors="replace") for c in ctl)
    subprocess.run([*cc, "-O1", "-DGP5_HOST", "-DUI_PANEL", "-DGP5_CTL_SIDE", f"-I{plat / 'nds32'}", f"-I{HOST / 'include'}",
                    f"-I{plat / 'dsp'}", f"-I{fw}", f"-I{fw / 'nds32'}", str(HOST / "sim.c"), str(plat / "nds32/gp5_params.c"),
                    str(plat / "nds32/gp5_ui.c"), str(plat / "nds32/text.c"), *map(str, ctl), *sources,
                    *([] if math_inline else [str(plat / "dsp/gp5_math.c")]), "-lm", *(["-ldl"] if sys.platform.startswith("linux") else []),
                    *libraries, "-o", str(exe)], check=True)
    return lib, exe


class OpenGP5:
    """gp5, gp50: <firmware> is an OpenGP5 firmware folder, built from source: sim.c (the control half, GP50_BOARD on
    the GP-50) with the front end, and sim_dsp.so (the DSP half), which is pedal_create's image"""
    def __init__(self, name): self.name = name

    def build(self, firmware, d, check, live):
        """-> (program, image, id for output names, title)"""
        fw = firmware_dir(firmware).resolve()
        try: m = manifest.load(fw)
        except manifest.ManifestError as e: sys.exit(str(e))
        if not m: sys.exit(f"{fw}: no firmware.json (the simulator runs OpenGP5 1.0 firmwares)")
        self.params = param_names(fw)
        lib, exe = build(fw, m, d, check, self.name, live)
        return exe, lib, m["id"], f"{m['name']} {m['version']}"

    def args(self, a):
        """pedal_create's backend args"""
        return [str(pathlib.Path(p).resolve()) if p else "-" for p in (a.store, a.files)]

    def script(self, w, line, bad):
        """OpenGP5's own script actions -> a pedal_command line, or None"""
        names, choices, shown = self.params
        if w[:1] == ["set"] and len(w) == 3:
            k, v = line[2].upper(), line[3]
            k = k if k in names else shown.get(k, k)                         # the code's name or the one shown
            if k in names:
                low = [c.lower() for c in choices.get(k, [])]
                if v.lower() in low: v = str(low.index(v.lower()))
                k = names.index(k)
            elif re.match(r"^\d+$", k): k = int(k)
            else: bad(f"no parameter {line[2]} (params.h has {', '.join(names) or 'none'}; or their names as shown, spaces as _)")
            try: return f"set {k} {int(v, 0)}"
            except ValueError: bad("set NAME VALUE (a number, or a choice's name)")
        if w[:1] == ["preset"] and len(w) == 3 and w[1] in ("load", "save") and w[2].isdigit() and int(w[2]) >= 1:
            return f"preset_{w[1]} {int(w[2]) - 1}"
        if w == ["storage", "changed"]: return "storage_changed"


class QemuPedal:
    """blackbox: <firmware> is an update package (.fwsc), run on the pedal's QEMU machine
    (blackbox/build.sh builds it); platform/host/qemu_pedal.c drives it with the pedal's description"""
    def __init__(self, name): self.name = name

    def build(self, firmware, d, check, live):
        sources, flags, libraries = front_end(live)
        exe = d / "sim"
        subprocess.run(["cc", "-std=gnu11", "-O1", "-g", "-Wall", *flags, *sources, str(HOST / "qemu_pedal.c"),
                        str(HOST / self.name / f"{self.name}.c"), *libraries, "-o", str(exe)], check=True)
        return exe, self.image(firmware, d), pathlib.Path(firmware).stem, f"{self.name} {pathlib.Path(firmware).name}"

    def image(self, firmware, d):
        image = d / "flash.bin"
        subprocess.run([sys.executable, "-I", str(ROOT / self.name / "fwsc.py"), firmware, str(image)], check=True)
        return image

    def args(self, a): return os.environ.get("QEMU_PEDAL_ARGS", "").split()  # e.g. "-machine trace=on -D boot.log"

    def script(self, w, line, bad):
        """peek ADDR LEN: guest memory, printed"""
        if w[:1] == ["peek"] and len(w) == 3: return f"peek {w[1]} {w[2]}"


class NanoCore(QemuPedal):
    """nanocore: <firmware> is an update package (.fmu), run on the nanocore QEMU machine (nanocore/build.sh builds
    it); the SPI flash starts erased, or is FILE with --store FILE"""
    def image(self, firmware, d):
        image, self.flash = d / "nanocore.elf", d / "flash.bin"
        subprocess.run([sys.executable, "-I", str(ROOT / "nanocore/fmu.py"), firmware, str(image)], check=True)
        return image

    def args(self, a):
        """NANOCORE_TRACE=FILE: the machine logs its bring-up there with guest time (every register write, the panel's
        commands, the codec's registers, NOR commands, DMA tasks, register polls over 1 ms); NANOCORE_ABSENT=codec,...:
        those parts never answer (codec flash spienc dma i2s lcd vblank gpai usb sid adcim ble); NANOCORE_USB=SOCKET:
        the USB port, for tools/usbhost.py"""
        trace, missing, usb = (os.environ.get("NANOCORE_" + k) for k in ("TRACE", "ABSENT", "USB"))
        flash = pathlib.Path(a.store or self.flash).resolve()
        first_stage = flash.exists() and flash.open("rb").read(4) == b"AIC "    # else the .fmu's application starts directly
        return ["-machine", f"flash={flash}"] + ([] if first_stage else ["-machine", "direct=on"]) + \
            (["-machine", "trace=on", "-d", "unimp", "-D", str(pathlib.Path(trace).resolve())] if trace else []) + \
            (["-machine", f"absent={missing}"] if missing else []) + \
            (["-machine", f"usb-socket={pathlib.Path(usb).resolve()}"] if usb else [])


PEDALS = {"gp5": OpenGP5("gp5"), "gp50": OpenGP5("gp50"), "blackbox": QemuPedal("blackbox"), "nanocore": NanoCore("nanocore")}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("firmware")
    ap.add_argument("--in", dest="inp"); ap.add_argument("--tone", action="store_true")
    ap.add_argument("--out"); ap.add_argument("--script"); ap.add_argument("--seconds", type=float)
    ap.add_argument("--shots"); ap.add_argument("--control", action="append", default=[])
    ap.add_argument("--store"); ap.add_argument("--files")
    ap.add_argument("--pedal", choices=PEDALS, default="gp5")
    ap.add_argument("--gp50", dest="pedal", action="store_const", const="gp50", help="--pedal gp50")
    ap.add_argument("--controls", action="store_true", help="list the pedal's jacks and controls")
    ap.add_argument("--live", action="store_true", help="open the pedal's window and JACK audio ports")
    ap.add_argument("--demo", metavar="WAV", help="enable sample playback in the live window")
    ap.add_argument("--check", action="store_true", help="build with the address and undefined-behaviour checkers")
    a = ap.parse_args()
    if a.demo and not a.live:
        ap.error("--demo requires --live")
    pedal = PEDALS[a.pedal]
    if a.live:
        if any((a.inp, a.out, a.script, a.seconds, a.shots, a.tone, a.store, a.files, a.control)):
            ap.error("--live takes input from the window and JACK. Use offline options without --live.")
        with tempfile.TemporaryDirectory(prefix="opengp5-live-") as d:
            d = pathlib.Path(d)
            demo_args = []
            if a.demo:
                try:
                    samples, rate = read_pcm_wav(a.demo)
                except (OSError, EOFError, wave.Error) as e:
                    ap.error(f"{a.demo}: {e}")
                if not samples:
                    ap.error(f"{a.demo}: empty demo clip")
                raw = d / "demo.raw"
                raw.write_bytes(samples.tobytes())
                demo_args = [str(raw), str(rate)]
            exe, image, _, title = pedal.build(a.firmware, d, a.check, True)
            return subprocess.call([str(exe), title, *(demo_args or ["-", "0"]), str(image), *pedal.args(a)])
    script = "".join(f"0 {c}\n" for c in a.control) + (pathlib.Path(a.script).read_text() if a.script else "")
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        exe, image, ident, title = pedal.build(a.firmware, d, a.check, False)
        desc = describe(exe)
        if a.controls:
            print(f"{desc['name']}: in {desc['inputs']}; out {desc['outputs']}")
            for name, kind, lo, hi in desc["control"]: print(f"  {name:8} {kind}" + (f" {lo}..{hi}" if kind == "knob" else ""))
            return 0
        rate, nout = int(desc["rate"]), len(desc["outputs"].split())
        ev = events(script, desc["control"], pedal.script)
        samples, wav_rate = read_pcm_wav(a.inp) if a.inp else (tone(rate), rate)
        if wav_rate != rate: sys.exit(f"{a.inp} is {wav_rate} Hz and {desc['name']} runs at {rate} Hz: convert it first "
                                      f"(sox {a.inp} -r {rate} in-{rate}.wav)")
        seconds = a.seconds or (len(samples) / rate)
        out = pathlib.Path(a.out or ROOT / "build/sim" / f"{ident}.wav")
        shots = pathlib.Path(a.shots or ROOT / "build/sim" / ident)
        out.parent.mkdir(parents=True, exist_ok=True); shots.mkdir(parents=True, exist_ok=True)
        for old in shots.glob("*.p[np][gm]"): old.unlink()
        (d / "events.txt").write_text("".join(f"{t} {e}\n" for t, e in ev))
        nin = len(desc["inputs"].split())                                    # the guitar into the first input
        (d / "in.raw").write_bytes(b"".join(struct.pack("<i", v) + bytes(4 * (nin - 1)) for v in samples) if nin > 1 else samples.tobytes())
        env = dict(os.environ, ASAN_OPTIONS=os.environ.get("ASAN_OPTIONS", "abort_on_error=0"))   # (--check: report, no crash report)
        r = subprocess.run([str(exe), str(d / "events.txt"), str(d / "in.raw"), str(d / "out.raw"), str(shots), f"{seconds}",
                            str(image), *pedal.args(a)], env=env)
        if r.returncode:
            sig = -r.returncode if r.returncode < 0 else r.returncode - 256 if r.returncode > 128 else 0
            sys.exit(f"the firmware crashed (signal {abs(sig)}): run again with --check to find where"
                     if r.returncode < 0 or r.returncode > 128 else f"the simulation failed ({r.returncode})")
        pcm = array.array("i"); pcm.frombytes((d / "out.raw").read_bytes())
    with wave.open(str(out), "wb") as w:
        w.setnchannels(nout); w.setsampwidth(3); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<i", v)[1:] for v in pcm))
    peak = max((abs(v) for v in pcm), default=0) / 2 ** 31
    try:
        from PIL import Image
        for p in sorted(shots.glob("*.ppm")):
            with Image.open(p) as screen:
                screen.resize((screen.width * 4, screen.height * 4), Image.NEAREST).save(p.with_suffix(".png"))
            p.unlink()
        kind = "png"
    except ImportError:
        kind = "ppm (pip install pillow for PNG)"
    print(f"{title}: {seconds:.2f} s at {rate} Hz -> {out} (peak {20 * math.log10(peak) if peak else -999:.1f} dBFS); "
          f"screens in {shots} ({kind})")


if __name__ == "__main__":
    sys.exit(main())
