#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build E125 v1.4.9 (electronic shutter sound, ip97) from v1.4.8 + patch JSON.

Usage:
    python scripts/build_e125_v1.4.9_es_shutter.py [base.BIN] [out.BIN]

Default base:
    firmware/E125_v1.4.8_XPAN8.BIN   (SHA-256 7758308a...)
Default output:
    firmware/E125_v1.4.9_ES_SHUTTER_9SOUNDS.BIN (SHA-256 bbf4a727...)
Patch manifest:
    patches/E125_v1.4.9_ES_SHUTTER_9SOUNDS.patch.json
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from extract_block0 import parse_blocks, descramble, scramble  # noqa: E402


def sum32(b: bytes) -> int:
    n = len(b) - len(b) % 4
    return sum(memoryview(b)[:n].cast("I")) & 0xFFFFFFFF

BASE = ROOT / "firmware/E125_v1.4.8_XPAN8.BIN"
OUT = ROOT / "firmware/E125_v1.4.9_ES_SHUTTER_9SOUNDS.BIN"
PATCH = ROOT / "patches/E125_v1.4.9_ES_SHUTTER_9SOUNDS.patch.json"
EXPECT_BASE_SHA = "7758308a3629647518b6ac3beb9edcde1ea25e46970b5a60da6116ed85d7a352"
EXPECT_OUT_SHA = "bbf4a7278b554f09b1cf31c60613fab073cfaddbc14ac1c2cc0b831647717e52"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rebuild_block(blocks, bi: int, new_plain: bytes) -> bytes:
    b = blocks[bi]
    head = bytearray(b["head"])
    tail = bytearray(b["tail"])
    head[0x1C:0x20] = b"\x00" * 4
    tail[0x1C:0x20] = b"\x00" * 4
    ck = (-(sum32(bytes(head)) + sum32(new_plain) + sum32(bytes(tail)))) & 0xFFFFFFFF
    tail[0x1C:0x20] = struct.pack("<I", ck)
    enc = scramble(new_plain) if b["flags"] else new_plain
    return bytes(head) + enc + bytes(tail)


def main() -> int:
    base_path = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else OUT
    raw = base_path.read_bytes()
    pj = json.loads(PATCH.read_text(encoding="utf-8"))
    if sha256(raw) != pj["base"]["sha256"]:
        raise SystemExit("FAIL: base sha256 mismatch")
    blocks = parse_blocks(raw)
    plains = [bytearray(descramble(b["body"]) if b["flags"] else b["body"]) for b in blocks]
    for p in pj["patches"]:
        bi = p["block"]
        off = int(p["decoded_body_offset"], 16)
        after = bytes.fromhex(p["after"])
        before = bytes.fromhex(p["before"])
        if plains[bi][off:off + len(before)] != before:
            raise SystemExit("FAIL: before mismatch block %d @ 0x%X" % (bi, off))
        plains[bi][off:off + len(after)] = after
    out = bytearray()
    for i, b in enumerate(blocks):
        if b["flags"] or i in {p["block"] for p in pj["patches"]}:
            out += rebuild_block(blocks, i, bytes(plains[i]))
        else:
            out += b["head"] + b["body"] + b["tail"]
    if len(out) != pj["output"]["size"]:
        raise SystemExit("FAIL: output size changed")
    if sha256(bytes(out)) != pj["output"]["sha256"]:
        raise SystemExit("FAIL: output sha256 mismatch: " + sha256(bytes(out)))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(out))
    print("built", out_path, len(out), "sha256", sha256(bytes(out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
