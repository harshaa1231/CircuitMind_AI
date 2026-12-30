// verify(trace, plan, spec) → report.json (CONTRACTS.md §10; SIMVERIFY_SPEC.md §4). Same gates and precedence as
// services/api/cm/sim/gates.py. Precedence (first failing class reported, every failing metric listed):
// SELF_PROGRAMMING > UNSAFE_PIN > PIN_NOT_DRIVEN > REGISTERS_WRONG > TRACE_INVALID > CARRIER_WRONG > FREQ_WRONG / DUTY_WRONG
// > SHAPE_WRONG > THD_HIGH > ISR_OVER_BUDGET.
// Two judges: the waveform measurements, and (independently) the final timer/port registers read back from the
// simulated chip, compared bit by bit with the deterministic plan. Plus hardware safety: no pin but the planned one
// may be set as an output, and no SPM (self-programming) instruction may run.
import { analogMetrics, digitalMetrics, EDGE_LAG_CYCLES, rising, type Metrics, type Shape } from './metrics.js';
import type { Trace } from './sim.js';

export const VERIFIER = 'simverify-ts 0.1.0';
const PRECEDENCE = ['SELF_PROGRAMMING', 'UNSAFE_PIN', 'PIN_NOT_DRIVEN', 'REGISTERS_WRONG', 'TRACE_INVALID', 'CARRIER_WRONG', 'FREQ_WRONG', 'DUTY_WRONG', 'SHAPE_WRONG', 'THD_HIGH', 'ISR_OVER_BUDGET'];
const CARRIER = 62_500, MAX_POINTS = 4000;

export interface Plan {
  run_id: string; strategy: 'dds_pwm_rc' | 'hwpwm_t1_mode14' | 'hwpwm_t2_mode7';
  waveform: { shape: Shape; freq_hz: number; duty_pct?: number | null };
  output: { net: string; drive_net: string; function: string };
  timer: { top: number; name?: string; wgm?: number; prescaler?: number };
  hwpwm?: { top: number; prescaler?: number; duty_actual_pct?: number; top_reg?: string; cmp_reg?: string; cmp?: number } | null;
  rc?: { source: string; r_ohm?: number | null; c_f?: number | null } | null;
  budget?: { isr_cycles_gate?: number | null };
}
export interface Spec { tolerances?: { freq_pct?: number; ncc_min?: number; thd_max_pct?: number; amp_pct?: number } }
export interface MetricRow { name: string; expected: unknown; measured: number | null; gate: string; pass: boolean; method: string }
export interface Report {
  schema: 'verify/v1'; run_id: string; pass: boolean; failure_class: string | null;
  signal_contract: { node: string; domain: 'analog' | 'digital'; circuit_model: string; window: string; samples_from: string };
  metrics: MetricRow[]; series: { t_ms: number[]; analog_v: number[]; reference_v: number[]; digital: number[] };
  limitations: string[]; verifier: string;
}

const ok = (x: unknown): x is number => typeof x === 'number' && !Number.isNaN(x);
const fin = (x: number | null | undefined) => (ok(x) && Number.isFinite(x) ? x : null);

export function simMs(plan: Plan): number {
  const f0 = plan.waveform.freq_hz;
  if (plan.strategy === 'dds_pwm_rc') {
    const K = Math.min(40, Math.max(4, Math.floor(0.4 * f0)));
    return Math.min(5000, 10 + (K * 1000) / f0 + 2);
  }
  return Math.min(5000, Math.max(20, 2 + (20 * 1000) / f0));
}

function levelAt(edges: [number, number][], cyc: number): number {
  let lvl = 0;
  for (const [c, s] of edges) { if (c > cyc) break; lvl = s; }
  return lvl;
}

const CS1: Record<number, number> = { 1: 1, 8: 2, 64: 3, 256: 4, 1024: 5 };
const CS2: Record<number, number> = { 1: 1, 8: 2, 32: 3, 64: 4, 128: 5, 256: 6, 1024: 7 };
const OC_PIN: Record<string, string> = { OC1A: 'B1', OC1B: 'B2', OC2A: 'B3', OC2B: 'D3' };

/** What the plan says the registers must hold after setup (datasheet bit positions, ATmega328P). Each entry: the
 *  register, the bits that matter, their value, and the field name for the report. OCR values that the DDS ISR keeps
 *  changing are not checked; ICR1/OCR2A (TOP) and the compare value are, for hardware PWM. */
export function expectedRegisters(plan: Plan): { reg: string; mask: number; want: number; what: string }[] {
  const t = plan.timer, fn = plan.output.function, out: { reg: string; mask: number; want: number; what: string }[] = [];
  if (t.wgm === undefined || t.prescaler === undefined || !t.name) return out;
  const pin = OC_PIN[fn];
  if (pin) out.push({ reg: `DDR${pin[0]}`, mask: 1 << Number(pin[1]), want: 1 << Number(pin[1]), what: `DD${pin} (output enable)` });
  const ch = fn.at(-1), comShift = ch === 'A' ? 6 : 4;
  if (t.name === 'TIMER1') {
    out.push({ reg: 'TCCR1A', mask: (3 << comShift) | 3, want: (2 << comShift) | (t.wgm & 3), what: `COM1${ch}1:0 = 10, WGM11:10` });
    out.push({ reg: 'TCCR1B', mask: 0x1f, want: (((t.wgm >> 2) & 3) << 3) | (CS1[t.prescaler] ?? 0), what: 'WGM13:12, CS12:10' });
    if (plan.strategy === 'dds_pwm_rc') out.push({ reg: 'TIMSK1', mask: 1, want: 1, what: 'TOIE1 (overflow ISR)' });
  } else {
    out.push({ reg: 'TCCR2A', mask: (3 << comShift) | 3, want: (2 << comShift) | (t.wgm & 3), what: `COM2${ch}1:0 = 10, WGM21:20` });
    out.push({ reg: 'TCCR2B', mask: 0x0f, want: (((t.wgm >> 2) & 1) << 3) | (CS2[t.prescaler] ?? 0), what: 'WGM22, CS22:20' });
    if (plan.strategy === 'dds_pwm_rc') out.push({ reg: 'TIMSK2', mask: 1, want: 1, what: 'TOIE2 (overflow ISR)' });
  }
  const hw = plan.hwpwm;
  if (hw?.top_reg) out.push({ reg: hw.top_reg, mask: 0xffff, want: hw.top, what: `${hw.top_reg} = TOP` });
  if (hw?.cmp_reg && hw.cmp !== undefined) out.push({ reg: hw.cmp_reg, mask: 0xffff, want: hw.cmp, what: `${hw.cmp_reg} = compare value` });
  return out;
}

function popcount(x: number): number { let n = 0; while (x) { n += x & 1; x >>>= 1; } return n; }

export function verify(tr: Trace, plan: Plan, spec?: Spec | null): { report: Report; metrics: Metrics } {
  const tol = { freq_pct: 0.5, ncc_min: 0.98, thd_max_pct: 5.0, amp_pct: 3.0, ...(spec?.tolerances ?? {}) };
  const f0 = plan.waveform.freq_hz;
  const dds = plan.strategy === 'dds_pwm_rc';
  const rc = plan.rc;
  const analog = dds && !!rc && ok(rc.r_ohm) && ok(rc.c_f);
  const rows: MetricRow[] = [];
  const fails = new Set<string>();
  const limitations = ['Simulated, not measured on hardware.', 'Edges lag ≤ 1 instruction in avr8js.'];
  const row = (name: string, expected: unknown, measured: number | null | undefined, gate: string, pass: boolean, method: string, cls?: string) => {
    rows.push({ name, expected, measured: fin(measured ?? null), gate, pass, method });
    if (!pass && cls) fails.add(cls);
  };
  const series = { t_ms: [] as number[], analog_v: [] as number[], reference_v: [] as number[], digital: [] as number[] };
  let metrics: Metrics = {};
  let contract: Report['signal_contract'];

  if (analog) {
    if (tr.edges.length === 0) fails.add('PIN_NOT_DRIVEN');
    const res = analogMetrics(tr, { shape: plan.waveform.shape, f0, top: plan.timer.top, r: rc!.r_ohm!, c: rc!.c_f!, vcc: 5.0 });
    metrics = res.metrics;
    if (res.error) fails.add('TRACE_INVALID');
    const K = Math.min(40, Math.max(4, Math.floor(0.4 * f0)));
    contract = { node: plan.output.net, domain: 'analog',
      circuit_model: `first-order RC, R=${rc!.r_ohm} Ω, C=${rc!.c_f} F (${rc!.source === 'schematic' ? 'from netlist' : 'assumed external filter'})`,
      window: `skip 10 ms, ${K} periods`, samples_from: 'OCR write log + datasheet fast-PWM rule' };
    if (rc!.source === 'assumed_external') limitations.push('Assumed external filter, not on the schematic.');
    if (!res.error) {
      const m = metrics;
      row('frequency_hz', f0, m.frequency_hz, `±${tol.freq_pct}%`, ok(m.frequency_hz) && Math.abs(m.frequency_hz - f0) / f0 * 100 <= tol.freq_pct,
        plan.waveform.shape === 'sine' ? '4-parameter sine fit' : 'hysteresis zero-crossing, least-squares period', 'FREQ_WRONG');
      row('ncc', `>=${tol.ncc_min}`, m.ncc, `≥${tol.ncc_min}`, ok(m.ncc) && m.ncc >= tol.ncc_min, 'vs ideal shape through same RC model, best circular lag', 'SHAPE_WRONG');
      if (plan.waveform.shape === 'sine') {
        row('thd_pct_h2_h10', `<=${tol.thd_max_pct}`, m.thd_pct_h2_h10, `≤${tol.thd_max_pct}%`, ok(m.thd_pct_h2_h10) && m.thd_pct_h2_h10 <= tol.thd_max_pct, 'coherent DFT at harmonic bins', 'THD_HIGH');
        row('thdn_pct', null, m.thdn_pct, 'report', true, '4-param sine fit');
        const e = m.expected_amp_peak_v as number;
        row('amp_peak_v', e, m.amp_peak_v, `±${tol.amp_pct}%`, ok(m.amp_peak_v) && Math.abs(m.amp_peak_v - e) / e * 100 <= tol.amp_pct, '4-parameter sine fit', 'SHAPE_WRONG');
      }
      row('carrier_hz', CARRIER, m.carrier_hz, '±0.1%', ok(m.carrier_hz) && Math.abs(m.carrier_hz - CARRIER) / CARRIER <= 0.001, 'median rising-edge period', 'CARRIER_WRONG');
      const gate = plan.budget?.isr_cycles_gate ?? 200;
      row('isr_cycles_max', `<${gate}`, m.isr_cycles_max, `<${gate}`, ok(m.isr_cycles_max) && m.isr_cycles_max > 0 && m.isr_cycles_max < gate, 'vector→RETI', 'ISR_OVER_BUDGET');
      // NaN = no period in the checkable OCR range (e.g. a square LUT holds only 1 and 254): not applicable, not a failure
      const agrNa = !ok(m.edge_write_agreement_max_cycles);
      const agrOk = agrNa || m.edge_write_agreement_max_cycles! <= 6;
      row('edge_write_agreement_cycles', '<=6', m.edge_write_agreement_max_cycles, agrNa ? 'n/a: every period at an extreme OCR' : '≤6',
          agrOk, 'per-period |width−(OCR+1)|');
      if (!agrOk && fails.size === 0) fails.add('TRACE_INVALID');   // only when nothing more specific failed
      // plot series: rebuilt node voltage, the RC-filtered ideal (same mean/amplitude, best lag), pin level
      const N = res.v!.length, step = Math.ceil(N / MAX_POINTS);
      const vMean = res.v!.reduce((s, q) => s + q, 0) / N;
      let sx = 0, sr = 0; for (let i = 0; i < N; i++) { sx += (res.v![i] - vMean) ** 2; sr += res.ref![i] ** 2; }
      const scale = Math.sqrt(sx / sr);
      for (let i = 0; i < N; i += step) {
        series.t_ms.push(+(res.t![i] * 1e3).toFixed(4));
        series.analog_v.push(+res.v![i].toFixed(5));
        const j = ((i - res.refLag!) % N + N) % N;
        series.reference_v.push(+(vMean + res.ref![j] * scale).toFixed(5));
      }
    }
  } else {
    const nRise = rising(tr.edges).length;
    if (dds) limitations.push('no analog claim: R/C unknown');
    contract = { node: plan.output.drive_net, domain: 'digital', circuit_model: 'pin edges', window: 'rising edges after 2 ms', samples_from: 'pin edges' };
    if (nRise < 3) fails.add('PIN_NOT_DRIVEN');
    else {
      // judge against what the PLAN can achieve (duty quantized to TOP+1 steps), not the raw request
      const duty = plan.hwpwm?.duty_actual_pct ?? plan.waveform.duty_pct ?? 50;
      metrics = digitalMetrics(tr, f0, duty);
      const top = plan.hwpwm?.top ?? plan.timer.top;
      const presc = plan.hwpwm?.prescaler ?? 1;
      // one timer tick + the simulator's edge lag (one instruction, 4 cycles) + 0.1 %
      const dg = 100 / (top + 1) + (100 * EDGE_LAG_CYCLES) / (presc * (top + 1)) + 0.1;
      row('frequency_hz', f0, metrics.frequency_hz, `±${tol.freq_pct}%`, ok(metrics.frequency_hz) && Math.abs(metrics.frequency_hz - f0) / f0 * 100 <= tol.freq_pct, 'median rising-edge period', 'FREQ_WRONG');
      row('duty_pct', duty, metrics.duty_pct, `±${dg.toFixed(3)}%`, ok(metrics.duty_pct) && Math.abs(metrics.duty_pct - duty) <= dg, 'median high/period', 'DUTY_WRONG');
      const start = 0.002 * tr.f_cpu, span = Math.min(5 / f0, tr.ms / 1000 - 0.002) * tr.f_cpu;
      const n = Math.min(MAX_POINTS, 2000);
      for (let i = 0; i < n; i++) { const c = start + (span * i) / n; series.t_ms.push(+(c / tr.f_cpu * 1e3).toFixed(4)); series.digital.push(levelAt(tr.edges, c)); }
    }
  }
  // ---- second judge and hardware safety (trace fields absent in old traces: not checked, and said so) ----
  if (tr.regs) {
    const exp = expectedRegisters(plan);
    let off = 0; const wrong: string[] = [];
    for (const e of exp) {
      const got = tr.regs[e.reg];
      if (got === undefined) continue;
      const bits = popcount((got ^ e.want) & e.mask);
      if (bits) { off += bits; wrong.push(`${e.reg}: ${e.what} expected 0x${e.want.toString(16)}, read 0x${(got & e.mask).toString(16)}`); }
    }
    row('register_bits_off', 0, off, '= 0 (plan)', off === 0,
        exp.length ? (wrong.length ? wrong.join('; ') : `final ${exp.map(e => e.reg).join(', ')} match the plan bit by bit`) : 'plan has no register fields', 'REGISTERS_WRONG');
  } else limitations.push('register read-back not available for this trace');
  if (tr.outputs) {
    const allowed = OC_PIN[plan.output.function];
    const extra = tr.outputs.filter(o => o !== allowed);
    row('other_outputs', 0, extra.length, '= 0', extra.length === 0,
        extra.length ? `pins set as outputs outside the plan: ${extra.join(', ')} (only ${allowed} may drive)` : `only ${allowed} was set as an output`, 'UNSAFE_PIN');
  }
  if (tr.spm !== undefined) {
    row('spm_instructions', 0, tr.spm, '= 0', tr.spm === 0, tr.spm ? 'the firmware executed SPM (rewrites its own flash)' : 'no SPM executed', 'SELF_PROGRAMMING');
  }
  const failing = PRECEDENCE.filter(c => fails.has(c));
  const report: Report = { schema: 'verify/v1', run_id: plan.run_id, pass: failing.length === 0, failure_class: failing[0] ?? null,
    signal_contract: contract, metrics: rows, series, limitations, verifier: VERIFIER };
  return { report, metrics };
}
