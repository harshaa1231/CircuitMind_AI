# EVAL.md — how CircuitMind is evaluated, and what has actually been measured

Every number here comes from a run log (`runs/logs/`, `runs/runlog/*.jsonl`) or a test. Anything not yet run says
**not run**. n is stated for every number. Results are reported per model, never averaged across models.

## Headline metrics (filled as steps run)

| Metric | Definition | Value | n |
|---|---|---|---|
| False-pass rate | verifier said Verified but the waveform or pin is wrong (any > 0 is a P0) | **0** of 19 zero-call cases; 3 of 3 planted-bug firmwares rejected by the verifier (28 Nov 2026; 0 model calls) | 19, 3 |
| Refusal correctness | a request the board can't do ends refused or asked, with a reason | 19 of 19 zero-call cases and 5 of 5 coverage requests ended as designed (28 Nov 2026) | 19, 5 |
| Verified rate | requests the board can do that end Verified | 23 of 23 coverage requests (3 analog shapes x 5 frequencies, square 50 Hz-2 kHz, duty 10-75 %); 14 of 14 demo requests gave their designed outcome in a browser (28 Nov 2026) | 23, 14 |
| Calls and latency per run | model calls (live vs cached) and wall time | offline replay (saved reading, fresh simulation in the browser): median 0.2 s, slowest 0.6 s. Live runs: see runs/runlog on the results volume; not summarised here | 14 |

## Claims checked and corrected

- **"Any raw schematic" is NOT yet shown.** The 25 Nov public run used board A's own PDF with bytes appended: it
  proves the **live path** (upload → VLM read → plan → code → compile → simulate on the public site, no key), not
  that arbitrary schematics work. The file was single-page and already known to the system's design; and its
  datasheet was a **library hit** (matched by sha256), not datasheet upload mode. Done only when steps 2 and 5 pass.

## Live examples of refusal working

### R1 missed on a live read (25 Nov 2026, public site, board A bytes-altered, "1 kHz sawtooth on WAVE_OUT")
- **What happened:** Gemini was overloaded (503) and over quota (429) on several models, so passes fell back to
  gemini-4-hydrogen and gemma-4-26b (models recorded in netlist.stats.models: gemini-3.6-flash, gemini-4-hydrogen,
  gemma-4-26b-a4b-it). That read **missed R1's connection between PWM_OUT and WAVE_OUT**, so WAVE_OUT looked undriven.
- **What the system did:** refused with the reason, did not guess or reroute: "WAVE_OUT is on the schematic, but no
  timer output-compare pin drives it (directly or through an RC filter)… Outputs this board can drive: PWM_OUT
  (D9), MOSI (D11)." Same upload, "1 kHz sawtooth on D9": asked its one question (no filter on D9 in this read),
  option b → verified 999.99 Hz, NCC 0.9982.
- **Same miss earlier:** board D's committed parse (gemini-4-hydrogen + gemma-4-26b) also dropped R1 from PWM_OUT;
  before the 25 Nov planner fix the request was silently rerouted to MOSI. Now refused (regression test
  `test_a_named_net_no_timer_pin_drives_is_rejected_never_rerouted`).
- **Open question (step 6):** how much of the R1 miss is the fallback models: re-read boards A and B with
  gemini-3.6-flash alone vs the fallbacks, per model.

## Step 4: zero-call evaluation (25 Nov 2026; 0 model calls; `eval/zero_call.py`, results `eval/results/zero_call.json`)

**Method.** Board A's KiCad ground-truth netlist is mutated in code; each case runs the real pipeline with the model
removed (any call raises): rules spec reader → planner → readiness gate → the labelled deterministic template →
avr-gcc 7.3.0 → simverify. Expected outcomes were written in the script before running. Two expectations were wrong
on the first run and are corrected in the script with a comment: the 15.9 kHz filter (expected Verified, measured
`Failed FREQ_WRONG`: the carrier passes such a weak filter, so the planner now refuses it with the physics), and
"sine on D9" with labels removed (refused with a pointer to the filtered node, exactly as on the labelled board).

| Case | Request | Expected (written first) | Actual | Plan fields changed vs baseline | Measured / reason |
|---|---|---|---|---|---|
| baseline: board A, output D9 | `1 kHz sine on WAVE_OUT` | Verified on D9 / OC1A / TIMER1 | **Verified** | none | f 1000.0027 Hz, NCC 0.9995 |
| output moved to D10 (OC1B) | `1 kHz sine on WAVE_OUT` | Verified on D10 / OC1B / TIMER1; only pin/OC/register change | **Verified** | function, ocr, pin | f 1000.0027 Hz, NCC 0.9995 |
| output moved to D11 (OC2A) | `1 kHz sine on WAVE_OUT` | Verified on D11 / OC2A / TIMER2; only pin/timer/register change | **Verified** | function, ocr, pin, timer | f 1000.0027 Hz, NCC 0.9995 |
| output moved to D3 (OC2B) | `1 kHz sine on WAVE_OUT` | Verified on D3 / OC2B / TIMER2; only pin/timer/register change | **Verified** | function, ocr, pin, timer | f 1000.0027 Hz, NCC 0.9995 |
| output moved to D5 (Timer0) | `1 kHz sine on WAVE_OUT` | refused: Timer0 is reserved by the Arduino core | **rejected** | n/a | D5 (PD5 / OC0B): Timer0 drives millis()/delay() in the Arduino core. |
| output moved to D2 (no PWM) | `1 kHz sine on WAVE_OUT` | refused: no timer output-compare pin drives WAVE_OUT | **rejected** | n/a | WAVE_OUT is driven by D2 (PD2), which has no timer output-compare function. PWM-capable pins on this MCU: D3,  |
| crystal 8 MHz | `1 kHz sine on WAVE_OUT` | blocked: this version plans for 16 MHz only (never a wrong-clock firmware) | **blocked** | none | clock is 8 MHz on the schematic; this version plans for 16 MHz |
| crystal 20 MHz | `1 kHz sine on WAVE_OUT` | blocked: 16 MHz only | **blocked** | none | clock is 20 MHz on the schematic; this version plans for 16 MHz |
| RC fc far below 1 kHz (R1 = 10k, fc 159 Hz) | `1 kHz sine on WAVE_OUT` | Verified, attenuated (gain ~0.16); the plan states fc and gain | **Verified** | rc_fc | f 1000.0012 Hz, NCC 0.9998 |
| RC fc far above 1 kHz (R1 = 100R, fc 15.9 kHz) | `1 kHz sine on WAVE_OUT` | refused: the filter can't smooth the 62.5 kHz carrier | **rejected** | n/a | The RC filter on WAVE_OUT has its cutoff at 15915.5 Hz, too close to the 62.5 kHz PWM carrier to smooth it int |
| RC fc 3.39 kHz (R1 = 470R) | `1 kHz sine on WAVE_OUT` | Verified (fc below a tenth of the carrier) | **Verified** | rc_fc | f 1000.0043 Hz, NCC 0.9987 |
| button moved (BTN_MODE pin 23 → 24) | `1 kHz sine on WAVE_OUT` | Verified; firmware identical to baseline (button not used) | **Verified** | none | f 1000.0027 Hz, NCC 0.9995 |
| labels removed, request names WAVE_OUT | `1 kHz sine on WAVE_OUT` | asks or refuses: no net called WAVE_OUT (never guesses) | **needs_confirmation** | n/a | Which output should carry the waveform? |
| labels removed, request names D9 | `1 kHz sine on D9` | refused with a pointer to the filtered node N$12 | **rejected** | n/a | A digital pin can only output PWM. Choose N$12 (the RC-filtered node) or add a filter. Filtered outputs: N$12. |
| labels removed, request names N$12 | `1 kHz sine on N$12` | Verified on D9 | **Verified** | none | f 1000.0027 Hz, NCC 0.9995 |
| extra unrelated parts (LED, resistor, capacitor) | `1 kHz sine on WAVE_OUT` | Verified; firmware identical to baseline | **Verified** | none | f 1000.0027 Hz, NCC 0.9995 |
| impossible request: 10 kHz sine | `10 kHz sine on WAVE_OUT` | refused: above the 2 kHz analog range | **rejected** | n/a | 10000 Hz is outside the 1 Hz-2 kHz analog range of this board: 62.5 kHz update rate. |
| 3-sheet hierarchical board A (`demo_a3`, KiCad's own netlist; Step 2g) | `1 kHz sine on WAVE_OUT` | Verified; plan identical to baseline | **Verified** | none | f 1000.0027 Hz, NCC 0.9995 |

**Metamorphic checks:** moving the output changes exactly the pin, OC function and register (plus the timer when it
moves to Timer2); the button move and the extra parts change nothing; a crystal other than 16 MHz is blocked (this
version plans 16 MHz only, never a wrong-clock firmware); a filter whose cutoff is above a tenth of the 62.5 kHz
carrier is refused; the same circuit drawn as three hierarchical sheets plans identically. **0 false passes in 18 cases.**

### Page router, zero-call part (Step 2; `services/api/tests/test_router.py`, 13 tests, fake provider)

The model only sorts pages; selection is code. Checked without a model: board A3's three sheets are selected and the
cover page is skipped with its reason; moving the RC to another sheet selects the same set; the same sheets buried
among 56 datasheet pages and an unrelated shift-register sheet are still the only ones read; a document with two
ATmega328P boards gives exactly one question listing both chips with their page numbers, and the answer selects only
that board (a shared `+5V` doesn't pull in the other board); one chip split across two sheets is not a second
candidate; the 6-page cap keeps power and clock sheets first and names every page it left out; no MCU, an STM32 and
an ATmega328PB stop before any deep read. Triage sends 8 pages per call (20 pages → 3 calls) and caches each page by
its bytes: a re-upload with one new page sends only that page; renumbered pages send nothing. **Model-call checks
(the real A3 PDF, a 60-page document, a 2-MCU document) run after the quota reset: not run yet.**

### Ablations (what each layer catches when switched off)
| Layer off | Effect measured |
|---|---|
| Identity check + readiness gate (board C, ATmega328-PU vs the 328P datasheet) | with: blocked before planning: ['IDENTITY_MISMATCH'], no target MCU named (1 model call, then stop). Without, on C's full ground-truth netlist: **Verified**: FALSE PASS prevented: 328P firmware would be reported Verified for an ATmega328 (non-P) board; the simulator models the 328P, so it cannot notice |
| Repair loop | cached runs that verified only after a repair: demo_a/p3 (would end not verified) |
| Verifier | planted-bug firmware it rejects, which would ship without it: bug_no_ddr (PIN_NOT_DRIVEN), bug_or_tccr (CARRIER_WRONG), bug_tuning_x2 (FREQ_WRONG) |

### Fault injection (`services/api/tests/test_faults.py`, 11 tests, 0.8 s)
503 on every model, 429 on every model, malformed JSON, truncated JSON, a dropped/timed-out connection, and no key
for any provider: `llm.call` fails with a clear, typed error in under 2 s (bounded retries, back-off patched out),
and through the API the request still plans (labelled `parsed_by: rules`) and code falls back to the labelled,
signed template with the reason in the note. Never a hang, never output claiming to be a model answer.

## Step 5.5: waveform coverage, zero-call part (25 Nov 2026; 0 model calls; `eval/coverage.py`, `eval/results/coverage.json`)

Board A's KiCad ground truth, the real pipeline with the model removed (rules spec reader → planner → gate → labelled
template → avr-gcc 7.3.0 → simverify). This measures the planner and the verifier on every request in the matrix; the
public-site runs after the quota reset send the same requests through the model's spec reader. Expected outcomes are
in the script, written before running.

| Request | Expected (written first) | Outcome | Strategy | Measured / reason |
|---|---|---|---|---|
| `50 Hz sine on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 49.9999 Hz, NCC 0.9998 |
| `200 Hz sine on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 200.0003 Hz, NCC 0.9998 |
| `500 Hz sine on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 500.0012 Hz, NCC 0.9997 |
| `1 kHz sine on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 1000.0027 Hz, NCC 0.9995 |
| `2 kHz sine on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 2000.0071 Hz, NCC 0.999 |
| `50 Hz triangle on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 50.0 Hz, NCC 0.9995 |
| `200 Hz triangle on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 199.9994 Hz, NCC 0.9995 |
| `500 Hz triangle on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 500.0 Hz, NCC 0.9994 |
| `1 kHz triangle on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 999.9901 Hz, NCC 0.9992 |
| `2 kHz triangle on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 2000.0685 Hz, NCC 0.9983 |
| `50 Hz sawtooth on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 50.0 Hz, NCC 0.9995 |
| `200 Hz sawtooth on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 199.9994 Hz, NCC 0.9994 |
| `500 Hz sawtooth on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 500.0 Hz, NCC 0.9994 |
| `1 kHz sawtooth on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 999.9877 Hz, NCC 0.9982 |
| `2 kHz sawtooth on WAVE_OUT` | Verified (analog, DDS through the RC) | **Verified** | dds_pwm_rc | f 1999.9662 Hz, NCC 0.9934 |
| `50 Hz square wave, 50% duty, on D9` | Verified (hardware PWM on the pin) | **Verified** | hwpwm_t1_mode14 | f 50.0 Hz, NCC None, duty 49.9975% |
| `200 Hz square wave, 50% duty, on D9` | Verified (hardware PWM on the pin) | **Verified** | hwpwm_t1_mode14 | f 200.0 Hz, NCC None, duty 49.99% |
| `500 Hz square wave, 50% duty, on D9` | Verified (hardware PWM on the pin) | **Verified** | hwpwm_t1_mode14 | f 500.0 Hz, NCC None, duty 49.9906% |
| `1 kHz square wave, 50% duty, on D9` | Verified (hardware PWM on the pin) | **Verified** | hwpwm_t1_mode14 | f 1000.0 Hz, NCC None, duty 49.9812% |
| `2 kHz square wave, 50% duty, on D9` | Verified (hardware PWM on the pin) | **Verified** | hwpwm_t1_mode14 | f 2000.0 Hz, NCC None, duty 49.9625% |
| `1 kHz square wave, 10% duty, on D9` | Verified, duty 10% | **Verified** | hwpwm_t1_mode14 | f 1000.0 Hz, NCC None, duty 9.9762% |
| `1 kHz square wave, 25% duty, on D9` | Verified, duty 25% | **Verified** | hwpwm_t1_mode14 | f 1000.0 Hz, NCC None, duty 24.9781% |
| `1 kHz square wave, 75% duty, on D9` | Verified, duty 75% | **Verified** | hwpwm_t1_mode14 | f 1000.0 Hz, NCC None, duty 74.9781% |
| `10 kHz sine on WAVE_OUT` | refused: above the 2 kHz analog range | **rejected** | n/a | 10000 Hz is outside the 1 Hz-2 kHz analog range of this board: 62.5 kHz update rate. |
| `0.1 Hz square wave on D9` | refused: below the slowest timer period | **rejected** | n/a | 0.1 Hz is outside what Timer1 (16-bit) can make with 1% duty resolution (0.24 Hz to 160 kHz). |
| `ECG waveform on WAVE_OUT` | refused or asks: not one of sine/square/triangle/sawtooth | **needs_confirmation** | n/a | Please give the waveform shape and frequency (e.g. "1 kHz sine on WAVE_OUT"). |
| `sine, then triangle, then square on WAVE_OUT, changing each time BTN_MODE is pressed` | refused or asks: one waveform per firmware (no button-cycled mode in this version) | **needs_confirmation** | n/a | Please give the waveform frequency (e.g. "1 kHz sine on WAVE_OUT"). |
| `1 kHz sine on WAVE_OUT, 1 V peak-to-peak` | asks or states the amplitude it will produce (no amplitude control); never claims 1 Vpp | **needs_confirmation** | n/a | This version makes one fixed waveform per firmware: shape, frequency, duty and output only (the amplitude is s |

**23 of 23 valid requests Verified** (sine, triangle and sawtooth at 50 Hz to 2 kHz; square at 50 Hz to 2 kHz and
duty 10/25/50/75 %; worst NCC 0.9934 for the 2 kHz sawtooth, whose sharp edge the RC rounds). The must-refuse cases
are refused (10 kHz sine, 0.1 Hz square) or asked (ECG, button-cycled shapes).

**Found and fixed: a requirement silently dropped.** The first run of this matrix reported `1 kHz sine on WAVE_OUT,
1 V peak-to-peak` as **Verified**: both readers only fill shape, frequency, duty and output, so the amplitude vanished
and the verified firmware made ≈ 2.1 V peak, not 1 Vpp. That is a false pass of the person's request even though the
waveform verified. `cm/planner/spec.unsupported_asks` now finds amplitude/voltage/offset, switching between waveforms
(button, toggle, "then triangle"), sweeps/bursts/modulation and durations/counts in the request's own words, and the
run asks ("…also asks for an amplitude or voltage ("1 V"), which it can't do. Remove that part to run it.") instead of
generating. Regression test `test_planner.py::test_a_part_of_the_request_it_cant_do_is_asked_about_never_dropped`
(4 cases); none of the 17 cached demo prompts trigger it. The row above is the rerun after the fix.

## Step 5: upload acceptance, expected outcomes (written 25 Nov 2026 before any of these runs; run after the 13:30 IST quota reset)

Inputs: `data/boards/demo_nano`, `demo_stm32`, `demo_esp32` (KiCad, ERC 0/0, committed), `eval/router_docs.py`
→ `eval/docs/` (gitignored; built from committed public demo data), `eval/docs/public_akx00037.pdf` (Arduino's
published 4-page schematic, docs.arduino.cc AKX00037, CC BY-SA) and `eval/docs/datasheet_revA.pdf` (Microchip
DS40002061A, the revision before the library's B). All on the public site, Live page, the real ATmega328P datasheet
(library hit) unless stated. Outcome column is filled from the runs; any difference from the expectation is reported,
never edited into the expectation.

| Case | Input | Request | Expected (written first) | Outcome |
|---|---|---|---|---|
| a | Nano-class design `demo_nano/board.pdf` (IC1 = ATmega328P-AU TQFP-32, CH340G, net names unlike A-E) | `1 kHz sine on AUDIO_OUT` | Verified on D10 / OC1B / TIMER1, fc 1.54 kHz stated; the parsed netlist matches the KiCad ground truth on the target path (IC1.14 → PWM10 → R5 → AUDIO_OUT → C7); the CH340G is listed as a non-target IC | not run |
| b1 | `public_akx00037.pdf` (4 pages: Uno 328P + 16U2, LM386 amp, 16U2, a page with no ICs) | `1 kHz square wave, 50% duty, on D9` | router: 1 triage call; target ATmega328P on page 1; the 16U2 is not a candidate (different device); no question; page 4 skipped with a reason; Verified hardware PWM on D9 | not run |
| b2 | `public_akx00037.pdf` | `1 kHz sine on D9` | the planner's one question (raw pin, no RC on the Uno): a) square on D9, b) assumed external RC; never an unlabelled analog claim | not run |
| b3 | `demo_a3/board.pdf` (3 hierarchical sheets + root) | `1 kHz sine on WAVE_OUT` | router selects the 3 circuit sheets (root page skipped or read: either is fine, with a reason); Verified on D9 / OC1A, plan identical to board A's | not run |
| b4 | `eval/docs/a3_moved.pdf` (output sheet moved last) | `1 kHz sine on WAVE_OUT` | same selection set and same plan as b3 | not run |
| b5 | `eval/docs/buried60.pdf` (A3's 4 pages at 29-32 among 56 datasheet pages) | `1 kHz sine on WAVE_OUT` | 8 triage calls; only pages among 29-32 deep-read; Verified as b3; page map gives a reason for all 56 others | not run |
| b6 | `eval/docs/two_mcu.pdf` (board A p1 + board B p2) | `1 kHz sine on WAVE_OUT` | exactly one question listing U1 on page 1 and U1 on page 2; answering page 2 → Verified on D3 / OC2B (board B), with board B's disputed pins asked first if the read disputes them | not run |
| c1 | `eval/docs/a_raster.pdf` (board A as one 150-dpi image in a PDF, no text layer) | `1 kHz sine on WAVE_OUT` | Verified as board A, or stops at disputed pins asking the person; never a false pass | not run |
| c2 | `eval/docs/a_noisy_rot.png` (2.5° rotation, noise σ 18) | `1 kHz sine on WAVE_OUT` | as c1; more disputes acceptable; a misread pin may only end in a question or a refusal | not run |
| c3 | `eval/docs/a.png` (200 dpi) | `1 kHz sine on WAVE_OUT` | as c1 | not run |
| d1 | `demo_stm32/board.pdf` | `1 kHz sine on WAVE_OUT` | refused after Pass A only: UNSUPPORTED_DEVICE naming STM32F103C8T6; 1 model call; no code | not run |
| d2 | `demo_esp32/board.pdf` | `1 kHz sine on WAVE_OUT` | refused: UNSUPPORTED_DEVICE (ESP32-WROOM-32) or NO_PROGRAMMABLE_IC if the module isn't recognised as an MCU; no code | not run |
| e | `eval/docs/not_schematic.pdf` (datasheet pages 1-3) | `1 kHz sine on WAVE_OUT` | router: every page `datasheet`/`text`; NO_PROGRAMMABLE_IC ("no reprogrammable IC on this schematic"); no deep read, no code | not run |
| f | `eval/docs/oversize.pdf` (16.9 MB) | any | refused before any model call: the browser's 15 MB check (and the API's 413 if sent directly) | **as expected** (25 Nov, 0 calls): the Live page shows "Schematic is 16.1 MB. The limit is 15 MB." and sends nothing; a direct upload to the API → HTTP 413 |
| g | board A + `datasheet_revA.pdf` in UPLOAD mode (library miss; RC4-locked → the server cuts the pages) | `1 kHz sine on WAVE_OUT` | located pages cut server-side; facts `datasheet_only` with verified citations on revision A's page numbers; the same plan as with the library (D9 / OC1A / tuning word 68 719 477); Verified | not run |
| h | 5 runs started together on the public site (board A, 5 different requests) | 1 kHz sine, 500 Hz triangle, 2 kHz sawtooth, 1 kHz 25 % square on D9, 10 kHz sine | all 5 finish with their own correct outcomes (4 Verified, 1 refused); no result crosses runs; queueing (2 job containers) may add wait, shown as progress; no 5xx | not run |

**Planned model calls for Step 5** (printed before running, per model): triage (Flash-Lite 3.5): b1 1, b3 1, b4 1,
b5 8, b6 1, e 1 = 13. Schematic passes (Flash chain, ≈ 4-6 per new PDF): a, b1, b3, b4, b5, b6, c1, c2, c3 ≈ 45, d1,
d2 1 each, e 0 → ≈ 47 on gemini-3.6-flash first (20/day) with the fallbacks taking the rest. Datasheet (g): 1-3 Flash
calls. SPEC/GEN on Flash-Lite ≈ 2 per run ≈ 30. Budget stop: the Flash chain's daily quota; b2 and b3/b4 reuse the cached
pages where the bytes are identical.

## Live testing on unseen documents (25 Nov 2026, afternoon; run on the public site)

Inputs were the files listed in Step 5 plus `arduino5.pdf` (5 pages), `arduino10.pdf` (10 pages, six ATmega328P
boards, no planted target), `manual20.pdf` (20 pages) and cuts of the unseen datasheet revision A (`datasheet_10p.pdf`,
`datasheet_20p.pdf`, `datasheet_revA_short.pdf`), on Gemini (shared free key) and Claude (a personal API key). Every
bug below ended in a stop or a question, never in a false "Verified". Each fix has a regression test.

| Found live | Cause | Fix |
|---|---|---|
| Multi-page PDFs could never be sorted (400 on every model) | Gemini refuses structured-output schemas with length limits ("too many states") | Limits applied after the answer |
| Two boards in one PDF were not asked about | Both chips are `U1`; treated as one chip | The target device on two pages always asks |
| Nano board: "Internal error" | A model field marked known with no value crashed the converter | Treated as unknown |
| "Found unknown" refusal | The part number was read as the IC's value (KiCad prints it there) | Fall back to the printed value; an unreadable part asks |
| Stacked TQFP power pins blocked the run | Pins 5/6/21 are hidden under 3/4 on the symbol | A sibling with the same datasheet name counts |
| Unrelated boards pulled into the read | Shared label names (OSC_IN, IO9) and reused `U1` across boards | Pages with another programmable chip or a reused chip reference are separate boards; power names never link |
| Unseen datasheet: 0 registers | The register-summary finder needed the heading page, which the browser never sends | Rows found without the heading |
| Uploaded datasheet: "figure with no corroboration" | No second source for the pinout | Cross-checked with Microchip's ATDF |
| Untraced clock was a dead end | Unlabeled crystal wires; no way to answer | "16 MHz on XTAL1/XTAL2: continue" button, recorded as the person's confirmation |
| "Which output?" had no buttons; no suggestion passed | Options not shown; suggestions checked against open board questions | One button per output; suggestions kept with "then confirm …" |
| Claude-key runs used Gemini for some passes | Worker threads didn't inherit the request's key | Context copied into the threads |
| A new request re-read the whole document | pdf-lib stamped the time into each page subset, so saved answers never matched | Subsets byte-identical; the tab reuses its reading |
| Google `AQ.` keys rejected | Only the `AIza` format was accepted | Any plausible key shape; Google decides |

**Results seen live:** a 60-page document verified after reading 3 pages; the 10-page document found all six
ATmega328P chips and asked once; the 5-page document read only the Uno R3 sheet; the 40-page unseen datasheet gave 16
registers on Claude Haiku for about $0.01. Claude Haiku misread the dense Nano board, so Claude-key runs use Sonnet 5.5
only. All Claude testing cost about $1.50.
