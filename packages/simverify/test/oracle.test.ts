// SIMVERIFY_SPEC.md §5: the TS metrics must equal the Python oracle (reference/verify.py) on the same trace.
// Tolerance: 1e-3 relative, or 1e-5 absolute for values near 0. (The oracle prints values rounded to 5 decimals,
// so 1e-5 is the finest absolute agreement its output can show; the spec's 1e-6 is below that resolution.)
// Traces: tests/golden/* (compiled firmware run in avr8js: `make golden-traces oracle`) and tests/synthetic/*
// (scripts/synth_traces.py: synthetic write logs, labelled as such).
import { describe, expect, it } from 'vitest';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { analogMetrics, digitalMetrics } from '../src/metrics.js';

const ROOT = resolve(__dirname, '../../..');
const json = (p: string) => JSON.parse(readFileSync(p, 'utf8').replace(/\bNaN\b/g, 'null'));
const GOLD = json(join(ROOT, 'firmware/golden/goldens.json'));

function argsOf(list: string[]): Record<string, string> {
  const o: Record<string, string> = {};
  for (let i = 0; i < list.length; i += 2) o[list[i].replace(/^--/, '')] = list[i + 1];
  return o;
}

function tsMetrics(trace: any, a: Record<string, string>) {
  const f0 = Number(a.f0 ?? 1000);
  if (a.domain === 'digital') return digitalMetrics(trace, f0, Number(a.duty ?? 50));
  const r = analogMetrics(trace, { shape: (a.shape ?? 'sine') as any, f0, top: Number(a.top ?? 255), r: Number(a.r ?? 1000),
    c: Number(a.c ?? 1e-7), vcc: Number(a.vcc ?? 5) });
  return r.error ? { error: r.error } : r.metrics;
}

function agree(name: string, oracle: Record<string, number | null>, ts: Record<string, unknown>) {
  for (const [k, want] of Object.entries(oracle)) {
    const got = ts[k] as number | null;
    if (want === null) { expect(got === null || Number.isNaN(got), `${name}.${k}: oracle NaN/null, TS ${got}`).toBe(true); continue; }
    expect(typeof got, `${name}.${k} missing in TS`).toBe('number');
    const ok = Math.abs(got! - want) <= 1e-3 * Math.abs(want) || Math.abs(got! - want) <= 1e-5;
    expect(ok, `${name}.${k}: TS ${got} vs oracle ${want}`).toBe(true);
  }
}

const synth = join(ROOT, 'tests/synthetic');
const synthCases = existsSync(synth) ? readdirSync(synth).filter(f => f.endsWith('.oracle.json')).map(f => f.replace('.oracle.json', '')) : [];

describe('oracle agreement: synthetic traces', () => {
  it('has synthetic cases', () => expect(synthCases.length).toBeGreaterThanOrEqual(10));
  for (const name of synthCases) {
    it(name, () => {
      const o = json(join(synth, `${name}.oracle.json`));
      agree(name, o.metrics, tsMetrics(json(join(synth, `${name}.trace.json`)), argsOf(o.args)) as any);
    });
  }
});

const goldDir = join(ROOT, 'tests/golden');
const goldCases = Object.keys(GOLD).filter(k => !k.startsWith('_'));
const haveGold = goldCases.every(n => existsSync(join(goldDir, `${n}.trace.json`)));

describe('oracle agreement: golden traces (compiled firmware in avr8js)', () => {
  it('golden traces exist (run `make golden-traces oracle`; needs avr-gcc 7.3.0)', () => expect(haveGold).toBe(true));
  for (const name of goldCases) {
    it.skipIf(!haveGold)(name, () => {
      const g = GOLD[name];
      const o = json(join(goldDir, `${name}.oracle.json`));
      const a: Record<string, string> = g.domain === 'digital' ? { domain: 'digital', f0: String(g.f0), duty: String(g.duty) }
        : { shape: g.shape, f0: String(g.f0), top: String(g.top) };
      if (o.error) { expect((tsMetrics(json(join(goldDir, `${name}.trace.json`)), a) as any).error).toBe(o.error); return; }
      agree(name, o, tsMetrics(json(join(goldDir, `${name}.trace.json`)), a) as any);
    });
  }
});
