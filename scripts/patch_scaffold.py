#!/usr/bin/env python3
"""E125 (E-M1 Mark II) 固件补丁脚手架。

提供：
  1. 补丁引擎的完整实现（解扰 / 加扰 / 校验和重算 / before-byte 校验）
  2. 以 om-c-firmware 的 profiles.json 风格组织的补丁定义（占位，见下）
  3. 四个目标功能的占位补丁点（需在 IDA 中确认具体字节后填入）

【2026-12-05 复核更新】
本文件里的 PATCHES 四项全部是 status='todo'，offset/old/new 均为 None ——
它们只是"定位线索"，不是真实补丁。真实补丁（16 处，3 个 feature）
已从 v0.4.7 官方工具提取到同目录的 E125_真实补丁表.json，
并用本引擎完成端到端验证（before-byte 16/16 匹配、5 block 校验全通过）。
要生成实际补丁文件，请以 E125_真实补丁表.json 为准。

用法：
    # 只检查，不写文件
    python patch_scaffold.py OLY_E_125_3700_0000_0000.BIN --dry-run

    # 应用已定义的补丁并输出 DCOLYMP/E1259999.BIN
    python patch_scaffold.py OLY_E_125_3700_0000_0000.BIN --apply

    # 列出所有可用补丁点及其定位线索
    python patch_scaffold.py --list

⚠️ 刷写相机固件有变砖风险。务必保留原厂备份。
"""
import sys, os, struct, json, hashlib, zlib

PERM = [1, 3, 0, 2,  6, 4, 7, 5,  11, 10, 9, 8,  13, 14, 12, 15]
XOR_FF = bytes(i ^ 0xFF for i in range(256))

# ── E125 容器常量 ────────────────────────────────────────────────────────
MAIN_BLOCK_FILE_OFF = 0x00000000      # 主代码块在 .BIN 中的偏移
MAIN_BLOCK_BODY_OFF = 0x20            # body 起点（head 占 32 字节）
MAIN_BLOCK_LEN      = 0x015fffc0      # body 长度
MAIN_BLOCK_TAIL_OFF = 0x015fffe0      # tail 起点
MODEL_SIG           = b'\x12\x50'     # E125
SIG                 = b'OE'

# ── 补丁定义表 ───────────────────────────────────────────────────────────
# 每条补丁：
#   id       功能标识
#   name     中文说明
#   block    目标 block（'main' / 'lang0101' / 'data0106' / 'image0102' / 'misc010e'）
#   offset   body 内偏移（★ 需在 IDA 中确认）
#   old      期望的原字节（None = 跳过 before-byte 校验）
#   new      替换后的字节
#   status   'todo' = 待定位 / 'located' = 已定位待填字节 / 'ready' = 可直接应用
#   hint     定位线索
PATCHES = [
    # ── 1. 全镜头焦点堆栈（最简单，风险最低）──────────────────────────
    {
        'id': 'focus-stacking-all-lenses',
        'name': '焦点堆栈：解除镜头白名单限制',
        'block': 'main',
        'offset': None,
        'old': None,
        'new': None,
        'status': 'todo',
        'hint': '两处可选切入点：\n'
                '  (a) 门控函数 fcs_check_focus_stacking_enable 返回值\n'
                '      → 找到调用点，把条件跳转改成无条件成立（1 byte 补丁，最干净）\n'
                '  (b) 设置项 MODE_FOCUS_STACKING_ENABLED_LENS（body 0x14293f5 附近的名称表）\n'
                '      → 找到该设置项的读写处理，强制写入 1\n'
                '  参考命令：mcon focus lens <val> <val>  (mf lens | stacking lens 0:off/1:on)\n'
                '  参考：Shooting::getFocusStackingStatus @ body 0xa8c2b1',
    },
    # ── 2. IR 红蓝通道交换 ─────────────────────────────────────────────
    {
        'id': 'ir-red-blue-swap',
        'name': 'IR 拍摄：红蓝通道交换',
        'block': 'main',
        'offset': None,
        'old': None,
        'new': None,
        'status': 'todo',
        'hint': '落点候选（按可能性排序）：\n'
                '  (a) ISP WB 增益键 kWBgainR_ / kWBgainB_（body 0xfcab28 / 0xfcab45）\n'
                '      → 让这两者的查表结果对调\n'
                '  (b) 色彩模式分发 mcon color p/u/d/du/dd（body 0x1429ead）\n'
                '      → 增加一个 IR 模式分支，插入 R/B 交换\n'
                '  (c) setWbsSetting()（body 0xb50851）的 WBAdjustRB 分支\n'
                '  ⚠ 必须排除 COLORTONE_MONOTONE（body 0xac41e1）单色模式\n'
                '  ⚠ 会破坏正常白平衡 —— 建议做成条件启用而非常开',
    },
    # ── 3. Panasonic 光圈环（协议扩展，最复杂）─────────────────────────
    {
        'id': 'panasonic-aperture-ring',
        'name': 'Panasonic 镜头光圈环（A/M 模式）',
        'block': 'main',
        'offset': None,
        'old': None,
        'new': None,
        'status': 'todo',
        'hint': '需要多个 patch site + 一段 code cave：\n'
                '  (a) lens-state 请求构造：把 p2 的 bit0 置位\n'
                '      原 c1 80 [00 06] → 新 c1 80 [00 07]\n'
                '  (b) state parser：多读一个 u16（0x8000=A档/无效）\n'
                '  (c) reply 长度计算：+2\n'
                '  (d) A/M 模式下用 ring 值替代机身光圈值\n'
                '      A=2 / M=4，条件含 FIX DATA LENS == 1\n'
                '  (e) gate 白名单：放开 record +1096 flags bit7 等判定\n'
                '  (f) code cave：从固件里的 0xff run 征用空间\n'
                '  参考字符串：\n'
                '    usage:lens aperture [mode] [av_target]  @ body 0x19a6df\n'
                '    FIX DATA LENS                            @ body 0x1a002a\n'
                '    updateLensState()                        @ body 0xb4cff7\n'
                '  ⚠ E125 无现成地址表 —— E143 的地址不可套用，必须重新定位',
    },
    # ── 4. 新 UI 移植（风险最高）─────────────────────────────────────
    {
        'id': 'new-ui-port',
        'name': 'OM-5 II / OM-1 新 UI 移植（菜单 / SCP / 取景）',
        'block': 'main',
        'offset': None,
        'old': None,
        'new': None,
        'status': 'todo',
        'hint': '跨机型移植，涉及三层：\n'
                '  资源层：新 UI 图像（blk0102）/ 字体字符串（blk0101）/ 数据（blk0106）\n'
                '  逻辑层：SCP 绘制 + 取景渲染 + 菜单状态机（主代码块 GUI App 段）\n'
                '  数据层：菜单项定义表 + 设置项注册表\n'
                '  切入点：LEGACY_SCP（body 0x100367d，全块仅 4 处引用）\n'
                '  → 找到这 4 处，定位新旧 UI 模式判定开关\n'
                '  ⚠ 社区记录：同款移植曾多次黑屏（未映射地址访问）\n'
                '  ⚠ 务必准备原厂救砖固件',
    },
]

# ── 容器操作 ─────────────────────────────────────────────────────────────
def descramble(b):
    out = bytearray(b)
    n = len(b) - len(b) % 16
    for k, p in enumerate(PERM):
        out[k:n:16] = b[p:n:16].translate(XOR_FF)
    return bytes(out)


def scramble(b):
    out = bytearray(b)
    n = len(b) - len(b) % 16
    for k, p in enumerate(PERM):
        out[p:n:16] = b[k:n:16].translate(XOR_FF)
    return bytes(out)


def sum32(b):
    n = len(b) - len(b) % 4
    return sum(memoryview(b)[:n].cast('I')) & 0xFFFFFFFF


class Block:
    """容器中的一个 block。"""

    def __init__(self, data, off):
        self.off = off
        self.head = bytearray(data[off:off + 32])
        self.sig = bytes(self.head[0:2])
        self.model = bytes(self.head[2:4])
        self.load = struct.unpack_from('<I', self.head, 8)[0]
        self.blen = struct.unpack_from('<I', self.head, 0xC)[0]
        self.ver = struct.unpack_from('<H', self.head, 0x10)[0]
        self.flags = struct.unpack_from('<H', self.head, 0x14)[0]
        self.body_raw = data[off + 32:off + 32 + self.blen]
        self.tail = bytearray(data[off + 32 + self.blen:off + 64 + self.blen])
        self.scrambled = self.flags != 0
        self.body = descramble(self.body_raw) if self.scrambled else self.body_raw

    def checksum_ok(self):
        h = bytearray(self.head); h[0x1C:0x1C + 4] = b'\x00' * 4
        return ((sum32(h) + sum32(self.body) + sum32(self.tail)) & 0xFFFFFFFF) == 0

    def rebuild(self, new_plain_body):
        """用新的明文 body 重建 head/body/tail（含校验和修正）。

        校验式： sum32(head) + sum32(解扰后的body) + sum32(tail) == 0
        ⚠ 注意：求和对象是**解扰后**的明文 body，不是加扰后的原始字节。
          （这一点最容易搞反 —— 对加扰后的数据求和一定不为 0。）

        设 X = sum32(tail 除校验和字段以外的部分)，
        则 tail_cks 必须满足  tail_cks = -(sum32(head) + sum32(body明文) + X)。
        """
        head = bytearray(self.head)
        head[0x1C:0x1C + 4] = b'\x00' * 4
        tail = bytearray(self.tail)
        raw = scramble(bytes(new_plain_body)) if self.scrambled else bytes(new_plain_body)

        # tail 中除校验和字段外的部分（校验和字段先清零再求和）
        tail_base = bytearray(tail)
        tail_base[0x1C:0x1C + 4] = b'\x00' * 4
        x = sum32(tail_base)

        # ★ 对解扰后的明文 body 求和，不是对加扰后的 raw
        ck = (-(sum32(head) + sum32(bytes(new_plain_body)) + x)) & 0xFFFFFFFF
        tail[0x1C:0x1C + 4] = struct.pack('<I', ck)
        return bytes(head) + raw + bytes(tail)


def walk(data):
    """遍历所有 block。"""
    blocks, off = [], 0
    while off + 32 <= len(data):
        if data[off:off + 2] not in (b'OE', b'OM', b'OA', b'OL'):
            break
        blocks.append(Block(data, off))
        off += 32 + blocks[-1].blen + 32
    return blocks, off


# ── 补丁应用 ─────────────────────────────────────────────────────────────
def apply_patch(blk, patch, verbose=True):
    """对单个 block 应用一条补丁。返回 (ok, message)。"""
    if patch['offset'] is None or patch['new'] is None:
        return False, '补丁未定位（offset/new 为空）'
    off, new = patch['offset'], patch['new']
    if off + len(new) > len(blk.body):
        return False, f'偏移越界（block body 长 {len(blk.body)}）'
    if patch['old'] is not None:
        actual = bytes(blk.body[off:off + len(patch['old'])])
        if actual != patch['old']:
            return False, (f'before-byte 不匹配\n'
                           f'      期望: {patch["old"].hex(" ")}\n'
                           f'      实际: {actual.hex(" ")}')
    body = bytearray(blk.body)
    body[off:off + len(new)] = new
    blk.body = bytes(body)
    if verbose:
        print(f"    ✔ {patch['id']} @ body 0x{off:x}")
    return True, '已应用'


def list_patches():
    print('=' * 74)
    print('E125 可用补丁点')
    print('=' * 74)
    for p in PATCHES:
        mark = {'todo': '[待定位]', 'located': '[已定位]', 'ready': '[可用]'}[p['status']]
        print(f"\n● {p['id']}  {mark}")
        print(f"  {p['name']}")
        print(f"  block={p['block']}  offset={p['offset']}  old={p['old']}  new={p['new']}")
        for line in p['hint'].split('\n'):
            print(f"    {line}")
    print('\n' + '=' * 74)
    print(f"共 {len(PATCHES)} 个补丁点；当前状态："
          f"{sum(1 for p in PATCHES if p['status'] == 'todo')} 个待定位")


def main():
    args = sys.argv[1:]
    if '--list' in args:
        list_patches()
        return 0
    if not args:
        print(__doc__)
        return 1

    path = args[0]
    dry = '--dry-run' in args
    data = bytearray(open(path, 'rb').read())
    print(f'输入: {path}  ({len(data)} 字节)')
    print(f'SHA-256: {hashlib.sha256(data).hexdigest()}\n')

    blocks, end = walk(data)
    print(f'解析到 {end:#x} / {len(data):#x}，共 {len(blocks)} 个 block\n')

    by_flags = {b.flags: b for b in blocks}
    print('block 清单:')
    for i, b in enumerate(blocks):
        ok = b.checksum_ok()
        print(f"  [{i}] flags=0x{b.flags:04x} load=0x{b.load:08x} "
              f"len=0x{b.blen:x} 校验={'✅' if ok else '❌'}")
    print()

    # 主代码块
    main_blk = by_flags.get(0x0100)
    if main_blk is None:
        print('未找到主代码块 (flags=0x0100)')
        return 1
    if main_blk.model != MODEL_SIG:
        print(f'⚠ 型号签名不匹配: {main_blk.model.hex()} != {MODEL_SIG.hex()}')

    print('待应用的补丁:')
    applied = 0
    for p in PATCHES:
        if p['block'] != 'main':
            print(f"    – {p['id']} (目标 block {p['block']}，暂未实现)")
            continue
        ok, msg = apply_patch(main_blk, p)
        if ok:
            applied += 1
        else:
            print(f"    – {p['id']}: {msg}")

    print(f'\n成功应用 {applied} / {len(PATCHES)} 个补丁')

    if dry or applied == 0:
        print('\n(dry-run 或无补丁应用，未写出文件)')
        return 0

    # 重建文件
    out = bytearray()
    off = 0
    for b in blocks:
        if b.off == MAIN_BLOCK_FILE_OFF:
            out += main_blk.rebuild(main_blk.body)
        else:
            out += data[b.off:b.off + 32 + b.blen + 32]
    # 文件尾部残留
    if end < len(data):
        out += data[end:]

    os.makedirs('DCOLYMP', exist_ok=True)
    dst = 'DCOLYMP/E1259999.BIN'
    open(dst, 'wb').write(out)
    print(f'\n已写出: {dst}  ({len(out)} 字节)')

    # 验证
    vb, ve = walk(out)
    print('\n输出校验:')
    for i, b in enumerate(vb):
        print(f"  [{i}] flags=0x{b.flags:04x} 校验={'✅' if b.checksum_ok() else '❌'}")
    print(f'\n⚠ 刷写有变砖风险。请把此文件放到 SD 卡 DCOLYMP/ 目录，'
          f'开机按住 OK 键。务必保留原厂备份。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
