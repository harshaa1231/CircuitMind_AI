// avr8js 0.21.1 runner (SIMVERIFY_SPEC.md §2; README rule 5). Port of reference/run_sim.mjs.
// * Timer0, Timer1, Timer2 and ports B/C/D exist (the core's millis() ISR runs on Timer0 in every sketch).
// * The OCR write log WRAPS the timer's own write hook (never replaces it: the timer owns that hook).
// * cpu.tick() after every avrInstruction().
// * Hard cap: 5,000 ms simulated (also the DoS bound for a malicious HEX in the visitor's Worker).
// * Hardware safety (SECURITY.md §4.5): every DDR write is recorded (WRAPPING the port's hook) so the verifier can fail
//   firmware that drives any pin but the planned one, and every SPM (self-programming) instruction executed is counted.
// * The final timer/port registers are read back so the verifier can compare them bit by bit with the plan.
import {
  CPU, avrInstruction, AVRTimer, timer0Config, timer1Config, timer2Config,
  AVRIOPort, portBConfig, portCConfig, portDConfig, PinState,
} from 'avr8js';
import { parseHex } from './hex.js';
import type { Target } from './targets.js';

export const F_CPU = 16_000_000;
export const MAX_MS = 5000;
const RETI = 0x9518;
const SPM = new Set([0x95e8, 0x95f8]);                        // SPM, SPM Z+
const DDR: Record<'B' | 'C' | 'D', number> = { B: 0x24, C: 0x27, D: 0x2a };
// registers the verifier compares with the plan (ATmega328P data addresses; 16-bit pairs read low | high << 8)
const REGS8: Record<string, number> = { TCCR1A: 0x80, TCCR1B: 0x81, TIMSK1: 0x6f, TCCR2A: 0xb0, TCCR2B: 0xb1, TIMSK2: 0x70,
  OCR2A: 0xb3, OCR2B: 0xb4, DDRB: 0x24, DDRC: 0x27, DDRD: 0x2a };
const REGS16: Record<string, number> = { ICR1: 0x86, OCR1A: 0x88, OCR1B: 0x8a };

export interface Trace {
  schema: 'trace/v1'; run_id: string; f_cpu: number; ms: number;
  target: { port: string; bit: number; ocr_addr: number; vector_word: number };
  edges: [number, number][]; writes: [number, number][];
  isr: { max: number; mean: number | null; n: number }; wall_ms: number;
  /** every pin ever set as an output ("B1"), SPM instructions executed, final register values */
  outputs?: string[]; spm?: number; regs?: Record<string, number>;
}

export interface SimOptions { runId?: string; onProgress?: (pct: number) => void | Promise<void>; chunkCycles?: number }

function setup(hex: string, target: Target) {
  const cpu = new CPU(parseHex(hex));
  new AVRTimer(cpu, timer0Config);
  new AVRTimer(cpu, timer1Config);
  new AVRTimer(cpu, timer2Config);
  const ports = { B: new AVRIOPort(cpu, portBConfig), C: new AVRIOPort(cpu, portCConfig), D: new AVRIOPort(cpu, portDConfig) };
  const port = ports[target.port];
  const writes: [number, number][] = [];
  const orig = cpu.writeHooks[target.ocrAddr];
  if (!orig) throw new Error('timer hook missing');          // never replace: the timer owns this hook
  cpu.writeHooks[target.ocrAddr] = (v, old, addr, mask) => { writes.push([cpu.cycles, v]); return orig(v, old, addr, mask); };
  const outputs = new Set<string>();
  for (const [name, addr] of Object.entries(DDR)) {
    const prev = cpu.writeHooks[addr];                        // the port owns this hook: wrap it, never replace it
    cpu.writeHooks[addr] = (v, old, a, mask) => {
      for (let b = 0; b < 8; b++) if (v & (1 << b)) outputs.add(`${name}${b}`);
      return prev ? prev(v, old, a, mask) : false;
    };
  }
  const edges: [number, number][] = [];
  let last = port.pinState(target.bit);
  port.addListener(() => {
    const s = port.pinState(target.bit);
    if (s !== last) { edges.push([cpu.cycles, s === PinState.High ? 1 : 0]); last = s; }
  });
  return { cpu, edges, writes, outputs };
}

export async function runSim(hex: string, target: Target, ms: number, opts: SimOptions = {}): Promise<Trace> {
  const simMs = Math.min(ms, MAX_MS);
  const { cpu, edges, writes, outputs } = setup(hex, target);
  let spm = 0;
  const end = Math.round((simMs / 1000) * F_CPU);
  const chunk = opts.chunkCycles ?? 2_000_000;
  let isrStart = -1, isrMax = 0, isrSum = 0, isrN = 0;
  const t0 = Date.now();
  let nextYield = chunk;
  while (cpu.cycles < end) {
    if (cpu.pc === target.ovfVectorWord && isrStart < 0) isrStart = cpu.cycles - 5;   // include hardware entry
    const op = cpu.progMem[cpu.pc];
    if (SPM.has(op)) spm++;
    avrInstruction(cpu);
    cpu.tick();                                                                      // REQUIRED after every instruction
    if (op === RETI && isrStart >= 0) {
      const d = cpu.cycles - isrStart; isrMax = Math.max(isrMax, d); isrSum += d; isrN++; isrStart = -1;
    }
    if (cpu.cycles >= nextYield) {
      nextYield += chunk;
      if (opts.onProgress) await opts.onProgress(Math.min(100, (100 * cpu.cycles) / end));
    }
  }
  return {
    schema: 'trace/v1', run_id: opts.runId ?? 'local', f_cpu: F_CPU, ms: simMs,
    target: { port: target.port, bit: target.bit, ocr_addr: target.ocrAddr, vector_word: target.ovfVectorWord },
    edges, writes, isr: { max: isrMax, mean: isrN ? isrSum / isrN : null, n: isrN }, wall_ms: Date.now() - t0,
    outputs: [...outputs].sort(), spm, regs: readRegs(cpu),
  };
}

export function readRegs(cpu: CPU): Record<string, number> {
  const r: Record<string, number> = {};
  for (const [n, a] of Object.entries(REGS8)) r[n] = cpu.data[a];
  for (const [n, a] of Object.entries(REGS16)) r[n] = cpu.data[a] | (cpu.data[a + 1] << 8);
  return r;
}
