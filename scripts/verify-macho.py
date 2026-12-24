#!/usr/bin/env python3
"""Reject ELF/64-bit and verify iOS min version, armv7 executable, and signature."""
import pathlib
import struct
import sys

p = pathlib.Path(sys.argv[1])
data = p.read_bytes()
assert len(data) >= 28, "Truncated header"
magic, cpu, subtype, kind, count, length, flags = struct.unpack_from("<7I", data)
assert magic == 0xfeedface, "Not a thin 32-bit little-endian Mach-O"
assert cpu == 12 and (subtype & 0xffffff) == 9, "Not ARMv7"
assert kind == 2, "Not an executable"
assert count > 0 and 28 + length <= len(data), "Invalid load commands"
pos = 28
minimum = None
signature = False
for _ in range(count):
    cmd, size = struct.unpack_from("<2I", data, pos)
    assert size >= 8 and pos + size <= 28 + length, "Invalid load command"
    if cmd == 0x25:  # LC_VERSION_MIN_IPHONEOS
        minimum = struct.unpack_from("<I", data, pos + 8)[0]
    elif cmd == 0x32:  # LC_BUILD_VERSION
        platform, minimum_version = struct.unpack_from("<2I", data, pos + 8)
        if platform == 2:
            minimum = minimum_version
    elif cmd == 0x1d:  # LC_CODE_SIGNATURE
        offset, n = struct.unpack_from("<2I", data, pos + 8)
        signature = n > 0 and offset + n <= len(data)
    pos += size
assert minimum is not None and minimum <= 0x00090000, "Missing iOS deployment target or requires later than iOS 9.0"
assert signature, "No embedded code signature"
print(f"Verified 32-bit Mach-O ARMv7 executable, iOS {minimum >> 16}.{(minimum >> 8) & 255}, signed ({len(data):,} bytes)")
