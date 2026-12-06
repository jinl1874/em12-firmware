#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自研 E125 LUT 第 4 步修复版编码器：8-bit delta 表查表 handler。

为什么改（v1.0.12 真机死机根因）：
  真机 boot 按 section 把固件从 flash 搬到 DRAM，每个 section 有加载上界。
  sec5 尾部擦除区 body 0xba7120..0xba77e0 只有 1728B，而 16-bit 表要 2048B，
  放进 sec5 会越过加载上界 0xba77e0 达 2167 字节 —— 真机上那部分从未被加载，
  handler 读到未初始化 RAM 的随机 delta -> 像素被破坏 -> 相机死机。
  （模拟器整块载入 body，所以永远发现不了；这是本次事故的核心教训。）

本版修复：
  1) 表项 16-bit -> 8-bit（1024 项 x 1B = 1024B），delta 限幅 ±120
  2) stub + handler + 表整体迁到 **sec4 尾部擦除区 body 0x76d893..0x76dfe0（1869B）**，
     完全落在 sec4 的加载区间 body [0x5b3fe0, 0x76dfe0) 内
  3) 注入脚本会校验每个写入区间都在真机 section 加载范围内（越界即拒绝生成）
  4) 注入脚本会校验所有写入区**互不重叠**（v4 初版 mat/tone stub 压住了 LUT 表项）

查表算法（索引映射与 16-bit 版一致，10-bit，EM13 同款）：
    idx = ((signed_val >> 6) + 0x200) & 0x3ff
    out = clamp_s16(signed_val + delta8[idx])

handler 机器码（逐条经 om-emu 执行体 interp.mjs 核对，非 mndis 文本）：
  0xf4 变址字段在 mndis 里显示反了（已知 bug），实际语义由 interp 决定：
    K.LDX_B: R[D0+x] = ld8(R[A0+(y&3)] + R[D0+(y>>2)])
    K.LDX_H: R[D0+x] = ld16(R[A0+(y&3)] + R[D0+(y>>2)])
  即 x=(p>>4)&3 是**目标**寄存器，y&3 是**基址** An，y>>2 是**索引** Dn。
"""
import struct

ORIG_FN   = 0x3CB2E0       # 原厂 hsl 函数
RET_ADDR  = 0x3CB8FC       # 原厂 hsl 调用点返回处

# sec4 尾部擦除区布局（body 偏移）。全部落在 sec4 加载区间
# [0x5B3FE0, 0x76DFE0) 内，且互不重叠。
#
# v4 初版曾把 mat/tone 透传 stub 放在 CAVE_STUB+0x100 / +0x120
# (= 0x76d993 / 0x76d9b3)，而 LUT 表占 [0x76d913, 0x76dd13) —— 两个 stub
# 落在表内部，且写入顺序是「表先写、stub 后写」，于是 stub 覆盖了表项
# 128~171（idx 128..171 对应 signed 值 -2304..-1856 一带）。
# 那些像素会加上垃圾 delta -> 画面异常/死机。故改为：所有 stub 排在表之前。
CAVE_STUB = 0x76D893       # hsl stub 19B   -> 0x76d8a5
HANDLER   = 0x76D8B3       # handler 69B    -> 0x76d8f7
MAT_STUB  = 0x76D8FB       # mat 透传 stub 12B -> 0x76d906
TONE_STUB = 0x76D90B       # tone 透传 stub 12B -> 0x76d916
LUT_OFF   = 0x76D920       # 8-bit 表 1024B -> 0x76dd20（区内还余 704B）
LUT_VA    = 0x60021020 + LUT_OFF
PLANE_OFF = 0x0C34         # ctx+0xc34 = 平面指针

# sec4 的加载区间（body 偏移），由 end switch 的 end word 反推
SEC4_LOAD = (0x5B3FE0, 0x76DFE0)


def enc_jmp(pc, target):
    return b'\xdc' + struct.pack('<i', target - pc)


def enc_call(pc, target):
    """call rel32 + regs=0xf0 + imm8=0x7c（与原厂 call 现场同参）"""
    return b'\xdd' + struct.pack('<i', target - pc) + b'\xf0\x7c'


def enc_mov_imm32_d0(v):
    return b'\xfc' + b'\xc8' + struct.pack('<I', v & 0xffffffff)


def enc_mov_imm32_a3(v):
    """mov imm32,a3 = fc df <imm32>
    CPU 解码 (cpu.mjs): op=0xfc -> w=4; src=(p>>2)&3; dst=p&3;
      p>=0x80 且 p<0x90 -> k=p&3; (k<2 ? st32 : ...) (imm, R[A0+src])
      要存到 a3, 需 src=3 -> p>>2 == 3 -> p 的高2位=3 -> p=0xdf (p&3=3 -> k=3 -> st32)
      => fc df = mem32[imm] = a3  ✓（原厂 2788 处使用）
      而 fc d3 是 mem32[imm] = a0（src=0），存错寄存器。
    """
    return b'\xfc\xdf' + struct.pack('<I', v & 0xffffffff)


def build_handler_at(pc):
    """返回 (机器码, 循环起始 pc, 索引计算结束 pc, 说明)。"""
    c = bytearray()

    def emit(b):
        c.extend(b)
        return pc + len(c)

    # mov 0xc34(a2),a0   ; a0 = 平面指针
    #   ★根因修复(v1.0.16)：原厂用 a1 传 ctx，但 CALL mask=0xf0 只保护 D2/D3/A2/A3，
    #   不保护 a1 —— 原厂 hsl 执行后 a1 会被改写(实测 0x8a2012a0 -> 0x3c8)。
    #   stub 先把 a1 复制进受保护的 a2，handler 改从 a2 取 ctx。
    #   fa 22 34 0c : cpu.mjs 执行体 p=0x22 -> src=(p>>2)&3=0, dst=p&3=2;
    #   p<0x40 -> mw=4(ld32), p&0x10==0 -> load, (p&0xe0)==0x20 -> 目标 A0+src=a0,
    #   基址 A0+dst=a2, 偏移 imm16=0x0c34。即 a0 = ld32(a2 + 0xc34)。
    emit(b'\xfa\x22\x34\x0c')

    # mov <LUT_VA>,a3   ; a3 = 表基址
    emit(enc_mov_imm32_a3(LUT_VA))

    # mov 0x40,d3       ; 循环 64 个 halfword
    emit(b'\x2f\x40\x00')

    loop_pc = pc + len(c)

    # movhu (a0),d0    ; f0 60
    emit(b'\xf0\x60')
    # exth d0          ; 18
    emit(b'\x18')
    # mov d0,d2        ; 82
    emit(b'\x82')
    # asr 6,d2         ; f8 ca 06
    emit(b'\xf8\xca\x06')
    # add 0x200,d2     ; fc c2 00 02 00 00
    emit(b'\xfc\xc2\x00\x02\x00\x00')
    # and 0x3ff,d2     ; fc e2 ff 03 00 00
    emit(b'\xfc\xe2\xff\x03\x00\x00')
    # movbu (d2,a3),d1 ; f4 1b  -> 执行体: d1 = mem8[a3 + d2]  (8-bit 表项)
    #   注意: 8-bit 表项宽 1 字节, 索引即字节偏移, **不能**像 16-bit 版那样 asl 1 (×2)。
    #   v4 初版沿用了 16-bit 版的 asl 1 -> 索引翻倍 -> 读到错位的表项 -> 值被钳到边界。
    emit(b'\xf4\x1b')
    # extb d1          ; 11  -> 符号扩展 int8 -> signed32
    emit(b'\x11')
    # add d1,d0        ; e4  -> d0 = 原值 + delta
    emit(b'\xe4')
    # cmp 0x7fff,d0    ; fc c8 ff 7f 00 00
    emit(b'\xfc\xc8\xff\x7f\x00\x00')

    # --- 饱和分支：先占位，稍后回填位移 ---
    ble_at = pc + len(c)
    emit(b'\xc3\x00')                      # ble <skip_hi>  (占位)
    # mov 0x7fff,d0    ; 2c ff 7f
    emit(b'\x2c\xff\x7f')
    # cmp -0x8000,d0   ; fc c8 00 80 ff ff
    emit(b'\xfc\xc8\x00\x80\xff\xff')
    bge_at = pc + len(c)
    emit(b'\xc2\x00')                      # bge <skip_lo>  (占位)
    # mov -0x8000,d0   ; 2c 00 80
    emit(b'\x2c\x00\x80')
    skip_lo = pc + len(c)                  # 两条饱和分支都汇到这里
    # movhu d0,(a0)    ; f0 70
    emit(b'\xf0\x70')
    # add 2,a0         ; 20 02
    emit(b'\x20\x02')
    # add -1,d3        ; 2b ff
    emit(b'\x2b\xff')
    # bne loop         ; c9 <disp8>
    bne_at = pc + len(c)
    disp = loop_pc - bne_at
    assert -128 <= disp <= 127, disp
    emit(b'\xc9' + struct.pack('<b', disp))

    # ret regs=0xf0,imm8=0x7c   ; df f0 7c
    emit(b'\xdf\xf0\x7c')

    code = bytearray(c)
    # --- 回填分支位移 ---
    # Bcc 的 disp 相对**本指令地址**(不含指令长度)，与原厂 0x3cb8d5 'c9 0d'->0x3cb8e2 交叉验证一致。
    # ble: 跳过 'mov 0x7fff,d0'(3B) -> 目标 = ble_at + 2 + 3 = ble_at + 5
    code[ble_at - pc + 1] = (ble_at + 5) - ble_at
    # bge: 跳过 'mov -0x8000,d0'(3B) -> 目标 = bge_at + 2 + 3 = bge_at + 5 = skip_lo
    code[bge_at - pc + 1] = (bge_at + 5) - bge_at
    code = bytes(code)

    # --- 分支目标必须落在指令边界（自动校验，杜绝"跳到指令中间"的错位） ---
    # 先算出所有指令起点
    boundaries = {pc}
    off = 0
    while off < len(code):
        boundaries.add(pc + off)
        b = code[off]
        if b == 0xdf:   insn_len = 3
        elif b == 0xfa: insn_len = 4
        elif b == 0xfc: insn_len = 6
        elif b == 0xf8: insn_len = 3
        elif b in (0xf4, 0xf0): insn_len = 2
        elif b in (0x2f, 0x2c): insn_len = 3
        elif b in (0x20, 0x2b): insn_len = 2
        else: insn_len = 1
        off += insn_len
    boundaries.add(pc + len(code))

    # 再逐条检查真分支（c3/c2/c9 且位于指令起点）
    off = 0
    while off < len(code):
        b = code[off]
        if b == 0xdf:   insn_len = 3
        elif b == 0xfa: insn_len = 4
        elif b == 0xfc: insn_len = 6
        elif b == 0xf8: insn_len = 3
        elif b in (0xf4, 0xf0): insn_len = 2
        elif b in (0x2f, 0x2c): insn_len = 3
        elif b in (0x20, 0x2b): insn_len = 2
        else: insn_len = 1
        if b in (0xc3, 0xc2, 0xc9, 0xca):
            d = code[off + 1]
            d = d - 256 if d >= 128 else d
            at = pc + off
            tgt = at + d
            if tgt not in boundaries:
                raise SystemExit(
                    f'ERROR: 分支 {b:#04x} @{at:#x} 的目标 {tgt:#x} 不在指令边界上'
                    f'（会跳到指令中间 -> 取指错位 -> fault 5）')
        off += insn_len

    return code, loop_pc, bne_at, '8-bit delta 表查表 + 累加 + 饱和'


def build_stub():
    """hsl stub: mov a1,a2 -> call 原厂 -> call handler -> jmp 返回点。21B。

    ★根因修复(v1.0.16)：原厂 hsl 执行后会改写 a1（CALL mask=0xf0 只保护
    D2/D3/A2/A3，不保护 a1），实测 a1 从 ctx 0x8a2012a0 变成 0x3c8。
    旧 stub 在 call 原厂后又 call handler，handler 从 a1 取 ctx -> 垃圾地址
    -> 真机黑屏/AF 跑飞。现先把 ctx 复制到受 mask 保护的 a2，handler 改从 a2 读。
    wrapper 末尾 RET(df f0 14, mask=0xf0) 会恢复调用者原始 a2，对调用者透明。
    """
    c = bytearray()
    c += b'\x96'                                      # mov a1,a2 (1B: src!=dst 无立即数)
    c += enc_call(CAVE_STUB + len(c), ORIG_FN)
    c += enc_call(CAVE_STUB + len(c), HANDLER)
    c += enc_jmp(CAVE_STUB + len(c), RET_ADDR)
    assert len(c) == 20, len(c)
    return bytes(c)


def assert_in_sec4(off, length, label):
    lo, hi = SEC4_LOAD
    if not (lo <= off and off + length <= hi):
        raise SystemExit(
            f'ERROR: {label} body {off:#x}+{length}B 超出 sec4 加载区间 '
            f'[{lo:#x},{hi:#x}) —— 真机不会加载此处，会读未初始化 RAM')
