#!/usr/bin/env python3
"""An erased 2 MiB NANOCORE flash with the UI theme in its ui_asset partition (python3 -I nanocore/flash.py
default.uia1 out.bin). default.uia1 is assets/nanocore/default_theme/default.uia1 of ToneCommand's host.dat
(tools/host_pack/decode_host_pack.py of https://github.com/jcuhnoio/re-nanocore unpacks it). Without it the firmware draws every glyph as a box."""
import sys

UI_ASSET = 0x1a8000
flash = bytearray(b"\xff" * 0x200000)
theme = open(sys.argv[1], "rb").read()
assert theme[:4] == b"1AIU" and len(theme) <= 0x1ff000 - UI_ASSET, "not a UIA1 theme that fits ui_asset"
flash[UI_ASSET:UI_ASSET + len(theme)] = theme
open(sys.argv[2], "wb").write(flash)
