# E125 胶片 LOOK 移植报告 —— E-M1X Stage13 → OM-D E-M1 II

**日期**：2026-12-06
**目标机型**：OM-D E-M1 II（机型码 E125，固件 v3.7.0）
**产物**：`BIN_EDITED/E125_v1.0.15_STAGE13_LOOK.BIN`
**SHA256**：`02ca95d8b6b9c694c2ed126a6b78a5d10bd7fbcf75d8ff581162580dd660a499`
**大小**：93,050,944 B（与原厂一致）　**内部版本字段**：保持 `0x3700`
**状态**：模拟器验证通过，**未刷真机**

---

## 1. 任务与结论摘要

用户提供的海报是 `bk2gf59w5d-ui/em1x-mod` 的 Release v2.1.0：**E-M1X 六套胶片 LOOK + 视图限时解除 + 景深合成白名单**。
该 Release **不发布固件**，而是发布一个"从 OM 官方服务器拉 E-M1X v2.4 → 本地生成 Stage13"的 Builder，
产物 `E1349999.BIN` 是 **E-M1X(1340) 专用**，容器块数/机型码/文件大小都与 E-M1 II 不同，**不能直接刷进 E125**。

因此本次工作的实质是：**逆向 Stage13 的实现机制 → 等价移植到 E125 → 生成 E1259999.BIN → 模拟器验证 → 准备刷机**。

**结论**：✅ Stage13 机制已 100% 解码，E125 侧全部锚点 100% 定位，移植完成度经逐字节审计证明无遗漏，
模拟器 boot 稳定（1.049 亿指令无 fault），30 处补丁在运行时 RAM 中全部读回正确。

| 项目 | 结果 |
|---|---|
| Stage13 机制解码 | ✅ 完全解码（代码洞 blob / LUT / record 表 / 名称串 / 6 类补丁） |
| E125 锚点定位 | ✅ 调用点、applier、property reader、描述符表、视频/景深锚点全部命中 |
| blob 移植保真度 | ✅ 与官方 blob **逐字节一致**，仅 5 处地址需重定位（20 字节） |
| 描述符表完整性 | ✅ 全盘审计证明 E125 只有 4 张相关表（官方 6 张），**无遗漏** |
| 块校验 | ✅ block0 校验和 sum == 0 |
| 模拟器 boot | ✅ state=running，104,942,538 指令，无 cpu_fault |
| 运行时补丁读回 | ✅ 30/30 全部正确 |
| 真机验证 | ⏳ **未做**（需用户刷机） |

---

## 2. Stage13 机制完整解码

官方 manifest：`oly-fw-byte-patches/1` 格式，`{offset, data}`，offset 相对 **block0 解扰后明文 body 起点**，
共 **116 段 / 793 字节**。

### 2.1 补丁分类（本次审计产出）

| 类别 | 段数 | 字节 | 内容 |
|---|---|---|---|
| cave-blob | 38 | 525 | 代码洞 blob（0x240 B） |
| descr-table | 72 | 252 | 6 张 picture-profile 描述符表 × 6 项 |
| call-site | 1 | 5 | 调用点 `call` → `jmp` |
| count-byte | 1 | 1 | profile 计数 `0x06 → 0x0B` |
| video-limit | 3 | 8 | 视频限时（4 个偏移，官方分散写） |
| fcs-whitelist | 1 | 2 | 景深合成白名单 |

### 2.2 代码洞 blob（0x240 B）

E-M1X 位置 body `0xB49E0`（VA `0x600D5A00`），原为整片 `0xFF`。结构：

```
+0x00  wrapper
       call helper(+0x60)        ; 取 record 指针
       call 原厂 applier (dd rel32)
       call helper(+0x60)        ; 再取一次
       从 record 拷 24 个 signed halfword 到 ctx 的 12 个 24B 槽
         （每槽写 +0x12 / +0x16 两 halfword；a1 += 4, a0 += 24, 循环 12 次）
       jmp 回原调用点返回地址 (dc rel32)

+0x60  helper
       d0 = 0xD3 (property id)
       call property reader (dd rel32)
       if d0 >= 8: d0 = 0
       a0 = LUT[blob+0x8C]
       d0 = LUT[d0]
       d1 = 0x3C (stride)
       a0 = table[blob+0x94] + d0 * 0x3C
       ret

+0x8C  mode→record LUT (8 B) = [1, 2, 3, 5, 0, 4, 0, 0]

+0x94  record 表：6 条 × 0x3C stride，每条 24 个 signed halfword
       （对比度 / 饱和度 / 锐度 / 色调偏移，量级 ±7000）

+0x200 六个 LOOK 名称 (ASCII)：
       Astia / Portra 400 / Classic Neg / Eterna / Polaroid / Cross Proc.
       相对偏移 {0x00, 0x06, 0x11, 0x1D, 0x24, 0x2D}
```

### 2.3 描述符表改写形状

每张表 6 项，每项 12 字节：`kind@0(u16) | id@2(u16) | nameptr@4(u32) | tail@8(u32)`

| 字段 | 原厂 | 改写后 |
|---|---|---|
| kind | 4 | 1 |
| id | 0xCA9/0xCBE/0xCBF/0xCAF/0xCC0/0x26A | 0x001B |
| nameptr | 原厂名称表基址 | `blob+0x200 + Δ[k]` |
| tail (idx) | 保留不变 | 保留不变 |

**关键事实**：官方 mod 把 6 张表共 24 个 entry 的 nameptr **全部指向同一组 6 个地址**（`cave+0x200+Δ`），
不是分组指向不同基址。本移植完全遵循该写法。

---

## 3. E-M1X → E125 锚点映射

| 锚点 | E-M1X | E125 | 验证方式 |
|---|---|---|---|
| 调用点 | `0x3D8E98` | **`0x3CB893`** | 两机型指令字节**完全相同**：`cd 8f fd f0 60` |
| applier | `0x3D8C27` | **`0x3CB622`** | 前 `0x4D` 字节逐字节相同；32 条分支偏移一一对应 |
| ctx profile 偏移 | `+0x2B0` | **`+0x2B0`** | `fa c0 b0 02` 两机型相同 |
| property reader | `0x2C441F` | **`0x2B95E2`** | `1ccd` case 簇（13 case）一一对应 |
| 描述符表 | 6 张（3 组 × 2 张） | **4 张（2 组 × 2 张）** | 全盘宽松扫描，见 §4 |
| 视频限时 | `0x33E3C8..0x33E3D3` | **`0x3339B2..0x3339BD`** | 原厂字节**逐字节相同**，改写后亦相同 |
| 景深合成白名单 | `0x68BEB2` | **`0x635A2A`** | — |
| profile 计数字节 | `0x4B4670` | **`0x4BC710`** | 6×0x3C 上下文匹配命中 |
| 代码洞 | `0xB49E0` | **`0x12C58A4`** | 0xFF run 104 KB，避开 LUT v1.0.11 占用的 `0xBA7120` |

### 3.2 真机 section 闸门（★v1.0.12 死机教训，必须过）

E125 属 **flash-copy family**：真机开机时按 **section** 从 flash 搬到 DRAM，**不是整块搬**。
**越过某 section 加载上界的区域在真机上就是未初始化 RAM** —— 模拟器整块载入 body，
所以「模拟器无 fault」根本查不出这类问题。v1.0.12 正是因此真机死机。

构建脚本已内置 `apply_lut_v4.load_ranges()` 双路推导 + `check_loaded()` + `check_no_overlap()` 闸门：

```
  sec1   [0x000bcfe0, 0x00235fe0)    1508.0 KB
  sec2   [0x0028cfe0, 0x0055f7e0)    2890.0 KB
  sec3   [0x005707e0, 0x005b1fe0)     262.0 KB
  sec4   [0x005b3fe0, 0x0076dfe0)    1768.0 KB
  sec5   [0x00774fe0, 0x00ba77e0)    4298.0 KB
  sec6   [0x00bcffe0, 0x012c5fe0)    7128.0 KB
  sec7   [0x012defe0, 0x013cbfe0)     948.0 KB
  sec8   [0x013d17e0, 0x013d17e0)       0.0 KB
  sec9   [0x013d57e0, 0x0144bfe0)     474.0 KB
  OK  Stage13 blob             0x012c58a4+576B  -> sec6
  OK  call site                0x003cb893+5B    -> sec2
  OK  video beq                0x003339b2+2B    -> sec2
  OK  video mov                0x003339b6+10B   -> sec2
  OK  fcs whitelist            0x00635a2a+2B    -> sec4
  OK  descr table 0x126b4f8    0x0126b4f8+72B   -> sec6
  OK  descr table 0x126e518    0x0126e518+72B   -> sec6
  OK  descr table 0x1278fb0    0x01278fb0+72B   -> sec6
  OK  descr table 0x127c048    0x0127c048+72B   -> sec6
  OK  count byte               0x004bc710+1B    -> sec2
  OK  no write-region overlap
```

代码洞 `0x12C58A4` 距 sec6 上界 `0x12C5FE0` 还有 4796 字节，blob 末端 `0x12C5AE4` —— **安全**。
（备用候选：sec1 `0x235CC8`、sec2 `0x55F16C`、sec3 `0x5B1A4C`、sec7 `0x13CBD7C`，
见 `learning/find_code_cave.py`。）

### 3.3 需要重定位的 5 个地址（blob 内）

| blob 偏移 | 类型 | 目标 | 重定位值 |
|---|---|---|---|
| `+0x2B` | `dd rel32` | 原厂 applier | `0x603EC642` |
| `+0x66` | `dd rel32` | property reader | `0x602DA602` |
| `+0x5B` | `dc rel32` | jmp 回原返回地址 | `0x603EC8B8` |
| `+0x75` | `mov imm32` | LUT 地址 | `0x612E6950` (= cave+0x8C) |
| `+0x81` | `mov imm32` | record 表地址 | `0x612E6958` (= cave+0x94) |

**rel32 语义已用原厂固件反推验证**：rel32 = `target_body − (cave_body + 指令偏移)`，
body 偏移空间与 VA 空间等价（`image_base = 0x60021020`，两机型相同）。

---

## 4. 完整性论证

### 4.1 描述符表无遗漏（全盘审计）

宽松扫描（不假设 kind==4，只按 id ∈ {0xCA9,0xCBE,0xCBF,0xCAF,0xCC0,0x26A} 且记录间距 12 字节链式聚类）：

- **E125**：仅 4 张 kind==4 表 —— `0x126B4F8` / `0x126E518`（一组，nameptr 同为 `0x6128C020`）、
  `0x1278FB0` / `0x127C048`（一组，nameptr 同为 `0x61299AD8`）
- **E-M1X**：6 张 —— `0x11B0588`/`0x11B3514`、`0x125FA94`/`0x1262A94`、`0x126DDF4`/`0x1270E6C`

E125 是 **2 组 × 2 张成对**，E-M1X 是 **3 组 × 2 张成对**。差异是机型固有的菜单分组数不同，
**不是移植遗漏** —— E125 中不存在第 5、第 6 张同类表。

### 4.2 blob 逐字节一致

`learning/stage13_coverage.py` 把 E125 生成的 blob 与官方 blob 对比：
**差异恰好 20 字节 = 5 个重定位地址 × 4 字节，无任何额外差异**（unexpected = ∅, missing = ∅）。

### 4.3 视频限时逐字节等价

`learning/video_limit_compare.py`：E-M1X 与 E125 该区域 32 字节**原厂完全相同**，
应用官方改动后两边也完全相同：

```
stock   c80ca009 c808a004 c809ca0d 2ccc 06ca052c 201c 60ca2ffc ...
patched c80ca009 c808a004 c804ca0d fccc 70707070 cbcb 60ca2ffc ...
```

---

## 5. E125 移植产物清单（30 处 / 882 字节）

| # | body 偏移 | 原厂 | 改写后 | 说明 |
|---|---|---|---|---|
| 1 | `0x12C58A4` (0x240 B) | `FF…` | Stage13 blob | 代码洞 blob（5 处地址已重定位） |
| 2 | `0x3CB893` | `cd 8f fd f0 60` | `dc 11 a0 ef 00` | call applier → jmp wrapper |
| 3 | `0x3339B2` | `c8 09` | `c8 04` | 视频限时分支重定向 |
| 4 | `0x3339B6` | `2c cc 06 ca 05 2c 20 1c` | `fc cc 70 70 70 70 cb cb` | 视频限时上限 1740/7200 → 0x70707070 |
| 5 | `0x635A2A` | `c9 04` | `cb cb` | 景深合成白名单 bne 强制通过 |
| 6 | `0x4BC710` | `06` | `0b` | profile 计数 6 → 11 |
| 7–30 | 4 张表 × 6 项 | kind=4, id=… | kind=1, id=0x001B, nameptr=blob+0x200+Δ | LOOK 描述符 |

补丁 JSON：`OUTPUT/PATCH_JSON/E125_v1.0.15_STAGE13_LOOK.patch.json`

**真机 section 闸门**：以上 10 个写入区全部通过 `check_loaded()`，分别落在 sec2 / sec4 / sec6
（详见 §3.2），互不重叠。闸门已固化进构建脚本 —— 任何越界或重叠都会**直接拒绝生成固件**。

---

## 6. 模拟器验证（om-emu）

```
node bin/play.mjs --model E125 --nvram off --no-browser --debug-api --port N --main <fw>
```

| 检查项 | 结果 |
|---|---|
| `state` | `running`，`routed: true` |
| `stats` | insns = 104,942,538，**无 cpu_fault** |
| `read` 0x603549D2 (视频 beq) | `c804…` ✅ |
| `read` 0x603549D6 (视频 mov) | `fccc70707070cbcb…` ✅ |
| `read` 0x60656A4A (景深 bne) | `cbcb…` ✅ |
| `read` 0x603EC8B3 (调用点) | `dc11a0ef00…` ✅ |
| `read` 0x604DD730 (计数字节) | `0b…` ✅ |
| `read` 0x612E68C4 (blob, 576 B) | 与官方 blob 仅差 20 字节（5 处重定位）✅ |
| 解码 blob+0x2B | → `0x603EC642`（applier）✅ |
| 解码 blob+0x66 | → `0x602DA602`（property reader）✅ |
| 解码 blob+0x5B | → `0x603EC8B8`（返回地址）✅ |
| 解码 blob+0x75 / +0x81 | → `0x612E6950` / `0x612E6958`（cave+0x8C / +0x94）✅ |
| 4 张描述符表 | 全部 kind=1 / id=0x001B / nameptr 指向 LOOK 名 ✅ |
| LOOK 名称串 | Astia / Portra 400 / Classic Neg / Eterna / Polaroid / Cross Proc. ✅ |
| block0 校验和 | sum = `0x00000000` ✅ |

**固件未改动内部版本字段**（保持 `0x3700`），否则 updater 会拒绝且需重算校验。

---

## 7. 已知差异与风险

1. **描述符组数 2 vs 3**：E125 只有 2 组 picture-profile 列表，E-M1X 有 3 组。
   官方 mod 在 E-M1X 上把 3 组全改成同样的 6 个 LOOK；本移植把 E125 的 2 组同样处理。
   菜单里可能出现两处相同的 LOOK 列表 —— 属机型固有结构，非移植错误。

2. **模拟器无法验证真实成像**：om-emu 无真实 ISP，LOOK 的实际色彩效果（对比度/饱和度/锐度/色调偏移
   24 个 halfword 的落地）**只能在真机上目视确认**。模拟器只能证明"代码路径与数据结构正确、
   不崩溃、参数被正确写入"。

3. **applier 属拍摄 still 链**：空相机空闲态不会走到 `0x3CB622`，因此"调用点被命中"无法在模拟器
   无相机状态下观测（与项目内 hsl 断点 0 命中同一原因）。

4. **视频限时 / 景深白名单**：这两项与 LOOK 无关，是原 mod 的附加功能。若只想上 LOOK，
   可只保留 #1/#2/#6/#7–30 五类补丁。

5. **★已写入 G 盘（2026-12-06 08:50）**：`G:/DCOLYMP/E1259999.BIN` 读回 SHA
   `02ca95d8…` 与源一致，容器 5 块 / 版本 0x3700 / block0 sum=0 / 补丁点抽查全对。
   卡根目录另放原厂 `OLY_E_125_3700_0000_0000.BIN`（`691a8a8e…`）作刷砖保险。
   卡上原有固件是 v1.0.06 NO_IR_NO_UI（`cbc8b3e5…`），已被本版覆盖。

6. **★a1 寄存器安全性（针对同项目 v1.0.14 的真机死机教训）**：
   自研 LUT 线 v1.0.14 曾在 call 原厂 hsl 后继续依赖 a1，而原厂 `CALL mask=0xf0`
   只保护 D2/D3/A2/A3、不保护 A1 → 真机黑屏（v1.0.16 已修）。
   **本 Stage13 wrapper 不受此缺陷影响**，逐条反汇编证据：
   - `+0x05` / `+0x09`：`mov a1,0x8(sp)` / `mov a1,0x10(sp)` —— **在 call 原厂 applier 之前**把 ctx 存入栈；
   - `+0x12`：`mov 0x10(sp),a1` —— 第一段拷贝从栈恢复 ctx，不依赖 call 后的 a1；
   - `+0x3f`：`mov 0xc(a2),a0` —— call 原厂 applier（`dd …,regs=0xf0`）**之后**，ctx 来自
     **受 mask 保护的 a2**，完全不读 a1；
   - 官方 E-M1X 原版逐字节一致，只重定位 5 个地址（见 §4.2）。
   这是官方实现本来就做对的点，本移植未改动这段语义。

> ⚠️ **刷机前请注意**：项目里 v1.0.12（LUT CURVE）曾因地址越界真机死机，
> 用户相机此前处于死机状态，现确认刷回 v1.0.06（`cbc8b3e5…`）后**硬件完全正常**，
> 问题锁定在 LUT 补丁链而非机身。本版本自身的 section 闸门已全绿（见 §3.2），
> 且不存在上述 a1 缺陷。卡根目录原厂固件可作失败回退。

---

## 8. 刷机方法（真机）

依据 `_em1x_mod/src/docs/INSTALL.md`：

1. FAT32 格式的 SD 卡（≤32 GB），根目录放置固件名为 **`E1259999.BIN`**；
2. 卡根需有目录 **`DCOLYMP`**；
3. 相机内先执行"删除/格式化卡片"，然后**按住 OK 键开机**；
4. **LED 橙色常亮 = 正在刷写**，等待其变为闪烁/常亮其他状态；
5. 刷写完成关机，取卡。

⚠ 刷机前务必确认电量充足、固件文件名与机型码匹配（**E1259999.BIN 是 E-M1 II**，
`E1209999.BIN` 是 E-M10 II，不要混）。

### 8.1 ★六套 LOOK 在相机菜单哪里（本次追加实证）

上游 README 明确："LOOK 通过修改版中的**自定义影像数据**提供，不新增官方固件
原本不存在的影像模式枚举。" 固件侧实证：被改写的 6 项描述符原始 id
`0xCA9/0xCBE/0xCBF/0xCAF/0xCC0/0x26A` + `tail` 索引 `0/1/2/5/3/0`，
正对应 E-M1 II 的 6 个可编辑 picture-mode 槽位。Olympus 官方手册（E-M1 II
"Creating Custom Picture Modes"，p.219/392）给出路径：

```
MENU  →  [拍摄菜单 1]（相机图标标签） →  [画面模式 / Picture Mode]
      →  光标移到  [自定义 / Custom]  →  按右方向键 / OK 进入
```

进入 [Custom] 后即可看到 6 个原本写着
`i-Enhance / Vivid / Natural / Muted / Portrait / Monochrome` 的槽位，
本固件已把它们的**显示名**换成：

| 槽位 | 原厂名 | 本固件显示名 |
|---|---|---|
| 1 | i-Enhance | **Astia** |
| 2 | Vivid | **Portra 400** |
| 3 | Natural | **Classic Neg** |
| 4 | Muted | **Eterna** |
| 5 | Portrait | **Polaroid** |
| 6 | Monochrome | **Cross Proc.** |

**关键：只改名字不会生效** —— 还必须回到上一层 [画面模式]，选中 **`Custom`（自定义，
手册里记作 K）** 作为当前画面模式，拍出来的照片才会套用对应 LOOK 参数。
若仍停在 i-Enhance/Vivid 等原模式，看到的只是名字变了、成像不变。

- E125 有 **2 组** picture-profile 描述符（4 张成对表，见 §4.1），
  所以在拍照与视频两套画面模式设置里都可能各自出现一份相同的 LOOK 列表，属机型固有结构。
-  playback/回放菜单里没有这个入口；只在**拍摄菜单 1**。
- 若菜单里完全看不到新名字：先确认已刷入本版本（设置菜单版本仍显示 3.7.0，
  修改版不改版本号），再进 [Custom] 子界面而不是只看 [画面模式] 顶层列表。

---

## 9. 相关脚本

| 脚本 | 作用 |
|---|---|
| `learning/build_e125_stage13.py` | 构建 E125 Stage13 固件 + patch JSON（含锚点自检、blob 重定位、块校验自检） |
| `learning/verify_e125_stage13.py` | om-emu 验证（boot/fault/30 处运行时读回/blob 对比/描述符表解码） |
| `learning/decode_stage13.py` | 官方 Stage13 manifest 完整解码 |
| `learning/stage13_coverage.py` | 补丁覆盖度审计（官方 116 段分类 + blob 逐字节对比） |
| `learning/look_tables_audit.py` | 两机型描述符表全盘宽松扫描（证明 E125 无遗漏） |
| `learning/video_limit_compare.py` | 视频限时补丁点逐字节对比 |
| `learning/find_code_cave.py` | 扫描真机 section 内可用的代码洞（含已占用区标注） |
| `_re/disfull.mjs` | 完整 MN10300 反汇编器（修正 `dd`/`dc` rel32 读取偏移 off-by-one） |

---

## 10. 参考

- 上游：`github.com/bk2gf59w5d-ui/em1x-mod` Release v2.1.0（Builder + Stage13 manifest）
- 原厂固件：`Origin/OLY_E_125_3700_0000_0000.BIN`（E-M1 II v3.7.0）
- 对照：`Origin/OLY_EM1X_134_2400_0000_0000.BIN`（E-M1X v2.4.0）
