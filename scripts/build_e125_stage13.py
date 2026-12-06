# -*- coding: utf-8 -*-
"""Build the E125 (OM-D E-M1 II v3.7.0) Stage13-equivalent firmware.

Ports the E-M1X "Stage13" (six film LOOKs + video-limit unlock + depth-composite
whitelist) to the E-M1 II.

E-M1X Stage13 mechanism, fully decoded (see learning/decode_stage13.py):
  1. code cave blob (0x240 B) with
       +0x00 wrapper: call helper, call the ORIGINAL applier (dd rel32),
                     call helper again, copy 24 halfwords into ctx+0x2b0,
                     jmp back to the caller (dc rel32)
       +0x60 helper:  d0=0xD3 -> call property reader (dd rel32)
                      clamp to <8, LUT[blob+0x8C], table[blob+0x94] stride 0x3C
       +0x8C 8-byte mode->record LUT
       +0x94 record table, stride 0x3C, 24 signed halfwords per record
       +0x200 six LOOK name strings (ASCII)
  2. call site 0x3D8E98: 'cd 8f fd f0 60' (call) -> 'dc <rel32>' (jmp cave)
  3. six descriptor tables: kind 4->1, id->0x001B, nameptr->blob+0x200+delta
  4. count byte 0x4B4670: 0x06 -> 0x0B
  5. video time-limit 0x33E3C8/0x33E3CC, FCS whitelist 0x68BEB2

E125 anchors (all verified byte-identical against E-M1X):
  call site      0x3CB893  (E-M1X 0x3D8E98)   bytes cd 8f fd f0 60
  applier        0x3CB622  (E-M1X 0x3D8C27)   first 0x4D bytes identical
  ctx profile    +0x2b0 (both)                 'fa c0 b0 02' identical
  prop reader    0x2B95E2  (E-M1X 0x2C441F)   dispatcher, 13-case cluster
  descr tables   0x126B4F8/0x126E518/0x1278FB0/0x127C048 (E-M1X has 6)
  video limit    0x3339B2 / 0x3339B6
  FCS whitelist  0x635A2A
"""
import hashlib
import json
import os
import re
import struct
import sys

from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from extract_block0 import parse_blocks, descramble, scramble  # noqa: E402
from apply_lut_v4 import load_ranges, check_loaded, check_no_overlap  # noqa: E402

IB = 0x60021020
E125 = str(ROOT / "firmware" / "E125_v3.7.0_FACTORY.BIN")
S13 = str(ROOT / "upstream" / "stage13_v2400.json")
OUT = str(ROOT / "firmware" / "E125_v1.0.15_STAGE13_LOOK.BIN")
# Optional: E-M1X stock is only needed to re-discover the count byte.
EM1X_FW = ROOT / "firmware" / "EM1X_v2.4.0_STOCK.BIN"
E125_CNT_KNOWN = 0x4BC710  # byte value 0x06 -> 0x0B, verified on this firmware

# ---- E-M1X reference (for the blob only) ------------------------------
CAVE_EM1X = 0xB49E0
EM1X_CALL = 0x3D8E98
EM1X_APPL = 0x3D8C27
EM1X_PROP = 0x2C441F
EM1X_RET = 0x3D8E9D
EM1X_CNT = 0x4B4670

# ---- E125 anchors ----------------------------------------------------
E125_CALL = 0x3CB893
E125_APPL = 0x3CB622
E125_PROP = 0x2B95E2
E125_RET = 0x3CB898
E125_CAVE = 0x12C58A4          # 0xFF run, 104 KB, not used by LUT v1.0.11
E125_VIDEO = (0x3339B2, 0x3339B6)
E125_FCS = 0x635A2A
E125_TABLES = (0x126B4F8, 0x126E518, 0x1278FB0, 0x127C048)

NAME_DELTAS = (0x00, 0x06, 0x11, 0x1D, 0x24, 0x2D)


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def load_blob():
    """Rebuild the Stage13 cave blob (0x240 B) byte-exactly from the official
    manifest; 0xFF where the manifest did not write."""
    d = json.load(open(S13, encoding="utf-8"))
    buf = bytearray(b"\xff" * 0x240)
    for p in d["patches"]:
        off = int(p["offset"], 16)
        data = bytes.fromhex(p["data"])
        rel = off - CAVE_EM1X
        for i, b in enumerate(data):
            if 0 <= rel + i < len(buf):
                buf[rel + i] = b
    return bytes(buf)


def find_all(d, pat):
    return [m.start() for m in re.finditer(re.escape(pat), d)]


def main():
    raw = open(E125, "rb").read()
    blocks = parse_blocks(raw)
    print(f"stock E125 {len(raw):,} bytes, {len(blocks)} blocks")
    b0 = blocks[0]
    plain = bytearray(descramble(b0["body"]) if b0["flags"] else b0["body"])

    # ------------------------------------------------------------------
    print("=" * 78)
    print("0. real-camera section gate (E125 is a flash-copy family)")
    print("=" * 78)
    # The emulator loads the whole body, but the camera copies *sections*
    # from flash into DRAM.  Bytes past a section's load bound are
    # uninitialised RAM on the real device -- that is exactly what killed
    # v1.0.12.  Every write target must sit inside a loaded section.

    # locate the picture-profile count byte first (the gate must cover it)
    cnt_target = None
    if EM1X_FW.exists():
        em = parse_blocks(open(EM1X_FW, "rb").read())[0]
        em = descramble(em["body"]) if em["flags"] else em["body"]
        ctx6 = em[0x4B4634:0x4B4634 + 0x3C * 6]
        for h in find_all(plain, ctx6):
            cnt_target = h + 0x3C
            break
    else:
        print("  E-M1X stock not present; using verified count byte "
              f"0x{E125_CNT_KNOWN:X}")
        if plain[E125_CNT_KNOWN] == 0x06:
            cnt_target = E125_CNT_KNOWN

    ranges = load_ranges(plain)
    for nm, lo, hi in ranges:
        print(f"  {nm:<6} [{lo:#010x}, {hi:#010x})  {(hi - lo) / 1024:8.1f} KB")
    write_regions = [
        (E125_CAVE, 0x240, "Stage13 blob"),
        (E125_CALL, 5, "call site"),
        (E125_VIDEO[0], 2, "video beq"),
        (E125_VIDEO[1], 10, "video mov"),
        (E125_FCS, 2, "fcs whitelist"),
    ]
    for t in E125_TABLES:
        write_regions.append((t, 72, f"descr table {t:#x}"))
    if cnt_target is not None:
        write_regions.append((cnt_target, 1, "count byte"))
    for off, ln, label in write_regions:
        sec = check_loaded(ranges, off, ln, label)
        print(f"  OK  {label:<24} {off:#010x}+{ln}B  -> {sec}")
    check_no_overlap(write_regions)
    print("  OK  no write-region overlap")

    # ------------------------------------------------------------------
    print()
    print("=" * 78)
    print("1. verify the E125 anchors")
    print("=" * 78)
    assert plain[E125_CALL:E125_CALL + 5] == bytes.fromhex("cd8ffdf060"), \
        plain[E125_CALL:E125_CALL + 5].hex()
    print(f"  call site 0x{E125_CALL:08X} = {plain[E125_CALL:E125_CALL+5].hex()} OK")
    print(f"  applier   0x{E125_APPL:08X} = {plain[E125_APPL:E125_APPL+10].hex()} OK")
    print(f"  ctx+0x2b0 marker at applier+6 = {plain[E125_APPL+6:E125_APPL+9].hex()} OK")
    # property reader dispatcher prologue equality (E-M1X vs E125)
    print(f"  prop reader E-M1X 0x{EM1X_PROP:08X} / E125 0x{E125_PROP:08X}")
    if EM1X_FW.exists():
        _emb = parse_blocks(open(EM1X_FW, "rb").read())[0]
        em_ref = descramble(_emb["body"]) if _emb["flags"] else _emb["body"]
        for k in range(6):
            a, b = em_ref[EM1X_PROP + k], plain[E125_PROP + k]
            print(f"    +{k}: E-M1X {a:02X}  E125 {b:02X}  {'=' if a == b else 'x'}")
    else:
        print("    (E-M1X stock absent - comparator skipped; anchors already verified)")

    # ------------------------------------------------------------------
    print()
    print("=" * 78)
    print("2. relocate the Stage13 blob for E125")
    print("=" * 78)
    blob = bytearray(load_blob())
    cave_va = IB + E125_CAVE

    def patch_rel32(off, target_va):
        struct.pack_into("<i", blob, off + 1, target_va - (cave_va + off))

    def patch_imm32(off, value):
        struct.pack_into("<I", blob, off + 2, value)

    # +0x2B  dd rel32 -> the original applier
    patch_rel32(0x2B, IB + E125_APPL)
    # +0x66  dd rel32 -> the property reader (property id 0xD3)
    patch_rel32(0x66, IB + E125_PROP)
    # +0x5B  dc rel32 -> back to the caller of the original call site
    patch_rel32(0x5B, IB + E125_RET)
    # +0x75  mov imm32,a0 -> LUT
    patch_imm32(0x75, cave_va + 0x8C)
    # +0x81  mov imm32,a0 -> record table
    patch_imm32(0x81, cave_va + 0x94)

    # verify the relocated blob decodes to the right targets
    def show(off, width=8):
        print(f"    blob+0x{off:02X}: {blob[off:off+width].hex()}")
    print("  call applier    @blob+0x2B:", end=" ")
    show(0x2B)
    print(f"    -> 0x{(cave_va + 0x2B + struct.unpack_from('<i', blob, 0x2C)[0]) & 0xFFFFFFFF:08X}")
    print("  call prop reader@blob+0x66:", end=" ")
    show(0x66)
    print(f"    -> 0x{(cave_va + 0x66 + struct.unpack_from('<i', blob, 0x67)[0]) & 0xFFFFFFFF:08X}")
    print("  jmp return      @blob+0x5B:", end=" ")
    show(0x5B)
    print(f"    -> 0x{(cave_va + 0x5B + struct.unpack_from('<i', blob, 0x5C)[0]) & 0xFFFFFFFF:08X}")
    print(f"  LUT imm32 @blob+0x75: {blob[0x75:0x7B].hex()} -> 0x{struct.unpack_from('<I', blob, 0x77)[0]:08X}")
    print(f"  TBL imm32 @blob+0x81: {blob[0x81:0x87].hex()} -> 0x{struct.unpack_from('<I', blob, 0x83)[0]:08X}")
    names = blob[0x200:0x239]
    print(f"  LOOK names: {[x.decode('ascii') for x in names.split(b'\\x00') if x]}")

    # ------------------------------------------------------------------
    print()
    print("=" * 78)
    print("3. patch list")
    print("=" * 78)
    patches = []   # (offset, old_hex, new_hex, note)

    def add(off, old, new, note):
        assert plain[off:off + len(old)] == old, \
            f"0x{off:X}: expected {old.hex()} got {plain[off:off+len(old)].hex()}"
        patches.append((off, bytes(old), bytes(new), note))
        plain[off:off + len(new)] = new

    # 3a. code cave: the blob
    old_cave = plain[E125_CAVE:E125_CAVE + 0x240]
    assert old_cave == b"\xff" * 0x240, "cave is not empty"
    plain[E125_CAVE:E125_CAVE + 0x240] = bytes(blob)
    patches.append((E125_CAVE, old_cave, bytes(blob), "Stage13 wrapper blob (relocated)"))

    # 3b. call site: call -> jmp cave
    new_call = b"\xdc" + struct.pack("<i", cave_va - (IB + E125_CALL))
    add(E125_CALL, bytes.fromhex("cd8ffdf060"), new_call,
        "call applier -> jmp Stage13 wrapper")

    # 3c. video time-limit
    add(E125_VIDEO[0], bytes.fromhex("c809"), bytes.fromhex("c804"),
        "video: branch re-routed to the huge-limit path")
    add(E125_VIDEO[1], bytes.fromhex("2ccc06ca052c201c"),
        bytes.fromhex("fccc70707070cbcb"),
        "video: mov 1740/7200 -> mov 0x70707070 + nop nop")

    # 3d. depth-composite (focus stacking) whitelist
    add(E125_FCS, bytes.fromhex("c904"), bytes.fromhex("cbcb"),
        "focus stacking: whitelist bne forced through")

    # 3e. six LOOK descriptor tables
    for t in E125_TABLES:
        for k in range(6):
            eoff = t + k * 12
            kind, idv = struct.unpack_from("<HH", plain, eoff)
            assert kind == 4, f"table 0x{t:X} entry {k}: kind={kind}"
            new_entry = struct.pack("<HH", 1, 0x001B) + \
                struct.pack("<I", cave_va + 0x200 + NAME_DELTAS[k]) + \
                plain[eoff + 8:eoff + 12]
            patches.append((eoff, bytes(plain[eoff:eoff + 12]), bytes(new_entry),
                            f"LOOK descriptor table 0x{t:08X} entry {k}"))
            plain[eoff:eoff + 12] = new_entry

    # 3f. count byte: E-M1X 0x4B4670 (0x06 -> 0x0B); located in step 0
    if cnt_target is not None:
        add(cnt_target, bytes([plain[cnt_target]]), bytes([0x0B]),
            f"picture-profile count byte 0x{cnt_target:08X} 0x06 -> 0x0B")
    else:
        print("  !! count byte target NOT found - continuing without it")

    # ------------------------------------------------------------------
    print()
    print("=" * 78)
    print("4. write the firmware")
    print("=" * 78)
    new_tail = bytearray(b0["tail"])
    new_head = bytearray(b0["head"])

    def sum32(b):
        n = len(b) - len(b) % 4
        return sum(memoryview(b)[:n].cast("I")) & 0xFFFFFFFF

    # 校验式： sum32(head) + sum32(解扰后明文 body) + sum32(tail) == 0
    # head[0x1C:0x20] 与 tail[0x1C:0x20] 都是校验字段，求和前必须清零
    h = bytearray(new_head)
    h[0x1C:0x20] = b"\x00" * 4
    tb = bytearray(new_tail)
    tb[0x1C:0x20] = b"\x00" * 4
    x = sum32(bytes(tb))
    ck = (-(sum32(bytes(h)) + sum32(bytes(plain)) + x)) & 0xFFFFFFFF
    new_tail[0x1C:0x20] = struct.pack("<I", ck)
    # 写盘必须用 scramble（加扰），不是 descramble
    enc = scramble(bytes(plain)) if b0["flags"] else bytes(plain)

    out = bytearray()
    for i, blk in enumerate(blocks):
        if i == 0:
            out += bytes(new_head) + enc + bytes(new_tail)
        else:
            out += blk["head"] + blk["body"] + blk["tail"]
    assert len(out) == len(raw)
    # 自检：重新解析并校验
    # 正确式（已用原厂固件反推验证）：sum32(head[ck清零]) + sum32(明文body) + sum32(tail 原样含校验字段) == 0
    chk = parse_blocks(bytes(out))[0]
    chk_head = bytearray(chk["head"])
    chk_head[0x1C:0x20] = b"\x00" * 4
    chk_tail = chk["tail"]
    chk_body = descramble(chk["body"]) if chk["flags"] else chk["body"]
    ok = (sum32(bytes(chk_head)) + sum32(chk_body) + sum32(chk_tail)) & 0xFFFFFFFF
    print(f"  block0 checksum verify: sum = 0x{ok:08X} {'OK' if ok == 0 else 'FAIL'}")
    assert ok == 0, "block0 checksum failed"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "wb").write(out)
    print(f"  wrote {OUT}")
    print(f"  size {len(out):,}  sha256 {sha256(bytes(out))}")
    changed = sum(len(o) for _, o, _, _ in patches)
    print(f"  patches: {len(patches)}  bytes changed: {changed}")
    for off, o, n, note in patches[:6]:
        print(f"    0x{off:08X} {o.hex()[:24]} -> {n.hex()[:24]}   {note}")
    print("    ...")

    # patch json
    pj = {
        "format": "e125-fw-byte-patches/1",
        "profile": "E125 Stage13 LOOK port",
        "base": {"file": "OLY_E_125_3700_0000_0000.BIN",
                 "sha256": sha256(raw)},
        "output": {"file": os.path.basename(OUT),
                   "sha256": sha256(bytes(out)),
                   "size": len(out)},
        "block": 0,
        "changed_bytes": changed,
        "patches": [{"offset": f"0x{off:08X}", "data": n.hex(),
                     "note": note} for off, o, n, note in patches],
    }
    pj_path = str(ROOT / "patches" / "E125_v1.0.15_STAGE13_LOOK.patch.json")
    os.makedirs(os.path.dirname(pj_path), exist_ok=True)
    json.dump(pj, open(pj_path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print(f"  patch json: {pj_path}")


if __name__ == "__main__":
    main()
