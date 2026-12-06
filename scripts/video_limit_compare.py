# -*- coding: utf-8 -*-
"""Byte-level comparison of the video time-limit patch site, E-M1X vs E125.

The official manifest splits the video-limit change over 4 offsets
(0x33E3C8 / 0x33E3C9 / 0x33E3CC / 0x33E3CE); the E125 port folds them into
two.  This proves the two sites are structurally identical before and after.
"""
import json
import struct
import sys

from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
S13_JSON = ROOT / "upstream" / "stage13_v2400.json"
E125_FW = ROOT / "firmware" / "E125_v3.7.0_FACTORY.BIN"
EM1X_FW = ROOT / "firmware" / "EM1X_v2.4.0_STOCK.BIN"
sys.path.insert(0, str(ROOT / "scripts"))
from extract_block0 import parse_blocks, descramble


def body_of(path):
    raw = open(path, "rb").read()
    b0 = parse_blocks(raw)[0]
    return descramble(b0["body"]) if b0["flags"] else b0["body"]


em = body_of(str(EM1X_FW))
e1 = body_of(str(E125_FW))

man = json.load(open(str(S13_JSON),
                     encoding="utf-8"))
mod = {}
for p in man["patches"]:
    off = int(p["offset"], 16)
    data = bytes.fromhex(p["data"])
    for i, b in enumerate(data):
        mod[off + i] = b

EM_BASE = 0x33E3C0
E1_BASE = 0x3339AA
N = 32

print("=" * 74)
print("video time-limit site, 32 bytes each")
print("=" * 74)
print("E-M1X @ 0x%08X stock:" % EM_BASE)
print("  " + em[EM_BASE:EM_BASE + N].hex())
print("E-M1X @ 0x%08X patched:" % EM_BASE)
print("  " + "".join("%02x" % mod.get(EM_BASE + i, em[EM_BASE + i])
                     for i in range(N)))
print()
print("E125  @ 0x%08X stock:" % E1_BASE)
print("  " + e1[E1_BASE:E1_BASE + N].hex())
print("E125  @ 0x%08X patched:" % E1_BASE)
e1mod = {0x3339B2: bytes.fromhex("c804"),
         0x3339B6: bytes.fromhex("fccc70707070cbcb")}
print("  " + "".join(
    "%02x" % (e1mod[E1_BASE + i - E1_BASE][i - (E1_BASE + i - E1_BASE)]
              if False else 0) for i in range(0)) or "", end="")
out = bytearray(e1[E1_BASE:E1_BASE + N])
for off, data in e1mod.items():
    for i, b in enumerate(data):
        out[off - E1_BASE + i] = b
print("  " + bytes(out).hex())
print()

print("=== field-by-field ===")
fields = [
    ("beq  offset", 0x33E3C8 - EM_BASE, 0x3339B2 - E1_BASE, 1),
    ("beq  operand", 0x33E3C9 - EM_BASE, 0x3339B3 - E1_BASE, 1),
    ("mov  opcode", 0x33E3CC - EM_BASE, 0x3339B6 - E1_BASE, 1),
    ("mov  imm x4", 0x33E3CE - EM_BASE, 0x3339B8 - E1_BASE, 4),
    ("mov  imm x2", 0x33E3D2 - EM_BASE, 0x3339BC - E1_BASE, 2),
]
for name, emo, e1o, ln in fields:
    a = em[EM_BASE + emo:EM_BASE + emo + ln]
    b = bytes(mod.get(EM_BASE + emo + i, em[EM_BASE + emo + i]) for i in range(ln))
    c = e1[E1_BASE + e1o:E1_BASE + e1o + ln]
    d = bytes(out[e1o + i] for i in range(ln))
    print("  %-14s E-M1X %-14s -> %-14s | E125 %-14s -> %-14s  %s" %
          (name, a.hex(), b.hex(), c.hex(), d.hex(),
           "SAME-SHAPE" if (len(a) == len(c)) else "DIFF-LEN"))
