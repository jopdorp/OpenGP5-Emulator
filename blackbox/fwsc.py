#!/usr/bin/env python3
"""A BlackBox update package (.fwsc) -> the 1 MiB flash image, as stored on the chip, that the QEMU machine boots.

  python3 -I blackbox/fwsc.py PACKAGE.fwsc OUT.bin

The package format (JieLi UFW, ENC stream cipher) is the one Disposition's (https://github.com/guysoft/disposition-mvave-blackbox-pedal)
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


def main(src, dst):
    image = flash_bin(open(src, "rb").read())
    open(dst, "wb").write(image + b"\xff" * (0x100000 - len(image)))


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit(__doc__)
    main(*sys.argv[1:])
