# -*- coding: utf-8 -*-
"""Stage13 blob decoding + E125-side anchor hunting.

Decoded E-M1X Stage13 mechanism (verified):
  cave blob at body 0xB49E0 (VA 0x600D5A00)
  +0x00 wrapper:
      call helper(+0x60)            -> record ptr for current mode
      ... scan ...
      dd  rel32 -> 0x603F9C47        -> ORIGINAL applier   (E-M1X)
      call helper(+0x60) again
      copy 24 halfwords (48 bytes) from record
        into ctx+0x2b0, 12 slots x 24 bytes,
        2 halfwords per slot at slot+0x12 / slot+0x16
      jmp  rel32 -> 0x603F9EBD        -> return to caller of the original call
  +0x60 helper:
      d0 = 0xD3 (property id)
      call 0x602E543F                 -> read property 0xD3  (E-M1X)
      if d0 >= 8 -> d0 = 0
      a0 = LUT  (blob+0x8C, 8 bytes)  -> LUT[mode]
      a0 = TABLE(blob+0x94) + LUT[mode]*0x3C
  +0x94 record table, stride 0x3C
  +0x200 name strings (ASCII, 6 names)
"""
import json
import re
import struct
import sys

from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
S13_JSON = ROOT / "upstream" / "stage13_v2400.json"
E125_FW = ROOT / "firmware" / "E125_v3.7.0_FACTORY.BIN"
EM1X_FW = ROOT / "firmware" / "EM1X_v2.4.0_STOCK.BIN"
sys.path.insert(0, str(ROOT / "scripts"))
from extract_block0 import parse_blocks, descramble  # noqa: E402

IB = 0x60021020
EM1X = str(EM1X_FW)
E125 = str(E125_FW)
CAVE = 0xB49E0
S13 = str(S13_JSON)


def b0(path):
    b = parse_blocks(open(path, "rb").read())[0]
    return descramble(b["body"]) if b["flags"] else b["body"]


def load_blob():
    """Rebuild the exact blob from the official patch manifest (offsets are
    relative to block0's descrambled body)."""
    d = json.load(open(S13, encoding="utf-8"))
    buf = bytearray(b"\xff" * 0x400)
    for p in d["patches"]:
        off = int(p["offset"], 16)
        data = bytes.fromhex(p["data"])
        rel = off - CAVE
        for i, b in enumerate(data):
            if 0 <= rel + i < len(buf):
                buf[rel + i] = b
    return bytes(buf)


def find_all(d, pat):
    return [m.start() for m in re.finditer(re.escape(pat), d)]


def main():
    em = b0(EM1X)
    e1 = b0(E125)
    blob = load_blob()

    print("=" * 78)
    print("1. blob LUT at +0x8C (mode -> record index)")
    print("=" * 78)
    lut = blob[0x8C:0x94]
    print(f"  bytes: {lut.hex()}  -> {[b for b in lut]}")

    print()
    print("=" * 78)
    print("2. record table at +0x94, stride 0x3C, 8 slots")
    print("=" * 78)
    for k in range(8):
        o = 0x94 + k * 0x3C
        rec = blob[o:o + 0x3C]
        hs = struct.unpack_from("<24h", rec, 0)
        used = blob[o:o + 48]
        allff = all(b == 0xFF for b in rec)
        print(f"  slot{k} @+0x{o:03X}: {'ALL-FF (unused)' if allff else ''}")
        if not allff:
            print(f"      raw48: {used.hex()}")
            print(f"      24 halfwords: {list(hs[:24])}")

    print()
    print("=" * 78)
    print("3. name strings at +0x200")
    print("=" * 78)
    names = blob[0x200:0x240]
    print(f"  raw: {names.hex()}")
    parts = [x.decode("ascii", "replace") for x in names.split(b"\x00") if x]
    print(f"  {parts}")
    offs = []
    cur = 0
    for x in names.split(b"\x00"):
        if x:
            offs.append(cur)
        cur += len(x) + 1
    print(f"  relative offsets: {[hex(o) for o in offs]}")

    print()
    print("=" * 78)
    print("4. E-M1X descriptor tables: id / nameptr / idx  (6 tables x 6 entries)")
    print("=" * 78)
    tbls = (0x11B0588, 0x11B3514, 0x125FA94, 0x1262A94, 0x126DDF4, 0x1270E6C)
    for off in tbls:
        rows = []
        for k in range(6):
            e = em[off + k * 12:off + k * 12 + 12]
            kind, idv = struct.unpack_from("<HH", e, 0)
            np, idx = struct.unpack_from("<II", e, 4)
            rows.append((kind, idv, np, idx))
        print(f"  0x{off:08X} np={hex(rows[0][2])} idx={[r[3] for r in rows]}"
              f" ids={[hex(r[1]) for r in rows]}")

    print()
    print("=" * 78)
    print("5. E125: hunt the same tables (signature: kind=4 + id 0x0ca9 at +0)")
    print("=" * 78)
    # E-M1X table entry: kind=4(u16) id=0x0ca9(u16) nameptr(u32) idx(u32)
    # search E125 for u16 kind==4 followed by id in the E-M1X set
    ids = {0x0ca9, 0x0cbe, 0x0cbf, 0x0caf, 0x0cc0, 0x026a}
    cands = []
    for i in range(len(e1) - 12):
        kind = struct.unpack_from("<H", e1, i)[0]
        if kind != 4:
            continue
        idv = struct.unpack_from("<H", e1, i + 2)[0]
        if idv not in ids:
            continue
        # must be a table head: 6 consecutive entries all with kind==4
        ok = True
        for k in range(6):
            if struct.unpack_from("<H", e1, i + k * 12)[0] != 4:
                ok = False
                break
        if not ok:
            continue
        if (i - 6) in cands:
            continue
        cands.append(i)
    print(f"  E125 table candidates: {len(cands)}")
    for off in cands:
        rows = []
        for k in range(6):
            e = e1[off + k * 12:off + k * 12 + 12]
            kind, idv = struct.unpack_from("<HH", e, 0)
            np, idx = struct.unpack_from("<II", e, 4)
            rows.append((kind, idv, np, idx))
        print(f"   0x{off:08X} np={hex(rows[0][2])} idx={[r[3] for r in rows]}"
              f" ids={[hex(r[1]) for r in rows]}")

    print()
    print("=" * 78)
    print("6. E125: hunt the property-0xD3 reader")
    print("=" * 78)
    # E-M1X: blob+0x63 'mov 0xd3,d0' then 'dd' to 0x602E543F (body 0x2C441F)
    prop_reader_em = 0x2C441F
    print(f"  E-M1X property reader body 0x{prop_reader_em:08X}")
    print(f"    first 64: {em[prop_reader_em:prop_reader_em+64].hex()}")
    # search E125 for the distinctive 'mov 0xd3,d0' + 'call' sequence in any function
    pat = bytes.fromhex("2cd300")
    hits = find_all(e1, pat)
    print(f"  E125 'mov 0xd3,d0' occurrences: {len(hits)} {[hex(h) for h in hits[:20]]}")
    # also E-M1X occurrences for comparison
    hitsm = find_all(em, pat)
    print(f"  E-M1X 'mov 0xd3,d0' occurrences: {len(hitsm)} {[hex(h) for h in hitsm[:20]]}")

    print()
    print("=" * 78)
    print("7. E125: hunt the count byte (E-M1X body 0x4B4670, 0x06 -> 0x0B)")
    print("=" * 78)
    # the byte sits in a sparse region; find the run structure in both
    def sparse(ctx):
        return ctx
    print(f"  E-M1X 0x4B4660..0x4B4690: {em[0x4B4660:0x4B4690].hex()}")
    # find all zero-run tables with a single non-zero byte in E125 near 0x4B4xxx
    for off in (0x4B4670,):
        ctx = em[off - 0x10:off + 0x10]
        hh = find_all(e1, ctx)
        print(f"  E125 ctx match at 0x4B4670: {len(hh)} -> {[hex(x + 0x10) for x in hh[:10]]}")


if __name__ == "__main__":
    main()
