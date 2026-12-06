# -*- coding: utf-8 -*-
"""Find a code cave that is ACTUALLY loaded on the real camera.

E125 is a flash-copy family: the loader copies *sections* from flash into
DRAM.  Bytes past a section's load upper bound are uninitialised RAM on the
real device, even though the emulator loads the whole body.  The Stage13 port
first chose 0x12C58A4, which sits past sec6's bound (0x12C5FE0) -- that would
have been another v1.0.12-class crash.  This script lists every 0xFF run that
is provably inside a loaded section.
"""
import struct
import sys

from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
S13_JSON = ROOT / "upstream" / "stage13_v2400.json"
E125_FW = ROOT / "firmware" / "E125_v3.7.0_FACTORY.BIN"
EM1X_FW = ROOT / "firmware" / "EM1X_v2.4.0_STOCK.BIN"
sys.path.insert(0, str(ROOT / "scripts"))
from extract_block0 import parse_blocks, descramble
from apply_lut_v4 import load_ranges

BODY = str(E125_FW)
NEED = 0x240

# regions already taken by other firmware builds (keep clear of them)
TAKEN = [
    (0xBA7120, 0x120, "LUT v1.0.11 stub"),
    (0xBA7200, 0x800, "LUT v1.0.11 table"),
    (0x76D893, 0x490, "LUT v1.0.14 code+table"),
    (0xA5898, 1, "face canary v1.0.13"),
]

raw = open(BODY, "rb").read()
b0 = parse_blocks(raw)[0]
body = descramble(b0["body"]) if b0["flags"] else b0["body"]
ranges = load_ranges(body)

print("real-camera loaded sections (body offsets):")
for name, lo, hi in ranges:
    print("  %-6s [%#010x, %#010x)  %8.1f KB" % (name, lo, hi, (hi - lo) / 1024))
print()

print("candidate code caves (%d bytes of 0xFF inside a loaded section):" % NEED)
hits = []
i = 0
n = len(body)
while i < n:
    if body[i] != 0xFF:
        i += 1
        continue
    j = i
    while j < n and body[j] == 0xFF:
        j += 1
    run = (i, j - i)
    i = j
    if run[1] < NEED:
        continue
    sec = None
    for name, lo, hi in ranges:
        if lo <= run[0] and run[0] + NEED <= hi:
            sec = name
            break
    if sec is None:
        continue
    conflict = None
    for off, ln, label in TAKEN:
        if run[0] < off + ln and off < run[0] + run[1]:
            conflict = label
            break
    hits.append((run[0], run[1], sec, conflict))

print("  %d runs found" % len(hits))
for off, ln, sec, conflict in hits[:40]:
    tag = "  <-- TAKEN by %s" % conflict if conflict else ""
    print("    %#010x  len %7d  %-6s%s" % (off, ln, sec, tag))

free = [h for h in hits if not h[3]]
print()
print("  %d free candidates" % len(free))
for off, ln, sec, _ in free[:20]:
    print("    %#010x  len %7d  %s" % (off, ln, sec))

# quick check of the address Stage13 originally picked
bad = 0x12C58A4
for nm, lo, hi in ranges:
    if lo <= bad < hi:
        end = bad + NEED
        print()
        print("originally chosen cave %#010x:" % bad)
        print("  inside %s [%#x, %#x); blob end = %#x -> %s"
              % (nm, lo, hi, end,
                 "LOADED" if end <= hi else "PAST the load bound -> NOT loaded"))
        break
else:
    print()
    print("originally chosen cave %#010x: in no section at all -> NOT loaded" % bad)
