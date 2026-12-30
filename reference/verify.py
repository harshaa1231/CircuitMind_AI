"""Reference verifier (oracle). The TypeScript port in packages/simverify must match these numbers within 1e-3.

Usage:
  python3 -I verify.py <trace.json> --domain analog --shape sine --f0 1000 [--top 255 --r 1000 --c 1e-7 --vcc 5]
  python3 -I verify.py <trace.json> --domain digital --f0 1000 --duty 50
  add --from-edges to rebuild the analog signal from pin edges instead of the OCR write log (diagnostic only).

Methods (keep in sync with SIMVERIFY_SPEC.md):
  * Analog samples come from the OCR write log: each write sets the NEXT period high for OCR+1 cycles
    (OCR = TOP -> constant high). Exact first-order RC per constant segment: v <- vin + (v - vin)*exp(-dt/tau).
  * Coherent sampling: fs = f0 * round(1e6 / f0) so every period has an integer number of samples;
    window = K whole periods after a 10 ms settle, K = min(40, max(4, floor(0.4 * f0))).
  * Frequency: rising mean-crossings with hysteresis + linear interpolation; period = LS slope of crossing
    time vs index (median is biased by DDS's 2-cycle pattern); for sines, refined by a
    4-parameter sine fit (Gauss-Newton, IEEE 1241 style).
  * THD (sine): rectangular-window DFT evaluated exactly at harmonic bins K*m, m = 1..10.
  * THD+N (sine): RMS residual of the 4-parameter fit / RMS of the fitted sine.
  * NCC: against the ideal shape passed through the same RC model, best circular lag over one period.
"""
import argparse, json, math
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("trace"); ap.add_argument("--domain", default="analog", choices=["analog", "digital"])
ap.add_argument("--shape", default="sine", choices=["sine", "square", "triangle", "sawtooth"])
ap.add_argument("--f0", type=float, default=1000.0); ap.add_argument("--duty", type=float, default=50.0)
ap.add_argument("--top", type=int, default=255); ap.add_argument("--r", type=float, default=1e3)
ap.add_argument("--c", type=float, default=100e-9); ap.add_argument("--vcc", type=float, default=5.0)
ap.add_argument("--from-edges", action="store_true")
a = ap.parse_args()
tr = json.load(open(a.trace))
F = tr["f_cpu"]
E = np.array(tr["edges"], dtype=float).reshape(-1, 2)
out = {}

def rising(e):
    return e[e[:, 1] == 1, 0]

if a.domain == "digital":
    r = rising(E); r = r[r > 0.002 * F]                    # skip 2 ms setup
    f = E[E[:, 1] == 0, 0]
    per = np.diff(r)
    hi = np.array([f[f > x][0] - x for x in r[:-1] if np.any(f > x)])
    out["frequency_hz"] = F / np.median(per)
    out["duty_pct"] = 100 * np.median(hi[: len(per)] / per[: len(hi)])
    out["freq_err_pct"] = 100 * abs(out["frequency_hz"] - a.f0) / a.f0
    out["duty_err_abs_pct"] = abs(out["duty_pct"] - a.duty)
    print(json.dumps({k: round(float(v), 5) for k, v in out.items()}, indent=1)); raise SystemExit

# ---------- analog ----------
P = a.top + 1
W = np.array(tr["writes"], dtype=float).reshape(-1, 2)
if a.from_edges:
    seg_t, seg_v = E[:, 0], E[:, 1] * a.vcc
else:
    ev = []
    for i in range(len(W) - 1):
        start = W[i, 0] - (W[i, 0] - W[0, 0]) % P + P      # next period boundary after the write
        hi = min(int(W[i, 1]) + 1, P)
        ev += [[start, 1], [start + hi, 0]]
    ev = np.array(ev); seg_t, seg_v = ev[:, 0], ev[:, 1] * a.vcc
seg_t = seg_t / F
tau = a.r * a.c
spp = round(1e6 / a.f0); fs = a.f0 * spp                   # integer samples per period
K = min(40, max(4, math.floor(0.4 * a.f0)))
t0 = seg_t[0] + 0.010
ts = t0 + np.arange(K * spp) / fs
# integrate exactly from the first segment up to each sample
v = np.empty_like(ts); vc = 0.0; k = 0; j = 0
# advance through segments before t0 and between samples
for i in range(len(seg_t) - 1):
    s0, s1, vin = seg_t[i], seg_t[i + 1], seg_v[i]
    while k < len(ts) and ts[k] < s1:
        v[k] = vin + (vc - vin) * math.exp(-(ts[k] - s0) / tau); k += 1
    vc = vin + (vc - vin) * math.exp(-(s1 - s0) / tau)
    if k >= len(ts): break
if k < len(ts): raise SystemExit(f"TRACE_TOO_SHORT: needed {len(ts)} samples, got {k}")
x = v - v.mean(); t = ts - ts[0]

# frequency from rising mean-crossings WITH HYSTERESIS: arm below -h, fire at the first sample >= 0.
# Without hysteresis, PWM ripple makes several crossings per period (measured 0.4% error).
h = 0.25 * np.std(x); armed = False; cross = []
for i in range(1, len(x)):
    if x[i] < -h: armed = True
    elif armed and x[i - 1] < 0 <= x[i]:
        cross.append(t[i - 1] + (-x[i - 1]) / (x[i] - x[i - 1]) / fs); armed = False
cross = np.array(cross)
# period = least-squares slope of crossing time vs crossing index. NOT the median of differences:
# DDS at a non-integer samples-per-cycle (62.5 at 1 kHz) alternates periods (996.24 / 1003.76 us).
f_zc = 1 / np.polyfit(np.arange(len(cross)), cross, 1)[0]
out["freq_zero_cross_hz"] = f_zc

def ideal(shape, ph):  # ph in cycles
    p = ph % 1.0
    if shape == "sine": return np.sin(2 * np.pi * p)
    if shape == "square": return np.where(p < 0.5, 1.0, -1.0)
    if shape == "triangle": return np.where(p < 0.5, 4 * p - 1, 3 - 4 * p)
    return 2 * p - 1  # sawtooth

# RC-filtered reference: run the same RC over the ideal shape (sampled at fs) for 10 periods to settle
ph = np.arange((10 + K) * spp) / spp
ref_in = ideal(a.shape, ph); y = np.empty_like(ref_in); yy = 0.0; al = 1 - math.exp(-1 / (fs * tau))
for i in range(len(ref_in)): yy += (ref_in[i] - yy) * al; y[i] = yy
ref = y[10 * spp:]; ref = ref - ref.mean()
best = max(float(np.dot(x, np.roll(ref, s))) for s in range(spp)) / (np.linalg.norm(x) * np.linalg.norm(ref))
out["ncc"] = best

if a.shape == "sine":
    # 4-parameter sine fit, Gauss-Newton from the zero-crossing estimate
    f = f_zc; w = 2 * np.pi * t
    for _ in range(20):
        M = np.column_stack([np.sin(w * f), np.cos(w * f), np.ones_like(t)])
        A, B, C = np.linalg.lstsq(M, v, rcond=None)[0]
        J = np.column_stack([M, w * (A * np.cos(w * f) - B * np.sin(w * f))])
        r = v - (A * np.sin(w * f) + B * np.cos(w * f) + C)
        d = np.linalg.lstsq(J, r, rcond=None)[0]
        A, B, C, f = A + d[0], B + d[1], C + d[2], f + d[3]
        if abs(d[3]) < 1e-9: break
    fit = A * np.sin(w * f) + B * np.cos(w * f) + C
    amp = math.hypot(A, B)
    out["frequency_hz"] = f
    out["amp_peak_v"] = amp
    out["thdn_pct"] = 100 * np.sqrt(np.mean((v - fit) ** 2)) / (amp / math.sqrt(2))
    n = len(x); nn = np.arange(n)
    H = [abs(np.dot(x, np.exp(-2j * np.pi * K * m * nn / n))) for m in range(1, 11)]
    out["thd_pct_h2_h10"] = 100 * math.sqrt(sum(h * h for h in H[1:])) / H[0]
    gain = 1 / math.sqrt(1 + (a.f0 * 2 * math.pi * tau) ** 2)
    out["expected_amp_peak_v"] = a.vcc / 2 * (a.top / P) * gain
else:
    out["frequency_hz"] = f_zc
out["freq_err_pct"] = 100 * abs(out["frequency_hz"] - a.f0) / a.f0

# carrier and edge/write agreement
r = rising(E); out["carrier_hz"] = F / np.median(np.diff(r))
fe = E[E[:, 1] == 0, 0]; errs = []
wb = {int(W[i, 0] - (W[i, 0] - W[0, 0]) % P + P): int(W[i, 1]) for i in range(len(W))}
for x0 in r[200:1200]:
    boundary = min(wb.keys(), key=lambda q: abs(q - x0))
    ocr = wb[boundary]
    # avr8js 0.21.1 updates the pin once per INSTRUCTION, so a high or low pulse no longer than one AVR instruction
    # (<= 4 cycles at prescaler 1) can be lost (measured 24 Nov 2026: OCR 0-3 on Timer1, 0-1 on Timer2). Skip those
    # periods and OCR = TOP (constant high). The analog verdict never uses edges (it rebuilds from the write log).
    if ocr + 1 <= 4 or P - (ocr + 1) <= 4 or ocr == a.top or abs(boundary - x0) > 8: continue
    nxt = fe[fe > x0]
    if len(nxt): errs.append(abs((nxt[0] - x0) - (ocr + 1)))
out["edge_write_agreement_max_cycles"] = max(errs) if errs else float("nan")
out["periods_K"] = K; out["isr_cycles_max"] = tr["isr"]["max"] if "isr" in tr else tr.get("isrMax")
print(json.dumps({k: (round(float(v), 5) if v is not None else None) for k, v in out.items()}, indent=1))
