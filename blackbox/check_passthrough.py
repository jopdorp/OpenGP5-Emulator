#!/usr/bin/env python3
"""End-to-end check of the BlackBox machine with Disposition's passthrough build
(https://github.com/guysoft/disposition-mvave-blackbox-pedal, `make` with its default MODE=passthrough; the build
directory has both files):

  python3 blackbox/check_passthrough.py <build dir with disposition-v17-passthrough-960.fwsc and app.symbols>

A 2 s two-tone WAV goes in through tools/simulate.py --pedal blackbox; the output must be the input, delayed, at
the firmware's gain (MASTER up: 32768/32768, so unity), and the firmware's own counters must show no fault and no
late block. Prints the delay, gain, error, the counters and where the screen went."""
import math, pathlib, re, struct, subprocess, sys, tempfile, wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
RATE, SECONDS = 44118, 2.0


def pcm(path):
    with wave.open(str(path)) as w:
        n, raw = w.getnchannels(), w.readframes(w.getnframes())
    return [struct.unpack("<i", b"\0" + raw[i:i + 3])[0] >> 8 for i in range(0, len(raw), 3 * n)]


def main(build):
    build = pathlib.Path(build)
    symbols = {m[1]: int(m[0], 16) for m in re.findall(r"^([0-9a-f]{8}) .* ([A-Za-z_]\w*)$", (build / "app.symbols").read_text(), re.M)}
    counters = ("audio_blocks", "audio_fault", "audio_late", "audio_max")
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        x = [round(0.25 * 8388607 * (math.sin(2 * math.pi * 440 * i / RATE) + 0.3 * math.sin(2 * math.pi * 1234.5 * i / RATE)))
             for i in range(int(RATE * SECONDS))]
        with wave.open(str(d / "x.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(3); w.setframerate(RATE)
            w.writeframes(b"".join(struct.pack("<i", v)[:3] for v in x))
        (d / "script.txt").write_text("".join(f"{SECONDS - 0.01} peek {symbols[c]:#x} 4\n" for c in counters))
        r = subprocess.run([sys.executable, str(ROOT / "tools/simulate.py"), "--pedal", "blackbox",
                            str(build / "disposition-v17-passthrough-960.fwsc"), "--in", str(d / "x.wav"),
                            "--out", str(d / "y.wav"), "--shots", str(ROOT / "build/sim/blackbox-passthrough"),
                            "--script", str(d / "script.txt")], capture_output=True, text=True)
        print(r.stdout + r.stderr, end="")
        if r.returncode: sys.exit("simulate.py failed")
        y = pcm(d / "y.wav")
    peeks = [int.from_bytes(bytes.fromhex("".join(l.split()[2:])), "little") for l in r.stdout.splitlines() if l.startswith("peek")]
    fw = dict(zip(counters, peeks))
    start = next((i for i, v in enumerate(y) if v), None)           # the firmware unmutes once it runs
    if start is None: sys.exit("FAIL: the output is silent")
    window = range(start + 1000, len(y) - 1000)
    delay = min(range(0, 2048), key=lambda k: sum(abs(y[i] - x[i - k]) for i in window[:2000:7]))
    sxy = sum(y[i] * x[i - delay] for i in window); sxx = sum(x[i - delay] ** 2 for i in window)
    gain = sxy / sxx
    err = max(abs(y[i] - x[i - delay]) for i in window)
    late = int(re.search(r"(\d+) late", r.stderr).group(1))
    print(f"delay {delay} frames, gain {gain:.6f}, max error {err} LSB of 24-bit over {len(window)} frames, "
          f"firmware {fw}, machine late {late}")
    ok = abs(gain - 1) < 1e-4 and err <= 1 and fw["audio_fault"] == 0 and fw["audio_late"] == 0 and late == 0 and fw["audio_blocks"] > 500
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 2: sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
