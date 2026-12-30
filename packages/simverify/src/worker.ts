// Web Worker entry (SIMVERIFY_SPEC.md §7).
//   main → worker: { type: "run", hex, plan, spec }
//   worker → main: { type: "progress", pct } | { type: "done", report, trace_summary, series } | { type: "error", code, message }
// The full trace stays in the Worker (posted only on { type: "trace" } after a run).
import { runSim, type Trace } from './sim.js';
import { targetFor } from './targets.js';
import { simMs, verify, type Plan, type Spec } from './verify.js';
import { HexError } from './hex.js';
import { runI2c, verifyI2c, type I2cPlan } from './i2c.js';
import { runDac, verifyDac, type DacPlan } from './dac.js';

declare const self: DedicatedWorkerGlobalScope;
let last: Trace | null = null;

self.onmessage = async (ev: MessageEvent) => {
  const msg = ev.data as { type: string; hex?: string; plan?: Plan; spec?: Spec };
  if (msg.type === 'trace') { self.postMessage({ type: 'trace', trace: last }); return; }
  if (msg.type !== 'run' || typeof msg.hex !== 'string' || !msg.plan) {
    self.postMessage({ type: 'error', code: 'BAD_REQUEST', message: 'expected {type:"run", hex, plan, spec}' });
    return;
  }
  try {
    if ((msg.plan as { strategy: string }).strategy === 'i2c_peripheral') {      // an external chip programmed over I2C
      const tr = await runI2c(msg.hex, msg.plan as unknown as I2cPlan);
      const { report } = verifyI2c(tr, msg.plan as unknown as I2cPlan);
      self.postMessage({ type: 'done', report, series: report.series,
        trace_summary: { edges: 0, writes: tr.accesses.length, isr: { max: 0, mean: null, n: 0 }, wall_ms: tr.wall_ms } });
      return;
    }
    if ((msg.plan as { strategy: string }).strategy === 'r2r_dds') {             // a resistor DAC on port pins
      const tr = await runDac(msg.hex, msg.plan as unknown as DacPlan);
      const { report } = verifyDac(tr, msg.plan as unknown as DacPlan);
      self.postMessage({ type: 'done', report, series: report.series,
        trace_summary: { edges: 0, writes: tr.writes.length, isr: { max: tr.isr.max, mean: null, n: tr.isr.n }, wall_ms: tr.wall_ms } });
      return;
    }
    const trace = await runSim(msg.hex, targetFor(msg.plan.output.function), simMs(msg.plan), {
      runId: msg.plan.run_id,
      onProgress: pct => new Promise<void>(res => { self.postMessage({ type: 'progress', pct }); setTimeout(res, 0); }),
    });
    last = trace;
    const { report } = verify(trace, msg.plan, msg.spec);
    self.postMessage({ type: 'done', report, series: report.series,
      trace_summary: { edges: trace.edges.length, writes: trace.writes.length, isr: trace.isr, wall_ms: trace.wall_ms } });
  } catch (e) {
    const code = e instanceof HexError ? 'HEX_INVALID' : 'SIM_ERROR';
    self.postMessage({ type: 'error', code, message: e instanceof Error ? e.message : String(e) });
  }
};
