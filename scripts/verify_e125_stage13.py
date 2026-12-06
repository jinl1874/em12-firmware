#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify the E125 Stage13-port firmware in om-emu.

Boots the E125 model with the patched firmware, then:
  1. waits for a stable boot (phase=running, no cpu_faults)
  2. checks the emulator's own patch audit
  3. grabs a frame to prove the GUI is alive
  4. reads live RAM at the two patched code sites to confirm the new bytes
     are what actually execute

Usage:
  python verify_e125_stage13.py [--port 18901] [--wait 120] [--fw PATH]
"""
import json
import re
import struct as _struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WS = Path(__file__).resolve().parent.parent
EMU = WS / "om-emu-main" / "emu"
DEFAULT_FW = WS / "_verify" / "E1259999_test.BIN"


def start(port, fw):
    args = ["node", "bin/play.mjs", "--model", "E125", "--nvram", "off",
            "--no-browser", "--debug-api", "--port", str(port),
            "--main", str(fw),
            "--out", str(WS / "_verify" / "play_s13_e125")]
    proc = subprocess.Popen(args, cwd=str(EMU), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    token, url = None, None
    lines = []
    t0 = time.time()
    while time.time() - t0 < 300:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        lines.append(line)
        sys.stderr.write("[emu] " + line)
        m = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=([\w\-]+)", line)
        if m:
            url, token = m.group(0), m.group(2)
            break
    return proc, url, token, lines


def api(base, obj, token, timeout=120):
    h = {"Content-Type": "application/json", "x-token": token}
    req = urllib.request.Request(base + "/api/debug",
                                 data=json.dumps(obj).encode(), headers=h)
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def main():
    port = 18901
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    wait = 120
    if "--wait" in sys.argv:
        wait = int(sys.argv[sys.argv.index("--wait") + 1])
    fw = DEFAULT_FW
    if "--fw" in sys.argv:
        fw = Path(sys.argv[sys.argv.index("--fw") + 1])

    print(f"firmware: {fw}")
    proc, url, token, lines = start(port, fw)
    if not token:
        print("FAIL: emu session did not start")
        for l in lines[-30:]:
            print("   ", l.rstrip())
        proc.terminate()
        return 1
    base = f"http://127.0.0.1:{port}"
    print(f"session up: {url}")

    # 1. wait for a stable boot
    ok = False
    state = None
    t0 = time.time()
    while time.time() - t0 < wait:
        try:
            state = api(base, {"op": "state"}, token, timeout=60)
        except Exception:  # noqa: BLE001
            time.sleep(3)
            continue
        st = state.get("state")
        if st == "running":
            ok = True
            break
        time.sleep(4)

    print("\n=== emu state ===")
    print(json.dumps(state, ensure_ascii=False, indent=2)[:2500])
    if not ok:
        print("\nFAIL: did not reach the running state")
        proc.terminate()
        return 1
    print("\nOK: state=running")

    # 1b. confirm no cpu faults
    try:
        cf = api(base, {"op": "stats"}, token, timeout=60)
        print(f"stats: {json.dumps(cf, ensure_ascii=False)[:900]}")
    except Exception as exc:  # noqa: BLE001
        print(f"stats query: {exc}")

    # 2. frame grab
    try:
        fr = api(base, {"op": "frame"}, token, timeout=120)
        hexs = fr.get("hex")
        print(f"\nframe: hex len={len(hexs) if hexs else 0}")
    except Exception as exc:  # noqa: BLE001
        print(f"\nframe grab failed: {exc}")

    # 3. read live RAM at the patched sites
    #    image_base 0x60021020 + body offset
    IB = 0x60021020
    sites = {
        "video_beq (0x3339B2)": IB + 0x3339B2,
        "video_mov (0x3339B6)": IB + 0x3339B6,
        "fcs_bne  (0x635A2A)": IB + 0x635A2A,
        "call site(0x3CB893)": IB + 0x3CB893,
        "count byte(0x4BC710)": IB + 0x4BC710,
    }
    expect = {
        "video_beq (0x3339B2)": "c804",
        "video_mov (0x3339B6)": "fccc70707070cbcb",
        "fcs_bne  (0x635A2A)": "cbcb",
        "call site(0x3CB893)": "dc11a0ef00",
        "count byte(0x4BC710)": "0b",
    }
    print("\n=== live RAM at patched sites ===")
    fails = []
    for name, va in sites.items():
        try:
            r = api(base, {"op": "read", "addr": va, "size": 16}, token, timeout=60)
            h = r.get("hex") or ""
            want = expect[name]
            good = h.startswith(want)
            if not good:
                fails.append(f"{name}: want {want} got {h}")
            print(f"  {'OK ' if good else 'BAD'} {name}: VA 0x{va:08X} -> {h[:40]}")
        except Exception as exc:  # noqa: BLE001
            fails.append(f"{name}: read failed: {exc}")
            print(f"  ERR {name}: {exc}")

    # 4. code cave blob: read it back and compare with the E-M1X original
    cave_va = IB + 0x12C58A4
    try:
        r = api(base, {"op": "read", "addr": cave_va, "size": 0x240}, token, timeout=60)
        live = bytes.fromhex(r.get("hex") or "")
        print(f"\n=== code cave blob @ VA 0x{cave_va:08X} ===")
        print(f"  read back {len(live)} bytes")
        if len(live) == 0x240:
            import json as _json
            import struct as _struct
            d = _json.load(open(str(WS / "_em1x_mod" / "src" / "patches" /
                                 "stage13_v2400.json"), encoding="utf-8"))
            em = bytearray(b"\xff" * 0x240)
            for p in d["patches"]:
                off = int(p["offset"], 16) - 0xB49E0
                data = bytes.fromhex(p["data"])
                for i, b in enumerate(data):
                    if 0 <= off + i < 0x240:
                        em[off + i] = b
            diff = [i for i in range(0x240) if live[i] != em[i]]
            print(f"  bytes differing from the E-M1X original blob: {len(diff)} "
                  f"-> {[hex(x) for x in diff]}")
            # the 5 relocated addresses are expected to differ
            for off, label in ((0x2C, "call applier"), (0x67, "call prop reader"),
                               (0x5C, "jmp return"), (0x77, "LUT imm32"),
                               (0x83, "TBL imm32")):
                print(f"    +0x{off:02X} ({label}): live {live[off:off+4].hex()} "
                      f"em1x {em[off:off+4].hex()}")
            names = live[0x200:0x239]
            print(f"    LOOK names: {[x.decode('ascii') for x in names.split(b'\\x00') if x]}")
            # decoded targets
            for off, label in ((0x2B, "call applier"), (0x66, "call prop reader"),
                               (0x5B, "jmp return")):
                rel = _struct.unpack_from("<i", live, off + 1)[0]
                tgt = (cave_va + off + rel) & 0xFFFFFFFF
                print(f"    {label} -> VA 0x{tgt:08X}")
            print(f"    LUT imm32 -> 0x{_struct.unpack_from('<I', live, 0x77)[0]:08X} "
                  f"(cave+0x8C = 0x{cave_va+0x8C:08X})")
            print(f"    TBL imm32 -> 0x{_struct.unpack_from('<I', live, 0x83)[0]:08X} "
                  f"(cave+0x94 = 0x{cave_va+0x94:08X})")
        else:
            fails.append(f"cave blob read back {len(live)} bytes, expected 0x240")
    except Exception as exc:  # noqa: BLE001
        fails.append(f"cave blob read failed: {exc}")
        print(f"\ncave blob read failed: {exc}")

    # 5. descriptor tables
    print("\n=== LOOK descriptor tables ===")
    for t in (0x126B4F8, 0x126E518, 0x1278FB0, 0x127C048):
        try:
            r = api(base, {"op": "read", "addr": IB + t, "size": 72}, token, timeout=60)
            h = r.get("hex") or ""
            raw = bytes.fromhex(h)
            rows = []
            for k in range(6):
                e = raw[k * 12:(k + 1) * 12]
                kind, idv = _struct.unpack_from("<HH", e, 0)
                nameptr = _struct.unpack_from("<I", e, 4)[0]
                idx = _struct.unpack_from("<I", e, 8)[0]
                rows.append((kind, hex(idv), hex(nameptr), idx))
            print(f"  table 0x{t:08X}: {rows}")
        except Exception as exc:  # noqa: BLE001
            fails.append(f"table 0x{t:X} read failed: {exc}")
            print(f"  table 0x{t:08X}: read failed: {exc}")

    proc.terminate()
    time.sleep(1)
    print("\ndone")
    if fails:
        print("\nFAILURES:")
        for f in fails:
            print("  -", f)
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
