#!/usr/bin/env python3
"""Update the NANOCORE over USB (python3 nanocore/update.py SOCKET os.itb [PARTITION=FILE ...]).

The application restarts into the first stage's USB upgrade mode on the SysEx F0 7D 44 46 55 01 F7 over USB MIDI;
a pedal already in upgrade mode (reboot reason, or three unconfirmed starts) is updated as it is. The first stage
then takes the SDK's upgrade protocol (tools/aicupg.py); a FILE alone goes to the os partition."""
import pathlib, struct, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
from usbhost import UsbHost
from aicupg import Aicupg

APP, UPGRADE = (0x33c3, 0x1301), (0x33c3, 0x6677)


def ids(device):
    return struct.unpack("<HH", device[8:12])


def upgrade_mode(h):
    """the configuration descriptor of the first stage's upgrade device, restarting the application into it first"""
    device, config = h.enumerate()
    if ids(device) == APP:
        h.wait(h.frame() + 6500)                                # this boot confirmed (5.8 s after it), its screen up
        h.write(next(config[i + 2] for i in range(len(config) - 6) if config[i] in (7, 9) and config[i + 1] == 5
                     and config[i + 3] & 3 == 2 and not config[i + 2] & 0x80),
                bytes([4, 0xf0, 0x7d, 0x44, 4, 0x46, 0x55, 1, 5, 0xf7, 0, 0]), 64)
        print(f"{h.frame()} ms: restart SysEx sent", flush=True)
        h.wait(h.frame() + 300)
        device, config = h.enumerate()
    if ids(device) != UPGRADE:
        sys.exit("%04x:%04x is not the NANOCORE in upgrade mode" % ids(device))
    print(f"{h.frame()} ms: upgrade device 33c3:6677", flush=True)
    return config


if __name__ == "__main__":
    h = UsbHost(sys.argv[1], timeout=600)
    parts = [a.split("=", 1) if "=" in a else ("os", a) for a in sys.argv[2:]]
    Aicupg(h, upgrade_mode(h)).burn("spi-nor", [(p, pathlib.Path(f).read_bytes()) for p, f in parts])
    print(f"{h.frame()} ms: done", flush=True)
