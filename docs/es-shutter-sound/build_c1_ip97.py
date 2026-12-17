# -*- coding: utf-8 -*-
"""ip97 = ip95 + Nyan 换回最初上传的问候 MP3 解码件（完整 1.32s，6k×8，8bit 源）。

  - 10 项顺序：关 / 原声 / 轻响 / 连响 / PENTAX ME / A92 / Z8 / Kodak / Ciallo / Nyan。
  - 音源：s1、4、18、6、19、16、7.wav 均 8k×6（16bit）；Ciallo=20.wav 6k×8（16bit）；
    Nyan=nyan_greeting_48k_mono.wav（1.32s 完整，6k×8，8bit 存储，raw 7,919B）。
  - 表项 32B：src_ptr, samples, data_bytes, total, hdr_ptr, factor, is8(1=8bit 源)。
  - 运行时 SEL：getter(1025) 非 0 → 变化时 malloc 8×16KB 连续块并把低采样率源展开为 48k WAV，
    写入 WOBJ io_adr/io_length；连拍/连续快门复用同一缓冲。
  - UI 数组（值表/标签/说明/allowed）全部放在 sec5 安全区音频布局之后，< 0x60A9D9F8。
  - 中文池缺字用同义可用字替代；Ciallo 说明用「快门声音：Ciallo」。
用法: python build_c1_ip97.py [ip86.bin] [out.bin]
"""
import sys, os, hashlib, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import olyfw, mn10300dis as DIS
from build_c1_ip7 import rebuild_block
from build_c1_ip9 import IB

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "_t_c1_ip86.bin")
OUTP = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "_t_c1_ip97.bin")

WAV_OFF = 0xA7553C
WAV_BASE_VA = IB + WAV_OFF          # 0x60A9655C
WAV_SAFE_END = 0x60A9D9F8
GETTER = 0x602DA602
MALLOC = 0x6002329A
WOBJ = 0x60257760
WRAPS = ((0x6072D260, 132), (0x6072F5D4, 131))
CAP = 136
BLOCK_SIZE = 16384
BLOCK_STRIDE = 0x4040               # emulator/固件 malloc 16KB 槽步长（含 64B 头）
NBLOCKS = 8

LIST_IKEY = (b'LIST' + struct.pack('<I', 28) + b'INFO' + b'IKEY' +
             struct.pack('<I', 16) + b'PRM_AUD_BGM_VOL\x00')
assert len(LIST_IKEY) == 36

# 48k 源裁段：值 1..9 对应表项 0..8；(名称, 起, 帧数, 倍率, 8bit标志)
TRIM48 = (
    ("s1_48k_ikey.wav", 250, 6800, 6, 0),                 # 1 原声：原 OM-1 快门音（8k×6 不变）
    ("_audio_small/pick/4.wav", 0, 2400, 6, 0),           # 2 轻响
    ("_audio_small/pick/18.wav", 0, 7680, 6, 0),          # 3 连响（四连响）
    ("_audio_small/pick/6.wav", 0, 2880, 6, 0),           # 4 PENTAX ME
    ("_audio_small/pick/19.wav", 0, 3984, 6, 0),          # 5 A92
    ("_audio_small/pick/16.wav", 0, 2880, 6, 0),          # 6 Z8
    ("_audio_small/pick/7.wav", 0, 3600, 6, 0),           # 7 Kodak
    ("_audio_small/pick/20.wav", 0, 33120, 8, 0),         # 8 Ciallo（6k×8）
    # 9 Nyan：换回最初上传的问候 MP3 解码件（1.32s 完整），6k×8；用 8bit 存储以容纳 9 段素材
    ("nyan_greeting_48k_mono.wav", 0, 63344, 8, 1),
)
NAMES = ("yuansheng", "qingxiang", "lianxiang", "pentax", "a92", "z8", "kodak", "ciallo", "nyan")

# ---- UI 字符串与 10 项 provider ----
# 固件中文字库缺少 经/枪/哒/尼/康/脆 等字形（渲染为空白），用同义可用字替代；
# Ciallo 的花体符号字库不支持，说明用「快门声音：Ciallo」。
LABELS = ("关", "原声", "轻响", "连响", "PENTAX ME", "A92", "Z8", "Kodak", "Ciallo", "Nyan")
DESCS = ("关闭电子快门声。", "电子快门声：原声。", "快门声：单声清响",
         "快门声：三连响", "快门声：Pentax ME", "快门声：A92", "快门声：Z8",
         "快门声：Kodak Brownie", "快门声音：Ciallo", "电子快门声：Nyan。")
LABEL_SIDS = (0x0B0E, 0x007A, 0x0076, 0x0B0F, 0x0273, 0x007B, 0x0075, 0x0078, 0x0275, 0x007C)
DESC_SIDS = (0x026B, 0x026D, 0x0271, 0x0274, 0x026C, 0x0272, 0x0270, 0x03DF, 0x026E, 0x026F)


def wav_pcm(name):
    sub = "_audio_small" if name.startswith("_audio_small/") else "_audio_new"
    bn = name.split("/")[-1] if sub == "_audio_small" else name
    path = os.path.join(HERE, "_audio_small", "pick", bn) if sub == "_audio_small" else os.path.join(HERE, "_audio_new", name)
    b = open(path, 'rb').read()
    assert b[:4] == b'RIFF' and b[8:12] == b'WAVE'
    i = 12; fmt = None; data = None
    while i + 8 <= len(b):
        cid = b[i:i + 4]; sz = struct.unpack_from('<I', b, i + 4)[0]
        if cid == b'fmt ':
            fmt = struct.unpack_from('<HHIIHH', b, i + 8)
        elif cid == b'data':
            data = b[i + 8:i + 8 + sz]; break
        i += 8 + sz + (sz & 1)
    assert fmt and data is not None and fmt[0] == 1 and fmt[1] == 1 and fmt[2] == 48000 and fmt[5] == 16, (name, fmt)
    return np.frombuffer(data, dtype='<i2').astype(np.float64)


def downsample_fir(x48, factor, cutoff, taps):
    """48k→(48k/factor)：windowed-sinc 低通(截止 cutoff Hz) 后 factor 取 1；返回低采样率序列。"""
    n = taps
    fc = cutoff / 48000.0  # cycles/sample
    k = np.arange(n) - (n - 1) / 2.0
    h = 2 * fc * np.sinc(2 * fc * k) * np.hanning(n)
    h = h / h.sum()
    y = np.convolve(x48, h, mode='same')
    return y[::factor]


def make_raw():
    raws = []
    meta = []
    for name, st48, cnt48, factor, is8 in TRIM48:
        x = wav_pcm(name)
        assert st48 + cnt48 <= len(x), (name, len(x), st48 + cnt48)
        seg = x[st48:st48 + cnt48]
        cutoff = 4000.0 * 6.0 / factor - 200.0
        y = downsample_fir(seg, factor, cutoff, 65)
        # 低采样率采样数 = 段时长 * (48000/factor)
        n8 = int(round(cnt48 / float(factor)))
        assert len(y) >= n8, (name, len(y), n8)
        y = y[:n8]
        pcm = np.clip(np.round(y), -32768, 32767).astype('<i2')
        if is8:
            # 8bit 有符号（取高字节，四舍五入），尾部 1B 哨兵
            q8 = np.clip((pcm.astype(np.int32) + 128) >> 8, -128, 127).astype(np.int8)
            raw = q8.tobytes()
            raw2 = raw + raw[-1:]
        else:
            raw = pcm.tobytes()
            # 尾部哨兵：最后采样再写一份，供插值读 s_next
            raw2 = raw + raw[-2:]
        raws.append(raw2)
        meta.append((len(raw2), n8, n8 * factor * 2, factor, is8))
        print('  %-5s 48k[%d:+%d] → /%d = %d samples%s, data48=%dB, raw %dB' % (
            name, st48, cnt48, factor, n8, ' 8bit' if is8 else '', n8 * factor * 2, len(raw2)))
    return raws, meta


class Asm:
    def __init__(self, base_va):
        self.base = base_va
        self.b = bytearray()
        self.labels = {}
        self.fix8 = []
        self.fix16 = []

    def pos(self):
        return len(self.b)

    def label(self, name):
        self.labels[name] = len(self.b)

    def emit(self, *bs):
        for x in bs:
            if isinstance(x, (bytes, bytearray)):
                self.b += x
            else:
                self.b.append(x & 0xFF)

    def u16(self, v):
        self.b += struct.pack('<H', v & 0xFFFF)

    def u32(self, v):
        self.b += struct.pack('<I', v & 0xFFFFFFFF)

    # 指令封装（编码已用 mn10300dis 校验）
    def mov_i8_d(self, n, imm): self.emit(0x80 + 5 * n, imm)
    def mov_i16_d(self, n, imm): self.emit(0x2c + n); self.u16(imm)
    def mov_i32_a(self, n, imm): self.emit(0xfc, 0xdc + n); self.u32(imm)
    def mov_i8_a(self, n, imm): self.emit(0x90 + 5 * n, imm)
    def mov_dd(self, s, d):
        assert s != d
        self.emit(0x80 | (s << 2) | d)
    def mov_aa(self, s, d):
        assert s != d
        self.emit(0x90 | (s << 2) | d)
    def mov_da(self, s, d): self.emit(0xf1, 0xe0 | (s << 2) | d)   # D[s] -> A[d]
    def mov_ad(self, s, d): self.emit(0xf1, 0xd0 | (s << 2) | d)   # A[s] -> D[d]
    def mov_a_store(self, s, d): self.emit(0xf0, 0x10 | (s << 2) | d)  # A[s] -> (A[d])
    def mov_a_load(self, an, adst): self.emit(0xf0, 0x00 | (adst << 2) | an)  # (A[an]) -> A[adst]
    def clr(self, n): self.emit(n << 2)
    def add_i8_d(self, n, imm): self.emit(0x28 + n, imm)
    def add_i8_a(self, n, imm): self.emit(0x20 + n, imm)
    def add_dd(self, s, d): self.emit(0xe0 | (s << 2) | d)
    def sub_dd(self, s, d): self.emit(0xf1, 0x00 | (s << 2) | d)
    def add_da(self, s, d): self.emit(0xf1, 0x60 | (s << 2) | d)
    def add_aa(self, s, d): self.emit(0xf1, 0x70 | (s << 2) | d)
    def cmp_i8_d(self, n, imm): self.emit(0xa0 + 5 * n, imm)
    def cmp_dd(self, s, d):
        assert s != d
        self.emit(0xa0 | (s << 2) | d)
    def cmp_aa(self, s, d):
        assert s != d
        self.emit(0xb0 | (s << 2) | d)
    def ld32(self, an, disp, d): self.emit(0xf8, (d << 2) | an, disp)
    def st32(self, s, an, disp): self.emit(0xf8, 0x10 | (s << 2) | an, disp)
    def ld16(self, an, disp, d): self.emit(0xf8, 0x60 | (d << 2) | an, disp)
    def st16(self, s, an, disp): self.emit(0xf8, 0x70 | (s << 2) | an, disp)
    def ld8(self, an, d): self.emit(0xf0, 0x40 | (d << 2) | an)
    def st8(self, s, an): self.emit(0xf0, 0x50 | (s << 2) | an)
    def asr_i8(self, n, imm): self.emit(0xf8, 0xc8 | n, imm)
    def asl_i8(self, n, imm): self.emit(0xf8, 0xc0 | n, imm)
    def nop(self): self.emit(0xcb)
    def sex16(self, n): self.emit(0x18 + n)
    def sex8(self, n): self.emit(0x10 + n)
    def call(self, target):
        p = self.pos()
        self.emit(0xdd); self.u32(target - (self.base + p)); self.emit(0x00, 0x04)
    def br8(self, op, label):
        p = self.pos()
        self.emit(op, 0)
        self.fix8.append((p + 1, p, label))
    def beq(self, l): self.br8(0xc8, l)
    def bne(self, l): self.br8(0xc9, l)
    def blo(self, l): self.br8(0xc4, l)
    def beq_long(self, l):
        self.emit(0xc9, 5); self.bra16(l)      # BNE over; BRA16 l
    def bne_long(self, l):
        self.emit(0xc8, 5); self.bra16(l)      # BEQ over; BRA16 l
    def blo_long(self, l):
        self.emit(0xc6, 5); self.bra16(l)      # BHS over; BRA16 l
    def bra16(self, label):
        p = self.pos()
        self.emit(0xcc)
        self.fix16.append((p + 1, p, label))
        self.u16(0)
    def rets(self): self.emit(0xdf, 0x00, 0x04)
    def resolve(self):
        for at, p, l in self.fix8:
            rel = self.labels[l] - p
            assert -128 <= rel <= 127, ('br8 out', hex(self.base + p), l, rel)
            self.b[at] = rel & 0xFF
        for at, p, l in self.fix16:
            rel = self.labels[l] - p
            assert -32768 <= rel <= 32767, ('br16 out', hex(self.base + p), l, rel)
            struct.pack_into('<h', self.b, at, rel)
        return bytes(self.b)


def build_code(code_va, tbl_va, hdr_tbl_va, list_va, vars_va, save_va):
    A = Asm(code_va)
    # ---- 入口：保存 callee-saved d2,d3,a2,a3 ----
    A.mov_i32_a(0, save_va)
    A.st32(2, 0, 0)            # d2 -> save+0
    A.st32(3, 0, 4)            # d3 -> save+4
    A.add_i8_a(0, 8)
    A.mov_a_store(2, 0)        # a2 -> save+8
    A.add_i8_a(0, 4)
    A.mov_a_store(3, 0)        # a3 -> save+12
    A.mov_i32_a(2, vars_va)    # a2 = VARS base

    # ---- getter(1025) ----
    A.mov_i16_d(0, 1025)
    A.call(GETTER)
    A.cmp_i8_d(0, 0)
    A.beq_long('ret0')
    # if LAST == value → ready
    A.ld8(2, 1)                # MOVBU (a2),d1
    A.cmp_dd(1, 0)             # CMP d1,d0
    A.beq_long('ready')
    # LAST = value
    A.st8(0, 2)                # MOVBU d0,(a2)
    # ---- 分配 6 块（仅 BUF==0） ----
    A.ld32(2, 4, 1)            # MOV (a2+4),d1 = BUF
    A.cmp_i8_d(1, 0)
    A.bne_long('have_buf')
    A.clr(3)                   # d3 = 0 count
    A.mov_i8_a(3, 0)           # a3 = 0 expected ptr
    A.label('alloc_loop')
    A.mov_i16_d(0, BLOCK_SIZE)
    A.call(MALLOC)
    # 检查 a0==0：MOV a0,d0; CMP #0,d0
    A.mov_ad(0, 0)
    A.cmp_i8_d(0, 0)
    A.beq_long('alloc_fail')
    A.cmp_i8_d(3, 0)
    A.bne_long('check_contig')
    A.mov_ad(0, 2)             # d2 = first ptr
    A.mov_aa(0, 3)             # a3 = first ptr
    A.label('alloc_next')
    A.add_i8_d(3, 1)
    A.bra16('alloc_loop')
    A.label('check_contig')
    A.mov_i16_d(1, BLOCK_STRIDE)
    A.add_da(1, 3)             # a3 += stride
    A.cmp_aa(3, 0)             # CMP a3,a0
    A.bne_long('alloc_fail')
    # if d3+1 < 6 loop else done
    A.add_i8_d(3, 1)
    A.cmp_i8_d(3, NBLOCKS)
    A.blo('alloc_loop')
    # BUF = d2
    A.mov_dd(2, 0)
    A.st32(0, 2, 4)
    A.bra16('have_buf')
    A.label('alloc_fail')
    A.mov_i8_d(0, 255)
    A.st8(0, 2)                # LAST=FF 允许下次重试
    A.bra16('ret0')

    A.label('have_buf')
    # ---- 查表（value = LAST byte）----
    A.ld8(2, 0)                # d0 = value
    A.add_i8_d(0, -1)
    A.asl_i8(0, 5)
    A.mov_i32_a(1, tbl_va)
    A.add_da(0, 1)             # a1 = entry ptr
    A.ld32(1, 0, 0)
    A.st32(0, 2, 8)            # TMP_SRC
    A.ld32(1, 4, 3)            # d3 = samples
    A.ld32(1, 12, 0)
    A.st32(0, 2, 16)           # TMP_TOTAL
    A.ld32(1, 16, 0)
    A.st32(0, 2, 20)           # TMP_HDR
    A.ld32(1, 20, 0)
    A.st32(0, 2, 28)           # TMP_FACTOR (6/8/12)
    A.ld32(1, 24, 0)
    A.st32(0, 2, 12)           # TMP_IS8（表项 +24）
    # ---- 复制 44B WAV 头到 BUF ----
    A.ld32(2, 20, 0)
    A.mov_da(0, 0)             # a0 = hdr src
    A.ld32(2, 4, 0)
    A.mov_da(0, 1)             # a1 = buf dst
    A.mov_i8_d(1, 44)
    A.label('copy_hdr')
    A.ld8(0, 0)
    A.st8(0, 1)
    A.add_i8_a(0, 1)
    A.add_i8_a(1, 1)
    A.add_i8_d(1, -1)
    A.bne('copy_hdr')
    # ---- 按倍率分派：factor==8 → ×8；factor==12 → ×12；否则 ×6 ----
    A.ld32(2, 28, 0)
    A.cmp_i8_d(0, 8)
    A.beq_long('expand8_setup')
    A.cmp_i8_d(0, 12)
    A.beq_long('expand12_setup')
    # ---- 展开 ×6：a0=src8k, a1=buf+44, d3=samples, a2=vars ----
    A.ld32(2, 8, 0)
    A.mov_da(0, 0)             # a0 = src ptr
    A.label('expand_loop')
    A.ld16(0, 0, 0)            # d0 = s_i
    A.sex16(0)                 # MOVh 零扩展 ⇒ 手动符号扩展
    A.ld16(0, 2, 1)            # d1 = s_next
    A.sex16(1)
    A.sub_dd(0, 1)             # d1 = s_next - s_i
    A.st32(1, 2, 24)           # delta -> TMP_DELTA
    A.clr(2)                   # d2 = q = 0
    A.asr_i8(1, 3)
    A.add_dd(1, 2)
    for sh in (5, 7, 9, 11, 13, 15):
        A.ld32(2, 24, 1)
        A.asr_i8(1, sh)
        A.add_dd(1, 2)
    # 6 个插值输出
    A.st16(0, 1, 0)
    for k in range(1, 6):
        A.add_dd(2, 0)         # d0 += d2
        A.st16(0, 1, k * 2)
    A.add_i8_a(0, 2)
    A.add_i8_a(1, 12)
    A.add_i8_d(3, -1)
    A.beq('expand6_done')
    A.bra16('expand_loop')
    A.label('expand6_done')
    A.bra16('copy_start')
    # ---- 展开 ×8（Nyan 6k→48k）：q = delta>>3 精确 ----
    A.label('expand8_setup')
    A.ld32(2, 12, 0)           # IS8?
    A.cmp_i8_d(0, 0)
    A.bne_long('expand8b_setup')
    A.ld32(2, 8, 0)
    A.mov_da(0, 0)             # a0 = src ptr
    A.label('expand8_loop')
    A.ld16(0, 0, 0)
    A.sex16(0)
    A.ld16(0, 2, 1)
    A.sex16(1)
    A.sub_dd(0, 1)             # d1 = delta
    A.asr_i8(1, 3)             # d1 = delta>>3
    A.st16(0, 1, 0)
    for k in range(1, 8):
        A.add_dd(1, 0)
        A.st16(0, 1, k * 2)
    A.add_i8_a(0, 2)
    A.add_i8_a(1, 16)
    A.add_i8_d(3, -1)
    A.beq_long('copy_start')
    A.bra16('expand8_loop')
    # ---- 展开 ×8 8bit 源（Nyan MP3 6k→48k）：每采样 1B，取 s<<8 后 q=delta>>3 ----
    A.label('expand8b_setup')
    A.ld32(2, 8, 0)
    A.mov_da(0, 0)             # a0 = src ptr（n+1 字节）
    A.label('expand8b_loop')
    A.ld8(0, 0)                # d0 = raw byte (零扩展)
    A.sex8(0)                  # 符号扩展为 int8
    A.asl_i8(0, 8)             # 还原为 int16 量级
    A.add_i8_a(0, 1)
    A.ld8(0, 1)                # d1 = next raw byte
    A.sex8(1)
    A.asl_i8(1, 8)
    A.sub_dd(0, 1)             # d1 = delta
    A.asr_i8(1, 3)             # d1 = delta>>3
    A.st16(0, 1, 0)
    for k in range(1, 8):
        A.add_dd(1, 0)
        A.st16(0, 1, k * 2)
    A.add_i8_a(1, 16)
    A.add_i8_d(3, -1)
    A.beq_long('copy_start')
    A.bra16('expand8b_loop')
    # ---- 展开 ×12（Nyan 4k→48k）：q = delta/12 = delta>>4 + delta>>6 + delta>>8 + delta>>10 + delta>>12 + delta>>14 ----
    A.label('expand12_setup')
    A.ld32(2, 8, 0)
    A.mov_da(0, 0)             # a0 = src ptr
    A.label('expand12_loop')
    A.ld16(0, 0, 0)
    A.sex16(0)
    A.ld16(0, 2, 1)
    A.sex16(1)
    A.sub_dd(0, 1)             # d1 = delta
    A.st32(1, 2, 24)           # delta -> TMP_DELTA
    A.clr(2)                   # d2 = q = 0
    for sh in (4, 6, 8, 10, 12, 14):
        A.ld32(2, 24, 1)
        A.asr_i8(1, sh)
        A.add_dd(1, 2)
    A.st16(0, 1, 0)
    for k in range(1, 12):
        A.add_dd(2, 0)
        A.st16(0, 1, k * 2)
    A.add_i8_a(0, 2)
    A.add_i8_a(1, 24)
    A.add_i8_d(3, -1)
    A.beq_long('copy_start')
    A.bra16('expand12_loop')
    A.label('copy_start')
    # ---- 复制 36B IKEY LIST 到 PCM 之后（a1 已指向该处）----
    A.mov_i32_a(0, list_va)
    A.mov_i8_d(1, 36)
    A.label('copy_list')
    A.ld8(0, 0)
    A.st8(0, 1)
    A.add_i8_a(0, 1)
    A.add_i8_a(1, 1)
    A.add_i8_d(1, -1)
    A.bne('copy_list')
    # ---- WAVE_OBJ +4/+8 ----
    A.mov_i32_a(1, WOBJ)
    A.ld32(2, 4, 0)
    A.st32(0, 1, 4)
    A.ld32(2, 16, 0)
    A.st32(0, 1, 8)

    A.label('ready')
    A.emit(0x80, 0x01)         # MOV #1,d0
    A.bra16('restore')

    A.label('ret0')
    A.mov_i8_d(0, 0)

    A.label('restore')
    A.mov_i32_a(0, save_va)
    A.ld32(0, 0, 2)
    A.ld32(0, 4, 3)
    A.add_i8_a(0, 8)
    A.mov_a_load(0, 2)         # (a0) -> a2
    A.add_i8_a(0, 4)
    A.mov_a_load(0, 3)         # (a0) -> a3
    A.rets()
    code = A.resolve()
    return code


def make_header(data_bytes):
    riff = 4 + 24 + 8 + data_bytes + 36
    b = bytearray()
    b += b'RIFF' + struct.pack('<I', riff) + b'WAVE'
    b += b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 48000, 96000, 2, 16)
    b += b'data' + struct.pack('<I', data_bytes)
    assert len(b) == 44
    return bytes(b)


def main():
    data = open(SRC, 'rb').read()
    blocks, _ = olyfw.walk(data)
    body = bytearray(blocks[0].body)

    print('准备 8k 去静音素材:')
    raws, meta = make_raw()
    blob = b''.join(raws)
    raw_len = len(blob)
    print('raw8k total=%dB end VA=0x%08X (safe 0x%08X)' % (raw_len, WAV_BASE_VA + raw_len, WAV_SAFE_END))
    body[WAV_OFF:WAV_OFF + raw_len] = blob
    # 各段绝对源地址/偏移
    src_vas = []
    p = WAV_BASE_VA
    for r in raws:
        src_vas.append(p)
        p += len(r)

    # 布局：code / tbl / headers / list / vars / save
    NT = len(TRIM48)
    code_va = (WAV_BASE_VA + raw_len + 15) // 16 * 16
    code0 = build_code(code_va, 0, 0, 0, 0, 0)
    tbl_va = (code_va + len(code0) + 15) // 16 * 16
    hdr_tbl_va = tbl_va + NT * 32
    list_va = hdr_tbl_va + NT * 44
    vars_va = (list_va + 36 + 3) // 4 * 4
    save_va = vars_va + 32
    # UI 数组放 sec5 安全区内（紧接 save）：vt@+0(120) allowed@+0x80(10) lbl@+0x90(120) dsc@+0x110(120)
    ui_va = (save_va + 16 + 15) // 16 * 16
    ui_end_va = ui_va + 0x188
    end_va = ui_end_va
    print('code@0x%08X len=%d tbl@0x%08X hdr@0x%08X list@0x%08X vars@0x%08X save@0x%08X ui@0x%08X end=0x%08X' % (
        code_va, len(code0), tbl_va, hdr_tbl_va, list_va, vars_va, save_va, ui_va, end_va))
    assert end_va <= WAV_SAFE_END, hex(end_va)
    from build_c1_ip26 import section_ranges, loaded_in
    sr = section_ranges(body)
    assert loaded_in(sr, WAV_OFF) == ['sec5'] and loaded_in(sr, end_va - 1 - IB) == ['sec5'], \
        (loaded_in(sr, WAV_OFF), loaded_in(sr, end_va - 1 - IB))
    code = build_code(code_va, tbl_va, hdr_tbl_va, list_va, vars_va, save_va)
    assert len(code) == len(code0)

    # headers / table
    headers_b = b''.join(make_header(data_bytes) for (_, _, data_bytes, _, _) in meta)
    assert len(headers_b) == NT * 44
    tbl = bytearray()
    for i, (rawsz, n8, data_bytes, factor, is8) in enumerate(meta):
        total = 44 + data_bytes + 36
        hdr_va = hdr_tbl_va + i * 44
        tbl += struct.pack('<IIIIIII', src_vas[i], n8, data_bytes, total, hdr_va, factor, is8)
        tbl += b'\x00' * 4
    assert len(tbl) == NT * 32

    def wr(va, bts):
        off = va - IB
        assert WAV_OFF <= off and off + len(bts) <= len(body)
        body[off:off + len(bts)] = bts

    wr(code_va, code)
    wr(tbl_va, bytes(tbl))
    wr(hdr_tbl_va, headers_b)
    wr(list_va, LIST_IKEY)
    # VARS: LAST=FF, BUF=0, rest 0
    wr(vars_va, b'\xFF' + b'\x00' * 31)
    wr(save_va, b'\x00' * 16)

    # 静态 WAVE_OBJ: 先指向 s1 展开前无效；保留旧值地址（会在首次 SEL 时更新）
    wobj_off = WOBJ - IB
    struct.pack_into('<I', body, wobj_off + 8, meta[0][2] + 80)

    # wrappers
    OLD_LEN = 14
    for wva, oldlen in WRAPS:
        off_w = wva - IB
        old = bytes(body[off_w:off_w + oldlen])
        idx = old.find(bytes([0x2c, 0x01, 0x04, 0xdd]))
        assert idx >= 0, hex(wva)
        assert old[idx + 8:idx + 10] == bytes([0x00, 0x04])
        assert old[idx + 10:idx + 12] == bytes([0xa0, 0x00]) and old[idx + 12] == 0xc8
        rel_new = (old[idx + 13] + 3) & 0xFF
        call_at = wva + idx
        newblk = bytes([0xdd]) + struct.pack('<i', code_va - call_at) + bytes([0x00, 0x04])
        newblk += bytes([0xa0, 0x00, 0xc8, rel_new, 0xCB, 0xCB, 0xCB])
        assert len(newblk) == OLD_LEN
        new = old[:idx] + newblk + old[idx + OLD_LEN:oldlen]
        assert len(new) == oldlen and len(new) <= CAP
        body[off_w:off_w + len(new)] = new

    # ================= UI：10 项 =================
    def wr_ui(va, bts):
        off = va - IB
        assert off >= WAV_OFF and off + len(bts) <= WAV_SAFE_END - IB, hex(va)
        body[off:off + len(bts)] = bts
        return off
    assert struct.unpack_from('<H', body, 0x4D20D8)[0] == 1025
    CTX = 0x6124D8B0
    LIT = 0x612AE228
    NT_UI = 10
    # 1) allowed {0..9} @ui+0x80
    wr_ui(ui_va + 0x80, bytes(range(NT_UI)))
    struct.pack_into('<I', body, 0x4D20D8 + 4, ui_va + 0x80)
    struct.pack_into('<H', body, 0x4D20D8 + 12, NT_UI)
    # 2) 值表 10×12B @ui+0（行值显示用标签 sid）
    vt = b''.join(struct.pack('<IHHI', v, 4, LABEL_SIDS[v], CTX) for v in range(NT_UI))
    wr_ui(ui_va, vt)
    for rec in (0x1230A24, 0x12112BC):
        struct.pack_into('<HH', body, rec + 2, NT_UI, NT_UI)
        struct.pack_into('<I', body, rec + 24, ui_va)
    # 3) provider 0x6D 描述符：count 5→10，标签/说明数组指向自建表
    ENTRY = 0x129141C
    assert struct.unpack_from('<I', body, ENTRY)[0] == 0x6D
    assert struct.unpack_from('<I', body, ENTRY + 8)[0] == 5
    struct.pack_into('<I', body, ENTRY + 8, NT_UI)
    struct.pack_into('<I', body, ENTRY + 12, ui_va + 0x90)
    struct.pack_into('<I', body, ENTRY + 16, ui_va + 0x110)
    # 4) 自建标签 10×12B @ui+0x90 / 说明 10×12B @ui+0x110
    lbl = b''.join(struct.pack('<IHHI', v, 4, LABEL_SIDS[v], LIT) for v in range(NT_UI))
    dsc = b''.join(struct.pack('<IHHI', v, 4, DESC_SIDS[v], LIT) for v in range(NT_UI))
    wr_ui(ui_va + 0x90, lbl)
    wr_ui(ui_va + 0x110, dsc)

    # ---- 中文池字符串（block1）----
    # 注意：ip65/67 曾把部分槽写成短串+零填充，导致顺序扫描的 sid 编号偏高段 +2；
    # 固件按原厂 sid 偏移表取串，故这里用原厂固件的池映射（物理偏移一致）。
    b1 = bytearray(blocks[1].body)
    osrc = open(r"Origin_BIN\E1259999.BIN", 'rb').read()
    obl, _ = olyfw.walk(osrc)
    ob1 = obl[1].body
    slots = {}
    i, sid = 0x9E9E00, 2
    while i < 0xA01200:
        j = i
        while not (ob1[j] == 0 and ob1[j + 1] == 0):
            j += 2
        slots[sid] = (i, (j - i) // 2)
        i, sid = j + 2, sid + 1
    for sids, texts in ((LABEL_SIDS, LABELS), (DESC_SIDS, DESCS)):
        for s, t in zip(sids, texts):
            start, cap = slots[s]
            assert len(t) <= cap, (hex(s), t, len(t), cap)
            tb = t.encode('utf-16le')
            # 不补全角空格：文本后立即 NUL 终止，槽余量清零；否则居中时尾随空格会让可见文字左偏
            blob = tb + b'\x00\x00' + b'\x00' * (2 * (cap - len(t)))
            assert len(blob) == (cap + 1) * 2
            b1[start:start + len(blob)] = blob
    out = rebuild_block(data, blocks, 0, bytes(body))
    open(OUTP, 'wb').write(out)
    d3, bl3, _ = olyfw.parse(OUTP)
    out = rebuild_block(out, bl3, 1, bytes(b1))
    open(OUTP, 'wb').write(out)
    d3, bl3, _ = olyfw.parse(OUTP)
    print('wrote', OUTP, len(out), 'cks', all(x.checksum_ok() for x in bl3))
    for i, nm in enumerate(NAMES):
        print('  %-4s src@0x%08X samples=%d factor=%d data48=%d total=%d' % (
            nm, src_vas[i], meta[i][1], meta[i][3], meta[i][2], meta[i][2] + 80))
    print('sha256:', hashlib.sha256(out).hexdigest())


if __name__ == '__main__':
    main()
