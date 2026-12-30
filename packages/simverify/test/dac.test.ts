// r2r_dds: compiled firmware (fixtures from services/api tests/test_dac.py + avr-gcc 7.3.0) runs on the simulated
// ATmega328P; the verifier turns its PORT writes into the resistor network's voltage and judges it.
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runDac, verifyDac, type DacPlan } from '../src/dac.js';

const D = resolve(__dirname, 'fixtures/dac');
const plan = (n: string): DacPlan => JSON.parse(readFileSync(`${D}/${n}.plan.json`, 'utf8'));
const hex = (n: string) => readFileSync(`${D}/${n}.hex`, 'utf8');
const row = (r: { metrics: { name: string; measured: number | null }[] }, n: string) => r.metrics.find(m => m.name === n)!.measured!;

describe('r2r_dds', () => {
  for (const [n, f, shape] of [['sine500', 500, 'sine'], ['tri200', 200, 'triangle'], ['saw1k', 1000, 'sawtooth'], ['square300', 300, 'square']] as const) {
    it(`verifies the ${f} Hz ${shape}`, async () => {
      const { report } = verifyDac(await runDac(hex(n), plan(n)), plan(n));
      expect(report.pass, JSON.stringify(report.metrics.filter(m => !m.pass))).toBe(true);
      expect(Math.abs(row(report, 'frequency_hz') - f) / f).toBeLessThan(0.005);
      expect(row(report, 'ncc')).toBeGreaterThan(0.98);
      expect(report.series.analog_v.length).toBeGreaterThan(100);
      expect(report.limitations.join(' ')).toMatch(/computed from the PORT writes/);
    });
  }
  it('a 30 % off ladder still verifies (the table was built from the solved weights)', async () => {
    const { report } = verifyDac(await runDac(hex('sine1k_bad'), plan('sine1k_bad')), plan('sine1k_bad'));
    expect(report.pass).toBe(true);
  });
  it('fails a firmware that runs at the wrong frequency', async () => {
    const { report } = verifyDac(await runDac(hex('sine500_wrongfreq'), plan('sine500')), plan('sine500'));
    expect(report.pass).toBe(false);
    expect(report.failure_class).toBe('FREQ_WRONG');
  });
  it('fails a firmware that sets extra pins as outputs', async () => {
    const { report } = verifyDac(await runDac(hex('sine500_extrapin'), plan('sine500')), plan('sine500'));
    expect(report.pass).toBe(false);
    expect(report.failure_class).toBe('UNSAFE_PIN');
  });
  it('is deterministic', async () => {
    const a = verifyDac(await runDac(hex('sine500'), plan('sine500')), plan('sine500')).report;
    const b = verifyDac(await runDac(hex('sine500'), plan('sine500')), plan('sine500')).report;
    expect(JSON.stringify(a.metrics)).toBe(JSON.stringify(b.metrics));
  });
});
