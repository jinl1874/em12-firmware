#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自研 E125 LUT 第 4 步修复版固件注入：8-bit delta 表。

相对 v1.0.12 的两处关键修复（v1.0.12 在真机上死机）：
  1) LUT 表 2048B(16bit) -> 1024B(8bit)，delta 限幅 ±120
  2) stub+handler+表 整体迁到 sec4 尾部擦除区 body 0x76d893..0x76dfe0（1869B），
     而非 sec5 尾部 0xba7120..0xba77e0（仅 1728B，装不下 16bit 表）

**本脚本会独立解析真机 section 加载表**（跳表 0x6004354c + end word），
并校验每一个写入区间都落在某个 section 的加载范围内；越界直接拒绝生成固件。
这是 v1.0.12 事故之后加的硬闸门 —— 模拟器整块载入 body，无法发现这类问题。

用法:
  python apply_lut_v4.py <in.bin> <out.bin> [--table <lut_table8.bin>]
"""
import sys, os, struct, hashlib, argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from patch_scaffold import Block, walk
from build_lut_handler_v4 import (
    ORIG_FN, RET_ADDR, CAVE_STUB, HANDLER, MAT_STUB, TONE_STUB, LUT_OFF,
    build_handler_at, build_stub, enc_jmp, enc_call,
)
from build_lut_table8 import TABLE_N, ENTRY_B

IMAGE_BASE = 0x60021020
SEC_JT     = 0x6004354C     # section end switch 的跳表（9 项）
SEC_TABLE  = 0x60027450     # section 表（9 行 x 12B: w0=DRAM起点, w1=源, w2=?）

HOOKS = [
    dict(name="mat",  off=0x3CC885, old=bytes.fromhex("cd18c3f054"), fn=0x3C8B9D, ret=0x3CC88A),
    dict(name="hsl",  off=0x3CB8EB, old=bytes.fromhex("cdf5f9f07c"), fn=0x3CB2E0, ret=0x3CB8FC),
    dict(name="tone", off=0x3CC8E7, old=bytes.fromhex("cd7df7f048"), fn=0x3CC064, ret=0x3CC8EC),
]

# stage-B 遗留的透传 stub（mat/tone），现在也一起搬到 sec4 区内
# （位置由 build_lut_handler_v4 统一给出，见那里的布局说明）


def load_ranges(body):
    """返回 [(name, body_lo, body_hi)]：每个 section 真机加载的 body 区间。

    双路独立推导并交叉校验：
      路 A（dest 空间）：section 表 w0 = DRAM 目标起点；
                        end-switch 跳表里 `mov imm32,d0` 的立即数 = 加载上界
      路 B（flash 源空间）：section 表 w1 = flash 源地址；
                        源区间 = [w1, w1 + (dest_hi - dest_lo))
                        再经 body<->flash 映射 (HEAD_LOAD + K = IMAGE_BASE) 换算
    两条路给出的 body 边界必须逐个相等，否则模型有误 -> 拒绝生成。
    """
    ends = []          # body 偏移空间的加载上界
    ends_raw = []      # 原始地址空间的加载上界
    for i in range(9):
        c = struct.unpack_from('<I', body, SEC_JT - IMAGE_BASE + 4 * i)[0] - IMAGE_BASE
        if body[c] != 0xfc or body[c + 1] != 0xcc:
            raise SystemExit(f'ERROR: section end switch case {i+1} 不是 mov imm32,d0')
        raw = struct.unpack_from('<I', body, c + 2)[0]
        ends_raw.append(raw)
        ends.append(raw - IMAGE_BASE)
    tbl = SEC_TABLE - IMAGE_BASE
    ranges = []
    ks = set()
    for i in range(9):
        w0, w1, w2 = struct.unpack_from('<III', body, tbl + i * 12)
        if w0 != w2:
            raise SystemExit(f'ERROR: section 表第 {i+1} 行 w0 != w2，布局假设不成立')
        # 路 A：dest 空间
        lo_a = w0 - IMAGE_BASE
        hi_a = ends[i]
        # 路 B：flash 源空间
        k = w0 - w1                       # dest = flash_src + K（9 行恒定）
        ks.add(k)
        src_hi = w1 + (ends_raw[i] - w0)  # flash 源空间的上界
        # body 偏移 <-> flash：flash_base + X，flash_base = IMAGE_BASE - K
        flash_base = IMAGE_BASE - k
        lo_b = w1 - flash_base
        hi_b = src_hi - flash_base
        if (lo_a, hi_a) != (lo_b, hi_b):
            raise SystemExit(
                f'ERROR: section {i+1} 双路推导不一致 dest=({lo_a:#x},{hi_a:#x}) '
                f'flash=({lo_b:#x},{hi_b:#x}) —— 装载模型有误，拒绝生成')
        ranges.append((f'sec{i+1}', lo_a, hi_a))
    if len(ks) != 1:
        raise SystemExit(f'ERROR: dest-src 偏移不是常量: {[hex(x) for x in ks]}')
    return ranges


def check_loaded(ranges, off, length, label):
    for name, lo, hi in ranges:
        if lo <= off and off + length <= hi:
            return name
    # 报告落在哪个区间之外，便于排查
    owner = [r for r in ranges if r[1] <= off < r[2]]
    detail = ''
    if owner:
        detail = f'（落在 {owner[0][0]} 内但越过其加载上界 {owner[0][2]:#x}）'
    raise SystemExit(
        f'ERROR: {label} body {off:#x}+{length}B 不在任何真机 section 加载范围内{detail}\n'
        f'       真机上该区域是未初始化 RAM —— 这正是 v1.0.12 死机的原因')


def check_no_overlap(regions):
    """所有写入区必须互不重叠。

    v4 初版把 mat/tone 透传 stub 放在 CAVE_STUB+0x100/+0x120，落在 LUT 表
    [0x76d913, 0x76dd13) 内部；写入顺序是「表先写、stub 后写」，stub 直接
    覆盖了表项 128~171。那些像素会加上垃圾 delta。此闸门杜绝此类事故。
    """
    regions = sorted(regions, key=lambda r: r[0])
    for i in range(1, len(regions)):
        a_off, a_len, a_name = regions[i - 1]
        b_off, b_len, b_name = regions[i]
        if a_off + a_len > b_off:
            raise SystemExit(
                f'ERROR: 写入区重叠: {a_name} [{a_off:#x},{a_off + a_len:#x}) '
                f'与 {b_name} [{b_off:#x},{b_off + b_len:#x})')


def build_passthrough_stub(h):
    code = bytearray()
    code += enc_call(h["cave"], h["fn"])
    code += enc_jmp(h["cave"] + len(code), h["ret"])
    assert len(code) == 12
    return bytes(code)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('dst')
    ap.add_argument('--table', default=None, help='8-bit LUT table bin (default: identity)')
    args = ap.parse_args()

    data = bytearray(open(args.src, "rb").read())
    assert data[:4] == b"OE\x12P", "bad magic"

    blocks, end = walk(data)
    main_blk = next((b for b in blocks if b.flags == 0x0100), None)
    assert main_blk is not None, "no main block"
    body = bytearray(main_blk.body)

    # --- 真机加载区间表 ---
    ranges = load_ranges(body)
    print('真机 section 加载区间 (body):')
    for name, lo, hi in ranges:
        print(f'  {name}: [{lo:#x}, {hi:#x})  len {hi-lo:#x}')

    # --- 校验 hook 原字节 ---
    for h in HOOKS:
        actual = bytes(body[h["off"]:h["off"] + 5])
        if actual != h["old"]:
            print(f"ERROR: {h['name']} hook bytes {actual.hex()} != {h['old'].hex()}")
            sys.exit(2)

    # --- 校验所有写入区都在加载范围内（硬闸门）---
    table_len = TABLE_N * ENTRY_B
    hcode, loop_pc, bne_at, _desc = build_handler_at(HANDLER)
    stub = build_stub()

    regions = [
        (CAVE_STUB, len(stub), 'hsl stub'),
        (HANDLER, len(hcode), 'lut handler'),
        (MAT_STUB, 12, 'mat stub'),
        (TONE_STUB, 12, 'tone stub'),
        (LUT_OFF, table_len, 'lut table (8-bit)'),
    ]
    for off, n, label in regions:
        check_loaded(ranges, off, n, label)
    for h in HOOKS:
        check_loaded(ranges, h["off"], 5, f'{h["name"]} hook')
    check_no_overlap(regions)
    print(f'加载区间校验: 全部通过（stub/handler/table/hooks 均在真机加载范围内）')
    print(f'重叠校验: 全部通过（{len(regions)} 个写入区互不重叠）')

    # --- 校验所有写入区所在区间原本是擦除区（0xFF）---
    cave_lo = min(r[0] for r in regions)
    cave_hi = max(r[0] + r[1] for r in regions)
    if not all(x == 0xFF for x in body[cave_lo:cave_hi]):
        bad = next(i for i, x in enumerate(body[cave_lo:cave_hi]) if x != 0xFF)
        print(f"ERROR: cave 区 [{cave_lo:#x},{cave_hi:#x}) 在 {cave_lo + bad:#x} 处不是 0xFF 擦除区")
        sys.exit(3)

    # --- 表数据 ---
    if args.table:
        lut = open(args.table, 'rb').read()
    else:
        from build_lut_table8 import build_identity, to_bytes
        lut = to_bytes(build_identity())
    assert len(lut) == table_len, f'table len {len(lut)} != {table_len}'

    # --- 写入 ---
    for h in HOOKS:
        if h["name"] == "hsl":
            h["cave"] = CAVE_STUB
        elif h["name"] == "mat":
            h["cave"] = MAT_STUB
        elif h["name"] == "tone":
            h["cave"] = TONE_STUB
    for h in HOOKS:
        body[h["off"]:h["off"] + 5] = enc_jmp(h["off"], h["cave"])

    hcode, loop_pc, bne_at, _desc = build_handler_at(HANDLER)
    stub = build_stub()
    assert HANDLER + len(hcode) <= MAT_STUB, 'handler overlaps mat stub'

    # --- 写入顺序：stub 先、表后 ---
    # 表必须最后写：若表与 stub 重叠，后写的表会盖掉 stub（stub 被破坏）；
    # 但那样反过来又会让 stub 盖掉表（表项变代码字节）。真正的保证是上面的
    # check_no_overlap 硬闸门 —— 两者不可能同时发生。表后写是为了让
    # 「表的内容」永远是完整的 LUT 数据，便于事后逐字节核验。
    body[CAVE_STUB:CAVE_STUB + len(stub)] = stub
    body[HANDLER:HANDLER + len(hcode)] = hcode

    # mat/tone 透传 stub（保持 stage-B 行为）
    for h in HOOKS:
        if h["name"] in ("mat", "tone"):
            s = build_passthrough_stub(h)
            body[h["cave"]:h["cave"] + len(s)] = s

    # 表最后写：确保表区字节就是 LUT 数据
    body[LUT_OFF:LUT_OFF + table_len] = lut

    changed = sum(1 for a, b in zip(body, main_blk.body) if a != b)
    print(f'\npatched bytes changed: {changed}')
    print(f'  hsl stub  @{CAVE_STUB:#x}: {stub.hex(" ")}')
    print(f'  handler   @{HANDLER:#x}: {hcode.hex(" ")}  (loop@{loop_pc:#x})')
    print(f'  lut table @{LUT_OFF:#x}: {table_len}B (8-bit x 1024), nonzero='
          f'{sum(1 for i in range(0, table_len, ENTRY_B) if lut[i] != 0)}')
    print(f'  mat stub  @{MAT_STUB:#x}, tone stub @{TONE_STUB:#x}')

    main_blk.body = bytes(body)
    out = bytearray()
    for b in blocks:
        if b.flags == 0x0100:
            out += b.rebuild(b.body)
        else:
            out += data[b.off:b.off + 32 + b.blen + 32]
    if end < len(data):
        out += data[end:]

    ver = struct.unpack_from('<H', out, 0x10)[0]
    print(f'version @0x10: {ver:#x}')
    assert ver == 0x3700, f'version changed unexpectedly: {ver:#x}'
    open(args.dst, "wb").write(out)

    vb, _ = walk(out)
    checks = [b.checksum_ok() for b in vb]
    print(f'block checks: {checks} (all ok={all(checks)})')
    assert all(checks)
    print(f'written: {args.dst} ({len(out)} bytes)')
    print(f'sha256: {hashlib.sha256(out).hexdigest()}')


if __name__ == "__main__":
    main()
