#!/usr/bin/env python3
"""A 2 MiB NANOCORE flash (python3 -I nanocore/flash.py default.uia1 out.bin [bootloader.bin d13x.pbp os.itb]).

default.uia1 goes into ui_asset: assets/nanocore/default_theme/default.uia1 of ToneCommand's host.dat
(tools/host_pack/decode_host_pack.py of https://github.com/jcuhnoio/re-nanocore unpacks it). Without it the firmware
draws every glyph as a box. With a first stage (nanocore/build.sh builds the SDK's bootloader.bin and fetches the PBP)
and a plaintext application FIT (nanocore/fmu.py in.fmu os.itb), spl gets the boot image the boot ROM reads and os the
FIT, so the machine boots ROM -> first stage -> application; everything else stays erased.

The boot image follows d13x-doc ic/brom/boot_image_format: a 256-byte header, the loader, private data (here only the
partition table the SDK loader reads from it), the PBP, a 256-byte MD5 area, and a 32-bit sum over the whole image of
0xffffffff. It loads whole at 0x30100000 and runs at +0x100, as the SDK's image_cfg.json for D13x packs it."""
import hashlib, itertools, json, pathlib, struct, sys

SIZES = {n: int(p["size"][:-1]) * 1024 for n, p in
         json.loads((pathlib.Path(__file__).parent / "spl/image_cfg.json").read_text())["spi-nor"]["partitions"].items()}
OFFSET = dict(zip(SIZES, itertools.accumulate(SIZES.values(), initial=0)))
SPL, OS, UI_ASSET, END = OFFSET["spl"], OFFSET["os"], OFFSET["ui_asset"], sum(SIZES.values())
PARTS = ("spi0.0:" + ",".join(f"{size // 1024}k({n})" for n, size in SIZES.items()) + "\0").encode()
LOAD = 0x30100000


def pad(b, n, fill=b"\0"): return b + fill * (-len(b) % n)


def boot_image(loader, pbp):
    priv = struct.pack("<II", 0x41490005, len(pad(PARTS, 4))) + pad(PARTS, 4) + struct.pack("<I", 0x4149ffff)
    body = pad(loader, 256)
    priv_off = 256 + len(body)
    body = pad(body + priv, 16)
    pbp_off = 256 + len(body)
    body = pad(body + pbp, 256)
    sig_off = 256 + len(body)
    head = struct.pack("<18I", 0x00010001, sig_off + 256, 0, len(loader), LOAD, LOAD + 256, 0, 0, sig_off, 16,
                       0, 0, 0, 0, priv_off, len(priv), pbp_off, len(pbp))
    head = pad(head, 248)
    img = bytearray(b"AIC " + bytes(4) + head + body + pad(hashlib.md5(head + body).digest(), 256))
    struct.pack_into("<I", img, 4, ~sum(struct.unpack(f"<{len(img) // 4}I", img)) & 0xffffffff)
    return bytes(img)


def main(theme, out, loader=None, pbp=None, fit=None):
    flash = bytearray(b"\xff" * END)
    theme = open(theme, "rb").read()
    assert theme[:4] == b"1AIU" and len(theme) <= SIZES["ui_asset"], "not a UIA1 theme that fits ui_asset"
    flash[UI_ASSET:UI_ASSET + len(theme)] = theme
    if loader:
        img = boot_image(open(loader, "rb").read(), open(pbp, "rb").read())
        assert len(img) <= 128 * 1024, "the boot ROM reads a first stage of at most 128 KiB"
        fit = open(fit, "rb").read()
        assert fit[:4] == b"\xd0\x0d\xfe\xed" and len(fit) <= SIZES["os"], "not a FIT that fits os"
        flash[SPL:SPL + len(img)] = img
        flash[OS:OS + len(fit)] = fit
    open(out, "wb").write(flash)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 6): sys.exit(__doc__)
    main(*sys.argv[1:])
