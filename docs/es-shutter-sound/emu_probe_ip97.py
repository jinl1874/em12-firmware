# -*- coding: utf-8 -*-
"""ip97 验证：9 段音源（v=1..9，Nyan 8bit 源）展开写入 RAM 缓冲；校验 WAV 头/PCM/LIST/length/复用。"""
import sys, os, re, json, time, shutil, subprocess, urllib.request, threading, struct
WORK = r"F:/User/OM-EM12-NEW/OUT/08_WORK"
sys.path.insert(0, WORK)
import olyfw, ui_nav as U
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
EMU, MAIN, RES, MODELS = U.EMU, U.MAIN, U.RES, U.MODELS
SETTER = 0x602FB89E
TSB, TSB_RESUME = 0x6086C851, 0x6086C857
N_PLAY = 0x6083E674
WOBJ = 0x60257760
BAK = ".bak_ip97p"

# 预期（与 build_c1_ip97.py 一致）
EXP = [  # (samples, data48, total, src_va, factor, is8)
    (1133, 13596, 13676, 0x60A9655C, 6, 0),
    (400, 4800, 4880, 0x60A96E38, 6, 0),
    (1280, 15360, 15440, 0x60A9715A, 6, 0),
    (480, 5760, 5840, 0x60A97B5C, 6, 0),
    (664, 7968, 8048, 0x60A97F1E, 6, 0),
    (480, 5760, 5840, 0x60A98450, 6, 0),
    (600, 7200, 7280, 0x60A98812, 6, 0),
    (4140, 66240, 66320, 0x60A98CC4, 8, 0),
    (7918, 126688, 126768, 0x60A9AD1E, 8, 1),
]


def run(fw, outdir, port):
    os.makedirs(outdir, exist_ok=True)
    blocks, _ = olyfw.walk(open(fw, 'rb').read())
    body = blocks[0].body
    for p in (MAIN, RES, MODELS):
        shutil.copy2(p, p + BAK)
    proc = None
    res = {"checks": {}, "verdict": "FAIL"}
    try:
        open(MAIN, 'wb').write(body)
        U.set_rom_hash(U.sha(body))
        time.sleep(1.0)
        proc = subprocess.Popen(["node", "bin/play.mjs", "--model", "E125", "--nvram", "off",
                                 "--no-browser", "--debug-api", "--port", str(port),
                                 "--out", os.path.join(outdir, "emu")],
                                cwd=EMU, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        logf = open(os.path.join(outdir, "emu_stdout.log"), "w", encoding="utf-8")
        def _drain():
            for l in proc.stdout:
                logf.write(l); logf.flush()
        threading.Thread(target=_drain, daemon=True).start()
        tok = None; t0 = time.time()
        while time.time() - t0 < 180:
            time.sleep(1.0)
            txt = open(os.path.join(outdir, "emu_stdout.log"), "r", encoding="utf-8", errors="replace").read()
            m = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=([\w\-]+)", txt)
            if m:
                tok, real = m.group(2), int(m.group(1)); break
        if not tok:
            print("no token"); return None
        base = f"http://127.0.0.1:{real}"
        def api(obj, timeout=300):
            req = urllib.request.Request(base + "/api/debug", data=json.dumps(obj).encode(),
                                         headers={"Content-Type": "application/json", "x-token": tok})
            return json.loads(_OPENER.open(req, timeout=timeout).read())
        t0 = time.time()
        while time.time() - t0 < 180:
            try:
                st = api({"op": "state"}, timeout=30)
            except Exception:
                time.sleep(3); continue
            if st.get("state") == "running":
                print("running"); break
            time.sleep(4)
        def toint(v):
            if isinstance(v, str):
                try: return int(v, 16) if v.lower().startswith('0x') else int(v)
                except Exception: return v
            return v
        def rd(addr, size):
            for _ in range(6):
                r = api({"op": "read", "addr": addr, "size": size})
                hx = r.get("hex") or r.get("data")
                if hx: return bytes.fromhex(hx)
                time.sleep(1)
            return b""
        def call(fn, stops, regs, frame, limit=20000000):
            r = api({"op": "call", "fn": fn, "frame": frame, "regs": regs, "stops": stops, "limit": limit}, timeout=300)
            stop = r.get("stop")
            return toint(stop.get("runtime") if isinstance(stop, dict) else stop), \
                   {k: toint(v) for k, v in (r.get("regs") or {}).items()}, r
        def setter(sid, val):
            return call(SETTER, [], {"d0": sid, "d1": val, "a0": 0, "a1": 0}, [0xC0, 0x0C], 1000000)

        ok_all = True
        pts = {}
        for v in range(1, 10):
            setter(762, 1); setter(1025, v)
            st, rg, r = call(TSB, [N_PLAY, TSB_RESUME],
                             {"d0": 0x1111, "d1": 0x2222, "a0": 0x3333, "a1": 0x4444}, [0xF0, 96])
            if st != N_PLAY:
                print("v=%d: unexpected stop=%s ok=%s err=%s" % (v, hex(st or 0), r.get("ok"), str(r.get("error"))[:160]))
                ok_all = False; break
            obj = rd(WOBJ, 12)
            ptr, ln = struct.unpack_from('<II', obj, 4)
            n8, data48, total, srcva, factor, is8 = EXP[v - 1]
            ok = (ln == total and ptr != 0)
            if ok:
                hdr = rd(ptr, 44)
                riff = struct.unpack_from('<I', hdr, 4)[0]
                fmt = struct.unpack_from('<HHIIHH', hdr, 20)
                dsz = struct.unpack_from('<I', hdr, 40)[0]
                ok = (hdr[:4] == b'RIFF' and hdr[8:12] == b'WAVE' and hdr[12:16] == b'fmt '
                      and fmt == (1, 1, 48000, 96000, 2, 16) and dsz == data48 and riff == total - 8)
                lst = rd(ptr + 44 + data48, 36) if ok else b''
                if ok:
                    ok = lst.startswith(b'LIST') and b'PRM_AUD_BGM_VOL' in lst
                # 抽样验证插值：读前 24 字节 PCM + 末尾 factor*2 字节
                pcm0 = rd(ptr + 44, 24) if ok else b''
                tail = rd(ptr + 44 + data48 - factor * 2, factor * 2) if ok else b''
                if is8:
                    src_raw = body[srcva - 0x60021020:srcva - 0x60021020 + (n8 + 1)]
                    u8 = struct.unpack('<%db' % (n8 + 1), src_raw)
                    s = tuple(x << 8 for x in u8)
                else:
                    src_raw = body[srcva - 0x60021020:srcva - 0x60021020 + 2 * (n8 + 1)]
                    s = struct.unpack('<%dh' % (n8 + 1), src_raw)
                def expect(i_out):  # 48k output sample index within first few
                    i = i_out // factor; k = i_out % factor
                    a = s[i]; b = s[i + 1]
                    d = b - a
                    if factor == 6:
                        q = (d >> 3) + (d >> 5) + (d >> 7) + (d >> 9) + (d >> 11) + (d >> 13) + (d >> 15)
                    elif factor == 8:
                        q = d >> 3
                    else:  # 12
                        q = sum(d >> sh for sh in (4, 6, 8, 10, 12, 14))
                    return a + q * k
                exp0 = struct.pack('<12h', *[expect(j) for j in range(12)])
                # 末尾 factor 个样本：对应最后源样本的输出
                last_i = n8 - 1
                expl = struct.pack('<%dh' % factor, *([s[last_i]] * factor))
                if pcm0 != exp0:
                    print("   v=%d pcm0 act=%s exp=%s" % (v, pcm0.hex(), exp0.hex()))
                    print("      src first: %s" % (s[:4],))
                ok = ok and pcm0 == exp0 and tail == expl
                print("v=%d ptr=0x%08X len=%d hdr=%s list=%s pcm0=%s tail=%s -> %s" % (
                    v, ptr, ln, ok, lst[:4], pcm0 == exp0, tail == expl, "OK" if ok else "NG"))
            else:
                print("v=%d stop=%s ptr=0x%08X len=%d -> NG" % (v, hex(st or 0), ptr, ln))
            # 记录缓冲指针
            pts[v] = ptr
            ok_all = ok_all and ok
        # 同一缓冲复用检查
        reuse = len(set(pts.values())) == 1 and all(pts.values())
        print("buffer reused across selections:", list(hex(p) for p in pts.values()), "->", "OK" if reuse else "NG")
        ok_all = ok_all and reuse
        # 1025=0 静音：stop TSB_RESUME
        setter(762, 1); setter(1025, 0)
        st, rg, r = call(TSB, [N_PLAY, TSB_RESUME],
                         {"d0": 1, "d1": 2, "a0": 3, "a1": 4}, [0xF0, 96], 1000000)
        ok0 = (st == TSB_RESUME)
        print("v=0 stop=%s -> %s" % (hex(st or 0), "OK" if ok0 else "NG"))
        ok_all = ok_all and ok0
        res["verdict"] = "PASS" if ok_all else "FAIL"
        print("=== 总判定:", res["verdict"], "===")
        return res
    finally:
        for p in (MAIN, RES, MODELS):
            try: shutil.move(p + BAK, p)
            except Exception: pass
        if proc:
            try: proc.terminate(); proc.wait(timeout=10)
            except Exception: proc.kill()
        print("[restored]")


if __name__ == "__main__":
    r = run(sys.argv[1], sys.argv[2], int(sys.argv[3]))
    if r:
        with open(os.path.join(sys.argv[2], "_ip97.json"), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
