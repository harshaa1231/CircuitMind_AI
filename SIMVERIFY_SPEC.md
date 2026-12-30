# SIMVERIFY_SPEC.md — simulator runner and verifier (`packages/simverify`)

One TypeScript package, used in two places:
- the browser Web Worker (the hosted app), and
- Node (the CLI, eval, tests).

The Python file `reference/verify.py` is the **oracle**. The TS verifier must reproduce its numbers (§5). If they disagree, the TS port is wrong until proven otherwise.

Everything here was run in the spike. The numbers in §6 are measured, not estimated.

## 1. Package layout
```
packages/simverify/
  src/hex.ts        # Intel HEX → Uint16Array program memory. Validates every record: checksum, record type ∈ {00, 01}, address+len ≤ 32768; anything else → reject (SECURITY.md §4.5)
  src/targets.ts    # OC function → {port, bit, ocrAddr, ovfVectorWord}  (same table as BACKEND_SPEC §5.2)
  src/sim.ts        # runSim(hex, target, ms) → Trace   (CONTRACTS.md §9)
  src/rc.ts         # exact first-order RC over piecewise-constant segments
  src/rebuild.ts    # OCR write log → PWM segments (datasheet rule)
  src/metrics.ts    # frequency, NCC, THD, THD+N, amplitude, carrier, digital freq/duty, agreement
  src/verify.ts     # verify(trace, plan, spec) → Report (CONTRACTS.md §10)
  src/worker.ts     # Web Worker entry: {hex, plan, spec} → progress events → {trace summary, report}
  src/cli.ts        # node dist/cli.js --hex f.hex --plan plan.json --spec spec.json --out report.json [--trace trace.json]
  test/             # vitest: oracle agreement, golden reports, failure cases
```

## 2. Simulator (`sim.ts`), avr8js 0.21.1

**Setup:**
- `new CPU(progMem)` with 32 KB program memory.
- `new AVRTimer(cpu, timer0Config)`, plus the same for timer1Config and timer2Config. Timer0 must exist, because the Arduino core's `millis()` ISR runs in every sketch.
- `new AVRIOPort(cpu, portBConfig)`, plus portCConfig and portDConfig.

**Main loop:**
```ts
while (cpu.cycles < endCycles) {
  if (cpu.pc === target.ovfVectorWord && isrStart < 0) isrStart = cpu.cycles - 5;   // include hardware entry
  const op = cpu.progMem[cpu.pc];
  avrInstruction(cpu);
  cpu.tick();                                   // REQUIRED after every instruction (timers, interrupts)
  if (op === 0x9518 && isrStart >= 0) { record(cpu.cycles - isrStart); isrStart = -1; }   // RETI
}
```

**Captures:**
1. **Edges:** `port.addListener(() => { const s = port.pinState(bit); if (s !== last) { edges.push([cpu.cycles, s === PinState.High ? 1 : 0]); last = s; } })`.
2. **OCR write log, by wrapping the timer's own hook:**
   ```ts
   const orig = cpu.writeHooks[target.ocrAddr];
   if (!orig) throw new Error('timer hook missing');       // never replace: the timer owns this hook
   cpu.writeHooks[target.ocrAddr] = (v, old, addr, mask) => { writes.push([cpu.cycles, v]); return orig(v, old, addr, mask); };
   ```
3. **ISR cycles:** from the vector to RETI, as above. Only meaningful for DDS strategies.

**Duration:**
- `sim_ms = 10 + K * 1000 / f0 + 2`, where `K = min(40, max(4, floor(0.4 * f0)))`. The extra 2 ms is margin.
- For digital strategies: `sim_ms = 2 + 20 periods` (minimum 20 ms).
- Hard cap 5,000 ms (1 Hz analog = 10 + 4,000 + 2 ms). This is also the DoS bound for a malicious HEX in the visitor's Worker.

**Progress and speed:**
- Yield to the event loop every 2,000,000 cycles in the Worker and post `{progress}`.
- Measured speed: 0.8–1.0× real time in Node 22. A 1 kHz run (≈ 52 ms simulated) takes ≈ 60–75 ms.

**Known simulator behaviour [measured]** (ARCHITECTURE.md §4.9):
- OCR = 0 holds the pin high for a whole period.
- Edges lag by up to one instruction.
- High time is OCR ticks, not OCR+1.

Neither the rebuild nor the gates rely on those details.

## 3. Rebuilding the analog signal (`rebuild.ts`, `rc.ts`)

**Samples come from the OCR write log, never from edges.** From edges: THD+N 16.6% and NCC 0.986 on firmware whose true THD+N is 3.03% **[measured]**.

```
P = TOP + 1                                   // 256 for the 8-bit DDS modes
w0 = writes[0].cycle
for each write i (except the last):
  start = w_i - ((w_i - w0) mod P) + P        // the next period boundary after the write (OCR double-buffered)
  high  = min(value_i + 1, P)                 // datasheet: high for OCR+1 ticks; OCR = TOP → constant high
  segments += [start, 1], [start + high, 0]
level = bit * VCC                             // VCC from the board's power net; default 5.0 V (state it in the contract)
```

RC, exact per constant segment (τ = R·C from the plan, which came from the netlist):
```
v(t) = vin + (v0 - vin) * exp(-(t - t_seg) / τ)
```

**Sampling (coherent):**
- `spp = round(1e6 / f0)` samples per period; `fs = f0 * spp`.
- Window starts at `t_first_segment + 10 ms` and runs for `K * spp` samples (K as in §2).
- If the segments end before the window does → `TRACE_INVALID` ("trace too short"). Never pass.

## 4. Metrics (`metrics.ts`): port `reference/verify.py` line for line

Let `x = v - mean(v)`, `t = sample time from window start`.

| Metric | Algorithm (exact) | Used for |
|---|---|---|
| `freq_zero_cross_hz` | Hysteresis `h = 0.25·std(x)`. Arm when `x[i] < -h`; when armed and `x[i-1] < 0 <= x[i]`, record a crossing at `t[i-1] + (-x[i-1])/(x[i]-x[i-1])/fs` and disarm. **Period = least-squares slope of crossing time vs index.** Not the median: DDS at 62.5 samples/cycle alternates 996.24/1003.76 µs, and the median of an odd count was 0.4% off **[measured]** | All analog shapes; initial value for the sine fit |
| `frequency_hz` (sine) | 4-parameter sine fit, Gauss-Newton: start from f_zc; each iteration solves LS for [A, B, C] at f, then the Jacobian step on [A, B, C, f]; stop when \|Δf\| < 1e-9 or after 20 iterations | Sine |
| `amp_peak_v` | `hypot(A, B)` from the fit | Sine. Expected `VCC/2 · (TOP/P) · gain(f)` = 2.1086 V at 1 kHz |
| `thdn_pct` | `100 · rms(v − fit) / (amp/√2)` | Sine, reported |
| `thd_pct_h2_h10` | Rectangular-window DFT of x evaluated **exactly** at bins `K·m`, m = 1..10 (coherent sampling, so no leakage): `100·sqrt(Σ_{m=2..10} |X_m|²) / |X_1|` | Sine, gate ≤ 5% |
| `ncc` | Reference = ideal shape (sine; square ±1 at duty 50%; triangle; sawtooth `2p−1`) at f0 sampled at fs, run through the same RC (`y += (in − y)(1 − e^{−1/(fs·τ)})`) for 10 + K periods; keep the last K periods; remove the mean. `max over s ∈ [0, spp) of dot(x, roll(ref, s)) / (‖x‖‖ref‖)` | All analog shapes, gate ≥ 0.98 |
| `carrier_hz` | `F / median(diff(rising edge cycles))` | DDS, gate 62,500 ± 0.1% |
| `edge_write_agreement_max_cycles` | For rising edges #200–#1199: map each to the nearest write-derived boundary (within 8 cycles); skip OCR ∈ {0, TOP}; `\|(next falling − rising) − (OCR + 1)\|`; take the max | DDS, gate ≤ 6. Catches a sim/model mismatch |
| `isr_cycles_max` | From the trace | DDS, gate < 200 |
| digital `frequency_hz` | Rising edges after 2 ms: `F / median(diff)` | hwpwm, gate ±0.5% |
| digital `duty_pct` | `100 · median(high_i / period_i)` | hwpwm, gate ±(100/(TOP+1) + 0.1)% (one timer tick + 0.1) |

**Failure states** (each produces `pass = false` with a repair class from BACKEND_SPEC.md §8):
- No edges on the planned pin → `PIN_NOT_DRIVEN`.
- Fewer than 2 writes in a DDS run → `TRACE_INVALID`.
- Carrier off → `CARRIER_WRONG`.
- Frequency off → `FREQ_WRONG`.
- NCC low → `SHAPE_WRONG`.
- THD high → `THD_HIGH`.
- ISR over budget → `ISR_OVER_BUDGET`.
- Duty off → `DUTY_WRONG`.

**Precedence** (report the first failing class; list every failing metric):
`PIN_NOT_DRIVEN` > `TRACE_INVALID` > `CARRIER_WRONG` > `FREQ_WRONG` / `DUTY_WRONG` > `SHAPE_WRONG` > `THD_HIGH` > `ISR_OVER_BUDGET`.

**No analog claim without R and C:** if the plan's `rc` values aren't known, skip every analog metric. The contract's domain becomes `digital` (edges only), and a limitation is added.

## 5. Oracle agreement (the test that keeps the TS port honest)

1. `make golden-traces`: compile each golden sketch → run `reference/run_sim.mjs` → `tests/golden/<name>.trace.json`.
2. `make oracle`: `python3 -I reference/verify.py <trace> …` → `tests/golden/<name>.oracle.json`.
3. Vitest: the TS `verify()` on the same trace must match every oracle metric within **1e-3 relative** (or 1e-6 absolute for values near 0).
4. Determinism: running the same HEX twice gives byte-identical traces.

## 6. Golden expectations [measured in the spike: avr8js 0.21.1, avr-gcc 7.3.0, RC 1 kΩ/100 nF, VCC 5 V]

| Sketch | Strategy / pin | Expected |
|---|---|---|
| `sine_d9` | dds Timer1, D9 | f 1000.0027 Hz (err 0.0003%); f_zc 1000.007; NCC 0.99954; THD 1.838%; THD+N 3.031%; amp 2.1062 V (expected 2.1086); carrier 62,500.0; ISR 115; agreement 3 |
| `sine_d3` | dds Timer2, D3 | Identical to sine_d9 |
| `triangle_d9` | dds Timer1 | NCC 0.99918; f err 0.0010% |
| `sawtooth_d9` | dds Timer1 | NCC 0.99816; f err 0.0012% |
| `square_dds_d9` | dds Timer1 (RC-filtered square) | NCC 0.9994; f err 0.0015% |
| `square_mode14_d9` | hwpwm Timer1 mode 14, N = 1, ICR1 = 15999, OCR1A = 7999 | 1000.0 Hz; duty 49.98–50.00% depending on the build (edge lag ≤ 4 cycles of 16,000), inside the gate |
| `square_mode7_d3` | hwpwm Timer2 mode 7, N = 64, OCR2A = 249, OCR2B = 124 | 1000.0 Hz, 49.60% (one tick short; inside the gate) |

**Negative goldens** (must FAIL with the right class):

| Sketch | Bug | Expected class |
|---|---|---|
| `bug_no_ddr` | DDR line removed | `PIN_NOT_DRIVEN` |
| `bug_or_tccr` | `TCCR1A/B \|= …` keeps init()'s prescaler bits (CS11\|CS10 → /64) | `CARRIER_WRONG`: carrier 976.5625 Hz (= 62,500/64), NCC 0.23 **[measured]** |
| `bug_tuning_x2` | Tuning word doubled | `FREQ_WRONG` (2 kHz) |
| `bug_unclamped_lut` | LUT 0..255 | Still passes; documents why clamping is precautionary, not required, for the write-log rebuild |

## 7. Worker protocol (browser)
```
main → worker: { type: "run", hex, plan, spec }
worker → main: { type: "progress", pct }
worker → main: { type: "done", report, trace_summary: { edges: n, writes: n, isr }, series }
worker → main: { type: "error", code, message }
```
- `series` is downsampled to ≤ 4,000 points (t, analog_v, reference_v scaled to the same mean and amplitude, plus the digital level) for plotting.
- The full trace stays in the Worker unless the user clicks "download trace".

---

## Verified / changed during the build (24 Nov 2026)
- **NCC lag search:** a direct port is O(N·spp): 10¹⁰ multiply-adds at 37 Hz, ~4·10¹² at 1 Hz (infeasible in a browser, and in the Python oracle). The TS port folds x by period and correlates one period: `dot(x, roll(ref, s)) = Σ_j X[j]·R[(j−s) mod spp]`. This is exact because `ref` is periodic in spp to machine precision after its 10 settling periods (transient ≤ e⁻⁵⁰) and N = K·spp. Direct for spp ≤ 4096, zero-padded FFT otherwise. The vitest suite went from 206 s to ~1 s, with oracle agreement unchanged.
- **Agreement tolerance:** 1e-3 relative, or 1e-5 absolute. `verify.py` prints values rounded to 5 decimals, so 1e-5 is the finest absolute agreement its output can show (the spec's 1e-6 is below that resolution).
- **Synthetic traces** (`scripts/synth_traces.py`, labelled synthetic) test the TS-vs-oracle agreement on 12 cases (4 shapes, 37 Hz–2 kHz, a doubled tuning word, 3 digital PWMs) before the compiler exists. The golden traces from compiled firmware remain the real test.
- `rebuild.ts` and `rc.ts` are one file (`rc.ts`).
- **[verified]** avr8js 0.21.1: timer1Config.OCRA 0x88, OCRB 0x8a; timer2Config.OCRA 0xb3, OCRB 0xb4; ovfInterrupt 0x1a / 0x12; the timer installs the write hooks on those addresses (it owns them).
