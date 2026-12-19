#!/usr/bin/env python3
"""End-to-end check of the NANOCORE machine with stock firmware 1.2 (nanocore/NOTES.md):

  python3 nanocore/check_passthrough.py <nanocore-1.2.fmu> <flash image with the UI theme at 0x1a8000>

The pedal boots for 12 s, then 2 s of two tones go in through tools/simulate.py --pedal nanocore. The stock default
preset (no amp profile, no IR) must give the input back on the jack and both headphone sides at the firmware's fixed
x0.5 within 1e-4, 160 frames late, within one 24-bit step of the measured gain, with no late block and the
firmware's own overrun counter at 0. Prints delay, gain and error."""
import math, pathlib, re, shutil, struct, subprocess, sys, tempfile, wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
RATE, BOOT, SECONDS = 48000, 12.0, 2.0
OVERRUNS = 0x3008aa00


def pcm(path):
    with wave.open(str(path)) as w:
        n, raw = w.getnchannels(), w.readframes(w.getnframes())
    v = [struct.unpack("<i", b"\0" + raw[i:i + 3])[0] >> 8 for i in range(0, len(raw), 3)]
    return [v[c::n] for c in range(n)]


def main(fmu, flash):
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        shutil.copy(flash, d / "flash.bin")
        x = [0] * int(RATE * BOOT) + [round(0.25 * 8388607 * (math.sin(2 * math.pi * 440 * i / RATE) + 0.3 * math.sin(
            2 * math.pi * 1234.5 * i / RATE))) for i in range(int(RATE * SECONDS))]
        with wave.open(str(d / "x.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(3); w.setframerate(RATE)
            w.writeframes(b"".join(struct.pack("<i", v)[:3] for v in x))
        (d / "script.txt").write_text(f"{BOOT + SECONDS - 0.01} peek {OVERRUNS:#x} 4\n")
        r = subprocess.run([sys.executable, str(ROOT / "tools/simulate.py"), "--pedal", "nanocore", fmu, "--in",
                            str(d / "x.wav"), "--out", str(d / "y.wav"), "--store", str(d / "flash.bin"),
                            "--shots", str(ROOT / "build/sim/nanocore-passthrough"), "--script", str(d / "script.txt")],
                           capture_output=True, text=True)
        print(r.stdout + r.stderr, end="")
        if r.returncode: sys.exit("simulate.py failed")
        outs = pcm(d / "y.wav")
    peek = next((l for l in r.stdout.splitlines() if l.startswith("peek")), None)
    overruns = int.from_bytes(bytes.fromhex("".join(peek.split()[2:])), "little") if peek else -1
    late = int(re.search(r"(\d+) late", r.stderr).group(1))
    window = range(int(RATE * (BOOT + 0.2)), len(outs[0]) - 1000)
    ok = overruns == 0 and late == 0
    for name, y in zip(("jack", "phones_l", "phones_r"), outs):
        delay = min(range(0, 1024), key=lambda k: sum(abs(2 * y[i] - x[i - k]) for i in window[:2000:7]))
        gain = sum(y[i] * x[i - delay] for i in window) / sum(x[i - delay] ** 2 for i in window)
        err = max(abs(y[i] - gain * x[i - delay]) for i in window)
        print(f"{name}: delay {delay} frames, gain {gain:.6f}, max error {err:.1f} LSB of 24-bit")
        ok &= delay == 160 and abs(gain - 0.5) < 1e-4 and err <= 1
    print(f"firmware overruns {overruns}, machine late {late}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
