# -*- coding: utf-8 -*-
"""Audit every picture-profile descriptor table in E125 and E-M1X.

The Stage13 port rewrites 6 descriptor tables on the E-M1X (kind 4 -> 1,
id -> 0x1B, nameptr -> the LOOK names).  E125 only yielded 4 tables with the
strict kind==4 signature; this sweeps both firmwares with a loose scan so we
can prove nothing was missed.

Record layout (12 bytes): kind@0 (u16), id@2 (u16), nameptr@4 (u32), tail@8 (u32).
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

IDS = [0xCA9, 0xCBE, 0xCBF, 0xCAF, 0xCC0, 0x26A]
FIRMS = {
    "E125": str(E125_FW),
    "EM1X": str(EM1X_FW),
}


def body_of(path):
    raw = open(path, "rb").read()
    b0 = parse_blocks(raw)[0]
    return descramble(b0["body"]) if b0["flags"] else b0["body"]


def sweep(name, b):
    print("=" * 74)
    print("%s (body %d bytes)" % (name, len(b)))
    print("=" * 74)
    hits = []
    for i in range(len(b) - 12):
        idv = struct.unpack_from("<H", b, i + 2)[0]
        if idv in IDS:
            kind = struct.unpack_from("<H", b, i)[0]
            nameptr = struct.unpack_from("<I", b, i + 4)[0]
            hits.append((i, kind, idv, nameptr))
    print("  %d records whose id is one of %s" % (len(hits), [hex(x) for x in IDS]))

    # group into tables: records exactly 12 bytes apart
    tables = []
    used = set()
    for i, kind, idv, np in hits:
        if i in used:
            continue
        chain = [(i, kind, idv, np)]
        used.add(i)
        j = i + 12
        while any(h[0] == j for h in hits):
            h = [h for h in hits if h[0] == j][0]
            chain.append(h)
            used.add(j)
            j += 12
        if len(chain) >= 3:
            tables.append(chain)

    for chain in tables:
        print("  table @ 0x%08X  %d entries" % (chain[0][0], len(chain)))
        print("      kinds = %s" % [c[1] for c in chain])
        print("      ids   = %s" % [hex(c[2]) for c in chain])
        print("      nameptr= %s" % [hex(c[3]) for c in chain])
    print("  -> %d tables with >=3 chained records" % len(tables))
    return tables


for n, p in FIRMS.items():
    sweep(n, body_of(p))
    print()
