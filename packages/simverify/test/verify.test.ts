// HEX parser (SECURITY.md §4.5), verdicts and failure classes (SIMVERIFY_SPEC.md §4), golden reports and determinism.
import { describe, expect, it } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { HexError, parseHex } from '../src/hex.js';
import { runSim } from '../src/sim.js';
import { targetFor } from '../src/targets.js';
import { simMs, verify, type Plan } from '../src/verify.js';

const ROOT = resolve(__dirname, '../../..');
const json = (p: string) => JSON.parse(readFileSync(p, 'utf8').replace(/\bNaN\b/g, 'null'));

function rec(addr: number, data: number[], type = 0): string {
  const b = [data.length, addr >> 8, addr & 0xff, type, ...data];
  const sum = (0x100 - (b.reduce((s, x) => s + x, 0) & 0xff)) & 0xff;
  return ':' + [...b, sum].map(x => x.toString(16).padStart(2, '0').toUpperCase()).join('');
}
const EOF = ':00000001FF';

describe('HEX parser', () => {
  it('accepts a valid file', () => {
    const p = parseHex([rec(0, [0x0c, 0x94, 0x34, 0x00]), EOF].join('\n'));
    expect(p[0]).toBe(0x940c);
  });
  it('rejects a bad checksum', () => expect(() => parseHex([rec(0, [1, 2]).slice(0, -2) + '00', EOF].join('\n'))).toThrow(HexError));
  it('rejects an address beyond 32 KB', () => expect(() => parseHex([rec(0x7fff, [1, 2]), EOF].join('\n'))).toThrow(/beyond 32 KB/));
  it('rejects an unknown record type', () => expect(() => parseHex([rec(0, [0, 0], 0x04), EOF].join('\n'))).toThrow(/not allowed/));
  it('rejects garbage and a missing EOF', () => {
    expect(() => parseHex('hello')).toThrow(HexError);
    expect(() => parseHex(rec(0, [1, 2]))).toThrow(/EOF/);
  });
});

const PLAN_SINE: Plan = { run_id: 't', strategy: 'dds_pwm_rc', waveform: { shape: 'sine', freq_hz: 1000 },
  output: { net: 'WAVE_OUT', drive_net: 'PWM_OUT', function: 'OC1A' }, timer: { top: 255 },
  rc: { source: 'schematic', r_ohm: 1000, c_f: 1e-7 }, budget: { isr_cycles_gate: 200 } };
const PLAN_SQ: Plan = { run_id: 't', strategy: 'hwpwm_t1_mode14', waveform: { shape: 'square', freq_hz: 1000, duty_pct: 50 },
  output: { net: 'PWM_OUT', drive_net: 'PWM_OUT', function: 'OC1A' }, timer: { top: 15999 }, hwpwm: { top: 15999 } };
const synth = (n: string) => json(join(ROOT, `tests/synthetic/${n}.trace.json`));

describe('verdicts on synthetic traces', () => {
  it('sine passes with every metric', () => {
    const { report } = verify(synth('sine_1k'), PLAN_SINE);
    expect(report.pass).toBe(true);
    expect(report.metrics.map(m => m.name)).toEqual(['frequency_hz', 'ncc', 'thd_pct_h2_h10', 'thdn_pct', 'amp_peak_v', 'carrier_hz',
      'isr_cycles_max', 'edge_write_agreement_cycles']);
    expect(report.series.t_ms.length).toBeLessThanOrEqual(4000);
  });
  it('doubled tuning word → FREQ_WRONG', () => expect(verify(synth('sine_x2_tuning'), PLAN_SINE).report.failure_class).toBe('FREQ_WRONG'));
  it('no edges → PIN_NOT_DRIVEN first', () => {
    const r = verify({ ...synth('sine_1k'), edges: [] }, PLAN_SINE).report;
    expect(r.pass).toBe(false);
    expect(r.failure_class).toBe('PIN_NOT_DRIVEN');
  });
  it('truncated trace → TRACE_INVALID, never pass', () => {
    const t = synth('sine_1k');
    const r = verify({ ...t, writes: t.writes.slice(0, 2000) }, PLAN_SINE).report;
    expect(r.pass).toBe(false);
    expect(r.failure_class).toBe('TRACE_INVALID');
  });
  it('digital square passes; wrong duty → DUTY_WRONG', () => {
    expect(verify(synth('pwm_mode14_1k'), PLAN_SQ).report.pass).toBe(true);
    expect(verify(synth('pwm_mode14_1k'), { ...PLAN_SQ, waveform: { ...PLAN_SQ.waveform, duty_pct: 40 } }).report.failure_class).toBe('DUTY_WRONG');
  });
  it('unknown R/C → digital-only report with the limitation', () => {
    const r = verify(synth('pwm_mode14_1k'), { ...PLAN_SINE, rc: { source: 'schematic', r_ohm: null, c_f: null } }).report;
    expect(r.signal_contract.domain).toBe('digital');
    expect(r.limitations).toContain('no analog claim: R/C unknown');
  });
  it('assumed external filter is labelled', () => {
    const r = verify(synth('sine_1k'), { ...PLAN_SINE, rc: { source: 'assumed_external', r_ohm: 1000, c_f: 1e-7 } }).report;
    expect(r.limitations).toContain('Assumed external filter, not on the schematic.');
    expect(r.signal_contract.circuit_model).toMatch(/assumed external/);
  });
  it('simulation length follows SIMVERIFY §2', () => {
    expect(simMs(PLAN_SINE)).toBe(52);
    expect(simMs(PLAN_SQ)).toBe(22);
    expect(simMs({ ...PLAN_SINE, waveform: { shape: 'sine', freq_hz: 1 } })).toBe(4012);
  });
});

const hexPath = join(ROOT, 'tests/golden/sine_d9.hex');
describe('real firmware in avr8js (needs `make golden-traces`)', () => {
  // fails loudly in CI (which builds the goldens); skipped locally until `make golden-traces` has been run
  it.skipIf(process.env.CI !== 'true' && !existsSync(hexPath))('golden HEX exists', () => expect(existsSync(hexPath)).toBe(true));
  it.skipIf(!existsSync(hexPath))('determinism: same HEX → identical trace', async () => {
    const hex = readFileSync(hexPath, 'utf8');
    const a = await runSim(hex, targetFor('OC1A'), 52), b = await runSim(hex, targetFor('OC1A'), 52);
    expect(JSON.stringify({ ...a, wall_ms: 0 })).toBe(JSON.stringify({ ...b, wall_ms: 0 }));
  });
  it.skipIf(!existsSync(hexPath))('TS simulator == reference run_sim.mjs on sine_d9', async () => {
    const ref = json(join(ROOT, 'tests/golden/sine_d9.trace.json'));
    const ts = await runSim(readFileSync(hexPath, 'utf8'), targetFor('OC1A'), 52);
    expect(ts.edges).toEqual(ref.edges);
    expect(ts.writes).toEqual(ref.writes);
    expect(ts.isr.max).toBe(ref.isr.max);
  });
});
