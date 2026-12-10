# -*- coding: utf-8 -*-
"""E125 v1.4.0 = v1.3.0-C (基底+ISO+LOOK) + 移植 E-M1 III 的 HUD 修复

方案 A: 把上游 E-M1 III 的 "Fix missing slot 6/8 & yellow tofu in EVF/LCD HUD
(fid=25->17, width=48->112px)" 移植到 E-M1 II。

上游改法 (open-em1m3/build_custom_e139.py::apply_lut_ux_enhancements):
  E-M1 III VA                     字节 -> 新字节                作用
  0x61640752  sd_ind_width_tft    8f30 -> 8f70                HUD 宽度 48px -> 112px
  0x6164075D  sd_ind_width_evf    8f30 -> 8f70                HUD 宽度 48px -> 112px
  0x61640767  sd_ind_set_dynamic  15B -> JMP32 + cb*10         跳到自写 hud_set_dynamic
  0x61640796  sd_ind_str_load     3d210c -> 5d0ccb             a1: SP -> [SP+12] 动态指针
  0x616407E5  sd_ind_rst          10B -> JMP32 + cb*4          跳到自写 hud_rst
  + 自写 hud_set_dynamic @code_cave / hud_rst @code_cave
  + 8x16B UTF-16LE 名字表 @str_cave

E-M1 II 侧 site (逐字节与上游同构, 相对偏移全同):
  width_tft  body 0xBA76EA   8f 30 90 26
  width_evf  body 0xBA76F5   8f 30 90 21
  set_dyn    body 0xBA76FF   8051f8930c882831f8930e00f89310
  str_load   body 0xBA772E   3d 21 0c
  rst        body 0xBA777D   00 9c dd 5b f9 31 00 e0 10

指令语义 (经 om-emu/src/core/interp.mjs 解码器实证):
  8f 30      MOVI_D d3, 48        (0x8f: src==dst -> MOVI_D d3, imm8)
  3d 21 0c   MOVI_AA a1 = SP
  5d 0c      LDSP_A a1 <- [SP+12]  (0x5d: op<=0x5f, op>=0x5c -> LDSP_A)
  cb         NOP
  42 0c      STSP_A a0 [SP+12]     (op=0x42, dst==2 -> STSP_A)
  80 51      MOVI_D d0, 81
  88         MOV d2 <- d0
  28 31      ADDI_D d0, 49

移植要点 (E-M1 II 与 E-M1 III 的差异):
  1. 名字数据源: 上游从 SD 卡 QLU40.BIN 的 chunk2+10400 实时读;
     E-M1 II 的 loader 内存布局不同 (0x28A0 / 16380 / f822 立即数在 E-M1 II 固件中
     **全部不存在**), 无法照搬 => 改为 **固件内置 8 槽 UTF-16LE 名字表**。
  2. 名字表 8x16B, 与上游 hud_str_base 布局一致 (base + slot*16)。
  3. 短名格式同上游 "N:XXX" (fid=17 字符集 0-9 - : A-Z, 最多 5 字符)。
"""
import sys, os, struct, json, hashlib, argparse

WORK = os.path.dirname(os.path.abspath(__file__))  # 自包含：脚本所在目录
sys.path.insert(0, WORK)
import olyfw

IB = 0x60021020
BASE = os.path.join(WORK, "E125_v1.3.0_C_IDFIX.BIN")  # 基底随包提供   # v1.3.0-C (真机已验证 LUT 正常)

# ---- 上游 site 在 E-M1 II 的落点 ----
S_WIDTH_TFT = 0xBA76EA
S_WIDTH_EVF = 0xBA76F5
S_SET_DYN = 0xBA76FF
S_STR_LOAD = 0xBA772E
S_RST = 0xBA777D

# ---- 新增代码/数据落点 ----
# sec5 上界 = 0xBA77E0, 那里只剩 12B, 放不下。
# 改用 sec1 内的连续空腔: body 0x236564..0x2367E0 (636 B), dest VA 0x60257584
# 校验: 零 32-bit 指针引用 / 零 rel32 跳入 / 落点全 0xFF
CODE_CAVE = 0x236564          # hud_set_dynamic + hud_rst (MN10300 机器码)
STR_CAVE = 0x236600           # 8 x 16B UTF-16LE 名字表 (紧跟代码区)
HUD_STR_BASE = STR_CAVE       # 上游同构: base + slot*16

# .ind 段内各 site 的"下一条指令"地址 (跳转回来继续)
RET_SET_DYN = S_SET_DYN + 15  # 0xBA770E  (body 0xBA772E 前的 `8c MOV d0<-d3`)
RET_STR_LOAD = S_STR_LOAD + 3 # 0xBA7731  (未使用: str_load 为原地改写)
RET_RST = S_RST + 9           # 0xBA7786  <- rst site 只有 9 字节!
                              # (site = `00 9c dd <rel32> e0 10` = 1+1+5+2 = 9B,
                              #  下一条指令是 `f8 42 1d`)

# rst site 内的原始 CALL (HUD 重绘) —— 目标必须原样复刻, 否则隐藏 HUD 时不重绘
ORIG_RST_CALL_VA = IB + S_RST + 2      # `dd` 指令自身的 VA = 0x60BC879F
ORIG_RST_CALL_DISP = 0x0031F95B        # rel32 (little-endian 5b f9 31 00)
REDRAW_VA = ORIG_RST_CALL_VA + ORIG_RST_CALL_DISP   # 0x60EE80FA (body 0xEC70DA)
REDRAW_REGS_IMM = bytes.fromhex("e010")  # CALL 的 mask=0xE0 / 栈帧=0x10

# 名字表: 8 槽 HUD 短名 (fid=17 字符集 0-9 - : A-Z)
# 与用户 SD 卡 QLU40.BIN 的 NAMES 表 (0xA2B0, 8x20B ASCII) 一一对应:
#   Leica M9 / Leica Classic / Kodak Portra 400 / Koda Tri-X 400 /
#   Fuji Classic / Fuji FLog FGamut / Fuji Neopan 1600 / Hasselblad Portrai
# 标签取 "槽号 + 名字前 3 字符", 与上游 _derive_slot_labels 的 `f"{i+1}:{clean_hud}"`
# 完全一致; 且 3 字符前缀必须互不重复 —— 否则重复 tag 会让槽位错乱/被跳过
# (项目已用 OUT/08_WORK/make_unique_tag_qlu.py 生成 uniqtag 对照件解决, 见 REPORT 17)。
NAMES_COLON = ["1:LEM", "2:LEC", "3:POR", "4:TRI", "5:FIC", "6:FLO", "7:NEO", "8:HAS"]
NAMES_NOCOLON = ["1LEM", "2LEC", "3POR", "4TRI", "5FIC", "6FLO", "7NEO", "8HAS"]
STYLES = {"colon": NAMES_COLON, "nocolon": NAMES_NOCOLON}


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def jmp32(src_va, dst_va):
    """MN10300 绝对跳转: dc <rel32>, disp = dst - src_va"""
    return b"\xdc" + struct.pack("<i", dst_va - src_va)


# ---------------------------------------------------------------- MN10300 编码器
# 依据 om-emu/src/core/interp.mjs 的解码规则反编码
def movi_d(reg, imm8):
    """MOVI_D d{reg}, imm8 : op = 0x80 | (reg<<2) | reg  (src==dst)"""
    assert 0 <= reg <= 3 and -128 <= imm8 <= 127
    return bytes([0x80 | (reg << 2) | reg, imm8 & 0xFF])


def mov_dd(dst, src):
    """MOV_DD d{dst} <- d{src} : op = 0x80 | (src<<2) | dst, src != dst

    注意 om-emu 执行语义: case K.MOV_DD: R[D0 + x] = R[D0 + y];
    其中 x=dst, y=src => R[D0+dst] = R[D0+src] => 确实 d{dst} <- d{src}.
    """
    assert src != dst
    return bytes([0x80 | (src << 2) | dst])


def movi_aa(reg):
    """MOVI_AA a{reg} = SP : op = 0x3c | reg"""
    return bytes([0x3C | reg, 0x21, 0x0C])


def ldsp_a(reg, off):
    """LDSP_A a{reg} <- [SP+off] : op = 0x5c | reg, imm8"""
    assert 0 <= off <= 255
    return bytes([0x5C | reg, off])


def stsp_d(reg, off):
    """STSP_D d{reg} [SP+off] : op = 0x40 | (reg<<2) | 2, imm8

    依据 om-emu interp.mjs L357-359:
      op<=0x4f 时 dst = op&3 —— dst==0 -> INC_D, dst==1 -> INC_A,
      dst==2 -> STSP_D (存 d), dst==3 -> STSP_A (存 a)。
    执行: st32((R[SP]+imm)|0, R[D0+src])  => 存的是 d{reg}。
    上游 E-M1 III fallback 路径用的正是 `42 0c` = "MOV d0, (12, SP)"。
    """
    assert 0 <= off <= 255
    return bytes([0x40 | (reg << 2) | 0x02, off])


def call32(src_va, dst_va, regs_imm=b"\xe0\x10"):
    """CALL rel32 : dd <rel32> <mask> <frame>

    依据 om-emu cpu.mjs L263-273:
      imm = cv(next,4); mask = cb(next+4); value = cb(next+5);
      返回地址压栈 = next(=pc+7); 目标 = pc + imm (pc = dd 自身地址)。
    """
    return b"\xdd" + struct.pack("<i", dst_va - src_va) + regs_imm


def movi_a(reg, imm16):
    """MOVI_A a{reg}, imm16 : op = 0x24 | reg"""
    return bytes([0x24 | reg]) + struct.pack("<H", imm16 & 0xFFFF)


def movi32_a(imm32):
    """MOV imm32, A0 : fc dc <imm32>"""
    return b"\xfc\xdc" + struct.pack("<I", imm32)


def add_a_d():
    """ADD a0, d0 : f1 50"""
    return b"\xf1\x50"


def asl4_d0():
    """ASL 4, d0 : f8 c0 04"""
    return b"\xf8\xc0\x04"


def mov_d_a(dst, src):
    """MOV_DA d{dst} <- a{src} : op = 0xd0 | (src<<2) | dst"""
    return bytes([0xD0 | (src << 2) | dst])


def nop():
    return b"\xcb"


def bra_rel8(off):
    """BRA rel8 : ca <off>"""
    assert -128 <= off <= 127
    return b"\xca" + struct.pack("<b", off)


def beq_rel8(off):
    """BEQ rel8 : c8 <off>"""
    assert -128 <= off <= 127
    return b"\xc8" + struct.pack("<b", off)


def movhu_a_d0(off, base=3):
    """MOVHU d0 <- [a{base}+off] : fa 73 <imm16>"""
    return b"\xfa\x73" + struct.pack("<H", off & 0xFFFF)


def mov_hu_d0_a3(off):
    """MOVHU (a3+off), d0 : fa 73 <imm16>  (fid 写入)"""
    return b"\xfa\x73" + struct.pack("<H", off & 0xFFFF)


def build_hud_set_dynamic(cave_va, fid=17):
    """hud_set_dynamic: 把 8 槽名字指针写入 SP+12, 并切 fid

    与上游 E-M1 III `hud_set_dynamic` 的 **fallback 分支逐字节同构**
    (上游 build_custom_e139.py L394-399):
        88            MOV_DD d0 <- d2        (d2 = 槽号 0..7)
        f8 c0 04      ASL 4, d0
        fc dc <imm32> MOV imm32, A0          (A0 = 名字表基址)
        f1 50         ADD a0, d0
        42 0c         STSP_D d0 [SP+12]      ([SP+12] = 该槽 16B 串指针)
    上游主分支从 SD 卡实时读名字并写到 a2+128 的缓冲区, E-M1 II 的 loader
    内存布局不同 (0x28A0 / 16380 在 E-M1 II 固件中零命中) 无法照搬,
    故本移植直接走上游自带的 fallback 分支 (固件内置 8 槽静态名表)。
    额外补上游 stub 开头的 fid 切换 (上游在读 SD 之前就写, fallback 也会带上):
        80 11         MOVI_D d0, 17
        fa 73 80 00   MOVHU (a3+128), d0
    """
    s = bytearray()
    s += mov_dd(0, 2)                 # d0 <- d2  (槽号)
    s += asl4_d0()                    # d0 <<= 4
    s += movi32_a(IB + HUD_STR_BASE)  # a0 = 名字表基址 (运行地址)
    s += add_a_d()                    # d0 += a0
    s += stsp_d(0, 12)                # [SP+12] = 指针
    s += movi_d(0, fid)               # d0 = fid
    s += mov_hu_d0_a3(128)            # (a3+128) = fid
    s += jmp32(cave_va + len(s), IB + RET_SET_DYN)
    return bytes(s)


def build_hud_rst(cave_va):
    """hud_rst: 隐藏 HUD 时恢复 fid=25, 并原样复刻原码的重绘 CALL

    原 rst site = `00 9c dd 5b f9 31 00 e0 10` (9B):
        00            CLR d0
        9c            MOV_AA a0 <- a3
        dd <rel32> e0 10   CALL 0x60EE80FA   (HUD 重绘)
    上游 E-M1 III 的 hud_rst 同样是"写 fid=25 + 复刻原 CALL"的结构
    (L417-424: MOV 25,d0 / MOVHU / CLR d0 / MOV a3,a0 / CALL / JMP back),
    证明隐藏 HUD 必须走一次重绘。直接 JMP 回去会漏掉重绘 => 必须复刻。
    """
    s = bytearray()
    s += movi_d(0, 25)                # d0 = 25
    s += mov_hu_d0_a3(128)            # (a3+128) = 25
    s += bytes([0x00])                # CLR d0
    s += bytes([0x9C])                # MOV_AA a0 <- a3
    s += call32(cave_va + len(s), REDRAW_VA, REDRAW_REGS_IMM)
    s += jmp32(cave_va + len(s), IB + RET_RST)
    return bytes(s)


def build(out_path, fid=17, style="colon"):
    raw = open(BASE, "rb").read()
    blocks, end = olyfw.walk(raw)
    b0 = blocks[0]
    plain = bytearray(b0.body)
    patches = []
    names = STYLES[style]

    def add(off, old, new, note):
        got = bytes(plain[off:off + len(old)])
        assert got == bytes(old), f"0x{off:08X}: 期望 {bytes(old).hex()} 实得 {got.hex()} ({note})"
        patches.append((off, bytes(old), bytes(new), note))
        plain[off:off + len(new)] = new

    # [1] HUD 宽度 48px -> 112px (2 处)
    for off, note in ((S_WIDTH_TFT, "HUD width TFT 48->112"),
                      (S_WIDTH_EVF, "HUD width EVF 48->112")):
        add(off, bytes.fromhex("8f30"), bytes.fromhex("8f70"), note)

    # [2] 名字表 (8 x 16B UTF-16LE)
    str_blob = bytearray()
    for n in names:
        enc = n.encode("utf-16le") + b"\x00\x00"
        assert len(enc) <= 16, n
        str_blob += enc + b"\x00" * (16 - len(enc))
    assert len(str_blob) == 128
    old = bytes(plain[STR_CAVE:STR_CAVE + 128])
    assert old == b"\xff" * 128, "STR_CAVE 不是空腔"
    add(STR_CAVE, old, bytes(str_blob), "HUD 8 槽名字表 (UTF-16LE, 16B/槽)")
    patches[-1] = (STR_CAVE, old, bytes(str_blob), "HUD 8 槽名字表 (UTF-16LE, 16B/槽)")

    # [3] hud_set_dynamic 代码
    hs = build_hud_set_dynamic(IB + CODE_CAVE, fid)
    assert len(hs) <= 0x80
    old = bytes(plain[CODE_CAVE:CODE_CAVE + len(hs)])
    assert old == b"\xff" * len(hs), "CODE_CAVE 不是空腔"
    add(CODE_CAVE, old, hs, f"hud_set_dynamic (写名字指针到 SP+12, 切 fid={fid})")

    # [4] hud_rst 代码
    hr = build_hud_rst(IB + CODE_CAVE + 0x80)
    assert len(hr) <= 0x40
    old = bytes(plain[CODE_CAVE + 0x80:CODE_CAVE + 0x80 + len(hr)])
    assert old == b"\xff" * len(hr), "CODE_CAVE+0x80 不是空腔"
    add(CODE_CAVE + 0x80, old, hr, "hud_rst (恢复 fid=25)")

    # [5] 站点改写
    #  set_dyn 15B -> JMP32 + cb*10
    old = bytes(plain[S_SET_DYN:S_SET_DYN + 15])
    assert old == bytes.fromhex("8051f8930c882831f8930e00f89310")
    new = jmp32(IB + S_SET_DYN, IB + CODE_CAVE) + nop() * 10
    add(S_SET_DYN, old, new, "set_dyn -> JMP hud_set_dynamic")

    #  str_load 3B: 3d 21 0c -> 5d 0c cb
    add(S_STR_LOAD, bytes.fromhex("3d210c"), bytes.fromhex("5d0ccb"),
        "str_load: a1 = SP -> a1 = [SP+12] 动态名字指针")

    #  rst site 只有 9 字节 (`00 9c dd <rel32> e0 10`); 下一条指令 `f8 42 1d` 保留不动
    old = bytes(plain[S_RST:S_RST + 9])
    assert old == bytes.fromhex("009cdd5bf93100e010"), f"rst site 字节不符: {old.hex()}"
    new = jmp32(IB + S_RST, IB + CODE_CAVE + 0x80) + nop() * 4
    assert len(new) == 9
    add(S_RST, old, new, "rst -> JMP hud_rst")
    #  断言: 返回点之后的第一条指令未被破坏
    assert bytes(plain[S_RST + 9:S_RST + 12]) == bytes.fromhex("f8421d"), "rst site 后续指令被破坏"

    # [6] section 闸门: 所有写入区必须在已装载 section 内且不重叠
    SEC_JT = 0x6004354C
    SEC_TABLE = 0x60027450
    ends = []
    for i in range(9):
        c = struct.unpack_from('<I', bytes(plain), SEC_JT - IB + 4 * i)[0] - IB
        ends.append(struct.unpack_from('<I', bytes(plain), c + 2)[0] - IB)
    tbl = SEC_TABLE - IB
    ranges = []
    for i in range(9):
        w0, w1, w2 = struct.unpack_from('<III', bytes(plain), tbl + i * 12)
        ranges.append((f'sec{i+1}', w0 - IB, ends[i], w0))

    def sec_of(off):
        for nm, lo, hi, w0 in ranges:
            if lo <= off < hi:
                return nm, hi
        return None, None

    regions = [(o, len(o_), n) for o, o_, _n, n in patches]
    for off, ln, note in regions:
        nm, hi = sec_of(off)
        assert nm is not None, f"{note}: 不在 section 内"
        assert off + ln <= hi, f"{note}: 跨越 {nm} 上界 (0x{hi:08X})"
    rs = sorted(regions)
    for i in range(1, len(rs)):
        assert rs[i][0] >= rs[i - 1][0] + rs[i - 1][1], \
            f"写入区重叠 {rs[i-1][2]} / {rs[i][2]}"

    # [7] 未触碰 0.4.8 relocated IR
    CAVE_IR = 0x12C58A4
    assert bytes(plain[CAVE_IR:CAVE_IR + 560]) == bytes(b0.body[CAVE_IR:CAVE_IR + 560]), \
        "IR 区被改"

    # [8] 写出
    blk0 = b0.rebuild(bytes(plain))
    out = blk0 + b"".join(b.rebuild(b.body) for b in blocks[1:])
    assert len(out) == len(raw)
    chk, _ = olyfw.walk(out)
    for i, b in enumerate(chk):
        assert b.checksum_ok(), f"块{i} 校验失败"
    assert chk[0].ver == b0.ver == 0x3700
    assert olyfw.scramble(chk[0].body) == chk[0].body_raw
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    open(out_path, 'wb').write(out)

    pj = {"format": "e125-fw-byte-patches/1",
          "profile": f"E125 v1.4.0 = v1.3.0-C + 移植 E-M1 III HUD 修复 "
                     f"(宽度48->112px + fid{fid} + 内置8槽名/{style})",
          "base": {"file": os.path.basename(BASE), "sha256": sha256(raw)},
          "output": {"file": os.path.basename(out_path), "sha256": sha256(out), "size": len(out)},
          "block": 0,
          "hud": {"fid": fid, "label_style": style, "names": names,
                  "code_cave_body": f"0x{CODE_CAVE:08X}", "str_cave_body": f"0x{STR_CAVE:08X}"},
          "changed_bytes": sum(len(o) for _, o, _, _ in patches),
          "patches": [{"offset": f"0x{off:08X}", "data": n.hex(), "note": note}
                      for off, o, n, note in patches]}
    open(os.path.splitext(out_path)[0] + ".patch.json", 'w', encoding='utf-8').write(
        json.dumps(pj, ensure_ascii=False, indent=1))
    print(f"  v1.4.0 (fid={fid}, {style}) -> {out_path}")
    print(f"     {len(out):,} B  SHA-256 = {sha256(out)}  changed={pj['changed_bytes']} B")
    print(f"     HUD 名字: {', '.join(names)}")


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--fid', type=int, default=17, choices=[17, 25],
                    help="HUD 字体 id (17=上游 E-M1 III 用; 25=E-M1 II 原厂)")
    ap.add_argument('--style', default='colon', choices=list(STYLES.keys()),
                    help="标签格式 (colon=1:M9; nocolon=1M9)")
    a = ap.parse_args()
    build(a.out, a.fid, a.style)
