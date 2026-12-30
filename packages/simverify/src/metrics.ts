// Waveform metrics: a line-for-line port of reference/verify.py, the ORACLE (SIMVERIFY_SPEC.md §4–5).
// If this file and verify.py disagree, this file is wrong until proven otherwise.
// numpy semantics kept: std is population (ddof 0); median of an even count is the mean of the middle two;
// np.roll(a, s)[i] = a[(i - s) mod n]; polyfit(deg 1) slope; Python round() is round-half-to-even.
import { pyMod, rcSample, segmentsFromWrites } from './rc.js';

export type Metrics = Record<string, number | null>;
export type Shape = 'sine' | 'square' | 'triangle' | 'sawtooth';

export interface AnalogParams { shape: Shape; f0: number; top: number; r: number; c: number; vcc: number }
export interface TraceLike { f_cpu: number; edges: [number, number][]; writes: [number, number][]; isr?: { max: number } }

export function roundHalfEven(x: number): number {
  const f = Math.floor(x), d = x - f;
  if (d > 0.5) return f + 1;
  if (d < 0.5) return f;
  return f % 2 === 0 ? f : f + 1;
}

export function median(a: ArrayLike<number>): number {
  const s = Array.from(a).sort((x, y) => x - y);
  const n = s.length;
  if (n === 0) return NaN;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
}

const mean = (a: ArrayLike<number>) => { let s = 0; for (let i = 0; i < a.length; i++) s += a[i]; return s / a.length; };
const diff = (a: number[]) => a.slice(1).map((v, i) => v - a[i]);

/** Least squares via normal equations + Gaussian elimination with partial pivoting (columns ≤ 4). */
export function lstsq(cols: Float64Array[], y: ArrayLike<number>): number[] {
  const m = cols.length, n = y.length;
  const A = Array.from({ length: m }, () => new Array(m + 1).fill(0));
  for (let i = 0; i < m; i++) {
    for (let j = i; j < m; j++) { let s = 0; for (let k = 0; k < n; k++) s += cols[i][k] * cols[j][k]; A[i][j] = s; A[j][i] = s; }
    let s = 0; for (let k = 0; k < n; k++) s += cols[i][k] * y[k]; A[i][m] = s;
  }
  for (let c = 0; c < m; c++) {
    let p = c;
    for (let r = c + 1; r < m; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
    [A[c], A[p]] = [A[p], A[c]];
    for (let r = c + 1; r < m; r++) { const f = A[r][c] / A[c][c]; for (let k = c; k <= m; k++) A[r][k] -= f * A[c][k]; }
  }
  const x = new Array(m).fill(0);
  for (let r = m - 1; r >= 0; r--) { let s = A[r][m]; for (let k = r + 1; k < m; k++) s -= A[r][k] * x[k]; x[r] = s / A[r][r]; }
  return x;
}

function ideal(shape: Shape, ph: number): number {
  const p = pyMod(ph, 1.0);
  if (shape === 'sine') return Math.sin(2 * Math.PI * p);
  if (shape === 'square') return p < 0.5 ? 1.0 : -1.0;
  if (shape === 'triangle') return p < 0.5 ? 4 * p - 1 : 3 - 4 * p;
  return 2 * p - 1;
}

export const rising = (e: [number, number][]) => e.filter(x => x[1] === 1).map(x => x[0]);
export const falling = (e: [number, number][]) => e.filter(x => x[1] === 0).map(x => x[0]);

function firstAfter(sorted: number[], x: number): number | undefined {
  let lo = 0, hi = sorted.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid] > x) hi = mid; else lo = mid + 1; }
  return sorted[lo];
}

export const EDGE_LAG_CYCLES = 4;   // avr8js renders edges at instruction granularity: up to one AVR instruction late

export function digitalMetrics(tr: TraceLike, f0: number, duty: number): Metrics {
  const F = tr.f_cpu;
  const r = rising(tr.edges).filter(x => x > 0.002 * F);          // skip 2 ms setup
  const f = falling(tr.edges);
  const per = diff(r);
  const hi: number[] = [];
  for (const x of r.slice(0, -1)) { const n = firstAfter(f, x); if (n !== undefined) hi.push(n - x); }
  const L = Math.min(hi.length, per.length);
  const out: Metrics = {};
  out.frequency_hz = F / median(per);
  out.duty_pct = 100 * median(hi.slice(0, L).map((h, i) => h / per[i]));
  out.freq_err_pct = 100 * Math.abs(out.frequency_hz - f0) / f0;
  out.duty_err_abs_pct = Math.abs(out.duty_pct - duty);
  return out;
}

export interface AnalogResult { metrics: Metrics; error?: 'TRACE_TOO_SHORT'; t?: Float64Array; v?: Float64Array; ref?: Float64Array; refLag?: number }

export function analogMetrics(tr: TraceLike, a: AnalogParams): AnalogResult {
  const F = tr.f_cpu;
  const out: Metrics = {};
  if (tr.writes.length < 2) return { metrics: out, error: 'TRACE_TOO_SHORT' };
  const P = a.top + 1;
  const ev = segmentsFromWrites(tr.writes, a.top);
  const segT = ev.map(e => e[0] / F), segV = ev.map(e => e[1] * a.vcc);
  const tau = a.r * a.c;
  const spp = roundHalfEven(1e6 / a.f0), fs = a.f0 * spp;
  const K = Math.min(40, Math.max(4, Math.floor(0.4 * a.f0)));
  const t0 = segT[0] + 0.010;
  const N = K * spp;
  const ts = new Float64Array(N);
  for (let i = 0; i < N; i++) ts[i] = t0 + i / fs;
  const v = rcSample(segT, segV, ts, tau);
  if (v === null) return { metrics: out, error: 'TRACE_TOO_SHORT' };
  const vm = mean(v);
  const x = new Float64Array(N), t = new Float64Array(N);
  for (let i = 0; i < N; i++) { x[i] = v[i] - vm; t[i] = ts[i] - ts[0]; }

  // rising mean-crossings with hysteresis; period = least-squares slope of crossing time vs index
  let s2 = 0; for (let i = 0; i < N; i++) s2 += x[i] * x[i];
  const h = 0.25 * Math.sqrt(s2 / N);
  let armed = false; const cross: number[] = [];
  for (let i = 1; i < N; i++) {
    if (x[i] < -h) armed = true;
    else if (armed && x[i - 1] < 0 && 0 <= x[i]) { cross.push(t[i - 1] + (-x[i - 1]) / (x[i] - x[i - 1]) / fs); armed = false; }
  }
  const ci = mean(cross.map((_, i) => i)), cc = mean(cross);
  let num = 0, den = 0;
  cross.forEach((c, i) => { num += (i - ci) * (c - cc); den += (i - ci) ** 2; });
  const fzc = 1 / (num / den);
  out.freq_zero_cross_hz = fzc;

  // NCC vs the ideal shape through the same RC (10 settling periods), best circular lag over one period
  const nref = (10 + K) * spp;
  const al = 1 - Math.exp(-1 / (fs * tau));
  const y = new Float64Array(nref);
  let yy = 0;
  for (let i = 0; i < nref; i++) { yy += (ideal(a.shape, i / spp) - yy) * al; y[i] = yy; }
  const ref = y.slice(10 * spp);
  const rm = mean(ref);
  for (let i = 0; i < ref.length; i++) ref[i] -= rm;
  let nx = 0, nr = 0;
  for (let i = 0; i < N; i++) { nx += x[i] * x[i]; nr += ref[i] * ref[i]; }
  // dot(x, roll(ref, s)) = Σ_j X[j]·R[(j−s) mod spp], where X folds x by period and R = one period of ref.
  // Exact because ref is periodic in spp to machine precision after 10 settling periods (and N = K·spp).
  const X = new Float64Array(spp);
  for (let i = 0; i < N; i++) X[i % spp] += x[i];
  const corr = circularCorr(X, ref.subarray(0, spp));
  let best = -Infinity, bestS = 0;
  for (let s0 = 0; s0 < spp; s0++) if (corr[s0] > best) { best = corr[s0]; bestS = s0; }
  out.ncc = best / (Math.sqrt(nx) * Math.sqrt(nr));

  if (a.shape === 'sine') {
    let f = fzc; let A = 0, B = 0, C = 0;
    const w = new Float64Array(N); for (let i = 0; i < N; i++) w[i] = 2 * Math.PI * t[i];
    for (let it = 0; it < 20; it++) {
      const sn = new Float64Array(N), cs = new Float64Array(N), one = new Float64Array(N).fill(1);
      for (let i = 0; i < N; i++) { sn[i] = Math.sin(w[i] * f); cs[i] = Math.cos(w[i] * f); }
      [A, B, C] = lstsq([sn, cs, one], v);
      const jf = new Float64Array(N), r = new Float64Array(N);
      for (let i = 0; i < N; i++) { jf[i] = w[i] * (A * cs[i] - B * sn[i]); r[i] = v[i] - (A * sn[i] + B * cs[i] + C); }
      const d = lstsq([sn, cs, one, jf], r);
      A += d[0]; B += d[1]; C += d[2]; f += d[3];
      if (Math.abs(d[3]) < 1e-9) break;
    }
    let se = 0;
    for (let i = 0; i < N; i++) { const fit = A * Math.sin(w[i] * f) + B * Math.cos(w[i] * f) + C; se += (v[i] - fit) ** 2; }
    const amp = Math.hypot(A, B);
    out.frequency_hz = f;
    out.amp_peak_v = amp;
    out.thdn_pct = 100 * Math.sqrt(se / N) / (amp / Math.SQRT2);
    const H: number[] = [];
    for (let m = 1; m <= 10; m++) {
      let re = 0, im = 0;
      for (let n = 0; n < N; n++) { const ang = -2 * Math.PI * K * m * n / N; re += x[n] * Math.cos(ang); im += x[n] * Math.sin(ang); }
      H.push(Math.hypot(re, im));
    }
    out.thd_pct_h2_h10 = 100 * Math.sqrt(H.slice(1).reduce((s, q) => s + q * q, 0)) / H[0];
    const gain = 1 / Math.sqrt(1 + (a.f0 * 2 * Math.PI * tau) ** 2);
    out.expected_amp_peak_v = a.vcc / 2 * (a.top / P) * gain;
  } else {
    out.frequency_hz = fzc;
  }
  out.freq_err_pct = 100 * Math.abs((out.frequency_hz as number) - a.f0) / a.f0;

  // carrier and edge/write agreement
  const r = rising(tr.edges);
  out.carrier_hz = F / median(diff(r));
  const fe = falling(tr.edges);
  const W = tr.writes;
  const wb = new Map<number, number>();
  for (const [c, val] of W) wb.set(c - pyMod(c - W[0][0], P) + P, val);
  const keys = Array.from(wb.keys());                       // ascending: writes are in time order
  const errs: number[] = [];
  for (const x0 of r.slice(200, 1200)) {
    let lo = 0, hi = keys.length - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (keys[mid] < x0) lo = mid + 1; else hi = mid; }
    let boundary = keys[lo];
    if (lo > 0 && Math.abs(keys[lo - 1] - x0) <= Math.abs(boundary - x0)) boundary = keys[lo - 1];
    const ocr = wb.get(boundary)!;
    // avr8js updates the pin once per instruction: a high or low pulse <= 4 cycles (one AVR instruction) can be lost
    // (measured 24 Nov 2026). Skip those periods and OCR = TOP, exactly as reference/verify.py does.
    if (ocr + 1 <= 4 || P - (ocr + 1) <= 4 || ocr === a.top || Math.abs(boundary - x0) > 8) continue;
    const nxt = firstAfter(fe, x0);
    if (nxt !== undefined) errs.push(Math.abs((nxt - x0) - (ocr + 1)));
  }
  out.edge_write_agreement_max_cycles = errs.length ? Math.max(...errs) : NaN;
  out.periods_K = K;
  out.isr_cycles_max = tr.isr ? tr.isr.max : null;
  return { metrics: out, t, v, ref, refLag: bestS };
}

/** c[s] = Σ_j X[j]·R[(j − s) mod n]. Direct O(n²) for short periods, FFT O(n log n) otherwise. */
export function circularCorr(X: Float64Array, R: Float64Array): Float64Array {
  const n = X.length, c = new Float64Array(n);
  if (n <= 4096) {
    for (let s = 0; s < n; s++) { let d = 0; for (let j = 0; j < n; j++) { const k = j - s; d += X[j] * R[k < 0 ? k + n : k]; } c[s] = d; }
    return c;
  }
  // c[s] = Σ_j X[j]·RR[j − s + n] with RR = R‖R; linear cross-correlation via zero-padded FFT (no wrap: M ≥ 3n)
  let M = 1; while (M < 3 * n) M <<= 1;
  const ar = new Float64Array(M), ai = new Float64Array(M), br = new Float64Array(M), bi = new Float64Array(M);
  ar.set(X); br.set(R); br.set(R, n);
  fft(ar, ai, false); fft(br, bi, false);
  for (let k = 0; k < M; k++) {                 // conj(A)·B
    const re = ar[k] * br[k] + ai[k] * bi[k], im = ar[k] * bi[k] - ai[k] * br[k];
    ar[k] = re; ai[k] = im;
  }
  fft(ar, ai, true);
  for (let s = 0; s < n; s++) c[s] = ar[n - s] / M;   // t = n − s
  return c;
}

/** In-place iterative radix-2 FFT (length a power of two). inverse → unscaled inverse transform. */
export function fft(re: Float64Array, im: Float64Array, inverse: boolean): void {
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = (2 * Math.PI / len) * (inverse ? 1 : -1), wr = Math.cos(ang), wi = Math.sin(ang);
    for (let i = 0; i < n; i += len) {
      let cr = 1, ci = 0;
      for (let k = 0; k < len / 2; k++) {
        const a = i + k, b = a + len / 2;
        const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
        re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
        const ncr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = ncr;
      }
    }
  }
}
