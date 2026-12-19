#!/usr/bin/env python3
"""A scriptable USB host for an emulated pedal's device controller (python3 tools/usbhost.py SOCKET [enumerate]).

The machine's controller model listens on SOCKET and takes one packet per request: {op, endpoint, length LE16, data}
with op 0 bus reset, 1 SETUP, 2 OUT, 3 IN, 4 the frame count; it answers {status, length LE16, data} with status 0 ACK, 1 NAK, 2 STALL.
Packet level, no bus timing: a NAK means the firmware has not armed the endpoint yet, so the host asks again."""
import socket, struct, sys, time

RESET, SETUP, OUT, IN, FRAME = range(5)
ACK, NAK, STALL = range(3)


class Stall(Exception):
    pass


class UsbHost:
    def __init__(self, path, timeout=60):
        self.timeout, self.mps0 = timeout, 64
        end = time.time() + timeout
        while True:
            try:
                self.s = socket.socket(socket.AF_UNIX); self.s.connect(path); break
            except OSError:
                if time.time() > end: raise
                time.sleep(0.2)

    def _recv(self, n):
        b = b""
        while len(b) < n:
            c = self.s.recv(n - len(b))
            if not c: raise ConnectionError("the machine closed the USB socket")
            b += c
        return b

    def packet(self, op, ep=0, data=b""):
        """one packet, retried while the device NAKs; returns the IN data"""
        end = time.time() + self.timeout
        while True:
            self.s.sendall(struct.pack("<BBH", op, ep, len(data)) + data)
            status, n = struct.unpack("<BH", self._recv(3))
            reply = self._recv(n)
            if status == ACK: return reply
            if status == STALL: raise Stall(f"endpoint {ep} stalled")
            if time.time() > end: raise TimeoutError(f"endpoint {ep} NAKs for {self.timeout} s (op {op})")
            time.sleep(0.002)

    def frame(self):
        """the bus's frame count: milliseconds of the pedal's own time"""
        return struct.unpack("<I", self.packet(FRAME))[0]

    def wait(self, ms):
        """until the pedal's clock reaches ms"""
        while self.frame() < ms: time.sleep(0.05)

    def reset(self):
        self.packet(RESET)

    def control(self, request_type, request, value=0, index=0, data_or_length=0):
        """a control transfer on endpoint 0: returns the IN data stage, or sends data_or_length when it is bytes"""
        out = isinstance(data_or_length, (bytes, bytearray))
        length = len(data_or_length) if out else data_or_length
        self.packet(SETUP, 0, struct.pack("<BBHHH", request_type, request, value, index, length))
        if request_type & 0x80:
            got = self.read(0, length, self.mps0)
            self.packet(OUT, 0)                                 # status stage
            return got
        if out:
            self.write(0, bytes(data_or_length), self.mps0)
        self.packet(IN, 0)                                      # status stage
        return b""

    def read(self, ep, length, mps):
        """IN packets from ep until length bytes or a short packet"""
        got = b""
        while len(got) < length:
            p = self.packet(IN, ep)
            got += p
            if len(p) < mps: break
        return got

    def write(self, ep, data, mps):
        """OUT packets to ep, mps bytes each"""
        for i in range(0, len(data), mps):
            self.packet(OUT, ep, data[i:i + mps])

    def descriptor(self, kind, index=0, length=255, lang=0):
        return self.control(0x80, 6, kind << 8 | index, lang, length)

    def enumerate(self, address=1, configuration=1):
        """reset, device descriptor, address, the whole configuration descriptor, configuration; returns both"""
        self.reset()
        self.mps0 = self.descriptor(1, length=8)[7]
        self.control(0x00, 5, address)
        device = self.descriptor(1, length=18)
        total = struct.unpack("<H", self.descriptor(2, length=9)[2:4])[0]
        config = self.descriptor(2, length=total)
        self.control(0x00, 9, configuration)
        return device, config

    def string(self, index):
        if not index: return ""
        return self.descriptor(3, index, lang=0x0409)[2:].decode("utf-16-le", "replace")


def describe(host, device, config):
    """the descriptors as text, one line each"""
    vid, pid = struct.unpack("<HH", device[8:12])
    lines = [f"device {vid:04x}:{pid:04x} usb {device[3]}.{device[2]:02x} class {device[4]:02x} ep0 {device[7]} "
             f"'{host.string(device[14])}' '{host.string(device[15])}' '{host.string(device[16])}'"]
    i = 0
    while i < len(config) and config[i]:
        d = config[i:i + config[i]]
        if d[1] == 2: lines.append(f"configuration {d[5]}: {d[4]} interfaces, attributes {d[7]:02x}, {d[8] * 2} mA")
        elif d[1] == 4: lines.append(f"  interface {d[2]} alt {d[3]}: class {d[5]:02x}/{d[6]:02x}, {d[4]} endpoints")
        elif d[1] == 5: lines.append(f"    endpoint {d[2]:02x}: type {d[3] & 3}, {struct.unpack('<H', d[4:6])[0]} bytes, interval {d[6]}")
        i += config[i]
    return "\n".join(lines)


if __name__ == "__main__":
    h = UsbHost(sys.argv[1])
    print(describe(h, *h.enumerate()))
