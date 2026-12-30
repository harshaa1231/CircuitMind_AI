// i2c_peripheral: compiled firmware on the simulated ATmega328P programs a chip modelled from its datasheet's register
// map (fixtures from services/api: cm/peripheral plan + template, compiled with the project's avr-gcc 7.3.0).
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runI2c, verifyI2c, type I2cPlan } from '../src/i2c.js';

const D = resolve(__dirname, 'fixtures/i2c');
const plan: I2cPlan = JSON.parse(readFileSync(`${D}/plan.json`, 'utf8'));
const hex = (n: string) => readFileSync(`${D}/${n}.hex`, 'utf8');

describe('i2c_peripheral', () => {
  it('passes the correct sketch: every datasheet step, in order, at the planned address', async () => {
    const tr = await runI2c(hex('good'), plan);
    const { report } = verifyI2c(tr, plan);
    expect(report.pass).toBe(true);
    const m = Object.fromEntries(report.metrics.map(r => [r.name, r.measured]));
    expect(m.sequence_steps).toBe(plan.peripheral.steps.length);
    expect(m.frequency_hz).toBeCloseTo(plan.waveform.freq_hz, 6);
    expect(m.duty_pct).toBeCloseTo(plan.peripheral.duty_actual_pct, 6);
    expect(m.other_outputs).toBe(0);
    expect(report.series.digital.length).toBeGreaterThan(0);
    expect(report.limitations.join(' ')).toMatch(/model built from its datasheet/);
  });
  it('fails a sketch that talks to the wrong address (the modelled chip never ACKs)', async () => {
    const { report } = verifyI2c(await runI2c(hex('addr61'), plan), plan);
    expect(report.pass).toBe(false);
    expect(report.failure_class).toBe('ADDRESS_WRONG');
  });
  it('fails a sketch that skips the enable write', async () => {
    const { report } = verifyI2c(await runI2c(hex('skip_enable'), plan), plan);
    expect(report.pass).toBe(false);
    expect(report.failure_class).toBe('SEQUENCE_WRONG');
    expect(report.metrics.find(r => r.name === 'sequence_steps')!.method).toMatch(/step \d+: expected W CONTROL=0x01/);
  });
  it('is deterministic', async () => {
    const a = verifyI2c(await runI2c(hex('good'), plan), plan).report;
    const b = verifyI2c(await runI2c(hex('good'), plan), plan).report;
    expect(JSON.stringify(a.metrics)).toBe(JSON.stringify(b.metrics));
  });
});
