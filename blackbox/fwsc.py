#!/usr/bin/env python3
"""A BlackBox update package (.fwsc) or a bare app.bin -> the plaintext 1 MiB flash image the QEMU machine boots.

  python3 -I blackbox/fwsc.py IMAGE OUT.bin      prints the app base (0x4000 V17/V20, 0x6000 V23)

The package format (JieLi UFW, ENC stream cipher, SFC cipher with chip key 0x980F) is the one Disposition's
vendor/platform/tools/blackbox_pkg.py and fm1pkg_make.py read; this only decodes, checking the CRCs on the way.
Reads the file as data, never runs anything from it."""
import struct, sys


def crc16(data, crc=0):
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def enc(buf, off, size, key=0xFFFF):
    for i in range(size):
        buf[off + i] ^= key & 0xFF
        key = ((key << 1) ^ (0x1021 if key & 0x8000 else 0)) & 0xFFFF


def check(ok, why):
    if not ok: sys.exit(f"fwsc: {why}")


def flash_bin(raw):
    """the UFW container's flash.bin: 20 rows of 48 bytes carry a product-name byte each"""
    logical = bytearray(b"".join(raw[i * 48:i * 48 + 47] for i in range(20)) + raw[960:])
    hdr = logical[:64]
    enc(hdr, 0, 64)
    hcrc, _, _, count = struct.unpack_from("<HHIH", hdr)
    check(hdr[16:22] == b"AC791N" and crc16(hdr[2:]) == hcrc, "not an AC791N UFW package")
    for i in range(count):
        e = logical[64 + i * 80:144 + i * 80]
        enc(e, 0, 80)
        typ, _, crc, _, off, size = struct.unpack_from("<HHHHII", e)
        if typ == 0:
            data = bytes(logical[off:off + size])
            check(crc16(data) == crc, "flash.bin CRC")
            return data
    check(False, "no flash.bin")


def plaintext(flash):
    top = bytearray(flash[:160])
    for off in range(0, 160, 32):
        enc(top, off, 32)
    base = next(int.from_bytes(top[o + 4:o + 8], "little") for o in range(32, 160, 32)
                if top[o + 16:o + 28] == b"app_dir_head")
    area = bytearray(flash[base:])
    for i in range(0, len(area), 32):                      # SFC: ENC per 32 bytes, key ^ (offset >> 2)
        enc(area, i, min(32, len(area) - i), 0x980F ^ (i >> 2))
    check(area[16:29] == b"app_area_head" and crc16(area[2:32]) == int.from_bytes(area[:2], "little"),
          "app area does not decrypt with key 0x980F")
    return base, flash[:base] + bytes(area)


def main(src, dst):
    raw = open(src, "rb").read()
    if raw[:4] == b"\x04\x81\x80\x00":                      # a bare open app.bin (goto +4; rts)
        base, image = 0x4000, b"\xff" * 0x4120 + raw
    else:
        base, image = plaintext(flash_bin(raw))
    open(dst, "wb").write(image + b"\xff" * (0x100000 - len(image)))
    print(hex(base))


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit(__doc__)
    main(*sys.argv[1:])
