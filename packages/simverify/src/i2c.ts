// i2c_peripheral: the firmware runs on the simulated ATmega328P; the chip it programs is modelled from the DATASHEET
// FACTS in the plan (its register map: addresses, access, reset values), attached to avr8js's TWI module through the
// documented TWIEventHandler interface (avr8js 0.21.1 twi.d.ts). The TWCR hook stays avr8js's own; nothing is replaced.
//
// What is simulated: every START/STOP, the address byte, every data byte the firmware sends, and every byte it reads
// back (from the modelled register file). What is NOT simulated: the chip's internals. Its output waveform is computed
// from the datasheet's equation applied to the bytes that actually reached its registers, and labelled so.
import {
  CPU, avrInstruction, AVRTimer, timer0Config, timer1Config, timer2Config, AVRIOPort, portBConfig, portCConfig,
  portDConfig, AVRTWI, twiConfig, type TWIEventHandler,
} from 'avr8js';
import { parseHex } from './hex.js';
import type { MetricRow, Report } from './verify.js';

export const F_CPU = 16_000_000;
const SPM = new Set([0x95e8, 0x95f8]);
const DDR: Record<'B' | 'C' | 'D', number> = { B: 0x24, C: 0x27, D: 0x2a };

export interface PRegister { name: string; address: number; access: 'R' | 'W' | 'R/W'; reset?: number | null }
export interface PStep { op: 'read' | 'write'; reg: string; address: number; value?: number | null; expect?: number | null; mask?: number; page?: number | null }
export interface I2cPlan {
  run_id: string; strategy: 'i2c_peripheral';
  waveform: { shape: string; freq_hz: number; duty_pct?: number | null };
  output: { net: string; function: string };
  peripheral: {
    device: string; refdes: string; i2c_address: number; clock_hz: number; period: number; compare: number;
    period_regs: string[]; compare_regs: string[]; period_offset: number; compare_offset: number; big_endian?: boolean;
    freq_actual_hz: number; duty_actual_pct: number; steps: PStep[]; registers: PRegister[]; tolerance_pct?: number | null;
  };
}

/** one completed register access as the chip saw it */
export interface Access { cycle: number; op: 'read' | 'write'; reg: number; value: number }
export interface I2cTrace {
  schema: 'i2c_trace/v1'; ms: number; connects: { cycle: number; addr: number; write: boolean; ack: boolean }[];
  accesses: Access[]; nacked: { cycle: number; addr: number; byte: number; why: string }[];
  /** registers whose starting value came from the datasheet's sequence (its reset value isn't stated) */
  from_sequence?: string[];
  regs: Record<number, number>; outputs: string[]; spm: number; wall_ms: number;
}

/** A register-file chip: the first byte after SLA+W sets the register pointer, every further byte is written there
 *  (pointer then +1); reads return the register at the pointer (then +1). Unknown register → NACK. Read-only registers
 *  keep their reset value; a write to one is ACKed and ignored (recorded). */
class RegisterChip implements TWIEventHandler {
  regs = new Map<number, number>();
  access = new Map<number, PRegister['access']>();
  ptr: number | null = null;
  selected = false; writing = false; first = false;
  /** registers whose reset value the datasheet doesn't state but whose value its set-up sequence does (e.g. "Read
   *  STATUS; confirm READY (bit 0) is set" before any write): the model answers what the datasheet says it should */
  readonly fromSequence: string[] = [];
  constructor(private twi: AVRTWI, private cpu: CPU, readonly addr: number, map: PRegister[], steps: PStep[], readonly tr: I2cTrace) {
    const firstWrite = steps.findIndex(s => s.op === 'write');
    const gates = steps.slice(0, firstWrite < 0 ? steps.length : firstWrite).filter(s => s.op === 'read' && s.expect != null);
    for (const r of map) {
      let v = r.reset ?? null;
      if (v === null) {
        const g = gates.find(s => s.address === r.address);
        if (g) { v = g.expect! & (g.mask ?? 0xff); this.fromSequence.push(r.name); }
      }
      this.regs.set(r.address, v ?? 0);
      this.access.set(r.address, r.access);
    }
  }
  start(): void { this.twi.completeStart(); }
  stop(): void { this.selected = false; this.twi.completeStop(); }
  connectToSlave(addr: number, write: boolean): void {
    const ack = addr === this.addr;
    this.tr.connects.push({ cycle: this.cpu.cycles, addr, write, ack });
    this.selected = ack; this.writing = write; this.first = write;
    this.twi.completeConnect(ack);
  }
  writeByte(value: number): void {
    if (!this.selected) { this.twi.completeWrite(false); return; }
    if (this.first) {
      this.first = false;
      const ok = this.regs.has(value);
      if (!ok) this.tr.nacked.push({ cycle: this.cpu.cycles, addr: this.addr, byte: value, why: 'register not in the datasheet map' });
      this.ptr = ok ? value : null;
      this.twi.completeWrite(ok);
      return;
    }
    if (this.ptr === null || !this.regs.has(this.ptr)) { this.twi.completeWrite(false); return; }
    this.tr.accesses.push({ cycle: this.cpu.cycles, op: 'write', reg: this.ptr, value });
    if (this.access.get(this.ptr) !== 'R') this.regs.set(this.ptr, value);
    this.ptr = this.ptr + 1;
    this.twi.completeWrite(true);
  }
  readByte(): void {
    const v = this.ptr !== null && this.regs.has(this.ptr) ? this.regs.get(this.ptr)! : 0xff;
    if (this.ptr !== null && this.regs.has(this.ptr)) {
      this.tr.accesses.push({ cycle: this.cpu.cycles, op: 'read', reg: this.ptr, value: v });
      this.ptr = this.ptr + 1;
    }
    this.twi.completeRead(v);
  }
}

export function simMsI2c(): number { return 60; }

export async function runI2c(hex: string, plan: I2cPlan, ms = simMsI2c()): Promise<I2cTrace> {
  const cpu = new CPU(parseHex(hex));
  new AVRTimer(cpu, timer0Config); new AVRTimer(cpu, timer1Config); new AVRTimer(cpu, timer2Config);
  new AVRIOPort(cpu, portBConfig); new AVRIOPort(cpu, portCConfig); new AVRIOPort(cpu, portDConfig);
  const twi = new AVRTWI(cpu, twiConfig, F_CPU);
  const tr: I2cTrace = { schema: 'i2c_trace/v1', ms, connects: [], accesses: [], nacked: [], regs: {}, outputs: [], spm: 0, wall_ms: 0 };
  const chip = new RegisterChip(twi, cpu, plan.peripheral.i2c_address, plan.peripheral.registers, plan.peripheral.steps, tr);
  twi.eventHandler = chip;
  const outputs = new Set<string>();
  for (const [name, addr] of Object.entries(DDR)) {
    const prev = cpu.writeHooks[addr];                      // the port owns this hook: wrap it, never replace it
    cpu.writeHooks[addr] = (v, old, a, mask) => {
      for (let b = 0; b < 8; b++) if (v & (1 << b)) outputs.add(`${name}${b}`);
      return prev ? prev(v, old, a, mask) : false;
    };
  }
  const end = Math.round((ms / 1000) * F_CPU);
  const t0 = Date.now();
  while (cpu.cycles < end) {
    if (SPM.has(cpu.progMem[cpu.pc])) tr.spm++;
    avrInstruction(cpu);
    cpu.tick();                                              // REQUIRED after every instruction
  }
  for (const [a, v] of chip.regs) tr.regs[a] = v;
  tr.from_sequence = chip.fromSequence;
  tr.outputs = [...outputs].sort();
  tr.wall_ms = Date.now() - t0;
  return tr;
}

function value(regs: Record<number, number>, names: string[], plan: I2cPlan): number | null {
  const byName = new Map(plan.peripheral.registers.map(r => [r.name, r.address]));
  let v = 0;
  for (let i = 0; i < names.length; i++) {
    const a = byName.get(names[i]);
    if (a === undefined || regs[a] === undefined) return null;
    v |= regs[a] << (8 * i);                                   // register lists are low byte first, always
  }
  return v >>> 0;
}

const hx = (n: number) => `0x${n.toString(16).toUpperCase().padStart(2, '0')}`;

export function verifyI2c(tr: I2cTrace, plan: I2cPlan): { report: Report } {
  const P = plan.peripheral, rows: MetricRow[] = [], fails = new Set<string>();
  const row = (name: string, expected: unknown, measured: number | null, gate: string, pass: boolean, method: string, cls?: string) => {
    rows.push({ name, expected, measured, gate, pass, method });
    if (!pass && cls) fails.add(cls);
  };
  const atAddr = tr.connects.filter(c => c.addr === P.i2c_address);
  row('i2c_transactions', '>0', tr.connects.length, '> 0', tr.connects.length > 0,
      tr.connects.length ? `${tr.connects.length} address phases on the bus` : 'the firmware never addressed any device', 'BUS_SILENT');
  const others = [...new Set(tr.connects.filter(c => c.addr !== P.i2c_address).map(c => hx(c.addr)))];
  row('i2c_address', hx(P.i2c_address), atAddr.length ? P.i2c_address : (tr.connects[0]?.addr ?? null), `= ${hx(P.i2c_address)}`,
      tr.connects.length === 0 || (atAddr.length > 0 && others.length === 0),
      others.length ? `addressed ${others.join(', ')} (not ${P.device})` : `every transaction addressed ${hx(P.i2c_address)} (${P.device})`, 'ADDRESS_WRONG');
  // the datasheet's sequence, step by step, against what reached the chip
  const want = P.steps.map(s => s.op === 'write' ? `W ${s.reg}=${hx(s.value!)}` : `R ${s.reg}`);
  const name = new Map(P.registers.map(r => [r.address, r.name]));
  const got = tr.accesses.map(a => a.op === 'write' ? `W ${name.get(a.reg) ?? hx(a.reg)}=${hx(a.value)}` : `R ${name.get(a.reg) ?? hx(a.reg)}`);
  let k = 0; while (k < want.length && k < got.length && want[k] === got[k]) k++;
  const seqOk = k === want.length && got.length === want.length;
  row('sequence_steps', want.length, k, `= ${want.length}, in the datasheet's order`, seqOk,
      seqOk ? `all ${want.length} register accesses in the datasheet's order with the planned values`
            : k < want.length ? `step ${k + 1}: expected ${want[k]}, ${k < got.length ? `the chip saw ${got[k]}` : 'the firmware stopped before it'}`
                              : `${got.length - want.length} extra access(es) after the sequence: ${got.slice(want.length, want.length + 3).join(', ')}`,
      'SEQUENCE_WRONG');
  // the waveform the chip will make: the datasheet's equations on the bytes that are in its registers now
  const per = value(tr.regs, P.period_regs, plan), cmp = value(tr.regs, P.compare_regs, plan);
  const f0 = plan.waveform.freq_hz, d0 = P.duty_actual_pct;
  const f = per !== null ? P.clock_hz / (per + P.period_offset) : null;
  const d = per !== null && cmp !== null ? (100 * (cmp + P.compare_offset)) / (per + P.period_offset) : null;
  row('frequency_hz', f0, f, '±0.5%', f !== null && Math.abs(f - f0) / f0 * 100 <= 0.5,
      `datasheet equation on the chip's registers after the run (PERIOD = ${per ?? 'unset'})`, 'FREQ_WRONG');
  row('duty_pct', d0, d, '±0.1%', d !== null && Math.abs(d - d0) <= 0.1,
      `datasheet equation on the chip's registers after the run (COMPARE = ${cmp ?? 'unset'})`, 'DUTY_WRONG');
  const extra = tr.outputs;
  row('other_outputs', 0, extra.length, '= 0', extra.length === 0,
      extra.length ? `the host set ${extra.join(', ')} as outputs; an I2C-only sketch must drive no pin` : 'the host drove no pin (SDA/SCL belong to the TWI module)', 'UNSAFE_PIN');
  row('spm_instructions', 0, tr.spm, '= 0', tr.spm === 0, tr.spm ? 'the firmware executed SPM (rewrites its own flash)' : 'no SPM executed', 'SELF_PROGRAMMING');
  // modelled output: 5 periods of the square wave those registers define
  const series = { t_ms: [] as number[], analog_v: [] as number[], reference_v: [] as number[], digital: [] as number[] };
  if (f && d !== null) {
    const N = 2000, span = 5 / f;
    for (let i = 0; i < N; i++) { const t = (span * i) / N; series.t_ms.push(+(t * 1e3).toFixed(5)); series.digital.push(((t * f) % 1) * 100 < d ? 1 : 0); }
  }
  const order = ['SELF_PROGRAMMING', 'UNSAFE_PIN', 'BUS_SILENT', 'ADDRESS_WRONG', 'SEQUENCE_WRONG', 'FREQ_WRONG', 'DUTY_WRONG'];
  const failing = order.filter(c => fails.has(c));
  const tol = P.tolerance_pct;
  return {
    report: {
      schema: 'verify/v1', run_id: plan.run_id, pass: failing.length === 0, failure_class: failing[0] ?? null,
      signal_contract: { node: `${P.refdes} ${plan.output.function} (${plan.output.net})`, domain: 'digital',
        circuit_model: `${P.device} modelled from its datasheet: register file on I2C at ${hx(P.i2c_address)}; output = datasheet equation on its registers`,
        window: `${tr.ms} ms of firmware`, samples_from: 'I2C bytes received by the modelled chip' },
      metrics: rows, series,
      limitations: [
        'Simulated, not measured on hardware.',
        `The ATmega328P and its I2C bus are simulated; ${P.device} is a model built from its datasheet's register map, and its output waveform is computed from the datasheet's equations, not simulated.`,
        ...(tol ? [`The datasheet gives the timebase ±${tol}%: the real frequency is ${(P.freq_actual_hz * (1 - tol / 100)).toFixed(1)}–${(P.freq_actual_hz * (1 + tol / 100)).toFixed(1)} Hz.`] : []),
        'Status bits that the chip itself would change (busy, active) keep their reset values in the model.',
        ...(tr.from_sequence?.length ? [`The datasheet gives no reset value for ${tr.from_sequence.join(', ')}; the model starts it at the value the datasheet's set-up sequence says to expect.`] : []),
      ],
      verifier: 'simverify-ts 0.1.0 (i2c)',
    },
  };
}
