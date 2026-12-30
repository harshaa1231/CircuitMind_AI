#!/usr/bin/env node
// node dist/cli.js --hex f.hex --plan plan.json [--spec spec.json] --out report.json [--trace trace.json]
//                  [--metrics-only --trace-in trace.json]   (oracle agreement: metrics of an existing trace)
import { readFileSync, writeFileSync } from 'node:fs';
import { runSim } from './sim.js';
import { targetFor } from './targets.js';
import { simMs, verify, type Plan } from './verify.js';
import { analogMetrics, digitalMetrics } from './metrics.js';
import { runI2c, verifyI2c, type I2cPlan } from './i2c.js';
import { runDac, verifyDac, type DacPlan } from './dac.js';

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? process.argv[i + 1] : undefined;
}

async function main() {
  if (process.argv.includes('--oracle-args')) {      // same arguments as reference/verify.py, prints metrics JSON
    const tr = JSON.parse(readFileSync(arg('trace')!, 'utf8'));
    const f0 = Number(arg('f0') ?? 1000);
    const m = arg('domain') === 'digital' ? digitalMetrics(tr, f0, Number(arg('duty') ?? 50))
      : analogMetrics(tr, { shape: (arg('shape') ?? 'sine') as never, f0, top: Number(arg('top') ?? 255), r: Number(arg('r') ?? 1000),
        c: Number(arg('c') ?? 1e-7), vcc: Number(arg('vcc') ?? 5) }).metrics;
    process.stdout.write(JSON.stringify(m) + '\n');
    return;
  }
  const plan: Plan = JSON.parse(readFileSync(arg('plan')!, 'utf8'));
  const spec = arg('spec') ? JSON.parse(readFileSync(arg('spec')!, 'utf8')) : null;
  const hex = readFileSync(arg('hex')!, 'utf8');
  if ((plan as { strategy: string }).strategy === 'r2r_dds') {
    const tr = await runDac(hex, plan as unknown as DacPlan);
    if (arg('trace')) writeFileSync(arg('trace')!, JSON.stringify(tr));
    const { report } = verifyDac(tr, plan as unknown as DacPlan);
    writeFileSync(arg('out')!, JSON.stringify(report, null, 1));
    process.stdout.write(`pass=${report.pass} class=${report.failure_class} writes=${tr.writes.length} isr=${tr.isr.max} wall=${tr.wall_ms}ms\n`);
    return;
  }
  if ((plan as { strategy: string }).strategy === 'i2c_peripheral') {   // an external chip programmed over I2C
    const tr = await runI2c(hex, plan as unknown as I2cPlan);
    if (arg('trace')) writeFileSync(arg('trace')!, JSON.stringify(tr));
    const { report } = verifyI2c(tr, plan as unknown as I2cPlan);
    writeFileSync(arg('out')!, JSON.stringify(report, null, 1));
    process.stdout.write(`pass=${report.pass} class=${report.failure_class} connects=${tr.connects.length} accesses=${tr.accesses.length} wall=${tr.wall_ms}ms\n`);
    return;
  }
  const trace = await runSim(hex, targetFor(plan.output.function), simMs(plan), { runId: plan.run_id });
  if (arg('trace')) writeFileSync(arg('trace')!, JSON.stringify(trace));
  const { report } = verify(trace, plan, spec);
  writeFileSync(arg('out')!, JSON.stringify(report, null, 1));
  process.stdout.write(`pass=${report.pass} class=${report.failure_class} edges=${trace.edges.length} writes=${trace.writes.length} wall=${trace.wall_ms}ms\n`);
}

main().catch(e => { process.stderr.write(`${e instanceof Error ? e.message : e}\n`); process.exit(2); });
