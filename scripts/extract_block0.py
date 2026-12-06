# -*- coding: utf-8 -*-
"""Extract block0 descrambled plain body from an Olympus firmware BIN.

Usage:
    python extract_block0.py <firmware.BIN> <out.bin>
"""
import os
import struct
import sys

HEAD = 0x20
SCRAMBLE_PERM = [2, 0, 3, 1, 5, 7, 4, 6, 11, 10, 9, 8, 14, 12, 13, 15]
INV_PERM = [0] * 16
for _i, _k in enumerate(SCRAMBLE_PERM):
    INV_PERM[_k] = _i


def _shuffle(data: bytes, perm) -> bytes:
    out = bytearray(len(data))
    for i in range(0, len(data), 16):
        for j in range(16):
            out[i + j] = data[i + perm[j]]
    return bytes(out)


def descramble(body: bytes) -> bytes:
    return bytes(b ^ 0xFF for b in _shuffle(body, INV_PERM))


def scramble(body: bytes) -> bytes:
    return bytes(b ^ 0xFF for b in _shuffle(body, SCRAMBLE_PERM))


def parse_blocks(data: bytes):
    off = 0
    blocks = []
    while off < len(data):
        head = data[off:off + HEAD]
        body_len = struct.unpack("<I", head[0x0C:0x10])[0]
        flags = struct.unpack("<H", head[0x14:0x16])[0]
        body = data[off + HEAD: off + HEAD + body_len]
        tail = data[off + HEAD + body_len: off + 2 * HEAD + body_len]
        blocks.append({"head": head, "body": body, "tail": tail,
                       "flags": flags, "body_len": body_len, "file_off": off})
        off += 2 * HEAD + body_len
    return blocks


def main():
    src, dst = sys.argv[1], sys.argv[2]
    data = open(src, "rb").read()
    blocks = parse_blocks(data)
    print(f"file {src}: {len(data):,} bytes, {len(blocks)} blocks")
    for i, b in enumerate(blocks):
        plain = descramble(b["body"]) if b["flags"] else b["body"]
        print(f"  block {i}: flags=0x{b['flags']:04x} body_len={b['body_len']:,} "
              f"file_off=0x{b['file_off']:08x} head0={b['head'][:8].hex()}")
        if i == 0:
            open(dst, "wb").write(plain)
            print(f"    -> wrote {dst} ({len(plain):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
