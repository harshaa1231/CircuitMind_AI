# CircuitMind — Architecture (v5.2: $0, Vercel, merged and verified)

> Schematic + datasheet + requirement → verified Arduino waveform firmware, plus a queryable board graph.
> Design document. Free tiers by default (Vercel frontend, Gemini free tier); the API and build service run on Modal under a hard monthly cap (see DEPLOY.md).
> Companion files: SECURITY.md (threat model + controls), MODELS.md (model choice + alternatives), CONTRACTS.md (artifact schemas + API), BACKEND_SPEC.md, SIMVERIFY_SPEC.md, PROMPTS.md (model prompts), TESTING_EVAL.md, EVAL.md (what was measured), DEPLOY.md, LIMITATIONS.md, DEMO_BOARDS.md (the test boards).
> Facts marked **[measured]** were run in the spike (Session 1). Facts marked **[source]** were checked against a primary source on 24 Nov 2026. **[verify]** means not yet checked.

---

## 0. What changed from v3

| # | v3 said | v4 says | Why |
|---|---|---|---|
| 1 | Spec = the written message only; MCP, graph, subsystem overview are optional Phase 7 | The written message is the floor. A thin board graph and subsystem overview are built; the MCP server is designed (§4.12) but not built (see LIMITATIONS.md) | Parsing alone doesn't tell an engineer what a board does. A functional overview of the subsystems, emitted as an MCP tool, is the useful half of the problem |
| 2 | Plan hard-codes D9 / OC1A / Timer1 | The planner derives pin, timer and channel from the parsed netlist. Two demo boards: RC filter on D9 (Timer1) and on D3 (Timer2) | If the code doesn't change when the schematic changes, schematic parsing is decoration. Both paths simulate correctly **[measured]** |
| 3 | "Don't call `analogWrite()`: it switches Timer1 back to phase-correct" | Wrong. Arduino's `init()` already sets Timer1 to 8-bit phase-correct PWM with prescaler 64. `analogWrite()` only sets COM1A1 and OCR1A. `analogWrite(0/255)` and `digitalWrite()` call `turnOffPWM()`, which clears COM1A1. Rule: **assign** TCCR1A/TCCR1B (don't OR into them) and never call `digitalWrite`/`analogWrite` on the output pin | Checked in ArduinoCore-avr `wiring.c`, `wiring_analog.c`, `wiring_digital.c` **[source]** |
| 4 | ISR estimated at 50–70 cycles | **115 cycles** (45% of the 256-cycle budget), including hardware entry and RETI | **[measured]** Still passes the < 200 gate, but the estimate was off by about 2× |
| 5 | Rebuild the analog signal from D9 pin edges | Rebuild from the **OCR write log**, using the datasheet's fast-PWM rule (high for OCR+1 cycles). Use edges only for carrier frequency, pin setup and a per-period agreement check | From edges: NCC 0.979–0.986, THD+N 16.6–20.6% depending on the LUT clamp (wrong either way). From the write log: NCC 0.9995, THD+N 3.0%, amplitude within 0.1% of prediction **[measured]** |
| 6 | Sine THD (h2–h10) "< 1%", THD+N "≈ 2.4%" | **1.84%** and **3.03%** | **[measured]** Both are still well inside the 5% gate. Quote measured numbers, not estimates |
| 7 | "Verify the avr8js write-hook API" | `cpu.writeHooks[addr]` exists, but the avr8js timer **already owns** the hook on OCR1AL (0x88). Replacing it breaks the timer, so wrap it and call the original | avr8js 0.21.1 `src/peripherals/timer.ts` **[source]**, chained hook working **[measured]** |
| 8 | (not covered) | avr8js 0.21.1 holds the pin high for a whole period when OCR = 0. The datasheet says OCR = BOTTOM gives a narrow spike. **Clamp the LUT to 1…254** | **[measured]** against the Microchip datasheet text **[source]** |
| 9 | `arduino-cli compile` produces `build/<sketch>.ino.hex` | Only with `--output-dir build`; otherwise output goes to a temp folder | arduino-cli docs **[source]** |
| 10 | ATDF is "the authority for registers" | The datasheet is the primary source and ATDF is the **scorer**. Ship a datasheet-only mode and report how often the two agree | Non-public silicon has no public ATDF. The pipeline has to work from the datasheet alone |
| 11 | B1's allowed pin list comes from the datasheet | The allowed pin list is **per package**. PB1 is pin 15 on PDIP-28 and pin 13 on TQFP-32 | Without this, B1 rejects correct pins on TQFP boards |
| 12 | Phase list with no time budget | A session-by-session plan with cut lines (§10 has the protection order) | The scope had to fit two days |
| 13 | (from GPT, adopted) | Fields can be `known` / `unknown` / `ambiguous` / `not_applicable`. Explicit run states. A signal contract per run. Adversarial tests | Good process ideas from the GPT plan |
| 14 | (from GPT, rejected) | Don't push "one waveform first" or "don't fix the MCU family". Fix the family (ATmega328P on Uno, FQBN `arduino:avr:uno`) as the stated supported envelope. Derive everything below that from the schematic | Fixing the family keeps it buildable in 48 hours. Deriving the pin keeps it honest |
| 15 | (v5) Cloud Run backend; GPT budget profile | **$0, no card:** Vercel for the UI **and** the Python API (pipeline + compile). Simulation and verification run in the visitor's browser. GPT profile removed | Constraint: free tiers only, spend nothing. Cloud Run needs a billing account |
| 16 | (v5) arduino-cli at runtime | Ship a minimal AVR toolchain (~84 MB) + the Arduino core **prebuilt once into `core.a`** (92 KB) inside the function. A runtime compile is just sketch + link: well under 1 s, and the result simulates identically **[measured]**. arduino-cli stays the local reference build | arduino-cli's install and cache don't fit a stateless function |
| 17 | (v5) every waveform through DDS | Two strategies. **Analog** shapes on an RC node → DDS (§4.5). **Digital** square/PWM on a raw pin → hardware PWM: Timer1 mode 14 (TOP = ICR1) on D9/D10, Timer2 mode 7 (TOP = OCR2A) on D3. 1 kHz/50% measured at 1000.0 Hz / 50.00% (mode 14, N = 1) and 1000.0 Hz / 49.60% (mode 7, N = 64) **[measured]** | A DDS "square" on a raw pin is a 62.5 kHz carrier, not a square wave. A firmware engineer would use the timer |
| 18 | (v5.1) Compile inside the API function | **A separate build service** (`circuitmind-build`) that holds no API keys and no user data. It compiles only HMAC-signed sketches, after a source-policy allowlist, inside a resource-limited sandbox, and returns only filtered diagnostics | gcc can read any file: `#include`, a digraph, a line splice, `#import` or a macro include echo it in errors, and `asm(".incbin")` embeds it in the HEX **[measured: 6 of 7 file-read attacks leaked]**. SECURITY.md §4.1 |
| 19 | (v5.1) Security as an afterthought | SECURITY.md: STRIDE threat model, OWASP LLM Top 10 (2025) mapping, 25 attack files and 1 denial-of-service case in `make test` | Production use needs a stated security posture |
| 20 | (v5.1) "Which VLM?" unanswered | MODELS.md: we use a pre-trained VLM behind a provider adapter (Gemini default); an open-model ablation; the production fine-tuning path | Open-source and free models are the obvious alternative; the choice needs evidence |
| 21 | (v5.2) Every test board drawn by us, all nets labelled | Add the **official Arduino UNO R3 schematic, unmodified** (CC BY-SA 4.0) with a 9-pin partial ground truth; plus an NE555 board with no MCU | “Take **any raw** schematic” can't be claimed from boards drawn for the tool. A real third-party drawing has two programmable ICs, a resonator and legacy pin names |
| 22 | (v5.2) Assumed an MCU exists, named U1 | Pass A classifies ICs; target = the reprogrammable IC matching the datasheet; `NO_PROGRAMMABLE_IC`, `UNSUPPORTED_DEVICE` | The brief's “should have active IC on it which is reprogrammable” is a condition to check, not assume |
| 23 | (v5.2) Hosted app used a fixed library datasheet | Upload mode: the browser extracts page text, the API locates pages, the browser sends a ≤ 12-page subset; citations checked on server-extracted text | “Take data sheet of the IC” must work for a user's file on the hosted app despite the 4.5 MB body limit |
| 24 | (v5.2) No rule against reading the schematic PDF's text layer | Rule 1 bans it, enforced by an import-ban test | Reading KiCad's embedded labels in code would parse the schematic without the VLM |
| 25 | (v5.2) Datasheet citations assumed prose with a text layer | Evidence kinds `text` / `table` / `figure` / `scan`: the VLM reads tables, diagrams and scans as pages (no OCR); checks differ by kind; figure and scan values need corroboration before codegen uses them | The obvious question: how do documents with tables and diagrams get parsed without OCR? Reading isn't the problem; trusting what was read is |

---

## 1. The ask

**The problem statement (the floor):**
> "Take any raw schematics as input. Should have active IC on it which is reprogramable. Take data sheet of the IC. Parse the schematics (without using OCR or image processing) use VLM. parse data sheet. Implement functionality. Start with Arduino and generate various waveforms on the web. Provide requirement prompt, parse schematics, parse data sheet and generate code. then use simulator to see if your waveforms are right."

**The intent behind it:**
- Schematic → VLM → structured graph of connections → functional overview of subsystems → **emit as an MCP**.
- Datasheet endpoint at scale ("5,000 datasheets"): automate what a firmware engineer works out from the datasheet, i.e. which pins and registers to program for a function.

**Who it's for:** a firmware engineer bringing up a board. Arduino is the small version of the real task: read the board and the chip docs, then write and check bring-up firmware.

**Supported envelope for the prototype (stated in the UI and README):**
- MCU: ATmega328P at 16 MHz on an Uno-compatible board, FQBN `arduino:avr:uno`. Other MCUs are rejected with a clear message.
- Output: an OC-capable pin, optionally through a first-order RC low-pass. The pin and the R/C values come from the schematic.
- Waveforms: sine, square, triangle, sawtooth, 1 Hz to 2 kHz on a filtered output.
- Input: one-page schematic as PDF (native) or PNG/JPG, plus the IC's datasheet PDF (uploaded: the browser sends only the relevant pages; or the cached library copy).
- Target: the reprogrammable IC on the schematic that matches the datasheet. No reprogrammable IC → blocked; an unsupported one → rejected with what would be needed.

---

## 2. Open questions and the assumptions made

These are the questions a stakeholder would be asked first. Nobody was available to answer, so each carries the assumption that was made.

1. **Who's the user?** A firmware engineer bringing up a new board (output is code) or a hardware engineer reviewing a design (output is checks and an overview)? *Assumption: firmware engineer.*
2. **Datasheets for in-house chips:** is the PDF the only source of truth, or do teams also keep register descriptions in a machine-readable file (IP-XACT, SystemRDL, SVD)? *Assumption: PDF only; the machine-readable file, if any, becomes the cross-check, as ATDF is here.*
3. **What does "right" mean to your firmware engineers?** What do they check, and how tight? *Assumption: frequency within 0.5%, shape match (NCC) ≥ 0.98, sine THD ≤ 5%, in simulation. The gates are config.*
Spare: are internal schematics native EDA files or PDFs/scans? *Assumption: PDFs (the problem requires the VLM path); native files would be imported exactly in production.*

---

## 3. System diagram

```mermaid
flowchart LR
  subgraph WEB["Vercel project 1: circuitmind-web (Next.js, free Hobby)"]
    UI[Workbench UI]
    W[Web Worker: avr8js + TS verifier]
    GV[Board graph + subsystem view]
    FIX[(Static demo artifacts: pre-parsed boards A/B)]
  end
  subgraph API["Vercel project 2: circuitmind-api (FastAPI Python function, free Hobby)"]
    SCH[Schematic VLM passes A/B1/B2/C + validator]
    DS[Datasheet facts + citation check + ATDF score]
    KG[Board graph + subsystem tagger + overview]
    SP[Spec + planner + readiness gate]
    GEN[Codegen: LLM + lint + template fallback + HMAC sign]
    REP[Repair]
    MCP[[/mcp: stateless MCP 2026-07-28]]
  end
  subgraph BLD["Vercel project 3: circuitmind-build (no API keys, no user data)"]
    CC[Verify signature → source policy → sandboxed avr-gcc + core.a → filtered output]
  end
  G[(Gemini API free tier)]
  UI -->|upload or pick demo board| SCH & DS
  SCH & DS --> KG --> SP --> GEN --> CC
  CC -->|HEX| W
  W -->|report: pass| UI
  W -->|report: fail + diagnostics| REP --> CC
  FIX --> UI
  SCH & DS & SP & GEN & REP -.-> G
  KG --> GV
  KG & DS --> MCP
```

**Why this split:**
- The browser does the CPU-heavy part (simulation and measurement). It costs nothing and it's deterministic, so anyone can reproduce a result.
- The server does only short, stateless calls: model calls and a sub-second compile. That fits free serverless functions.
- MCP 2026-07-28 is stateless, so it runs on the same free function. That's the point of the new spec.
- **The compiler lives in its own service with nothing worth stealing.** It's the one component that executes attacker-influenced input (SECURITY.md §2, §4.1).

## 4. Pipeline

### 4.0 Intake
Hash the original files and record the run ID, declared part, model, prompt and schema versions in `source_manifest.json`. The originals are never modified.

### 4.1 Schematic → netlist (VLM only)
**Hard rule:** no OCR, no CV symbol or wire detection, no cropping, tiling or enhancement.
- **Input:** the PDF sent natively as document input. For PNG/JPG uploads, send the image as-is.
- **Pass A (inventory):** refdes, part, value, **package**, visible pin numbers and names, page. Every field can be `unknown`.
- **Pass B1 (component view):** `{refdes, pin} → net`. The `pin` field is an enum built from the **package-specific** pinout in the datasheet facts.
- **Pass B2 (net view):** `net_label → [{refdes, pin}]`.
- **Reconcile (C):** agreements are accepted. Each disagreement gets one targeted question ("Which net is U1 pin 15 on? Choose from: PWM_OUT, NC, …"). Anything still unresolved becomes `ambiguous` and is shown to the user to confirm.
- **Validator:**
  - Every pin exists in the package pinout.
  - Every net has at least two members (except labelled test points).
  - No power-to-ground short.
  - VCC, GND, AVCC and AREF are present.
  - No floating nets.
  - Part number on the schematic = part in the datasheet. A mismatch **blocks** the run.
- **Single-pass baseline:** run it once per board as an ablation. The v3 report says Knossos found staged extraction *lowered* GPT-5.6's Edge F1 (81.1 → 77.1) **[verify in the paper's table before quoting]**. Keep the A/B split for engineering reasons (shorter outputs, per-pin retries, provenance), not on the assumption that it's more accurate.
- **Cheap experiment:** add one worked example to the prompt. OmniSch's table appears to show much higher net F1 few-shot than zero-shot for Gemini 2.5 Flash, but the paper's text doesn't discuss it, so treat it as a hint **[source, table read only]**.

### 4.2 Datasheet → cited device facts
1. Extract the born-digital text with page anchors using pymupdf4llm. This is text extraction, not OCR.
2. Find pages by heading: *Pin Configurations*, *Pin Descriptions / Alternate Functions*, *16-bit Timer/Counter1*, *8-bit Timer/Counter2*, *Register Description*, *Register Summary*.
3. Send only those pages to the VLM with a strict schema. Every field is `{value, quote, page, status}`.
4. **Citation check:** drop any field whose quote isn't a substring of that page's extracted text.
5. **ATDF scoring:** compare register addresses and bit positions against `atdf/ATmega328P.atdf` from Microchip's ATmega DFP. Report agreement. Codegen uses the datasheet value. A disagreement **blocks** the run and shows both values.
6. **Datasheet-only mode:** the same pipeline with ATDF turned off. This is the honest answer to "internal ICs have no public metadata".

Output: `device_facts.json`, which includes `pinout[package]`, alternate functions (OC1A/OC1B/OC2A/OC2B/OC0A/OC0B), the timer registers used, and rules such as double buffering and the special cases at OCR = BOTTOM and OCR = TOP.

### 4.3 Board graph and subsystem overview (thin version)
- **Graph (NetworkX, saved as JSON):**
  - Nodes: Component, Pin, Net, Peripheral, Register, Requirement, Firmware, SimRun, Evidence.
  - Edges: HAS_PIN, CONNECTED_TO, SUPPORTS_FUNCTION, USES_REGISTER, EVIDENCED_BY, GENERATED_FROM, VERIFIED_BY.
  - The planner needs this graph anyway, so it costs almost nothing extra.
- **Subsystem tagger (rules first, deterministic):**
  - Power: VCC/GND nets, regulator, decoupling caps on VCC pins.
  - Clock: crystal or resonator on XTAL1/XTAL2.
  - Reset: RESET pin with a pull-up and a cap.
  - Programming: ISP or UART header.
  - Output stage: an OC pin → series R → node with C to GND, tagged as an RC low-pass with τ = RC.
  - User I/O: buttons and LEDs.
- **Overview:** the LLM writes a short functional summary. Every claim cites graph node IDs. Any claim without a node citation is dropped.
- No Neo4j. A graph database only earns its place at multi-board scale (section 11).

### 4.4 Requirement → spec
Natural language becomes `spec.json`: shape, frequency, output net, tolerances. If the output net isn't given and the board has more than one candidate, **ask**. Never silently default the output.

### 4.5 Planner (net → pin → timer)
1. Find the output net in the graph. If it's the filtered node, walk back through the series R to the driving MCU pin, and read R and C.
2. Look up the pin's alternate functions in `device_facts`.

| Uno pin | Port | PDIP-28 pin | Function | Timer | Planner decision |
|---|---|---|---|---|---|
| D9 | PB1 | 15 | OC1A | Timer1 | Use (WGM 5, 8-bit fast PWM). Note: conflicts with the Servo library |
| D10 | PB2 | 16 | OC1B | Timer1 | Use |
| D11 | PB3 | 17 | OC2A | Timer2 | Use (WGM 3). Note: conflicts with `tone()` |
| D3 | PD3 | 5 | OC2B | Timer2 | Use (WGM 3) **[measured]** |
| D5 / D6 | PD5 / PD6 | 11 / 12 | OC0B / OC0A | Timer0 | **Reject.** Timer0 drives `millis()`/`delay()` |
| D0 / D1 | PD0 / PD1 | 2 / 3 | UART | — | **Reject** |
| any other pin | — | — | no OC | — | **Reject** with an explanation (stretch: R-2R ladder on a port) |

PDIP pin numbers are shown for reference. The validator uses the package detected in Pass A, and the pinout extraction confirms them.

3. Calculate the parameters:
   - Carrier: f_PWM = 16 MHz / 256 = 62,500 Hz (prescaler 1).
   - DDS tuning word: M = round(f · 2³² / 62,500). For 1 kHz, M = 68,719,477, which gives 1000.0000038 Hz.
4. Check feasibility:
   - With RC at fc = 1/(2πRC) (1 kΩ / 100 nF gives 1,591.5 Hz), the advertised range for analog shapes is 1 Hz–2 kHz. Reject anything above that and explain why.
   - Check the ISR budget against the gate (< 200 cycles).
5. **Pick the strategy from the signal domain:**

| Request | Strategy | Timer setup | Example |
|---|---|---|---|
| Analog shape (sine/triangle/saw/square) on an RC node | `dds_pwm_rc` | Timer1 WGM 5 or Timer2 WGM 3, prescaler 1, 62.5 kHz carrier, OVF ISR updates OCR | 1 kHz sine on WAVE_OUT → M = 68,719,477 |
| Digital square/PWM on a raw OC pin, Timer1 (D9/D10) | `hwpwm_t1_mode14` | WGM 14, TOP = ICR1. f = 16 MHz / (N·(1+ICR1)); duty = (OCR1x+1)/(ICR1+1) | 1 kHz 50% on D9 → smallest prescaler with 99 ≤ TOP ≤ 65535: N = 1, ICR1 = 15999, OCR1A = 7999 **[measured 1000.0 Hz / 50.00%]** |
| Digital square/PWM on D3 (OC2B) | `hwpwm_t2_mode7` | WGM 7, TOP = OCR2A, output on OC2B only. f = 16 MHz / (N·(1+OCR2A)) | 1 kHz 50% on D3 → N = 64, OCR2A = 249, OCR2B = 124 **[measured 1000.0 Hz / 49.60%]** |
| Digital on D11 (OC2A) with arbitrary frequency | reject or fall back to 8-bit fixed-TOP PWM | OC2A can't be both TOP and output | Explain the trade-off |

6. Emit `plan.json` (CONTRACTS.md), including the rejected options and the reason for each.

### 4.6 Readiness gate
Codegen runs only when:
- there's no `ambiguous` field on the output path (MCU, output pin, R, C, power),
- the identity check passed,
- the citations are valid,
- there's no ATDF disagreement on a register codegen will use.

Otherwise the run moves to `needs_confirmation` or `blocked`.

**Run states** (CONTRACTS.md §0): `interpreting → needs_confirmation | blocked | rejected → ready_to_generate → generating → compiling → simulating → verified | verification_failed`.

### 4.7 Codegen
The **LLM writes the sketch** from the plan, the cited device facts and a reference template for the chosen strategy, and explains each register line with a citation. Static lint rules then enforce the following (any failure → repair; after 3 failures, use the deterministic template and **label it "template fallback"** in the UI):
- Assign TCCRnA/TCCRnB outright.
- Set the DDR bit for the output pin.
- No `digitalWrite`/`analogWrite` on the output pin.
- LUT in PROGMEM, clamped to 1…254.
- 32-bit phase accumulator, with the top 8 bits as the LUT index.

- For `hwpwm_*` strategies: ICR1 / OCR2A written **before** the clock-select bits are set.

Templates live in `firmware/templates/` (dds_t1, dds_t2, hwpwm_t1_mode14, hwpwm_t2_mode7). Everything goes through compile, simulate and verify whichever generator produced it.

### 4.8 Compile
- **Production (the `circuitmind-build` Vercel function; no secrets; SECURITY.md §4.1):** HMAC signature check → source-policy allowlist → sandboxed compile with a minimal avr-gcc 7.3.0 toolchain + the Arduino core prebuilt into `core.a` (FQBN-equivalent flags for `arduino:avr:uno`) → filtered diagnostics. Runtime = compile the sketch + link against `core.a` + objcopy to HEX.
  - Use the **Arduino-distributed toolchain** (the one arduino-cli downloads for `arduino:avr`). It's built to run on old glibc; Ubuntu's apt build links against newer system libraries.
  - Copy the binaries to `/tmp` and `chmod +x` at cold start.
  - **[verify in S11: executes on Vercel]**
- **Reference build (local, CI):** `arduino-cli compile --fqbn arduino:avr:uno --output-dir build <sketch>` with pinned versions. A test checks that both builds of the golden sketches give the **same verification metrics**.
- Ephemeral temp dir per request, clean environment, rlimits, 25 s timeout, no network needed. Log flash/RAM use and the HEX sha256.

### 4.9 Simulate (avr8js 0.21.1: browser Worker in the app, Node for CLI/eval)
Setup, all confirmed working in the spike **[measured]**:
- Load the Intel HEX into 32 KB of program memory.
- Create `CPU`, `AVRTimer` ×3 (timer0/1/2 configs) and `AVRIOPort` B/C/D.
- Loop `avrInstruction(cpu); cpu.tick();`. Time = `cpu.cycles / 16e6`.

Capture three traces:
1. **Output-pin edges** via the port listener. These confirm the carrier period (256 cycles) and that the pin is actually driven.
2. **OCR write log** by **wrapping** the timer's own write hook:
   ```js
   const orig = cpu.writeHooks[OCR];            // the timer owns this hook
   cpu.writeHooks[OCR] = (v, old, addr, mask) => { log.push([cpu.cycles, v]); return orig(v, old, addr, mask); };
   ```
   OCR1AL is 0x88 (`timer1Config.OCRA`). For Timer2 channel B use `timer2Config.OCRB`.
3. **ISR cost:** cycles from the PC reaching the vector to RETI (opcode 0x9518).
   - Vector word addresses: TIMER1_OVF = 0x1A, TIMER2_OVF = 0x12.

**Speed:** a 60 ms simulation took 61–75 ms in Node 22 (≈ 0.8–1× real time) **[measured]**. Measure again in the browser Worker.

**Verifier location:** port `verify.py` to TypeScript (`packages/simverify`) so the browser and Node run the same code. `verify.py` stays as the **reference oracle**: a test requires the TS and Python metrics to agree within 1e-3 on the golden traces.

**Known gaps in avr8js [measured]:**
- OCR = 0 gives a full high period instead of the datasheet's narrow spike.
- Edge timestamps lag by up to one instruction.
- In fast PWM, the simulated pin stays high for **OCR** timer ticks. The datasheet's BOTTOM special case (OCR = 0 → a one-tick spike) implies **OCR+1**. That's one timer tick short: 1 CPU cycle at prescaler 1 (negligible: mode 14 at N = 1 measures 50.00%; at N = 8 it measured 49.95%), and 64 cycles in mode 7 at N = 64 (duty 49.60%). The digital duty gate allows exactly one tick (§4.10).

All are handled: the LUT is clamped, analog samples come from the write log using the datasheet rule (OCR+1), and the digital duty gate is one timer tick + 0.1%.

**Cross-check:** run Wokwi CLI once before the demo. The free plan gives 50 simulation minutes per 30 days **[verify]**.

### 4.10 Verify
**Signal contract** (written into every report):

| Field | Value |
|---|---|
| Measured node | Filtered net, e.g. `WAVE_OUT` |
| Domain | Analog (RC model) **and** digital (PWM pin), reported separately |
| Circuit model | First-order RC with R and C taken from the validated netlist. If R or C is `unknown`, report the digital trace only and make no analog claim |
| Window | Skip the first 10 ms, then measure an integer number of periods (40 periods at 1 kHz) |

**Analog rebuild:**
- Each write sets the next period: high for OCR+1 cycles, low for the rest. OCR = 255 means constant high.
- Apply the exact RC solution per segment: v ← Vin + (v − Vin)·e^(−Δt/τ). Resample at 1 MS/s.
- **Agreement check:** per period, |edge width − (OCR+1)| ≤ 6 cycles. Excluded: OCR = 0 and OCR = 255 (and OCR = 0 shouldn't occur, because the LUT is clamped).

**Metrics and gates (simulation):**

| Metric | Method | Gate | Spike result (sine, 1 kHz, D9 and D3) |
|---|---|---|---|
| Frequency | Sine: 4-parameter sine fit (Gauss-Newton). Other shapes: rising mean-crossings with hysteresis, period = least-squares slope of crossing time vs index (never the median: DDS's 2-cycle pattern biases it 0.4%) | error ≤ 0.5% | sine 0.0003%, triangle 0.0010%, sawtooth 0.0012%, square 0.0015% **[measured]** |
| PWM carrier | median rising-edge period | 62.5 kHz ± 0.1% | 62,500.0 Hz **[measured]** |
| Shape | NCC against the ideal shape passed through the same RC model, best circular lag | ≥ 0.98 | sine 0.9995, triangle 0.9992, sawtooth 0.9982, square 0.9994 **[measured]** |
| Amplitude | sine fit vs (127.5/256)·5 V × RC gain at f (0.847 at 1 kHz) | ± 3% | 2.106 V vs 2.109 V predicted **[measured]** |
| Sine THD (h2–h10) | coherent sampling (integer samples per period, whole periods), DFT evaluated exactly at harmonic bins | ≤ 5% | 1.84% **[measured]** |
| THD+N | 4-parameter sine fit residual (IEEE 1241 style) | reported | 3.03% **[measured]** |
| ISR cost | vector entry → RETI | < 200 cycles | 115 **[measured]** |
| Trace validity | expected sample count in the window | 100% | 3,744 writes / 60 ms **[measured]** |

**Digital domain** (`hwpwm_*` strategies), from edges:
- Frequency: median edge period, gate ±0.5%. Measured 1000.0 Hz in both modes.
- Duty: median high/period, gate ±(one timer tick + 0.1%). Measured 50.00% (mode 14, N = 1) and 49.60% (mode 7, N = 64).

The exact methods are in SIMVERIFY_SPEC.md and the reference oracle `reference/verify.py`.

### 4.11 Repair
At most 3 attempts, each fed with structured diagnostics:
- compiler errors with line numbers, or
- the failing metric plus which trace disagreed: "pin never toggles" (register setup is wrong) vs "write values wrong" (the DDS maths is wrong).

**Stop** without retrying when source facts conflict or a critical field is ambiguous.

### 4.12 MCP server (designed, not built)

> **Status (25 Nov 2026): not built, by decision.** Kept as a design note only; nothing in the product calls itself an agent.

Use MCP Python SDK **2.x** (`pip install mcp`). In 2.x, `FastMCP` was renamed `MCPServer` **[source]**. Serve it stateless over Streamable HTTP.

A stateless server on the **2026-07-28** spec: no initialize handshake, no session ID. Streamable HTTP requests carry `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers **[source: MCP blog]**.

Tools (exact names, inputs and outputs in BACKEND_SPEC.md §11): `board_list`, `board_netlist`, `board_trace_net`, `board_subsystems`, `datasheet_lookup`, `plan_waveform`. All are read-only over cached artifacts, and every answer carries citations or node IDs. Simulation is not exposed over MCP, because it runs in the browser.

**Demo:** an agent asks "which pin drives the filtered output and what's the cutoff?" and answers with cited tool calls. The official SDKs (TypeScript, Python, Go, C#) support 2026-07-28 **[source]**, and older clients can keep using earlier protocol versions until both sides negotiate the new one. **[verify]** that the client you demo with speaks 2026-07-28; otherwise demo with the SDK's own client (the UI's Agent tab).

---

## 5. Models ($0: Gemini free tier only). Rationale, alternatives and the open-model ablation: MODELS.md

| Job | Model | Why |
|---|---|---|
| Schematic passes A / B1 / B2 / C | Gemini Flash (copy the exact ID from AI Studio into `config/models.yaml`) | Best free vision. PDF goes in natively; `media_resolution` HIGH |
| Datasheet page extraction | Gemini Flash | Tables on located pages only |
| Spec, overview, codegen, repair | Gemini Flash-Lite | ~25× the daily quota of Flash |
| Prompt iteration during development | Flash-Lite first, confirm on Flash | Saves the scarce Flash quota |

**Quotas** (Google doesn't publish free limits; check your project in AI Studio) **[source: third-party readings + Google forum, Oct–Nov 2026]**:
- Flash: 5 RPM, **20 RPD**. Flash-Lite: 500 RPD. Per project; reset at midnight Pacific.
- A fresh schematic parse is ≈ 4–6 Flash calls, so ≈ 3–5 fresh parses a day.

**Protecting the quota on a public link:**
- Demo boards A and B are served from **pre-parsed static artifacts**: no model calls.
- Codegen for the demo prompts is cached by `sha256(plan + prompt_version + model)`.
- Live upload and new prompts sit behind a **demo passcode** (env var) shared with reviewers out of band. Otherwise a stranger can use up the day's 20 requests.
- Calls per run capped at 12. Every response cached; cached results labelled in the UI.

**Free-tier data use:** Google may use free-tier inputs to improve its products. Use only public files: your own KiCad boards and the public ATmega328P datasheet.

**No paid models.** The provider adapter stays OpenAI-compatible, so an Azure OpenAI (or any OpenAI-compatible) endpoint is a config change in production. It is not used here.

## 6. Hosting ($0, no card)

| Layer | Choice | Free-tier facts | Notes |
|---|---|---|---|
| Frontend | Vercel Hobby, project `circuitmind-web` (Next.js) | — | Free tier |
| Build | Vercel Hobby, project `circuitmind-build` (Python function: signature + policy + sandboxed compile; env holds only `BUILD_SIG_KEY`) | Same limits as the API | SECURITY.md §4.1 |
| API | Vercel Hobby, project `circuitmind-api` (FastAPI as a Python function) | Function bundle ≤ 500 MB (Python), max duration 300 s, 2 GB / 1 vCPU **[source: Vercel limits docs, checked 24 Nov]**. Request/response body ≤ 4.5 MB → datasheet library mode (DEPLOY.md §2) | Toolchain ≈ 84 MB + core.a. Each endpoint is one short step; the browser orchestrates the steps |
| Sim + verify | Visitor's browser (Web Worker) | $0 | Same engine and verifier as the CLI |
| Storage | Demo artifacts committed as static JSON; per-run artifacts kept in the browser (IndexedDB) and downloadable as a zip | $0 | No server database |
| Fallback 1 | Render free web service (Docker) | 512 MB, 0.1 CPU, sleeps after 15 min **[verify: no card needed today]** | Compile is sub-second with prebuilt core.a, so 0.1 CPU is acceptable |
| Fallback 2 (live sessions) | Run the API on your laptop + `cloudflared tunnel --url http://localhost:8000` (quick tunnel, no account) | $0 | Point the Vercel UI's `API_URL` at it. Good backup during live demos |

Hosting is decided in S11, after the LinkedIn requirements work locally. That's safe because there are two free fallbacks for the build service (Modal Sandboxes, Render) and a local API + tunnel; S11 caps the attempt at 90 minutes.

## 7. Evaluation (what we will actually claim in 48 hours)

| Item | Size | Report |
|---|---|---|
| Schematic parse vs KiCad ground truth (`kicad-cli sch export netlist --format kicadxml`) | 2 boards × 3 runs | component F1, pin→net accuracy, exact match (yes/no), number of disputed pins |
| Datasheet facts vs ATDF | fields used by codegen (~30) | agreement %, citation validity % |
| Prompts | 6 valid + 4 invalid | compile@1/@3, pass@1/@3. Every invalid prompt must be rejected with a reason |
| Cost / latency | every run | calls, tokens, $, cold/warm seconds |

Always state the sample size. "2/2 boards" is a demonstration, not an accuracy claim. The Uno Rev3 PDF and the OmniSch subset are later steps (see Future scope in README.md).

**Invalid prompts / adversarial cases for the demo:**
- "sine on D2" (no OC function).
- "10 kHz sine on WAVE_OUT" (above the filter and sample-rate limits).
- "PWM on D5" (Timer0 conflict).
- Datasheet for a different part (identity block).

---

## 8. Responsible-AI alignment

Map the design to responsible-AI goals without overclaiming:
- **Human oversight and control:** disputed pins need a person to confirm them, and codegen is blocked until they do.
- **Transparency:** cited facts, a LIMITATIONS.md file, and a signal contract on every report.
- **Reliability and fit-for-purpose:** compile, simulate and measure gates. Nothing is called "verified" without simulator evidence.

---

## 9. Research numbers

| Source | Finding | Status |
|---|---|---|
| Knossos/Ariadne (arXiv 2610.04721) | Node extraction is near-solved (Ariadne macro Node F1 97.8%). Relations and topology are the hard part | **[source]** |
| SGAnalog (arXiv 2610.03934) | Best model reaches 56.1% exact graph isomorphism on 66 tasks. Hiding net labels drops claude-opus-5 from 51.5% to 36.4% | **[source]** |
| OmniSch (arXiv 2604.00270) | On 1,854 real PCB schematics, the best zero-shot LMM (Gemini 2.5 Flash) gets net F1 27.44% vs a human engineer's 98.67%, and graph IoU 0.19 vs 0.87 | **[source]** |
| EmbedBench (arXiv 2506.11003) | 126 cases. DeepSeek-R1 reaches 55.6% pass@1 with schematic info, and 65.1% with RAG + compiler feedback | **[source]**. v3's "checked in Wokwi" isn't stated in the abstract, so don't say it |
| GPT-5.6 vs others on Knossos Circuit Edge F1 (77.0% etc.) | From the v3 report | [verify] against the paper's table before quoting |

**Why OmniSch matters:** the benchmark shows VLMs read real PCB schematics poorly. That's exactly why every stage here is gated by validation.

---

## 10. Build order (what was protected first)

**Order of protection** (cut from the bottom when behind):
1. Core verified loop.
2. Two-board proof (same prompt, different code).
3. Digital square path.
4. Workbench UI on Vercel.
5. Graph and subsystem overview.
6. MCP.
7. Extra waveforms.

## 11. Scaling design (not built)

- **Schematics:** import native EDA netlists where they exist (exact). Keep the VLM for PDFs, scans and legacy boards, always behind the validator and human confirmation. This follows directly from OmniSch and SGAnalog.
- **5,000 datasheets:**
  1. Identity (MPN, package, revision).
  2. Section locate.
  3. Schema extraction with quotes.
  4. Citation check.
  5. Cross-check against machine-readable sources (ATDF for AVR, CMSIS-SVD for Arm, IP-XACT/SystemRDL where silicon teams produce them).
  6. Device-fact store keyed by MPN + revision.

  Retrieval is by part identity first, not vector similarity. Facts are versioned so a datasheet revision invalidates the facts that depend on it.
- **Graph at scale:** the same schema in a graph store across boards, so you can ask "every board where U-type X drives a net with no pull-up".
- **MCP as the interface:** other agents (codegen, bring-up checklists, review bots) query board and device facts with citations, instead of rereading PDFs.
- **Beyond waveforms:** the planner and verifier pattern carries over to bring-up interfaces (I2C, SPI, UART), with protocol-level checks in place of waveform metrics.

---

## 12. Security (summary; SECURITY.md is the source of truth)
- **Method:** STRIDE threat modeling per trust boundary + an OWASP Top 10 for LLM Applications (2025) control map.
- **The critical finding:** the compiler is an execution engine that can read files. It's handled by isolation (secret-free build service) + provenance (HMAC) + a source-policy allowlist + a sandbox + output filtering, **each proven by tests**: 25/25 file-access attacks rejected; legitimate sketches 4/4 compile; with the policy switched off, the sandbox still contains DoS and diagnostic leaks, and the `.incbin` leak shows why the policy is mandatory.
- **Data:** uploads never stored or logged; third-party model consent; public demo data; production keeps the model inside the tenant.

## 13. Risks

| Risk | Mitigation |
|---|---|
| Free Flash quota runs out (20 RPD) | Pre-parse and cache demo boards; Flash-Lite for text and prompt iteration; demo passcode |
| VLM silently miswires a pin | Per-package pin enum, dual view, validator, readiness gate, human confirmation |
| Simulator differs from the datasheet at the extremes | Clamp the LUT; take samples from the write log; per-period edge agreement check; Wokwi cross-check once |
| Analog claim with unknown R/C | Signal contract: report digital only |
| Vercel function can't execute the bundled compiler | Found in S11 (90-minute cap); fall back to Modal Sandboxes, Render free, or the local API + quick tunnel |
| A stranger burns the 20 RPD Flash quota | Static demo artifacts; passcode on live calls; cache |
| Over-claiming research numbers | Cite only section 9 rows marked [source] |
| Generated or tampered code abuses the compiler | SECURITY.md §4.1 (five layers + tests) |
| Proprietary schematic sent to a third-party model | Consent gate; public demo data; production model in tenant (SECURITY.md §4.8) |
| Running out of time | Section 10 cut lines; protect the verified loop first |

---

## 14. Demo walkthrough (2 minutes)

1. Upload Board A + datasheet. Show the parsed components, the one disputed pin, and the confirmation.
2. Show the datasheet evidence: OC1A on PB1, quoted with page numbers, and the ATDF agreement %.
3. Prompt "1 kHz sine on WAVE_OUT". Show the plan: D9 / Timer1 / WGM 5 / M = 68,719,477, plus the rejected D5 (Timer0).
4. Compile, simulate, live plot. Report: f error < 0.001%, NCC 0.9995, THD 1.8%, ISR 115 cycles.
5. **Swap to Board B, same prompt.** The code changes to D3 / Timer2. Still verified.
5b. Prompt "1 kHz square, 50% duty, on the D9 pin" on Board A. The plan switches strategy to Timer1 mode 14 (N = 1, ICR1 = 15999, OCR1A = 7999). Measured 1000.0 Hz / 50.00%.
6. Prompt "sine on D2". Rejected, with the reason.
6b. **Switch to the official Arduino UNO R3 schematic, unmodified.** It finds two programmable ICs and targets the 328P, accepts the resonator, and "1 kHz square on D3" resolves to OC2B from the datasheet even though the drawing's symbol doesn't show it. Say plainly how many pins needed confirmation.
7. Board graph + subsystem overview (the MCP server that would expose it is designed, not built).

### 11.1 Document memory at very large scale, without OCR

**Question:** with petabytes of schematics, datasheets, workflows and diagrams, and no OCR, how does the system know accurately which document is which, and how do we know it's accurate?

**Answer in one line:** the VLM reads each document **once, at ingest**, into a **structured, cited, verified record**. From then on the system remembers by **identity and structure**, never by re-reading pixels, and accuracy is **measured continuously against machine-readable truth**.

| Need | How (what exists in this build → what scales it) |
|---|---|
| **Exact identity** ("is this the same file?") | `sha256` of the bytes is the document ID (`source_manifest`, the datasheet library keyed by sha256). Byte-identical copies dedupe for free, which at PB scale removes a large share of the corpus before any model runs |
| **Semantic identity** ("which board / part / revision is this?") | Pass A + identity (`cm/schematic/identity.py`) extract the title block, part numbers, package and revision into typed fields. The record is keyed by `(board or MPN, revision)`; a new revision gets a new record and invalidates facts that depend on the old one |
| **Document type** (schematic vs datasheet vs workflow vs block diagram) | One cheap classification read per document (Flash-Lite / Gemma class: measured 1.3 s per page for Flash-Lite, ~14K free requests/day for Gemma), into a closed enum with `unknown` allowed. Deep parses run only for types that need them |
| **Content memory** ("which boards use part X on net Y?") | Records are graphs, not text: components, pins, nets, subsystems (`board_graph.json`, NetworkX here → a graph store at scale) linked to device facts by MPN. Questions are answered by graph queries over stored records: deterministic, repeatable, cheap |
| **Same question, same answer** | The content-addressed cache key `sha256(bytes + prompt version + model + schema)` guarantees a document is never silently re-interpreted. A new answer appears only when the prompt, model or schema changes, and then it is a new, versioned record (measured: demo replay = 0 model calls, byte-identical results) |
| **Provenance** | Every field carries its page, quote and evidence kind (`Cite`), and every parse records which model produced each pass (`netlist.stats.models`) |
| **Accuracy you can trust** | (1) **Validators** reject impossible readings: pins outside the package, power shorts, identity mismatches (measured: Gemma invented 12 pins on a 28-pin chip and was blocked). (2) **Two independent reads** + targeted re-query; disagreement → a human confirmation queue, never a guess. (3) **Citations checked against the document's own text layer** for born-digital datasheets (measured 96/96). (4) **Cross-checks against machine-readable sources** (ATDF here, 16/16; IP-XACT, SVD or SystemRDL where a silicon team produces them) |
| **Measuring accuracy at PB scale** | Organisations that hold schematics as PDFs usually also hold the native EDA files (KiCad, Eagle, Altium) for many of them. Those export exact netlists, which is free ground truth. This build does exactly that: KiCad netlists for boards A–E, the Eagle file for the official UNO R3. At scale: a continuously refreshed audit sample per document type and model, with accuracy reported with n, never averaged across models |
| **Why not OCR?** | OCR returns characters without structure: it can't say which pin connects to which net, or what a block diagram means. Character-level retrieval also needs a separate structure layer anyway. The VLM produces the structure directly; the validators, citations and ground-truth audits supply the trust that OCR's character accuracy would not |
| **Cost** | Tiering: hash dedupe → one cheap classification read → deep parse on demand or for high-value types → cache forever. Re-index only on prompt/model upgrades, in batch, and measure the delta before promoting |

**Measured in this build (n stated, small scale):** the UNO R3 MCU parse 28/28 pins on gemini-3.6-flash, full board 36.1 % (n = 299 pins); boards A and B 54/56 each on gemini-3.6-flash; a mixed chain including Gemma 20/56 (blocked by the validator). That gap is why the model order follows measured accuracy, and why every record says which model produced it.

**Honest limits:** a VLM misreads dense real schematics (OmniSch: net F1 27 % for the best zero-shot model on real PCB schematics), so at PB scale the guarantee comes from validation, dual reads, human confirmation queues and ground-truth audits, not from the model. Where native EDA files exist, import them exactly and keep the VLM for the PDFs and scans that have nothing else.

## 15. External programmable IC over I²C (added 28 Nov 2026)

The brief says the schematic has "an active IC on it which is reprogrammable" and asks for "the data sheet of the IC".
When that datasheet is not the microcontroller's but a chip the microcontroller programs over I²C (a waveform
generator, a PWM or clock chip), the firmware still runs on the ATmega328P and its job is to program that chip.
Nothing about a particular chip is in code (`cm/peripheral/`):

| Step | What happens | Model? |
|---|---|---|
| Classify the datasheet | its own text names an I²C interface and a register map and doesn't describe a CPU (and has none of the ATmega328P's timer registers) | no |
| Facts (`facts.py`) | one call (task PER) over ≤ 12 pages → address + strap rule, register map, pins, output pins, the frequency and duty equations, the set-up sequence. Each claim is kept only if its quote is on the cited page AND its value is in the quote ("0x60", "1 MHz", "(PERIOD + 1)", "MODE=0x01"); a sequence with one bad step is dropped whole | 1 call |
| Schematic (`schematic.py`) | Pass A; the part matching the datasheet's device is the chip, a supported microcontroller (the chip or an Uno/Nano/Pro Mini board block, `config/devices.yaml` `boards:`) is its host; B1 + B2 read both parts' nets and are compared pin by pin, C re-asks disputes. The file goes to the model unchanged | ~3-4 calls |
| Plan (`plan.py`) | the chip's SDA/SCL nets must be the host's (A4/A5, PC4/PC5); the address comes from the strap pin's net (ground → the "low" address); PERIOD and COMPARE are solved from the datasheet's equations and the achieved f/duty reported; range checks cite their page; a sine on a digital output is refused | no (the request is read by SPEC) |
| Firmware (`firmware.py`) | a bare-metal TWI master (the Wire library is not on the source policy's include list) rendered from the plan's integers; reads before the first write are gates (identity, ready), writes must be ACKed; lint: no pin driven, address and every write equal the plan | no |
| Verify (`packages/simverify/src/i2c.ts`) | the HEX runs on the simulated ATmega328P; the chip is a register file built from the datasheet's map, attached through avr8js's `TWIEventHandler` (the TWCR hook stays avr8js's). Checks: bus used, address, every step in order with its value, the datasheet equation on the chip's final registers vs the request, no host pin driven, no SPM | no |

Honest limit, stated on the page: the chip's output is *computed* from its datasheet's equations on the bytes it
received, not simulated; status bits the chip would change keep their reset values. Tests: `test_peripheral.py`
(the WFG-100 test datasheet and a made-up PWX-20 with a different address, clock, offsets, byte order and register
names go through the same code), `packages/simverify/test/i2c.test.ts` (wrong address → ADDRESS_WRONG, a skipped
enable → SEQUENCE_WRONG), web `tests/i2c.test.ts`.

## 16. Three more ways a schematic can make a waveform (added 28 Nov 2026)

| Case | How it is found | Plan / firmware | Verified how |
|---|---|---|---|
| **Arduino drawn as one block** (A1 "Arduino Uno R3": D9, A4/SDA, 5V, GND…) | `cm/schematic/board.py`: any listed board name inside the part label; its header pins are read by the same two passes and compared, then mapped to the ATmega328P's pins as wired on that board (pins_arduino.h); only the output and supply pins are critical to the gate | the normal planner on the mapped pins; the clock is the board's documented crystal, labelled "board definition, not drawn"; a 3.3 V / 8 MHz label is refused | as for a drawn chip |
| **Amplifier after the RC filter** (op-amp, LM386…) | `plan.amp_stages`: an IC (not the MCU, 3+ pins) with a pin on the filter node (or one series R/C away) and a pin named OUT/VOUT/OUTA becomes an output candidate | the request may name the amp's output; the firmware drives the filter node | verified at the filter node; the plan says the amplifier isn't modelled and no gain or amplitude is claimed at its output |
| **Resistor DAC on port pins** (R-2R, binary-weighted, imperfect ladders) | `cm/graph/dac.py`: nodal analysis (numpy) of the drawn resistors, each port pin a 0 / VCC source; a net where ≥ 4 pins of one port contribute weights that roughly double is a DAC output (a plain chain of equal resistors is not) | strategy `r2r_dds`: Timer1 CTC compare ISR at 50 kHz, 32-bit phase accumulator, 256 PORT bytes chosen from the SOLVED weights (so a 30 %-off ladder still makes the right wave); template only, never model-written | the simulated ATmega328P's PORT writes become the network voltage (ideal, unloaded; said on the page): frequency, NCC, THD, amplitude; register read-back; only the DAC pins may be outputs |

Suggestions and tips use the same candidate list, so they cover these paths: any shape on a DAC output, the amp's output
net, the board block's pins; each suggestion is re-planned by the deterministic planner and only runnable ones are shown
(`tests/test_suggest_paths.py`: six wrong requests per path, with the model down and with a model proposing junk).
