// r2r_dds: the firmware's PORT writes become the voltage of the resistor network drawn on the schematic (ideal, DC,
// unloaded: each pin is 0 V or VCC, the weights come from the plan, solved from the drawn resistors). The ATmega328P is
// simulated by avr8js (the PORT and DDR write hooks are WRAPPED, never replaced); the network is not simulated, it is
// computed from the writes, and the report says so.
import { CPU, avrInstruction, AVRTimer, timer0Config, timer1Config, timer2Config, AVRIOPort, portBConfig, portCConfig, portDConfig } from 'avr8js';
import { parseHex } from './hex.js';
import { F_CPU, readRegs } from './sim.js';
import { circularCorr } from './metrics.js';
import type { MetricRow, Report } from './verify.js';

const SPM = new Set([0x95e8, 0x95f8]);
const RETI = 0x9518;
const DDR: Record<'B' | 'C' | 'D', number> = { B: 0x24, C: 0x27, D: 0x2a };
const PORT: Record<'B' | 'C' | 'D', number> = { B: 0x25, C: 0x28, D: 0x2b };
const SPP = 200;                                              // samples per period of the measured waveform

export interface DacPlan {
  run_id: string; strategy: 'r2r_dds';
  waveform: { shape: 'sine' | 'square' | 'triangle' | 'sawtooth'; freq_hz: number };
  output: { net: string };
  timer: { isr?: string | null; top: number };
  budget?: { isr_cycles_gate?: number | null };
  dac: { node: string; port: 'PB' | 'PC' | 'PD'; mask: number; bits: { pin: string; port_bit: number; weight: number }[];
         offset: number; fs_hz: number; ocr1a: number; tuning_word: number; f_actual_hz: number; lut: number[]; vcc: number };
}
export interface DacTrace {
  schema: 'dac_trace/v1'; ms: number; f_cpu: number; port: string; writes: [number, number][]; outputs: string[]; spm: number;
  isr: { max: number; n: number }; regs: Record<string, number>; wall_ms: number;
}

export function simMsDac(plan: DacPlan): number {
  const f0 = plan.waveform.freq_hz, K = periods(f0);
  return Math.min(5000, 12 + (K * 1000) / f0 + 2);
}
const periods = (f0: number) => Math.min(20, Math.max(2, Math.floor(0.4 * f0)));

export async function runDac(hex: string, plan: DacPlan, ms = simMsDac(plan)): Promise<DacTrace> {
  const L = plan.dac.port[1] as 'B' | 'C' | 'D';
  const cpu = new CPU(parseHex(hex));
  new AVRTimer(cpu, timer0Config); new AVRTimer(cpu, timer1Config); new AVRTimer(cpu, timer2Config);
  new AVRIOPort(cpu, portBConfig); new AVRIOPort(cpu, portCConfig); new AVRIOPort(cpu, portDConfig);
  const writes: [number, number][] = [];
  const outputs = new Set<string>();
  for (const [name, addr] of Object.entries(DDR)) {
    const prev = cpu.writeHooks[addr];
    cpu.writeHooks[addr] = (v, old, a, mask) => {
      for (let b = 0; b < 8; b++) if (v & (1 << b)) outputs.add(`${name}${b}`);
      return prev ? prev(v, old, a, mask) : false;
    };
  }
  const prevP = cpu.writeHooks[PORT[L]];
  cpu.writeHooks[PORT[L]] = (v, old, a, mask) => { writes.push([cpu.cycles, v]); return prevP ? prevP(v, old, a, mask) : false; };
  const vec = 0x16;                                           // TIMER1_COMPA vector (word address, ATmega328P)
  const end = Math.round((ms / 1000) * F_CPU);
  let isrStart = -1, isrMax = 0, isrN = 0, spm = 0;
  const t0 = Date.now();
  while (cpu.cycles < end) {
    if (cpu.pc === vec && isrStart < 0) isrStart = cpu.cycles - 5;
    const op = cpu.progMem[cpu.pc];
    if (SPM.has(op)) spm++;
    avrInstruction(cpu);
    cpu.tick();                                               // REQUIRED after every instruction
    if (op === RETI && isrStart >= 0) { isrMax = Math.max(isrMax, cpu.cycles - isrStart); isrN++; isrStart = -1; }
  }
  return { schema: 'dac_trace/v1', ms, f_cpu: F_CPU, port: plan.dac.port, writes, outputs: [...outputs].sort(), spm,
           isr: { max: isrMax, n: isrN }, regs: readRegs(cpu), wall_ms: Date.now() - t0 };
}

/** node voltage for a PORT byte */
export function dacVolts(plan: DacPlan, byte: number): number {
  const d = plan.dac;
  let v = d.offset;
  for (const b of d.bits) if (byte >> b.port_bit & 1) v += b.weight;
  return v * d.vcc;
}

function idealUnit(shape: DacPlan['waveform']['shape'], p: number): number {
  if (shape === 'sine') return 0.5 + 0.5 * Math.sin(2 * Math.PI * p);
  if (shape === 'square') return p < 0.5 ? 1 : 0;
  if (shape === 'triangle') return p < 0.5 ? 2 * p : 2 - 2 * p;
  return p;
}
const mean = (a: ArrayLike<number>) => { let s = 0; for (let i = 0; i < a.length; i++) s += a[i]; return s / a.length; };

export function dacMetrics(tr: DacTrace, plan: DacPlan): { m: Record<string, number | null>; t: Float64Array; v: Float64Array; error?: string } {
  const f0 = plan.waveform.freq_hz, shape = plan.waveform.shape, K = periods(f0), N = K * SPP, fs = f0 * SPP;
  if (tr.writes.length < 8) return { m: {}, t: new Float64Array(0), v: new Float64Array(0), error: 'TRACE_TOO_SHORT' };
  const cyc = tr.writes.map(w => w[0] / tr.f_cpu), vol = tr.writes.map(w => dacVolts(plan, w[1]));
  const start = Math.max(0.010, cyc.findIndex((_, i) => i > 4) >= 0 ? cyc[4] + 0.005 : 0.010);
  if (start + K / f0 > tr.ms / 1000) return { m: {}, t: new Float64Array(0), v: new Float64Array(0), error: 'TRACE_TOO_SHORT' };
  const v = new Float64Array(N), t = new Float64Array(N);
  let j = 0;
  for (let i = 0; i < N; i++) {
    const ti = start + i / fs;
    while (j + 1 < cyc.length && cyc[j + 1] <= ti) j++;
    v[i] = vol[j]; t[i] = i / fs;
  }
  const vm = mean(v);
  const x = new Float64Array(N); for (let i = 0; i < N; i++) x[i] = v[i] - vm;
  // frequency: rising mean-crossings with hysteresis, least-squares period
  let s2 = 0; for (let i = 0; i < N; i++) s2 += x[i] * x[i];
  const h = 0.25 * Math.sqrt(s2 / N);
  let armed = false; const cross: number[] = [];
  for (let i = 1; i < N; i++) {
    if (x[i] < -h) armed = true;
    else if (armed && x[i - 1] < 0 && 0 <= x[i]) { cross.push((i - 1 + (-x[i - 1]) / (x[i] - x[i - 1])) / fs); armed = false; }
  }
  const m: Record<string, number | null> = {};
  if (cross.length < 3) return { m, t, v, error: 'TRACE_INVALID' };
  const ci = mean(cross.map((_, i) => i)), cc = mean(cross);
  let num = 0, den = 0; cross.forEach((c, i) => { num += (i - ci) * (c - cc); den += (i - ci) ** 2; });
  m.frequency_hz = 1 / (num / den);
  // shape: NCC against the ideal shape, best circular lag over one period
  const ref = new Float64Array(SPP); for (let i = 0; i < SPP; i++) ref[i] = idealUnit(shape, i / SPP);
  const rm = mean(ref); for (let i = 0; i < SPP; i++) ref[i] -= rm;
  const X = new Float64Array(SPP); for (let i = 0; i < N; i++) X[i % SPP] += x[i];
  const corr = circularCorr(X, ref);
  let best = -Infinity; for (let s = 0; s < SPP; s++) if (corr[s] > best) best = corr[s];
  let nx = 0, nr = 0; for (let i = 0; i < N; i++) nx += x[i] * x[i]; for (let i = 0; i < SPP; i++) nr += ref[i] * ref[i] * K;
  m.ncc = best / (Math.sqrt(nx) * Math.sqrt(nr));
  if (shape === 'sine') {
    const H: number[] = [];
    for (let k = 1; k <= 10; k++) {
      let re = 0, im = 0;
      for (let n = 0; n < N; n++) { const a = -2 * Math.PI * K * k * n / N; re += x[n] * Math.cos(a); im += x[n] * Math.sin(a); }
      H.push(Math.hypot(re, im));
    }
    m.thd_pct_h2_h10 = 100 * Math.sqrt(H.slice(1).reduce((s, q) => s + q * q, 0)) / H[0];
    m.amp_peak_v = 2 * H[0] / N;
    const lv = plan.dac.lut.map(b => dacVolts(plan, b));
    m.expected_amp_peak_v = (Math.max(...lv) - Math.min(...lv)) / 2;
  }
  return { m, t, v };
}

const hx = (n: number) => `0x${n.toString(16).toUpperCase().padStart(2, '0')}`;

export function verifyDac(tr: DacTrace, plan: DacPlan, tol = { freq_pct: 0.5, ncc_min: 0.98, thd_max_pct: 5.0, amp_pct: 3.0 }): { report: Report } {
  const rows: MetricRow[] = [], fails = new Set<string>();
  const row = (name: string, expected: unknown, measured: number | null, gate: string, pass: boolean, method: string, cls?: string) => {
    rows.push({ name, expected, measured, gate, pass, method }); if (!pass && cls) fails.add(cls);
  };
  const { m, t, v, error } = dacMetrics(tr, plan);
  const f0 = plan.waveform.freq_hz, d = plan.dac;
  if (error === 'TRACE_TOO_SHORT' && tr.writes.length === 0) fails.add('PIN_NOT_DRIVEN');
  else if (error) fails.add('TRACE_INVALID');
  else {
    row('frequency_hz', f0, m.frequency_hz, `±${tol.freq_pct}%`, Math.abs((m.frequency_hz as number) - f0) / f0 * 100 <= tol.freq_pct,
        'rising mean-crossings of the network voltage, least-squares period', 'FREQ_WRONG');
    row('ncc', `>=${tol.ncc_min}`, m.ncc, `≥${tol.ncc_min}`, (m.ncc as number) >= tol.ncc_min, 'vs the ideal shape, best circular lag', 'SHAPE_WRONG');
    if (plan.waveform.shape === 'sine') {
      row('thd_pct_h2_h10', `<=${tol.thd_max_pct}`, m.thd_pct_h2_h10, `≤${tol.thd_max_pct}%`, (m.thd_pct_h2_h10 as number) <= tol.thd_max_pct, 'coherent DFT at harmonic bins', 'THD_HIGH');
      const e = m.expected_amp_peak_v as number;
      row('amp_peak_v', e, m.amp_peak_v, `±${tol.amp_pct}%`, Math.abs((m.amp_peak_v as number) - e) / e * 100 <= tol.amp_pct, 'fundamental of the network voltage vs the table', 'SHAPE_WRONG');
    }
  }
  const gate = plan.budget?.isr_cycles_gate ?? 320;
  row('isr_cycles_max', `<${gate}`, tr.isr.max, `<${gate}`, tr.isr.max > 0 && tr.isr.max < gate, 'vector→RETI', 'ISR_OVER_BUDGET');
  // second judge: the final timer/port registers against the plan, bit by bit
  const want: [string, number, number, string][] = [
    [`DDR${d.port[1]}`, d.mask, d.mask, 'the DAC pins are outputs'], ['TCCR1A', 0x03, 0, 'WGM11:10 = 0 (CTC)'],
    ['TCCR1B', 0x1f, 0x09, 'WGM13:12 = 01, CS12:10 = 001'], ['TIMSK1', 0x02, 0x02, 'OCIE1A'], ['OCR1A', 0xffff, d.ocr1a, `OCR1A = ${d.ocr1a}`]];
  let off = 0; const wrong: string[] = [];
  for (const [reg, mask, w, what] of want) {
    const got = tr.regs[reg]; if (got === undefined) continue;
    let x = (got ^ w) & mask, c = 0; while (x) { c += x & 1; x >>>= 1; }
    if (c) { off += c; wrong.push(`${reg}: ${what}, read 0x${(got & mask).toString(16)}`); }
  }
  row('register_bits_off', 0, off, '= 0 (plan)', off === 0, wrong.length ? wrong.join('; ') : `final ${want.map(w => w[0]).join(', ')} match the plan bit by bit`, 'REGISTERS_WRONG');
  const extra = tr.outputs.filter(o => !(o[0] === d.port[1] && (d.mask >> Number(o[1]) & 1)));
  row('other_outputs', 0, extra.length, '= 0', extra.length === 0,
      extra.length ? `pins set as outputs outside the DAC: ${extra.join(', ')}` : `only the ${d.bits.length} DAC pins (${hx(d.mask)} of PORT${d.port[1]}) were set as outputs`, 'UNSAFE_PIN');
  row('spm_instructions', 0, tr.spm, '= 0', tr.spm === 0, tr.spm ? 'the firmware executed SPM' : 'no SPM executed', 'SELF_PROGRAMMING');
  const series = { t_ms: [] as number[], analog_v: [] as number[], reference_v: [] as number[], digital: [] as number[] };
  const step = Math.max(1, Math.floor(v.length / 2000));
  for (let i = 0; i < v.length; i += step) { series.t_ms.push(+(t[i] * 1e3).toFixed(5)); series.analog_v.push(+v[i].toFixed(5)); }
  const order = ['SELF_PROGRAMMING', 'UNSAFE_PIN', 'PIN_NOT_DRIVEN', 'REGISTERS_WRONG', 'TRACE_INVALID', 'FREQ_WRONG', 'SHAPE_WRONG', 'THD_HIGH', 'ISR_OVER_BUDGET'];
  const failing = order.filter(c => fails.has(c));
  return { report: {
    schema: 'verify/v1', run_id: plan.run_id, pass: failing.length === 0, failure_class: failing[0] ?? null,
    signal_contract: { node: d.node, domain: 'analog', circuit_model: `resistor DAC from the drawn resistors: ${d.bits.length} bits, weights ${d.bits.map(b => b.weight.toFixed(4)).join(', ')}, ideal and unloaded, VCC ${d.vcc} V`,
      window: `${Math.min(20, Math.max(2, Math.floor(0.4 * f0)))} periods after 10 ms`, samples_from: `PORT${d.port[1]} writes of the simulated firmware` },
    metrics: rows, series,
    limitations: ['Simulated, not measured on hardware.', 'The ATmega328P is simulated; the resistor network is computed from the PORT writes (ideal, DC, no load, pin output impedance ignored), not simulated.',
      `Staircase at ${(d.fs_hz / 1000).toFixed(0)} kHz: the update images are not filtered; with a following RC the waveform is smoother than shown.`],
    verifier: 'simverify-ts 0.1.0 (r2r)' } };
}
