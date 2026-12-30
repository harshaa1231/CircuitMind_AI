/// <reference lib="webworker" />
/**
 * Live scope: runs the exact HEX the verifier measured on avr8js. For an
 * analog (DDS + RC) plan the trace is rebuilt from the firmware's OCR write
 * log through the board's RC (the verifier's model, see writelog.ts); for a
 * digital (hardware PWM) plan the trace is the emulated pin itself. The raw
 * pin is always shown in the thin lane. Nothing here is pre-rendered.
 *
 * The worker never computes pass/fail. Readouts come from verify/v1.
 */
import { AvrRunner, type ProbeTarget } from "@/lib/sim/avr-runner";
import { initRc, reconstruct, type Edge, type RcStage, type RcState } from "@/lib/sim/rc";
import { WriteLogPwm } from "@/lib/sim/writelog";

export type ScopeIn =
  | {
      type: "load";
      hex: string;
      clockHz: number;
      probe: ProbeTarget;
      button?: ProbeTarget;
      pwm: { timer: string; oc: string; top: number };
      /** true: rebuild from the OCR write log through `stages`; false: the pin is the signal */
      analog: boolean;
      stages: RcStage[];
      windowS: number;
      vcc: number;
    }
  | { type: "press"; count: number }
  | { type: "pause"; paused: boolean }
  | { type: "stop" };

export type ScopeOut =
  | {
      type: "frame";
      /** seconds relative to trigger */
      ta: Float64Array;
      va: Float64Array;
      tp: Float64Array;
      vp: Float64Array;
      simT: number;
      presses: number;
      realtime: number;
      /** trigger level (V) when the frame is locked to a rising edge, else null (auto) */
      trigLevel: number | null;
    }
  | { type: "error"; message: string };

// sample step and history follow the time base (set on load)
let DT = 2e-6;
let KEEP_S = 0.012;
let analog = true;

let runner: AvrRunner | null = null;
let rc: RcState | null = null;
let stages: RcStage[] = [];
let windowS = 0.003;
let vcc = 5;
let aT: number[] = [];
let aV: number[] = [];
let edges: Edge[] = [];
let gen: WriteLogPwm | null = null;
let pendingPresses = 0;
let nextPressAt = 0;
let pressesDone = 0;
let paused = false;
let running = false;
let lastPost = 0;
let wallStart = 0;
let simStart = 0;

function post(msg: ScopeOut, transfer: Transferable[] = []) {
  (self as unknown as DedicatedWorkerGlobalScope).postMessage(msg, transfer);
}

function trim(tNow: number) {
  const cut = tNow - KEEP_S;
  let i = 0;
  while (i < aT.length && aT[i] < cut) i++;
  if (i > 0) {
    aT = aT.slice(i);
    aV = aV.slice(i);
  }
  let j = 0;
  while (j < edges.length - 1 && edges[j + 1].t < cut) j++;
  if (j > 0) edges = edges.slice(j);
}

function frame() {
  if (!runner || aT.length < 10) return;
  const tEnd = aT[aT.length - 1];
  // mid-level over the last 4 ms; the edge search must span more than one
  // window, or no crossing ever has a full window after it (scope would free-run)
  const levelFrom = Math.max(0, aT.length - Math.round(windowS / DT));
  const from = Math.max(1, aT.length - Math.round((windowS * 1.8) / DT));
  let lo = Infinity;
  let hi = -Infinity;
  for (let i = levelFrom; i < aV.length; i++) {
    if (aV[i] < lo) lo = aV[i];
    if (aV[i] > hi) hi = aV[i];
  }
  const mid = (lo + hi) / 2;
  const hyst = (hi - lo) * 0.05;
  let trig = -1;
  let armed = false;
  for (let i = from; i < aT.length; i++) {
    if (aT[i] + windowS > tEnd) break;
    if (aV[i] < mid - hyst) armed = true;
    if (armed && aV[i] >= mid && aV[i - 1] < mid) {
      trig = i;
      armed = false;
    }
  }
  const t0 = trig >= 0 ? aT[trig] : tEnd - windowS;
  const s = trig >= 0 ? trig : Math.max(0, aT.length - Math.round(windowS / DT));
  const n = Math.min(aT.length - s, Math.round(windowS / DT) + 1);
  const ta = new Float64Array(n);
  const va = new Float64Array(n);
  for (let k = 0; k < n; k++) {
    ta[k] = aT[s + k] - t0;
    va[k] = aV[s + k];
  }
  // PWM as a step polyline inside the window
  const tp: number[] = [];
  const vp: number[] = [];
  let lvl = 0;
  for (const e of edges) {
    if (e.t <= t0) lvl = e.v;
  }
  tp.push(0);
  vp.push(lvl * vcc);
  for (const e of edges) {
    if (e.t <= t0 || e.t > t0 + windowS) continue;
    tp.push(e.t - t0, e.t - t0);
    vp.push(lvl * vcc, e.v * vcc);
    lvl = e.v;
  }
  tp.push(windowS);
  vp.push(lvl * vcc);
  const tpa = Float64Array.from(tp);
  const vpa = Float64Array.from(vp);
  const wall = (performance.now() - wallStart) / 1000;
  post(
    {
      type: "frame",
      ta,
      va,
      tp: tpa,
      vp: vpa,
      simT: runner.time,
      presses: pressesDone,
      trigLevel: trig >= 0 ? mid : null,
      realtime: wall > 0 ? (runner.time - simStart) / wall : 0,
    },
    [ta.buffer, va.buffer, tpa.buffer, vpa.buffer],
  );
}

function loop() {
  if (!runner || !rc) {
    running = false;
    return;
  }
  if (paused) {
    running = false;
    return;
  }
  const budget = performance.now() + 10;
  try {
    while (performance.now() < budget) {
      const tNext = runner.time + Math.min(0.0005, windowS / 10);
      if (pendingPresses > 0 && runner.time >= nextPressAt) {
        runner.pressButton(0.03);
        pendingPresses--;
        pressesDone++;
        nextPressAt = runner.time + 0.07;
      }
      const newEdges = runner.runUntil(tNext);
      edges.push(...newEdges);
      if (!analog) {
        // digital output: the pin is the signal (hardware PWM, no filter on the board)
        reconstruct(rc, stages, newEdges, runner.time, DT, vcc, { t: aT, v: aV });
        continue;
      }
      if (runner.pwmClock && gen?.clock !== runner.pwmClock) gen = new WriteLogPwm(runner.pwmClock, runner.clockHz);
      if (gen) {
        const ideal = gen.advance(runner.ocrLog, runner.cpu.cycles);
        runner.trimLog(gen.consumed());
        // reconstruct only up to the last whole PWM period the log has described
        const tDone = (gen.clock.startCycle + Math.floor((runner.cpu.cycles - gen.clock.startCycle) / gen.periodCycles) * gen.periodCycles) / runner.clockHz;
        if (tDone > rc.t) reconstruct(rc, stages, ideal, tDone, DT, vcc, { t: aT, v: aV });
      }
    }
  } catch (err) {
    post({ type: "error", message: err instanceof Error ? err.message : String(err) });
    running = false;
    return;
  }
  trim(runner.time);
  const now = performance.now();
  if (now - lastPost > 33) {
    frame();
    lastPost = now;
  }
  setTimeout(loop, 0);
}

function kick() {
  if (!running) {
    running = true;
    setTimeout(loop, 0);
  }
}

self.onmessage = (ev: MessageEvent<ScopeIn>) => {
  const m = ev.data;
  if (m.type === "load") {
    try {
      runner = new AvrRunner({ hex: m.hex, clockHz: m.clockHz, probe: m.probe, button: m.button, pwm: m.pwm });
    } catch (err) {
      post({ type: "error", message: `Could not load HEX: ${err instanceof Error ? err.message : String(err)}` });
      return;
    }
    stages = m.analog ? m.stages : [];
    analog = m.analog;
    windowS = m.windowS;
    DT = windowS / 2500;
    KEEP_S = windowS * 2.4;
    vcc = m.vcc;
    rc = initRc(stages, 0, 0, 0);
    gen = null;
    aT = [];
    aV = [];
    edges = [];
    pendingPresses = 0;
    pressesDone = 0;
    nextPressAt = 0;
    wallStart = performance.now();
    simStart = 0;
    kick();
  } else if (m.type === "press") {
    pendingPresses += m.count;
    if (runner) nextPressAt = Math.max(nextPressAt, runner.time);
  } else if (m.type === "pause") {
    paused = m.paused;
    if (!paused) {
      wallStart = performance.now();
      simStart = runner?.time ?? 0;
      kick();
    }
  } else if (m.type === "stop") {
    runner = null;
    rc = null;
  }
};
