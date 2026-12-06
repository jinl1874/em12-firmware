#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自研 E125 LUT 表（8-bit delta 版）—— 第 4 步修复版。

背景（v1.0.12 真机死机根因）：
  真机 boot 按 section 把固件从 flash 搬到 DRAM，每个 section 有加载上界（end word）。
  sec5 的加载区间是 body [0x774fe0, 0xba77e0)，其尾部 0xFF 擦除区只有 1728 字节。
  v1.0.11/v1.0.12 把 2048 字节的 16-bit 表放在 body 0xba7200，**越过加载上界 2167 字节**，
  真机上那部分从未被加载 -> handler 读到未初始化 RAM 的随机 delta -> 像素被破坏 -> 相机死机。
  模拟器直接载入整个 body，所以永远发现不了这个问题。

修复：
  表项从 signed16 改为 **signed8**（1024 项 × 1B = 1024B），
  加上 stub(19B) + handler(72B) 共 1115B，能完整放进 sec4 的 1869B 擦除区（body 0x76d893）。

索引映射与 16bit 版完全一致（10-bit，EM13 同款）：
    idx = ((signed_val >> 6) + 0x200) & 0x3ff
    out = clamp_s16(signed_val + delta[idx])

delta 范围：signed8 -> [-128, 127]。本脚本限幅 ±120（留余量），
相对 signed16 满量程 ±32767 约 0.37% —— 幅度刻意很小，
本轮真机验证的目标是「不死机 + 查表链路真实生效」，不是可见的调色效果。

曲线：
  identity         : 全 0，精确恒等，画面绝对不变
  gentle-contrast  : 中段向中心压缩（轻微降对比度），delta 限幅 ±120

用法：
  python build_lut_table8.py                          # 恒等表
  python build_lut_table8.py --curve gentle-contrast  # 曲线表
  python build_lut_table8.py --out <path>
"""
import struct, argparse, math

TABLE_N   = 0x400        # 1024 项
ENTRY_B   = 1            # signed 8-bit delta
DELTA_LIM = 120          # ±120（int8 上限 127，留余量）

# 放置位置：sec4 尾部 0xFF 擦除区（真机加载区间 body [0x5b3fe0, 0x76dfe0) 的最后一段）
# stub @ 0x76d893, handler @ 0x76d8b3, mat/tone stub @ 0x76d8fb/0x76d90b,
# table @ 0x76d920（1024B，用到 0x76dd20，仍在区内）
TABLE_OFF = 0x76D920


def clamp_s8(v):
    return max(-128, min(127, int(v)))


def build_identity():
    return [0] * TABLE_N


def build_gentle_contrast():
    """与 16bit 版同款 S 曲线：out = sign(x)*|x|^1.10，中段向中心压缩（降对比度）。"""
    out = []
    hi = 0x7fff
    for i in range(TABLE_N):
        x = (i - 0x200) * 64
        ax = abs(x)
        if ax == 0:
            y = 0
        else:
            y = math.copysign(hi * (ax / hi) ** 1.10, x)
        d = clamp_s8(round(y - x))
        d = max(-DELTA_LIM, min(DELTA_LIM, d))
        out.append(d)
    return out


def to_bytes(deltas):
    return b''.join(struct.pack('<b', d) for d in deltas)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--curve', choices=['identity', 'gentle-contrast'], default='identity')
    ap.add_argument('--out', default='_re/_lut_table8.bin')
    args = ap.parse_args()

    deltas = build_identity() if args.curve == 'identity' else build_gentle_contrast()
    raw = to_bytes(deltas)
    assert len(raw) == TABLE_N * ENTRY_B

    import os
    os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
    open(args.out, 'wb').write(raw)

    nz = sum(1 for d in deltas if d != 0)
    print(f'curve  : {args.curve}')
    print(f'table  : body {TABLE_OFF:#x}, VA {0x60021020+TABLE_OFF:#x}, '
          f'{TABLE_N} entries x {ENTRY_B}B = {len(raw)}B')
    print(f'nonzero: {nz}/{TABLE_N}')
    print(f'delta min/max: {min(deltas)}/{max(deltas)}  (限幅 ±{DELTA_LIM})')
    print(f'幅度占满量程: {max(abs(min(deltas)), abs(max(deltas)))/32767*100:.3f}%')
    print(f'head   : {raw[:24].hex()}')
    print(f'written: {args.out}')


if __name__ == '__main__':
    main()
