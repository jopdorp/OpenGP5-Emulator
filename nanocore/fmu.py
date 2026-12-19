#!/usr/bin/env python3
"""NanoCore .fmu -> ELF of the FIT segments, for QEMU's loader (python3 -I nanocore/fmu.py in.fmu out.elf), or
-> the plaintext FIT the os partition holds (out.itb).

LUM0 header, SHA256-counter XOR stream over the payload, plaintext CRC32 trailer; the payload is a U-Boot FIT
whose images load at their 'load' address. Format and KEY as published by https://github.com/jcuhnoio/re-nanocore in
docs/firmware-format.txt and docs/firmware-decoding.txt (also tools/firmware_decode/decode.py there).
The signatures are not checked: the CRC and the FIT parse are enough to know the decode is right."""
import hashlib, struct, sys, zlib

KEY = bytes.fromhex("125a6c3e9bc107a4d2ff348955aae119c7425d2b800f6397182c4e713bd5e8f0")


def payload(fmu):
    assert fmu[:5] == b"LUM0\x02" and int.from_bytes(fmu[6:8], "little") == 0x1301, "not a NanoCore LUM0 package"
    size = struct.unpack_from("<I", fmu, 12)[0]
    start = 37 + fmu[36]
    nonce, enc = fmu[20:36], fmu[start:start + size]
    stream = b"".join(hashlib.sha256(KEY + nonce + struct.pack("<Q", i)).digest() for i in range((size + 31) // 32))
    plain = bytes(a ^ b for a, b in zip(enc, stream))
    assert zlib.crc32(plain) == int.from_bytes(fmu[start + size:start + size + 4], "little"), "payload CRC32 mismatch"
    return plain


def fit_segments(blob):
    _, total, off_struct, off_str = struct.unpack_from(">4I", blob)
    pos, path, props = off_struct, [], {}
    while True:
        tok = struct.unpack_from(">I", blob, pos)[0]; pos += 4
        if tok == 1:
            end = blob.index(b"\0", pos); path.append(blob[pos:end].decode()); pos = (end + 4) & ~3
        elif tok == 2: path.pop()
        elif tok == 3:
            n, name = struct.unpack_from(">II", blob, pos); pos += 8
            key = blob[off_str + name:blob.index(b"\0", off_str + name)].decode()
            props.setdefault("/".join(path), {})[key] = blob[pos:pos + n]; pos = (pos + n + 3) & ~3
        elif tok == 9: break
    u32 = lambda v: int.from_bytes(v, "big")
    segs, entry = [], None
    for node, p in props.items():
        if node.startswith("/images/") and node.count("/") == 2 and "load" in p:
            off = u32(p["data-position"]) if "data-position" in p else total + u32(p["data-offset"])
            segs.append((u32(p["load"]), blob[off:off + u32(p["data-size"])]))
            entry = u32(p["entry"])
    return sorted(segs), entry


def elf(segs, entry):
    hdr = 52 + 32 * len(segs)
    out, ph, off = bytearray(), b"", hdr
    for addr, data in segs:
        ph += struct.pack("<8I", 1, off, addr, addr, len(data), len(data), 7, 4)
        off += len(data)
    out += struct.pack("<16sHHIIIIIHHHHHH", b"\x7fELF\x01\x01\x01" + bytes(9), 2, 243, 1, entry, 52, 0, 0x5,
                       52, 32, len(segs), 40, 0, 0)
    return bytes(out + ph + b"".join(d for _, d in segs))


if __name__ == "__main__":
    fit = payload(open(sys.argv[1], "rb").read())
    if sys.argv[2].endswith(".itb"):
        open(sys.argv[2], "wb").write(fit); sys.exit()
    segs, entry = fit_segments(fit)
    for addr, data in segs: print(f"segment {addr:#010x} {len(data)} B")
    print(f"entry {entry:#010x}")
    open(sys.argv[2], "wb").write(elf(segs, entry))
