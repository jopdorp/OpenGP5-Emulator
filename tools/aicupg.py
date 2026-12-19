#!/usr/bin/env python3
"""Host side of the ArtInChip SDK's USB upgrade protocol, the one its first stage speaks as 33c3:6677
(python3 tools/aicupg.py SOCKET MEDIA PARTITION=FILE ...; MEDIA as the SDK names it, e.g. spi-nor).

Written from the SDK's device side (https://github.com/artinchip/luban-lite at 77fbe30dd2de366fae702ece84e1694153d94591,
application/baremetal/bootloader: include/aicupg.h, include/trans_rw_data.h, lib/aicupg). A bulk-only transport like USB mass storage's (a 31-byte "USBC" block saying write or read and how much,
the data, a 13-byte "USBS" status) carries "UPGC" commands and "UPGR" responses. A burn is the image info first, which
names the media, then per partition its metadata (name, size, CRC-32) and the data, read back to compare."""
import struct, sys, zlib
from usbhost import UsbHost

CBW, CSW, CMD, RESP = 0x43425355, 0x53425355, 0x43475055, 0x52475055
WRITE, READ = 1, 2
SET_UPG_END, SET_FWC_META, SEND_FWC_DATA, READ_FWC_DATA = 0x0b, 0x10, 0x12, 0x18


class UpgradeError(Exception):
    pass


class Aicupg:
    def __init__(self, host, config):
        """config: the configuration descriptor; the first bulk IN and OUT endpoints carry the protocol"""
        eps = [config[i + 2] for i in range(len(config) - 6) if config[i] == 7 and config[i + 1] == 5 and config[i + 3] & 3 == 2]
        self.h, self.tag = host, 0
        self.ep_in = next(e & 0xf for e in eps if e & 0x80)
        self.ep_out = next(e for e in eps if not e & 0x80)

    def transfer(self, command, data_or_length):
        """one transport round: the block, the data either way, the status; returns the data read"""
        read = isinstance(data_or_length, int)
        length = data_or_length if read else len(data_or_length)
        self.tag += 1
        self.h.write(self.ep_out, struct.pack("<IIIBBBB15x", CBW, self.tag, length, 0x80 if read else 0, 0, 16, command), 512)
        got = self.h.read(self.ep_in, length, 512) if read else self.h.write(self.ep_out, data_or_length, 512)
        csw = self.h.read(self.ep_in, 13, 512)
        if read and len(got) != length or len(csw) != 13:
            raise UpgradeError(f"short read: {len(got) if read else '-'} of {length}, status {len(csw)} of 13")
        sig, tag, rest, status = struct.unpack("<IIIB", csw)
        if sig != CSW or tag != self.tag or status:
            raise UpgradeError(f"transport status {status}, {rest} bytes not moved")
        return got

    def command(self, cmd, data=b""):
        """a command and its response; returns the response's data"""
        head = struct.pack("<IBBBBI", CMD, 1, 1, cmd, 0, len(data))
        self.transfer(WRITE, head + struct.pack("<I", sum(struct.unpack("<III", head)) & 0xffffffff))
        if data:
            self.transfer(WRITE, data)                          # its own round: the device takes a header alone
        resp = self.transfer(READ, 16)
        magic, _, _, answered, status, n, check = struct.unpack("<IBBBBII", resp)
        if magic != RESP or answered != cmd or check != sum(struct.unpack("<III", resp[:12])) & 0xffffffff or status:
            raise UpgradeError(f"command {cmd:#x} failed: response to {answered:#x}, status {status}")
        return self.transfer(READ, n) if n else b""

    def send(self, name, partition, data):
        meta = struct.pack("<8s64s64sIIII64s", b"META", name.encode(), partition.encode(), 0, len(data),
                           zlib.crc32(data), 0, b"required,burn,mtd")
        self.command(SET_FWC_META, meta.ljust(512, b"\0"))
        self.command(SEND_FWC_DATA, data)

    def verify(self, media, partition, data):
        """read the partition's first len(data) bytes back (struct media_partition, RV32 layout)"""
        where = struct.pack("<64sI4x144sQQ8x64s", media.encode(), 0, partition.encode(), 0, len(data), b"")
        if self.command(READ_FWC_DATA, where) != data:
            raise UpgradeError(f"{partition}: what was written does not read back")

    def burn(self, media, parts):
        """parts: (partition, data) pairs, written in order"""
        self.send("image.info", "", struct.pack("<8s64s64s64s64sI64s4I", b"INFO", b"", b"", b"", media.encode(), 0, b"", 0, 0, 0, 0))
        for partition, data in parts:
            self.send("image." + partition, partition, data)
            self.verify(media, partition, data)
            print(f"{self.h.frame()} ms: {partition}: {len(data)} bytes, crc32 {zlib.crc32(data):08x}, read back", flush=True)
        self.command(SET_UPG_END, struct.pack("<I32x", 32))


if __name__ == "__main__":
    h = UsbHost(sys.argv[1], timeout=600)
    device, config = h.enumerate()
    if struct.unpack("<HH", device[8:12]) != (0x33c3, 0x6677):
        sys.exit("not the SDK upgrade device")
    parts = [a.split("=", 1) for a in sys.argv[3:]]
    Aicupg(h, config).burn(sys.argv[2], [(p, open(f, "rb").read()) for p, f in parts])
