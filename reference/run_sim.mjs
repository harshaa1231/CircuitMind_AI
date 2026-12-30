// Run a compiled Uno HEX in avr8js 0.21.1; capture output-pin edges, every OCR write, and ISR cycle cost.
// Usage: node run_sim.mjs <hex> <out.json> <ms> <d9|d3>
import fs from 'fs';
import {
  CPU, avrInstruction, AVRTimer, timer0Config, timer1Config, timer2Config,
  AVRIOPort, portBConfig, portCConfig, portDConfig, PinState,
} from 'avr8js';

const [hexPath, outPath, msArg, targetArg] = process.argv.slice(2);
// Output targets: which port/pin carries the PWM, which OCR register to log, which OVF vector (word address).
const TARGETS = {
  d9: { port: 'B', bit: 1, ocr: () => timer1Config.OCRA, vec: 0x1a }, // PB1 / OC1A / TIMER1_OVF
  d3: { port: 'D', bit: 3, ocr: () => timer2Config.OCRB, vec: 0x12 }, // PD3 / OC2B / TIMER2_OVF
};
const T = TARGETS[targetArg || 'd9'];
if (!T) throw new Error('target must be d9 or d3');
const MS = Number(msArg || 60);
const F = 16e6;

function loadHex(src, target) {
  for (const line of src.split('\n')) {
    if (line[0] === ':' && line.substr(7, 2) === '00') {
      const n = parseInt(line.substr(1, 2), 16);
      const addr = parseInt(line.substr(3, 4), 16);
      for (let i = 0; i < n; i++) target[addr + i] = parseInt(line.substr(9 + i * 2, 2), 16);
    }
  }
}

const progBytes = new Uint8Array(0x8000);
loadHex(fs.readFileSync(hexPath, 'utf8'), progBytes);
const cpu = new CPU(new Uint16Array(progBytes.buffer));
new AVRTimer(cpu, timer0Config);
new AVRTimer(cpu, timer1Config);
new AVRTimer(cpu, timer2Config);
const ports = { B: new AVRIOPort(cpu, portBConfig), C: new AVRIOPort(cpu, portCConfig), D: new AVRIOPort(cpu, portDConfig) };
const outPort = ports[T.port];

// Chain (do not replace) the timer's own OCR hook, or the timer stops seeing duty updates.
const OCR = T.ocr(); // OCR1AL = 0x88, OCR2B = 0xB4
const original = cpu.writeHooks[OCR];
if (!original) throw new Error('expected avr8js timer to own a write hook on the OCR register');
const writes = [];
cpu.writeHooks[OCR] = (value, old, addr, mask) => {
  writes.push([cpu.cycles, value]);
  return original(value, old, addr, mask);
};

const edges = [];
let last = outPort.pinState(T.bit);
outPort.addListener(() => {
  const s = outPort.pinState(T.bit);
  if (s !== last) { edges.push([cpu.cycles, s === PinState.High ? 1 : 0]); last = s; }
});

// ISR cost: from vector entry to RETI (0x9518) completion.
const VEC = T.vec;
let isrStart = -1, isrMax = 0, isrSum = 0, isrN = 0;
const end = Math.round((MS / 1000) * F);
const t0 = Date.now();
while (cpu.cycles < end) {
  if (cpu.pc === VEC && isrStart < 0) isrStart = cpu.cycles - 5; // include ~5-cycle hardware entry
  const op = cpu.progMem[cpu.pc];
  avrInstruction(cpu);
  cpu.tick();
  if (op === 0x9518 && isrStart >= 0) {
    const d = cpu.cycles - isrStart; isrMax = Math.max(isrMax, d); isrSum += d; isrN++; isrStart = -1;
  }
}
const wall = (Date.now() - t0) / 1000;
fs.writeFileSync(outPath, JSON.stringify({ schema: "trace/v1", f_cpu: F, ms: MS, edges, writes, isr: { max: isrMax, mean: isrN ? isrSum / isrN : null, n: isrN }, wall_ms: wall * 1000 }));
console.log(`edges=${edges.length} writes=${writes.length} isr max/mean=${isrMax}/${(isrSum / isrN).toFixed(1)} (n=${isrN}) sim ${MS}ms in ${wall}s (${(MS / 1000 / wall).toFixed(2)}x realtime)`);
