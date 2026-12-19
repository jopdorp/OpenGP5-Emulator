#!/usr/bin/env python3
"""End-to-end check of the NANOCORE update (python3 nanocore/check_update.py <flash with a first stage> <os.itb>).

A copy of the flash boots without a kept RTC; nanocore/update.py sends the restart SysEx to the running application
and burns os.itb, which must differ from the os already there, through the first stage. The NOR must then hold it
byte for byte and the next power-on must boot it: the application on USB and its start confirmed (boot counter 0)."""
import pathlib, shutil, signal, struct, subprocess, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from usbhost import UsbHost
from aicupg import Aicupg
from update import APP, ids, upgrade_mode
from flash import OS

QEMU = pathlib.Path("~/.cache/nanocore-qemu/build/qemu-system-riscv32").expanduser()


def power_on(flash, sock):
    return subprocess.Popen([QEMU, "-M", f"nanocore,flash={flash},usb-socket={sock}", "-icount", "shift=1,sleep=off",
                             "-display", "none", "-monitor", "none", "-serial", "none", "-nodefaults"])


def main(flash, new):
    new = pathlib.Path(new).read_bytes()
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        shutil.copy(flash, d / "flash.bin")
        assert (d / "flash.bin").read_bytes()[OS:OS + len(new)] != new, "os already holds this image"
        q = power_on(d / "flash.bin", d / "usb")
        try:
            h = UsbHost(str(d / "usb"), timeout=600)
            Aicupg(h, upgrade_mode(h)).burn("spi-nor", [("os", new)])
        finally:
            q.send_signal(signal.SIGKILL); q.wait()
        if (d / "flash.bin").read_bytes()[OS:OS + len(new)] != new:
            sys.exit("FAIL: os in NOR is not the image burned")
        q = power_on(d / "flash.bin", d / "usb")
        try:
            h = UsbHost(str(d / "usb"), timeout=600)
            device, _ = h.enumerate()
            h.wait(h.frame() + 6500)
        finally:
            q.send_signal(signal.SIGKILL); q.wait()
        count = (d / "flash.bin.rtc").read_bytes()[0x108] & 3
        if ids(device) != APP or count:
            sys.exit(f"FAIL: next power-on %04x:%04x, boot counter {count}" % ids(device))
    print("PASS: burned, read back, NOR holds the new os, it boots and confirms")


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit(__doc__)
    main(*sys.argv[1:])
