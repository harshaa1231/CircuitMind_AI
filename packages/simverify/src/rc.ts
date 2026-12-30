// Analog rebuild from the OCR write log + exact first-order RC (SIMVERIFY_SPEC.md §3; ports verify.py).
// Samples come from the OCR write log, never from pin edges: each write sets the NEXT period (double-buffered)
// high for OCR+1 ticks (datasheet fast-PWM rule; OCR = TOP → constant high).

/** Event list [cycle, level] from the write log (reference/verify.py, analog section). */
export function segmentsFromWrites(writes: [number, number][], top: number): [number, number][] {
  const P = top + 1;
  const w0 = writes[0][0];
  const ev: [number, number][] = [];
  for (let i = 0; i < writes.length - 1; i++) {
    const w = writes[i][0];
    const start = w - pyMod(w - w0, P) + P;
    const hi = Math.min(writes[i][1] + 1, P);
    ev.push([start, 1], [start + hi, 0]);
  }
  return ev;
}

export function pyMod(a: number, b: number): number { return ((a % b) + b) % b; }

/** Integrate the exact RC response from the first segment to each sample time ts (seconds).
 *  Returns null (TRACE_TOO_SHORT) if the segments end before the window does. */
export function rcSample(segT: number[], segV: number[], ts: Float64Array, tau: number): Float64Array | null {
  const v = new Float64Array(ts.length);
  let vc = 0, k = 0;
  for (let i = 0; i < segT.length - 1; i++) {
    const s0 = segT[i], s1 = segT[i + 1], vin = segV[i];
    while (k < ts.length && ts[k] < s1) { v[k] = vin + (vc - vin) * Math.exp(-(ts[k] - s0) / tau); k++; }
    vc = vin + (vc - vin) * Math.exp(-(s1 - s0) / tau);
    if (k >= ts.length) break;
  }
  return k < ts.length ? null : v;
}
