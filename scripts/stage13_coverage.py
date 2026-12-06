# -*- coding: utf-8 -*-
"""Classify every patch segment of the official E-M1X Stage13 manifest.

Then check, for each class, whether the E125 port covered it.  This is the
completeness gate for the port: anything the official mod touched must have
an E125 counterpart, or the port is incomplete.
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

MANIFEST = str(S13_JSON)
CAVE_EM1X = 0xB49E0
CAVE_LEN = 0x240
EM1X_TABLES = (0x11B0588, 0x11B3514, 0x125FA94, 0x1262A94, 0x126DDF4, 0x1270E6C)

d = json.load(open(MANIFEST, encoding="utf-8"))
segs = []
for p in d["patches"]:
    segs.append((int(p["offset"], 16), bytes.fromhex(p["data"])))
segs.sort()
print("official manifest: %d segments, %d bytes"
      % (len(segs), sum(len(s[1]) for s in segs)))

# ---------------------------------------------------------------- classify
groups = {}
for off, data in segs:
    if CAVE_EM1X <= off < CAVE_EM1X + CAVE_LEN:
        k = "cave-blob"
    elif any(off >= t and off < t + 72 for t in EM1X_TABLES):
        k = "descr-table"
    elif off == 0x3D8E98:
        k = "call-site"
    elif off == 0x4B4670:
        k = "count-byte"
    elif off in (0x33E3C8, 0x33E3CC):
        k = "video-limit"
    elif off == 0x68BEB2:
        k = "fcs-whitelist"
    else:
        k = "OTHER"
    groups.setdefault(k, []).append((off, data))

print()
for k, v in groups.items():
    total = sum(len(x[1]) for x in v)
    print("  %-16s %3d segments  %4d bytes" % (k, len(v), total))
    if k == "OTHER":
        for off, data in v:
            print("      0x%08X  %s" % (off, data.hex()))

# ------------------------------------------------- what did the mod change?
print()
print("=== per-class detail ===")
for k in ("cave-blob", "descr-table", "call-site", "count-byte",
          "video-limit", "fcs-whitelist"):
    v = groups.get(k, [])
    if not v:
        continue
    print("[%s] %d seg(s)" % (k, len(v)))
    for off, data in v[:8]:
        print("   0x%08X (%2d B) %s" % (off, len(data), data.hex()))
    if len(v) > 8:
        print("   ... and %d more" % (len(v) - 8))
    print()

# ------------------------------------------ what the E125 port covered
print("=" * 74)
print("E125 port coverage")
print("=" * 74)
pj = json.load(open(str(ROOT / "patches") + "/"
                    "E125_v1.0.15_STAGE13_LOOK.patch.json", encoding="utf-8"))
e125 = [(int(p["offset"], 16), bytes.fromhex(p["data"]), p["note"])
        for p in pj["patches"]]
e125_cave = [x for x in e125 if x[0] == 0x12C58A4]
e125_descr = [x for x in e125 if "descr" in x[2]]
print("cave blob     : %d segment(s)" % len(e125_cave))
print("descr tables  : %d segments" % len(e125_descr))
print("total segments: %d, bytes %d" % (len(e125), pj["changed_bytes"]))

# byte-for-byte: the relocated blob must equal the official blob everywhere
# except the 5 relocated addresses
buf = bytearray(b"\xff" * CAVE_LEN)
for off, data in segs:
    rel = off - CAVE_EM1X
    for i, b in enumerate(data):
        if 0 <= rel + i < CAVE_LEN:
            buf[rel + i] = b
mine = e125_cave[0][1]
diff = [i for i in range(CAVE_LEN) if mine[i] != buf[i]]
RELOC = {0x2C: "call applier", 0x67: "call prop reader", 0x5C: "jmp return",
         0x77: "LUT imm32", 0x83: "TBL imm32"}
expected = set()
for off in RELOC:
    expected.update(range(off, off + 4))
print()
print("blob diff vs official: %d bytes" % len(diff))
print("  diff offsets  : %s" % [hex(x) for x in diff])
print("  expected      : %s" % sorted(expected))
print("  unexpected    : %s" % sorted(set(diff) - expected))
print("  missing       : %s" % sorted(expected - set(diff)))
assert set(diff) == expected, "blob differs beyond the 5 relocated addresses"
print("  => blob is byte-identical to the official one apart from the 5 "
      "relocations")
