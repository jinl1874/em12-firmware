// Full MN10300 disassembler: mnemonic text (from mndis's table) + authoritative
// branch/call targets (from emu's isa.mjs decode).
// Fixes mndis's known bugs:
//   * `dd`/`dc` rel32 is read at o+1, not o+2
//   * `cd`/`cc` rel16 target is o + s16 (relative to the instruction address)
//   * `f0` `fc`/`fd`/`fe` families
// Usage: node _re/disfull.mjs <file> <baseHex> <count>
import fs from 'node:fs';
import { decode, u16, u32 } from '../om-emu-main/emu/fwmap/isa.mjs';

const [file, baseArg, countArg] = process.argv.slice(2);
const blob = fs.readFileSync(file);
const base = parseInt(baseArg, 16);
const count = parseInt(countArg || '80');
const pad = Buffer.alloc(base + blob.length, 0xff);
blob.copy(pad, base);
const end = base + blob.length;

const D = (n) => `d${n}`, A = (n) => `a${n}`;
const sx8 = (x) => (x << 24) >> 24;
const s16 = (x) => (x << 16) >> 16;
const s32 = (x) => (x | 0);

function mnem(b, p) {
  const op = b[p], q = b[p + 1];
  const m = (x) => (x >> 2) & 3, n = (x) => x & 3;
  const i8 = () => sx8(q);
  const ua16 = () => u16(b, p + 1);
  const sa16 = () => s16(ua16());
  const ua32 = () => u32(b, p + 2);

  if (op <= 0x0f) {
    const r = op >> 2;
    if ((op & 3) === 0) return `clr ${D(r)}`;
    const a = ua16();
    return [`mov ${D(r)},0x${a.toString(16)}`, `movbu ${D(r)},0x${a.toString(16)}`,
      `movhu ${D(r)},0x${a.toString(16)}`][(op & 3) - 1];
  }
  if (op >= 0x10 && op <= 0x1f) return ['extb', 'extbu', 'exth', 'exthu'][(op >> 2) & 3] + ' ' + D(n(op));
  if (op >= 0x20 && op <= 0x2f) {
    const r = op & 3;
    if ((op & 0x0c) === 0) return `add ${i8()},${A(r)}`;
    if ((op & 0x0c) === 4) return `mov 0x${ua16().toString(16)},${A(r)}`;
    if ((op & 0x0c) === 8) return `add ${i8()},${D(r)}`;
    return `mov 0x${sa16().toString(16)},${D(r)}`;
  }
  if (op >= 0x30 && op <= 0x3f) {
    const r = op & 3;
    if ((op & 0x0c) === 0) return `mov 0x${ua16().toString(16)},${A(r)}`;
    if ((op & 0x0c) === 4) return `movbu 0x${ua16().toString(16)},${A(r)}`;
    if ((op & 0x0c) === 8) return `movhu 0x${ua16().toString(16)},${A(r)}`;
    return `mov sp,${A(r)}`;
  }
  if (op >= 0x40 && op <= 0x5f) {
    const r = op & 3;
    if (op >= 0x42 && op <= 0x4f) {
      return `mov ${((op & 0x0c) === 2 || (op & 0x0c) === 6) ? D(m(op)) : A(m(op))},0x${q.toString(16)}(sp)`;
    }
    if (op >= 0x50 && op <= 0x53) return `inc4 ${A(r)}`;
    if (op >= 0x54 && op <= 0x57) return `asl2 ${D(r)}`;
    return `mov 0x${q.toString(16)}(sp),${(op & 0x0c) === 8 ? D(r) : A(r)}`;
  }
  if (op >= 0x60 && op <= 0x6f) return `mov ${D(m(op))},(${A(n(op))})`;
  if (op >= 0x70 && op <= 0x7f) return `mov (${A(n(op))}),${D(m(op))}`;
  if (op >= 0x80 && op <= 0x8f) return m(op) === n(op) ? `mov 0x${i8().toString(16)},${D(n(op))}` : `mov ${D(m(op))},${D(n(op))}`;
  if (op >= 0x90 && op <= 0x9f) return m(op) === n(op) ? `mov 0x${q.toString(16)},${A(n(op))}` : `mov ${A(m(op))},${A(n(op))}`;
  if (op >= 0xa0 && op <= 0xaf) return m(op) === n(op) ? `cmp 0x${i8().toString(16)},${D(n(op))}` : `cmp ${D(m(op))},${D(n(op))}`;
  if (op >= 0xb0 && op <= 0xbf) return m(op) === n(op) ? `cmp 0x${q.toString(16)},${A(n(op))}` : `cmp ${A(m(op))},${A(n(op))}`;
  const cc = ['lt', 'gt', 'ge', 'le', 'cs', 'hi', 'cc', 'ls', 'eq', 'ne'];
  if (op >= 0xc0 && op <= 0xc9) return `b${cc[op & 0xf]}`;
  if (op === 0xca) return 'bra';
  if (op === 0xcb) return 'nop';
  if (op === 0xcc) return 'jmp';
  if (op === 0xcd) return `call,regs=0x${b[p + 3].toString(16)},imm8=0x${b[p + 4].toString(16)}`;
  if (op === 0xce || op === 0xcf) return `movm ${op === 0xce ? '(sp),' : ''}regs=0x${q.toString(16)}${op === 0xcf ? ',(sp)' : ''}`;
  if (op >= 0xd0 && op <= 0xd9) return `l${cc[op & 0xf]}`;
  if (op === 0xda) return 'lra';
  if (op === 0xdb) return 'setlb';
  if (op === 0xdc) return 'jmp';
  if (op === 0xdd) return `call,regs=0x${b[p + 5].toString(16)},imm8=0x${b[p + 6].toString(16)}`;
  if (op === 0xde || op === 0xdf) return `${op === 0xde ? 'retf' : 'ret'},regs=0x${q.toString(16)},imm8=0x${b[p + 2].toString(16)}`;
  if (op >= 0xe0 && op <= 0xe7) return `add ${D(m(op))},${D(n(op))}`;
  if (op === 0xff) return 'break';

  if (op === 0xf0) {
    const ss = ['0x', '0x'];
    if (q <= 0x0f) return `mov (${A(n(q))}),${A(m(q))}`;
    if (q <= 0x1f) return `mov ${A(m(q))},(${A(n(q))})`;
    if (q <= 0x4f) return `movbu (${A(n(q))}),${D(m(q))}`;
    if (q <= 0x5f) return `movbu ${D(m(q))},(${A(n(q))})`;
    if (q <= 0x6f) return `movhu (${A(n(q))}),${D(m(q))}`;
    if (q <= 0x7f) return `movhu ${D(m(q))},(${A(n(q))})`;
    if (q <= 0x8f) return `bset ${D(m(q))},(${A(n(q))})`;
    if (q <= 0x9f) return `bclr ${D(m(q))},(${A(n(q))})`;
    if (q >= 0xf0 && q <= 0xf3) return `calls (${A(q & 3)})`;
    if (q >= 0xf4 && q <= 0xf7) return `jmp (${A(q & 3)})`;
    if (q === 0xfc) return 'rets';
    if (q === 0xfd) return 'rti';
    return `f0 0x${q.toString(16)}`;
  }
  if (op === 0xf1) {
    const forms = ['sub', 'sub', 'sub', 'sub', 'addc', 'add', 'add', 'add', 'subc', 'cmp', 'cmp', null, null, 'mov', 'mov'];
    const f = forms[q >> 4];
    if (!f) return `f1 0x${q.toString(16)}`;
    const isA = [1, 3, 5, 7, 9, 12].includes(q >> 4);
    return `${f} ${isA ? A(m(q)) : D(m(q))},${(q >> 4) >= 12 ? A(n(q)) : D(n(q))}`;
  }
  if (op === 0xf2) {
    if (q <= 0x2f) return ['and', 'or', 'xor'][q >> 4] + ` ${D(m(q))},${D(n(q))}`;
    if (q >= 0x30 && q <= 0x33) return `not ${D(n(q))}`;
    if (q >= 0x40 && q <= 0x4f) return `mul ${D(m(q))},${D(n(q))}`;
    if (q >= 0x50 && q <= 0x5f) return `mulu ${D(m(q))},${D(n(q))}`;
    if (q >= 0x60 && q <= 0x6f) return `div ${D(m(q))},${D(n(q))}`;
    if (q >= 0x70 && q <= 0x7f) return `divu ${D(m(q))},${D(n(q))}`;
    if (q >= 0x80 && q <= 0x83) return `rol ${D(n(q))}`;
    if (q >= 0x84 && q <= 0x87) return `ror ${D(n(q))}`;
    if (q >= 0x90 && q <= 0x9f) return `asl ${D(m(q))},${D(n(q))}`;
    if (q >= 0xa0 && q <= 0xaf) return `lsr ${D(m(q))},${D(n(q))}`;
    if (q >= 0xb0 && q <= 0xbf) return `asr ${D(m(q))},${D(n(q))}`;
    if (q >= 0xd0 && q <= 0xd3) return `ext ${D(n(q))}`;
    if (q >= 0xe0 && q <= 0xe3) return `mov mdr,${D(n(q))}`;
    if (q >= 0xe4 && q <= 0xe7) return `mov psw,${D(n(q))}`;
    return `f2 0x${q.toString(16)}`;
  }
  if (op === 0xf3 || op === 0xf4) {
    const regN = m(q), ai = n(q), dispI = (q >> 4) & 3;
    const isA = op === 0xf3 && q >= 0x80;
    const byte = op === 0xf4 && q < 0x80;
    const half = op === 0xf4 && q >= 0x80;
    const store = (q & 0x40) !== 0;
    const pre = byte ? 'movbu' : half ? 'movhu' : 'mov';
    const reg = isA ? A(regN) : D(regN);
    const mem = `(${D(dispI)},${A(ai)})`;
    return store ? `${pre} ${reg},${mem}` : `${pre} ${mem},${reg}`;
  }
  if (op === 0xf8) {
    const h = q >> 4, r = n(q), d = sx8(b[p + 2]);
    if (h <= 0x7) {
      const kind = ['mov', 'mov', 'mov', 'mov', 'movbu', 'movbu', 'movhu', 'movhu'][h];
      const mem = `0x${d.toString(16)}(${A(r)})`;
      const reg = () => (h < 2 || h >= 4 ? D(m(q)) : A(m(q)));
      return h % 2 === 0 ? `${kind} ${mem},${reg()}` : `${kind} ${reg()},${mem}`;
    }
    if (q >= 0x92 && q <= 0x9f) return `${q & 3 === 2 ? 'movbu' : 'movhu'} ${D(m(q))},0x${(b[p + 2] >>> 0).toString(16)}(sp)`;
    if (q >= 0xb8 && q <= 0xbf) return `${q <= 0xbb ? 'movbu' : 'movhu'} 0x${(b[p + 2] >>> 0).toString(16)}(sp),${D(n(q))}`;
    return `f8 0x${q.toString(16)}`;
  }
  if (op === 0xf9 || op === 0xfb) return `fpu 0x${q.toString(16)}`;
  if (op === 0xfa) {
    if (q === 0xff) return 'call abs';
    const h = q >> 4;
    const kind = ['mov', 'mov', 'mov', 'mov', 'movbu', 'movbu', 'movhu', 'movhu'][h & 7];
    return `${kind} 0x${(b[p + 2] >>> 0).toString(16)}(${A(n(q))})`;
  }
  if (op === 0xfc) {
    const h = q >> 4;
    if (q >= 0x80 && q <= 0x8f) return `movbu 0x${ua32().toString(16)},${D(q & 3)}`;
    if (q >= 0xa0 && q <= 0xaf) return `movhu 0x${ua32().toString(16)},${D(q & 3)}`;
    if (q >= 0xcc && q <= 0xcf) return `mov 0x${ua32().toString(16)},${D(q & 3)}`;
    if (q >= 0xdc && q <= 0xdf) return `mov 0x${ua32().toString(16)},${A(q & 3)}`;
    return `fc 0x${q.toString(16)}`;
  }
  if (op === 0xfe) {
    if (q <= 0x02) return `movbu 0x${ua32().toString(16)},${D(q & 3)}`;
    if (q >= 0x80 && q <= 0x82) return `movhu 0x${u16(b, p + 2).toString(16)},${D(q & 3)}`;
    return `fe 0x${q.toString(16)}`;
  }
  return `?${op.toString(16)}`;
}

let p = base;
for (let i = 0; i < count && p < end; i++) {
  const d = decode(pad, p);
  const hex = [...pad.subarray(p, p + Math.max(1, d.len))]
    .map(x => x.toString(16).padStart(2, '0')).join(' ');
  let txt = mnem(pad, p);
  if (d.target !== undefined) txt += ` 0x${d.target.toString(16).padStart(8, '0')}`;
  console.log(`${p.toString(16).padStart(8, '0')}  ${hex.padEnd(22)} ${txt}`);
  p += d.len < 1 ? 1 : d.len;
}
