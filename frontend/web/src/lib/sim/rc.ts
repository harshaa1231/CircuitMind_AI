/**
 * Display reconstruction of the PWM output through the board's RC ladder.
 *
 * The pin is a piecewise-constant voltage (0 or VCC), so each RC stage is
 * solved in closed form per step instead of being integrated numerically:
 *   stage 1 (constant input u):   y1' = y1 + (u - y1)(1 - e^{-dt/τ1})
 *   stage n (input = stage n-1, linear between steps): exact ramp solution.
 * Steps are split at every pin edge, so the result is independent of the
 * output sample rate. Loading between stages is ignored (buffered ladder),
 * which must match the backend oracle's model.
 */
export interface RcStage {
  r_ohm: number;
  c_farad: number;
}

export interface Edge {
  /** time in seconds */
  t: number;
  /** pin level after the edge, 0 or 1 */
  v: 0 | 1;
}

export interface RcState {
  y: number[];
  t: number;
  level: 0 | 1;
}

export function initRc(stages: RcStage[], level: 0 | 1 = 0, t = 0, y0 = 0): RcState {
  return { y: stages.map(() => y0), t, level };
}

function advance(state: RcState, stages: RcStage[], dt: number, vcc: number) {
  if (dt <= 0) return;
  let uStart = state.level * vcc;
  let uEnd = uStart;
  for (let k = 0; k < stages.length; k++) {
    const tau = stages[k].r_ohm * stages[k].c_farad;
    const a = Math.exp(-dt / tau);
    const y = state.y[k];
    let yNext: number;
    if (uStart === uEnd) {
      yNext = uEnd + (y - uEnd) * a;
    } else {
      // input ramps linearly from uStart to uEnd over dt
      const m = (uEnd - uStart) / dt;
      yNext = uEnd - m * tau + (y - uStart + m * tau) * a;
    }
    state.y[k] = yNext;
    uStart = y;
    uEnd = yNext;
  }
  state.t += dt;
}

/**
 * Advance the filter through `edges` (sorted, all >= state.t) and emit
 * samples of the last stage every `dtSample` seconds until `tEnd`.
 */
export function reconstruct(
  state: RcState,
  stages: RcStage[],
  edges: Edge[],
  tEnd: number,
  dtSample: number,
  vcc = 5,
  out?: { t: number[]; v: number[] },
): { t: number[]; v: number[] } {
  const res = out ?? { t: [], v: [] };
  let next = Math.ceil(state.t / dtSample - 1e-9) * dtSample;
  let ei = 0;
  while (true) {
    const tEdge = ei < edges.length ? edges[ei].t : Infinity;
    const target = Math.min(tEdge, next, tEnd);
    advance(state, stages, target - state.t, vcc);
    state.t = target;
    if (target === next && next <= tEnd) {
      res.t.push(next);
      // no stages: the node is the pin itself (a digital output)
      res.v.push(stages.length ? state.y[state.y.length - 1] : state.level * vcc);
      next += dtSample;
    }
    if (target === tEdge) {
      state.level = edges[ei].v;
      ei++;
    }
    if (target >= tEnd && (ei >= edges.length || edges[ei].t > tEnd)) break;
  }
  return res;
}
