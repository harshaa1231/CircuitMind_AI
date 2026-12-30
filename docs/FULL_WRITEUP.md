# CircuitMind: the full write-up

> This is the long version. The five-minute summary is the [README](../README.md).

**Schematic + datasheet + one sentence in. Compiled Arduino firmware out, proven right in a simulator.**

CircuitMind reads a raw circuit schematic and the datasheet of the programmable chip on it, with a vision-language model (**VLM**) and **without OCR or any image processing**. You then ask for a waveform in plain English ("a 1 kHz sine on WAVE_OUT"). It plans the timer and register settings with ordinary code, writes and compiles the firmware in a sandbox, runs it on a simulated ATmega328P in your browser, and measures the result against explicit gates. Only then does it say *Verified*. When it can't be sure, it asks a question or refuses and gives the reason. It never guesses.

**Try it**

- **Live app:** https://circuitmind-web.vercel.app (upload your own schematic and datasheet, or none for an ATmega328P)
- **Demo, instant:** https://circuitmind-web.vercel.app/demo (saved runs on six boards, including the official Arduino Uno R3 schematic; the firmware is simulated again in your browser, with no model calls)
- Live runs use a shared free model quota. A first read of a new document can take a minute or more, and the number of live runs per day is limited. You can paste your own Gemini or Claude key on the Live page to use your own quota.

**Core idea:** the model reads, ordinary code decides, a simulator proves.

## Contents

1. [The problem](#1-the-problem)
2. [The assumptions I made](#2-the-assumptions-i-made)
3. [A worked example](#3-a-worked-example)
4. [Architecture](#4-architecture)
5. [Decisions and the reasoning behind each](#5-decisions-and-the-reasoning-behind-each)
6. [Models: why Gemini, why a fallback chain, and what I would change](#6-models-why-gemini-why-a-fallback-chain-and-what-i-would-change)
7. [How it works without OCR](#7-how-it-works-without-ocr)
8. [How we define and measure success](#8-how-we-define-and-measure-success)
9. [Status: what works end to end](#9-status-what-works-end-to-end)
10. [Using it](#10-using-it)
11. [Where it helps](#11-where-it-helps)
12. [Scope and limitations](#12-scope-and-limitations)
13. [Future scope](#13-future-scope)
14. [About the author and positioning](#14-about-the-author-and-positioning)
15. [Repository map, rules and third-party inputs](#15-repository-map-rules-and-third-party-inputs)

---

## 1. The problem

Bringing up a board means reading two documents together: the **schematic** (what is wired to what) and the **datasheet** (what each pin and register does). Firmware that makes a chip produce a given signal depends on both. Which pin has a timer output? Which prescaler gives this frequency? Is there an RC filter on the output, and what are its values? Getting any of these wrong gives firmware that compiles and runs but does the wrong thing, sometimes on the wrong pin.

We set ourselves this problem:

> Take any raw schematic that has a reprogrammable IC on it. Take that IC's datasheet. Parse the schematic with a vision-language model, not OCR or image processing. Parse the datasheet. Take a plain-English requirement, generate code, and use a simulator to check that the waveform is right. Start with Arduino.

Three things make it hard, and they shaped every decision below:

1. **Schematics are pictures.** There is no reliable text to parse, and the usual shortcut (OCR plus rules) is fragile on drawings. We decided up front not to use it.
2. **Models misread, differently on different days.** A vision model that is right 95 % of the time is still wrong about a pin often enough to matter. A wrong pin can produce firmware that "works" on the wrong output. So *trust in what was read* matters more than reading.
3. **"The code compiled" proves nothing about the waveform.** The output has to be measured against the request.

## 2. The assumptions I made

The problem statement is a paragraph. Before writing code I wrote down what it leaves open and the assumption I would make for each, so that each one could be tested later. The decision log in [ARCHITECTURE.md](../ARCHITECTURE.md) (section 0) records 25 revisions to my first plan, almost all of them because a measurement contradicted an assumption.

| What the statement leaves open | The assumption I made | What happened |
|---|---|---|
| Who is the user? | A firmware engineer bringing up a board, so the output is code plus its evidence, not a design review | Kept |
| What is "the reprogrammable IC"? | The microcontroller on the board (an ATmega328P on an Uno), making the waveform with its own timers | **Too narrow.** Testing with schematics where an Arduino drives a separate waveform chip showed that reading is just as valid. I widened it to resistor DACs, amplifier stages and external I²C chips. SPI and DDS chips are still refused |
| Does "any schematic" mean any? | No. One MCU family at one clock (ATmega328P at 16 MHz), and everything else refused with a reason. A narrow scope that is verified beats a wide one that is guessed. The tool must also check that a programmable IC is there at all, not assume one | Kept. Tested with a board that has no MCU, a wrong chip, an STM32 and an ESP32 |
| Which waveforms? | Sine, square (with duty), triangle and sawtooth, one fixed waveform per firmware | Kept. Amplitude, sweeps and button modes are asked about, never silently dropped |
| What does "right" mean? | Numbers, fixed before building: frequency within 0.5 %, shape correlation at least 0.98, sine THD at most 5 %, amplitude within 3 %, registers matching the plan. The gates are configuration | Kept. Measured values sit well inside them |
| Where do datasheet facts come from? | The PDF is the source. Microchip's machine-readable device file is only a cross-check, so the pipeline still works for chips that have none | Kept. The cross-check agreed on 16 of 16 registers |
| What may the model do? | Read only. Decisions, arithmetic and the verdict are code. Unknown stays unknown | Kept. It is the main design principle |
| What resources do I have? | No budget for paid model APIs, so free tiers only and no card. A paid key only if a visitor brings their own | Shaped the whole model strategy ([section 6](#6-models-why-gemini-why-a-fallback-chain-and-what-i-would-change)) |
| How far do I trust the simulator? | It is evidence, not truth: simulated, not measured. Anything we don't simulate is labelled modelled | Kept. A real-hardware comparison is the third item of future scope |

**Where measurement beat my assumptions:**
- I estimated the sine's interrupt routine at 50 to 70 clock cycles. Measured: 115.
- I estimated harmonic distortion under 1 %. Measured: 1.84 %.
- My first plan said not to call Arduino's `analogWrite()` because it switches Timer1 back to phase-correct mode. That was wrong: Arduino's `init()` already presets Timer1 to phase-correct at prescaler 64, and it is `analogWrite(0)` and `analogWrite(255)` that clear the output-compare bits. The lint rules now encode the correct fact.
- I planned to rebuild the analog waveform from the pin's edges. That gave a shape correlation of 0.979 to 0.986; rebuilding it from the compare-register write log gave 0.9995.

---

## 3. A worked example

Input: a KiCad schematic (an ATmega328P drives pin D9 through a 1 kΩ / 100 nF RC filter onto a net called `WAVE_OUT`), Microchip's ATmega328P datasheet, and the request `1 kHz sine on WAVE_OUT`.

| Step | What happens | Evidence shown |
|---|---|---|
| Read | The model finds D9 → R1 → `WAVE_OUT` → C1 → GND, and the 16 MHz crystal. A second, independent reading is compared pin by pin. | Per-pin netlist with where each answer came from |
| Facts | D9 is PB1, which is the OC1A timer output (datasheet), with the register fields to program. Each fact carries a quote that is verified on its cited page. | Citations with page numbers |
| Plan | Analog output through the RC filter, so a direct-digital-synthesis sine on a 62.5 kHz PWM carrier: tuning word M = round(1000 · 2³² / 62500) = 68,719,477. The filter's cutoff (1.59 kHz) is checked against the carrier. | The plan with every number and why |
| Code | A sketch with a 256-entry sine table in flash memory and a Timer1 interrupt, linted, signed, and compiled by avr-gcc 7.3.0 (the version Arduino ships). | Source with explanations, lint results |
| Prove | The HEX runs in a simulator in your browser. The output is rebuilt through the RC model, then measured. | Measured: 1000.0027 Hz, shape correlation 0.9995, THD 1.84 %, amplitude 2.106 V; registers match the plan bit for bit |

Ask for something the board can't do and the answer changes shape rather than quality. "10 kHz sine" is refused with the physics (an RC filter on a 62.5 kHz carrier tops out near 2 kHz). "A sine on D2" is refused because D2 has no timer output. An untraced crystal produces a question with a button, not an assumption.

## 4. Architecture

### System

```mermaid
flowchart LR
  subgraph Browser["Browser (Next.js on Vercel)"]
    UI["Workbench UI"]
    SPLIT["Split multi-page PDFs<br/>(page bytes copied, never rendered)"]
    SIM["Web Worker<br/>avr8js simulator + TypeScript verifier"]
  end
  subgraph API["API (FastAPI on Modal)"]
    ROUTE["Page router"]
    READ["Schematic reader<br/>passes A / B1 / B2 / C"]
    DS["Datasheet extractor<br/>quote-checked facts"]
    PLAN["Planner + readiness gate<br/>deterministic, no model"]
    GEN["Firmware generator<br/>lint + HMAC signature"]
  end
  subgraph BUILD["Build service (Modal)"]
    POL["verify signature, source policy,<br/>sandboxed avr-gcc 7.3.0"]
  end
  MODELS[("Vision-language models<br/>free Gemini tier, or the visitor's own<br/>Gemini / Claude key")]
  UI --> SPLIT --> ROUTE --> READ
  UI --> DS
  READ --> PLAN
  DS --> PLAN
  PLAN --> GEN
  GEN -- "signed sketch" --> POL
  POL -- "HEX" --> SIM
  SIM -- "verify/v1 report" --> UI
  ROUTE -.-> MODELS
  READ -.-> MODELS
  DS -.-> MODELS
  GEN -.-> MODELS
```

The build service holds **no model keys** and compiles only code the API has signed. The API never compiles anything. The verdict is computed in the visitor's browser from the simulated chip, not typed in by the UI.

### One run, with its gates

```mermaid
flowchart TD
  IN["Schematic + datasheet + request"] --> A["Pass A: list the parts"]
  A --> ID{"Is there a programmable IC that<br/>matches the datasheet?"}
  ID -- "no / wrong chip / unsupported" --> STOP1["Refuse with the reason<br/>(after 1 model call)"]
  ID -- yes --> RD["Two independent readings:<br/>B1 pin to net, B2 net to pins"]
  RD --> REC["Compare pin by pin"]
  REC -- "disagree" --> C["Pass C: re-ask only the disputed pins"]
  C --> REC
  REC --> VAL["Validate: pins exist in the package,<br/>no power shorts, floating nets"]
  VAL --> SPEC["Read the request into shape,<br/>frequency, duty, output"]
  SPEC --> PL["Plan: pin, timer, prescaler, DDS word, RC check<br/>(plain maths from cited facts)"]
  PL --> GATE{"Readiness gate:<br/>output, power, clock pins certain?<br/>clock = 16 MHz?"}
  GATE -- "unsure" --> ASK["Ask a question with buttons<br/>or refuse with the reason"]
  GATE -- ready --> CODE["Generate firmware<br/>(model draft, or labelled template)"]
  CODE --> LINT{"Lint rules pass?"}
  LINT -- no --> REP["Repair loop, max 3, then template"]
  REP --> LINT
  LINT -- yes --> SIGN["HMAC-sign the sketch"]
  SIGN --> COMP["Build service: policy, sandbox, avr-gcc"]
  COMP --> RUN["Simulate on avr8js<br/>(Web Worker, 16 MHz)"]
  RUN --> JUDGE{"Two judges:<br/>measured waveform within gates<br/>AND registers match the plan?"}
  JUDGE -- yes --> OK["Verified"]
  JUDGE -- no --> FAIL["Failed with the failing check<br/>(then repair, max 3)"]
```

### The stages in detail

| Stage | Code | Produces | Model? | If it fails |
|---|---|---|---|---|
| Page routing (multi-page PDFs) | browser (pdf-lib), `cm/schematic/router.py` | a page map and the pages to read | a cheap model sorts pages, code chooses | one question (which chip) or a refusal |
| Chip identity | `cm/schematic/identity.py`, `config/devices.yaml` | the target chip, or a stop | no | refuse: no programmable IC, wrong chip, unsupported chip |
| Schematic reading | `cm/schematic/passes.py`, `reconcile.py`, `validate.py` | `netlist/v1`: components, pins, nets, disputes | yes: passes A, B1, B2, C | disputed pins become a question |
| Datasheet facts | `cm/datasheet/` (`locate`, `extract`, `citations`, `facts`, `atdf`) | `device_facts/v1`: pins, registers, rules, each with a verified quote | yes: 1 to 3 calls | an unverified fact is dropped; a missing fact that the plan needs blocks the run |
| Board graph and subsystems | `cm/graph/` | `board_graph/v1`, `subsystems/v1`: clock, RC filters, resistor DACs | no | the plan falls back to what is known |
| Request reading | `cm/planner/spec.py` | `spec/v1`: shape, frequency, duty, output | a text model, with a rule-based fallback | a clarifying question |
| Plan and readiness gate | `cm/planner/plan.py`, `strategies.py`, `gate.py` | `plan/v1` with the reason for every number | no | ask or refuse, with the reason |
| Firmware | `cm/codegen/` and `firmware/templates/` | `codegen/v1`: a signed sketch, lint results, explanations | a text model drafts; a labelled template is the fallback | repair loop, at most 3, then the template |
| Build | `services/build/`, `cm/security/policy.py` | `build/v1`: the HEX, or filtered diagnostics | no | diagnostics about the sketch only |
| Simulate and verify | `packages/simverify/` | `verify/v1`: every metric with its gate and method | no | the failing check, then repair |

Every artifact has a schema ([CONTRACTS.md](../CONTRACTS.md)) and is validated at each boundary, so a malformed model answer is rejected where it enters, not three stages later.

---

## 5. Decisions and the reasoning behind each

**D1. The model reads; code decides.**
Everything that needs judgment about a picture goes to a vision-language model. Everything that has a right answer (which timer, which prescaler, which tuning word, whether the filter will smooth the carrier, pass or fail) is ordinary, tested code. *Why:* arithmetic and rule application are exact and repeatable in code and unreliable in a model; reading a messy drawing is the reverse. *Trade-off:* more code to write and test; in return a wrong waveform can always be traced to a specific, inspectable step.

**D2. No OCR, no image processing on the schematic (see [section 5](#7-how-it-works-without-ocr)).**
The file's bytes go to the model unchanged. *Why:* OCR plus rules is brittle on drawings (rotated text, symbols, connectivity that is implied by lines rather than written), and it would put our own parser between the user's drawing and the truth. A vision-language model sees the drawing the way an engineer does.

**D3. Read the schematic twice, in two different ways, and compare.**
Pass B1 lists, for each pin, which net it is on. Pass B2 lists, for each net, which pins are on it. They are independent views of the same drawing. A pin on which they agree is *known*. A pin on which they disagree is re-asked in a narrow follow-up (Pass C, at most 8 pins). If it is still unclear it stays *ambiguous* and the readiness gate asks the person, but only about pins on the output, power or clock path of the target chip. *Why:* one reading can't tell you when it is wrong; two disagreeing readings can. *Trade-off:* more model calls per run (typically about 5 for a one-page schematic).

**D4. "Unknown" is a valid answer and is never filled in.**
Every field that comes from a model is `known`, `unknown`, `ambiguous` or `not_applicable`. Tests check that an unknown stays unknown even when filling it would make a test pass. *Why:* a confident wrong value is worse than a question.

**D5. Every datasheet fact must carry a quote that is checked on its page.**
For each register, pin and rule, the model returns a verbatim quote and a page. Our code checks, against the page's own text, that the quote is really there (for tables: the cells appear in order within a short window; for figures: the caption is on the page and the value appears among the figure's labels). A fact that fails is dropped and listed, never used. Pin names read from a figure are additionally cross-checked against Microchip's machine-readable device file (ATDF). *Why:* this stops the model inventing an address or a bit. *Limit:* it proves the quote exists on the page, not that the page is the right one to rely on.

**D6. A deterministic planner and a readiness gate sit between reading and writing code.**
The planner picks the strategy from the *request and the circuit*: a sine, triangle or sawtooth needs a filtered output (direct digital synthesis on a PWM carrier through the RC); a square wave uses the timer's own PWM (Timer1 mode 14 or Timer2 mode 7). The gate refuses or asks if the output, power or clock pins are uncertain, the chip is not the datasheet's chip, or the clock is not 16 MHz. *Why:* the firmware's timing assumes 16 MHz and the simulator runs at 16 MHz; a missing crystal would "verify" while being wrong on the real board, so the system asks.

**D7. Firmware is untrusted, even though we asked for it.**
Generated code passes lint rules that encode hard-won AVR facts (assign `TCCRnA/B` with `=` because Arduino's `init()` presets Timer1/Timer2; set the DDR bit; never call `digitalWrite` on a timer pin; table in `PROGMEM` clamped to 1..254; write the TOP register before starting the clock; no delay or Serial in an interrupt). Code that fails lint is never signed. Only HMAC-signed code reaches the compiler, then a source policy (an allow-list of includes and directives, banned identifiers such as `asm`), then a sandboxed `avr-gcc` with resource limits and a clean environment. *Why:* we proved that a C++ sketch can read arbitrary files through `#include` errors, digraphs, line splices, `#import` or `.incbin` and leak them into the output. See [SECURITY.md](../SECURITY.md).

**D8. Prove it in a simulator with two independent judges.**
The HEX runs on avr8js (an AVR instruction simulator) in a Web Worker. Judge 1 measures the waveform: frequency, shape correlation against the ideal, harmonic distortion, amplitude, carrier, interrupt time. Judge 2 reads the timer and port registers back from the simulated chip and compares them with the plan bit for bit. It also fails firmware that sets any pin other than the planned one as an output, or executes self-programming instructions. *Why two:* a waveform can look right for the wrong reasons, and registers can be right while the output is wrong.

**D9. Rebuild analog signals from the compare-register write log, not from pin edges.**
avr8js 0.21.1 can hold a fast-PWM pin high for a whole period at small compare values. Drawing the sine from the pin would show a defect that isn't in the firmware, and "fixing" the firmware to hide it would be wrong. The simulator wraps the timer's write hook (never replaces it) and the analog trace is reconstructed from the writes through a first-order RC model. The verifier is a TypeScript port validated against a Python oracle (24 agreement tests).

**D10. Ask rather than guess, and always offer a way forward.**
Stops come with a reason in plain words and a button (pick the chip, confirm the clock, pick the output, or a change to the request). When a request can't run, three suggested requests are offered; each is re-planned by the deterministic planner first, so a suggestion is never something that would also fail. This holds on every output path (PWM pin, RC-filtered pin, amplifier stage, resistor DAC, external chip).

**D11. Cost and reliability are designed in, not bolted on.**
All model calls go through one function that caches validated answers by `sha256(input bytes + prompt version + model + schema version)`, counts calls, and caps a run at 12. Files are never stored, only validated answers (kept 7 days). Models are a fallback chain (seven Gemini-family models for vision, a one-retry rule, then the next model), so a busy or out-of-quota model slows a run instead of ending it. Free tiers are the default. A visitor can paste their own Gemini or Claude key: that run then uses *only* that provider, and the key is held for the one request, never stored or logged.

**D12. Multi-page documents are routed, not dumped.**
A real PDF can be 60 pages of several boards. The browser splits it into one-page PDFs (page bytes copied, nothing rendered). A cheap model sorts pages 8 per call. Deterministic code then picks the target chip's sheets by following net labels outward (never power or ground names, which link every board), asks one question when several chips match, and reads at most six pages in depth. *Result seen live:* a 60-page document verified after reading 3 pages.

**D13. Datasheets are located in the browser, extracted from a page subset.**
The browser finds the register and pinout pages from the datasheet's own text layer and sends at most 12 pages. A 600-page datasheet then costs about the same as a 10-page one. The model is given the PDF pages together with the text our server extracted from them, so tables and figures are read as the page shows them.

**D14. Never show illustrative data.**
Every number, waveform, citation and page in the UI comes from an artifact produced by a real run, or from the committed demo cache labelled "cached". Template-written code is labelled as such. Modelled parts (a chip or amplifier we don't simulate) are labelled as modelled. What hasn't run says "not run".

**D15. Separate the builder from the thinker.**
The API holds the model keys and never compiles. The build service compiles and holds only the signing-verification key. If the compiler sandbox were ever escaped, there is nothing to steal there. Hosting is a static site (Vercel) plus two small, scale-to-zero services (Modal) under a hard monthly spend cap.

## 6. Models: why Gemini, why a fallback chain, and what I would change

I built this with no budget for paid model APIs. I treated that as a design constraint instead of an apology: free tiers only, no card, and a design that survives the weaknesses free models have.

| Option | Why it was considered | Decision |
|---|---|---|
| Build or fine-tune a vision model | The highest ceiling | No. It needs a labelled schematic-to-netlist dataset and GPUs, which I did not have, and it is not what the problem asks for |
| **Gemini free tier** | Free with no card; reads a PDF natively (so I never rasterize, which keeps the no-image-processing rule intact); structured output with enums; nothing to host | **Yes, the default**, as a chain of seven models because each has its own small daily quota |
| Open models through free hosts | Free | Not the default: image input only, so a PDF would have to be rasterized; reliability unproven. Planned as a measured comparison, not yet run |
| Self-hosted open weights | Privacy and no per-call cost | No free GPU host for a public demo |
| Free text models (Groq, OpenRouter) | A fast fallback | Text steps only (reading the request, drafting code, suggestions). **Never sent a file** |
| Claude, with the visitor's own key | Steadier on dense schematics | Optional and billed to the visitor. Sonnet 5.5 only, because Haiku misread a dense Nano-class board. All Claude testing for this project cost about $1.50 |
| A tenant-hosted frontier model, or an open model fine-tuned on an organisation's own EDA exports | What I would do in production | Not built (future scope) |

**How the chain works.** Every model call goes through one function. It tries the models in order of measured accuracy, waits once for three seconds on a busy answer, and moves on after an out-of-quota error, a timeout or an answer that fails its schema. Each pass records which model produced it. Validated answers are cached by the file's bytes, so re-running the same file costs no model calls. A run is capped at 12 calls. A visitor's own key is sent for that one request, used for that provider only, and never stored or logged.

**What free models cost, measured.**
- Fallback models read worse. On board D the fallback models missed one connection (52 of 56 pins). A mixed chain that included Gemma scored 20 of 56 pins on one board and was blocked by the validator; in a separate case Gemma invented 12 pins on a 28-pin chip, which the validator also blocked.
- Readings vary between runs: in live testing a chip's printed name was read in one run and missed in another. Identification therefore no longer depends on the name alone: it falls back to matching the drawn pins against the datasheet's pin table, then to asking.
- A first read of a new document can take minutes when a model is busy.

**Why it was still the right call.** Every one of those failures ended as a question, a refusal or a blocked run, never as a false *Verified*, because the architecture does not trust the model (decisions D1 to D6). A weaker free model costs time and extra questions, not correctness. And because the model is a replaceable component behind one adapter, a stronger model is a configuration change that the evaluation can then measure.

---

## 7. How it works without OCR

The rule is binding and enforced by tests, not just stated:

- **The schematic's bytes go to the model unchanged.** PDF as `application/pdf`; PNG or JPG as they are. Our server code only checks magic bytes, size, and sha256. A test asserts that the bytes sent equal the bytes uploaded.
- **No schematic code can import an OCR, imaging or PDF-reading library.** An AST test fails the build if anything under `services/api/cm/schematic/` imports `fitz`, `pymupdf`, `pdfplumber`, `pdfminer`, `pypdf`, `PIL`, `cv2` or `pytesseract`. That includes the schematic PDF's embedded text layer, which a KiCad export carries; reading it in code would be parsing the schematic without the model.
- **The one transformation** is splitting a multi-page PDF into page-sized PDFs in the browser, copying page objects. Nothing is rendered, cropped, thresholded or read. The browser's preview of a schematic is display only and feeds nothing.
- **Datasheets are different, and the line is drawn precisely.** The no-OCR rule is about the schematic. For datasheets the model still reads the page itself (PDF pages go to it). Our code uses the datasheet's embedded text for two supporting jobs only: finding which pages to send, and checking that each returned quote really appears on its cited page. A scanned page with no text layer cannot be quote-checked, so its values need a second source before they are used.

Why this matters beyond a rule: it keeps the failure analysis honest. When a pin is wrong, the cause is the model's reading (which we can compare, re-ask, and measure), not a hidden preprocessing step.

## 8. How we define and measure success

Success has four layers. A product that is only good at the first can still be dangerous, so the second matters most.

| Layer | Question | Target |
|---|---|---|
| 1. Faithful reading | Does what the model read match the drawing and the datasheet? | High pin accuracy, and no critical errors that go unnoticed |
| 2. Safe decisions | When the system says *Verified*, is it right? When it can't be sure, does it say so? | **0 false passes** (any is a P0). Every impossible or unclear request ends in a refusal or a question with a reason |
| 3. Correct output | Does the measured waveform match the request? | Frequency within 0.5 %; shape correlation at least 0.98; harmonic distortion at most 5 % (sine); amplitude within 3 % of the prediction; registers match the plan with 0 bits off; no unplanned pin driven; no self-programming instruction |
| 4. Usable | Does a person get a result or a clear reason in one run, and can they recover from a stop? | Few model calls per run, bounded cost, every stop has a reason and a next step |

### How we measured it

- **Expected outcomes are written before running.** Evaluation scripts state the expected result in the code first. Two expectations were wrong on the first run and were corrected *with a comment saying so* (a 15.9 kHz filter that was expected to pass and let the carrier through; "sine on D9" with labels removed).
- **Zero-call evaluation** (`eval/zero_call.py`): the KiCad ground-truth netlist of board A is mutated in code (output moved to another pin, crystal changed to 8 or 20 MHz, RC values far from the carrier, labels removed, extra parts added, the same circuit drawn as three hierarchical sheets), and each variant runs through the real pipeline with the model removed. Metamorphic checks confirm that moving the output pin changes only the pin, timer and register fields of the plan.
- **Ablations:** switch a safety layer off and record what then slips through, to prove the layer earns its place.
- **Fault injection:** timeouts, malformed model output, quota errors, and cancelled jobs.
- **Real model answers as test fixtures.** Hand-written fakes of a model answer test your idea of the model, not the model. Saved real answers (gemini-3.6-flash) from live runs are regression fixtures; two of them caught a bug the hand-written ones had hidden.

### What was measured, with its sample size

| Measure | Result | n and caveat |
|---|---|---|
| False-pass rate | **0** of 19 mutation cases; **3 of 3** planted-bug firmwares rejected by the verifier (a missing DDR bit, a compound assignment on the timer register, a doubled tuning word; they fail as `PIN_NOT_DRIVEN`, `CARRIER_WRONG` and `FREQ_WRONG`) | 19 and 3. Zero-call, 28 Nov 2026. The absence of a false pass in 19 cases is not a proven rate |
| Feasible requests that end *Verified* | **23 of 23** (3 analog shapes at 50 Hz to 2 kHz; square waves 50 Hz to 2 kHz; duty 10, 25, 50, 75 %). Measured frequency error was under 0.01 % in most cases, shape correlation 0.9934 to 0.9998 | 23 requests on one board design |
| Impossible or unclear requests that end in a refusal or a question | **5 of 5** coverage cases (10 kHz sine, 0.1 Hz square, an ECG shape, a button-cycled sequence, "1 V peak-to-peak"); **19 of 19** zero-call cases ended as designed | Includes refusing a sine on a pin without a timer, a Timer0 pin, an 8 MHz or 20 MHz crystal, and a filter that can't smooth the carrier |
| Demo boards, replayed with a fresh simulation in a browser | **14 of 14** requests gave their designed outcome, median 0.2 s to outcome, slowest 0.6 s | 14 requests, 6 boards; run on 28 Nov 2026 |
| Schematic reading: pin-to-net accuracy | Board A **54/56** pins (96.4 %, edge F1 0.933). Board B **56/56** after the system asked a person to confirm 2 uncertain pins. Board D **52/56** (92.9 %, edge F1 0.891), read by fallback models, which missed one connection; the run was refused, not guessed. Board C stops by design at the chip-identity check | 56 pins per board, 3 boards, scored against KiCad ground truth by `cm/schematic/score.py`. **These are development boards**, not hidden ones. Component-level F1 was 0.74 to 0.77 and we have not broken that down |
| A dense real design | The official Arduino Uno R3 schematic: the microcontroller's own pins **28 of 28** and the 9 key pins **9 of 9**, but only **36.1 %** edge F1 over the whole board (299 pins). In the saved demo reading, 69 pins were left in dispute instead of guessed, and the three requests on that board verified | 1 board, one model run. This is the honest picture of dense real designs: the system only needs certainty on the pins that matter, and asks about those |
| Datasheet extraction | **96/96** facts passed the quote check; **16/16** registers agree with Microchip's device file; **60/60** package pins corroborated | 1 datasheet (ATmega328P). The quote check proves the quote exists on the cited page, not that the fact is correct |
| Tests | 382 backend, 52 simulator, 25 web unit, 18 browser end-to-end, plus a compiler attack suite (25 attack files and 1 denial-of-service case; 0 failures) | Backend, simulator and web unit counts re-run on 30 Dec 2026 from a clean copy of this repository; end-to-end last run 28 Nov 2026 |
| Resistor DAC and external I²C chip paths | A 500 Hz sine on a 6-bit R-2R ladder: THD 0.45 %, shape correlation 0.9998; a ladder with one resistor 30 % off still verifies; firmware at the wrong frequency or driving an extra pin is rejected. An I²C chip's 10-step set-up sequence is checked in order at the planned address | Simulated fixtures, 1 design each; the chip/ladder is modelled from its datasheet or drawn resistors, not simulated, and the report says so |
| Calls and cost | About 8 model calls for a new document, about 2 for a new request on files already read; hard cap 12; all Claude testing for the project cost about $1.50 | Observed in run logs, not a benchmark |

### What was *not* measured (stated before anyone asks)

- **Accuracy on documents we haven't seen.** Live tests on unseen documents found 13 bugs in one afternoon and three more on external-chip tests, all fixed with regression tests, none ending in a false "Verified". But we have no pass rate across a held-out set. This is the most important missing number (see [Future scope](#13-future-scope)).
- **Agreement with real hardware.** Everything is simulated. A simulator is not a bench measurement.
- **Reliability under real use:** no uptime history, no alerting, a free-tier model quota that varies by day, and a cold start of about 12 seconds on the API.
- **User outcomes:** no study of whether engineers get to a working board faster.

## 9. Status: what works end to end

| Capability | State | Evidence |
|---|---|---|
| Upload, read, plan, code, compile, simulate, verify, on a public site | **Working** | Deployed on Vercel and Modal; 14 of 14 demo requests gave their designed outcome in a browser |
| Multi-page documents and the page router | Working | A 60-page document verified after reading 3 pages; a 10-page document with six ATmega328P boards asked one question |
| Datasheet upload with quote checks | Working | 96 of 96 facts passed; 16 of 16 registers agree with the device file |
| Sine, triangle, sawtooth through an RC filter; square waves on timer pins | **Working** | 23 of 23 feasible requests verified |
| Arduino drawn as a board block; amplifier stage; resistor DAC | Built and tested on fixtures and in the simulator. **Not yet tested on a new live schematic of that kind** | `services/api/tests/test_board_block.py`, `test_dac.py`, `packages/simverify/test/dac.test.ts`; design in [ARCHITECTURE.md](../ARCHITECTURE.md) section 16 |
| External I²C chip from its datasheet | Built and tested offline, using real model answers saved from live runs. **A complete live run on this path has not been confirmed** | Backend and simulator tests |
| Suggested requests and plain-word advice | Working on every path above | Tests that type six wrong requests per path and require runnable suggestions |
| Visitor's own Gemini or Claude key; save and replay a run | Working | Browser tests |
| Compiler isolation | Working | 25 attack files and 1 denial-of-service case, 0 failures |
| Monitoring, alerts and visit analytics | **Not built** | A single maintainer on free tiers |
| SPI or DDS chips (for example the AD9833), I²C DAC chips, PWM chips with a fixed duty denominator | **Not built.** Refused with the reason | [Future scope](#13-future-scope) |
| MCP server for board and device facts; any real-hardware measurement | **Not built** | [Future scope](#13-future-scope) |

---

## 10. Using it

### On the web

1. Open the live site. **Demo** replays saved runs on six boards (including the official Arduino Uno R3 schematic), instantly, with the firmware simulated again in your browser. **Live** accepts your own files.
2. Drop a schematic (PDF, PNG or JPG, up to 15 MB) and, optionally, the datasheet. For an ATmega328P with no datasheet, built-in cited facts are used.
3. Type a request, in plain words or with numbers ("something slow and smooth for the speaker", "1 kHz sine on WAVE_OUT"). Grey text completes as you type; Tab accepts.
4. Answer any question it asks (which chip, which output, confirm the 16 MHz clock), or click a suggested request.
5. Read the result: the plan and why, the code with explanations and citations, and the live scope with the verifier's measurements.
6. **Save** a run to replay it later with no model calls.

Optional: paste your own Gemini or Claude key on the Live page. That run uses only your provider and bills to you.

### Locally

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
scripts/fetch_inputs.sh                      # Microchip's datasheet (not redistributed here); checks its sha256
npm --prefix reference ci && npm --prefix packages/simverify ci && npm --prefix packages/simverify run build
make test                                    # backend + compiler attack suite + simulator
make dev-api                                 # API on :8000  (copy .env.example to .env for live model calls)
npm --prefix frontend/web ci && npm --prefix frontend/web run dev    # workbench on :3000
./cm run --board demo_a --prompt "1 kHz sine on WAVE_OUT"            # the whole loop on the command line
```

Compiling needs `avr-gcc` 7.3.0 exactly as Arduino ships it (`arduino-cli core install arduino:avr@1.8.8`), then `toolchain/build_core.sh`. Use that version, not a newer Homebrew one: the goldens are measured against it.

### Through the API

| Endpoint | Purpose |
|---|---|
| `POST /parse/triage`, `/parse/select` | Sort a multi-page PDF; pick the target chip's pages |
| `POST /parse/datasheet/locate`, `/parse/datasheet/extract` | Find and extract datasheet facts |
| `POST /parse/schematic`, `/confirm` | Read the schematic; apply a person's answer for a disputed pin |
| `POST /plan`, `/suggest`, `/suggest/tips` | Plan a request; runnable alternatives; plain-word advice |
| `POST /generate`, `/repair` | Firmware, with lint and signature |
| `GET /jobs/{id}`, `POST /jobs/{id}/cancel` | Long model work runs as jobs the page polls |

Every artifact has a schema in [CONTRACTS.md](../CONTRACTS.md). There is no compile endpoint on the API by design.

## 11. Where it helps

These are potential uses, not validated with customers.

- **Firmware bring-up teams** that start from a schematic and a datasheet. The plan, the cited registers and the verified firmware are a first, checked draft with the reasoning attached, instead of a blank file.
- **Regression checks when a schematic changes.** Re-run the same request on a revised board. If a pin or a filter changed, the plan's pin, timer and register fields change and the verdict says whether the firmware still holds. We use exactly this idea (moving the output pin) in our own evaluation.
- **Test and QA benches** that need a known waveform from an Arduino-class controller or a waveform chip, without hand-deriving timer registers each time.
- **Teaching.** Every number in a plan is explained with its source and its alternatives (what was rejected and why), so it works as a worked example of reading a datasheet.
- **Any team that must trust model-read documents.** The pattern is reusable beyond this domain: two independent readings, quote-checked facts, a deterministic decision layer, and independent verification, with "ask or refuse" as a first-class outcome. Swap the schematic reader and the simulator for another document type and verifier.

## 12. Scope and limitations

The full list is in [LIMITATIONS.md](../LIMITATIONS.md). The ones that matter most:

- **MCU:** ATmega328P at 16 MHz on an Uno, Nano or Pro Mini class board (a 3.3 V / 8 MHz board is refused). Other chips are refused with the reason, not guessed.
- **One fixed waveform per firmware:** shape, frequency, duty and output. Amplitude control, sweeps, bursts, and button-cycled modes are asked about, not silently dropped.
- **Analog range:** 1 Hz to 2 kHz through an RC filter. Square waves 0.24 Hz to 160 kHz on timer pins.
- **Also supported:** an Arduino drawn as one board block; an amplifier stage after the filter (verified at the filter, gain not claimed); a resistor DAC on port pins (R-2R or any resistor network; ideal and unloaded); an external I²C chip that the Arduino programs, when its datasheet gives the output as a counter-and-compare equation (all values come from that datasheet and are quote-checked).
- **Not built:** SPI or DDS waveform chips such as the AD9833 (refused with the reason today), I²C DAC chips that stream samples, PWM chips with a fixed duty denominator, an MCP server for board facts, any real-hardware measurement.
- **Free-tier models vary by day.** A first read of a new document can take minutes when a model is busy.

## 13. Future scope

Each item says what, why, and how. They are ordered by how much each would change our confidence.

**1. A held-out evaluation set, and published pass rates.** *Why:* the biggest gap is that we can't state how often it works on documents we haven't seen. *How:* write 30 to 50 schematic and datasheet pairs the way different vendors draw them (CAD exports, block diagrams, PNG screenshots, multi-page sets; Arduino as a chip, as a board block, with an amplifier, a DAC, an external chip), write the expected outcome of each (*Verified*, asks, or refuses) before running, run them live once, and report per category with confidence intervals. Turn the saved real model answers into regression tests so each fix is checked against how the model actually words things. We do this first because it also decides what to build next.

**2. More chip families.** *Why:* waveform chips are a large share of real Arduino projects. *How:* extend the datasheet-fact schema from register-plus-value writes to fixed-length serial words with bit fields (the AD9833 family), add the phase-accumulator frequency equation next to the counter equation, read the clock from the schematic when the datasheet leaves it to the board, and add a hardware-SPI sketch template with an SPI-aware simulator check. Then I²C DAC chips (streaming samples) and fixed-denominator PWM chips. Each stays generic: no chip names in code, everything from the quote-checked datasheet.

**3. Measure against real hardware.** *Why:* the strongest claim a simulator can make is "agrees with the model of the chip". *How:* run the verified firmware on an Uno, capture the output with a logic analyzer or scope, and compare frequency, duty and shape with the simulated measurements. Even a small table of simulated versus measured numbers across ten requests would turn the simulator from an assumption into a calibrated instrument.

**4. A better reader, measured.** *Why:* reading quality sets the ceiling, and it varies by model and day. *How:* score each model per category on the held-out set; use the netlist files that designers already have (KiCad, Eagle) as a second, exact reader and as ground truth where they exist; compare against a domain-tuned open model (for example a vision model fine-tuned on schematic and EDA data) and keep it only if it wins on measured results. Cross-check the model's reading with electrical rules (a net can't join power and ground).

**5. More targets.** *Why:* the same loop applies to other microcontrollers. *How:* make the target a data file (device facts, package, timers, simulator definition) rather than code, starting with chips that have an accurate open simulator, and add each only with its own held-out evaluation.

**6. Operations a team could depend on.** *Why:* free tiers and one maintainer don't suit a shared service. *How:* synthetic checks of the whole path every 15 minutes with alerts, visit and funnel analytics (including the Demo page, which makes no server calls), tracing of each model call, cost and fallback dashboards, a warm instance during review windows, and an evaluation job in CI that blocks a change if a measured rate drops. On Azure: Container Apps dynamic sessions for the compiler sandbox, Foundry for models, Application Insights for telemetry.

**7. Product depth based on real context.** *Why:* we built to a stated problem; real boards and real habits will change the priorities. *How:* collect a team's own boards and datasheets as the golden corpus; define their acceptance criteria (which tolerances, which pins are reserved); export a ready Arduino IDE or PlatformIO project; support several waveforms and modes in one firmware; keep an organisation-wide library of cited datasheet facts so the same chip is never read twice; expose board facts to other tools through the MCP server we designed.

## 14. About the author and positioning

I build applied-AI systems where a model's output has to be trusted before anything acts on it. This project is a deliberate case study in that, in a domain (embedded firmware) where being wrong is visible and measurable.

**What this project shows about how I work**

- **Framing an ambiguous problem into something testable.** The brief was one paragraph. I turned it into layers of success (read, decide, output, usability), thresholds for each, and a list of what is not yet measured.
- **Working with vision-language models without hiding behind them.** I chose not to use OCR, and then built what that choice demands: two independent readings, a comparison, narrow re-asks, quote-checked datasheet facts, and a human question as a normal outcome. When models misread (a pin, a part name, a fallback model skipping a connection) the system ends in a question or a refusal, never in a false pass. I know where the model fails because I measured and logged where it failed.
- **Evaluation before optimisation.** Expected outcomes first, mutation and metamorphic tests, ablations, fault injection, and real model answers as fixtures. Live testing on documents the system hadn't seen found 16 bugs; each one has a regression test.
- **Security as part of the design.** A threat model for what the *engine* can do with model output (a compiler can be made to leak files), signed code, a source policy, a sandbox, and a build service that holds no secrets.
- **Domain learning from primary sources.** Timers, PWM versus direct digital synthesis, RC filters, I²C addressing: each decision cites the datasheet and says what was rejected and why, so a reviewer can disagree with a specific line.
- **Honesty as a product feature.** Modelled parts are labelled modelled; cached results are labelled cached; "not run" is written where something hasn't run.

**What I learned about vision-language models on engineering documents** (each point measured or observed in this project):
- **They are not repeatable.** In live testing a chip's printed name was read in one run and missed in another. I can't say whether the model, the day or the file caused it, which is the point: any rule that depends on one exact reading will fail some day, so the system checks the reading against other evidence or asks.
- **Different models fail differently.** Fallback models dropped a connection that the primary model read; one invented 12 pins on a 28-pin chip. A smaller Claude model misread a dense board that the larger one read.
- **Whole-board accuracy and decision-relevant accuracy are different numbers.** The Uno R3 scored 36.1 % edge F1 over the whole board but 28 of 28 on the microcontroller's own pins. Building the readiness gate around the pins that matter, and asking about the rest, is what makes a low whole-board score survivable.
- **A required quote is the strongest guard against invented facts.** Hallucinated values die at the check that looks for them on the page.
- **Real answers beat imagined ones in tests.** Two live runs failed on a wording my hand-written test answers never contained.
- **API details matter.** Gemini refused structured-output schemas with length limits ("too many states"), so limits are applied after the answer; per-package pin enums constrain what a pass may say; page subsets must be byte-identical or cached answers never match.
- **Document size is a routing problem.** Locating the 12 relevant pages of a 600-page datasheet in the browser, and the 3 relevant pages of a 60-page schematic set with a cheap model, makes size nearly irrelevant to cost.

**How it was built.** I built this from the problem statement to a deployed product in five days (24 to 28 November 2026; over 125 commits in the original working history), with AI coding assistants under my direction. I started from a written specification set (architecture, contracts, security, test plan), then worked in short sessions that each had a stated goal, the files allowed to change, and a check that defined done. In that process: I set the requirements and constraints, made the architecture and scoping decisions, designed the tests and acceptance criteria, ran the live tests on unseen documents, and decided what to fix and what to refuse. The assistants wrote much of the implementation. I say this plainly because a review that can't tell what I specified from what I typed would be a worse review.

**Positioning.** I am aiming at forward-deployed and applied-AI engineering: the work of taking a customer's messy, specific problem, deciding what to build and what to refuse, making a model's output trustworthy enough to act on, and showing the evidence. This repository is my evidence for that claim, including the parts that are not finished.

*Contact: add your preferred links here.*

## 15. Repository map, rules and third-party inputs

```
services/api/          FastAPI app and the cm package (schematic reader, datasheet extractor, planner, codegen, peripherals)
services/build/        build service: signature check, source policy, sandboxed compile
packages/simverify/    avr8js runner and verifier (browser Worker and Node CLI)
frontend/web/          Next.js workbench
reference/             Python oracle for the verifier, the compiler attack suite
firmware/              templates and known-good sketches
config/                model chains, supported devices and boards (data, not code)
data/                  KiCad test boards with ground truth, ATDF, committed demo cache
eval/                  evaluation scripts (zero-call, coverage, live)
infra/modal/           deployment of the API and build service
toolchain/             avr-gcc core build scripts and the minimal toolchain archive
```

Documents: [ARCHITECTURE.md](../ARCHITECTURE.md), [SECURITY.md](../SECURITY.md), [MODELS.md](../MODELS.md), [CONTRACTS.md](../CONTRACTS.md), [BACKEND_SPEC.md](../BACKEND_SPEC.md), [SIMVERIFY_SPEC.md](../SIMVERIFY_SPEC.md), [PROMPTS.md](../PROMPTS.md), [TESTING_EVAL.md](../TESTING_EVAL.md), [EVAL.md](../EVAL.md), [DEPLOY.md](../DEPLOY.md), [LIMITATIONS.md](../LIMITATIONS.md), [DEMO_BOARDS.md](../DEMO_BOARDS.md). A shorter architecture brief is in [docs/]().

### Rules the code enforces

Code comments refer to these by number.

1. **No OCR or image processing on the schematic.** Bytes go to the model unchanged; no schematic code may import an imaging, OCR or PDF-reading library (tested).
2. **Never show illustrative data as real.** Every number, waveform and citation comes from an artifact of a real run or a labelled cached one.
3. **Never invent facts.** Datasheet values, pages and quotes come from the extractor and pass the citation check. Unknown stays unknown.
4. **Firmware rules:** `=` not `|=` on `TCCRnA/B`; set the output pin's DDR bit; no `digitalWrite`/`analogWrite`/`pinMode` on the output pin; lookup table in `PROGMEM` clamped to 1..254; write TOP before starting the clock; no delay or Serial in an interrupt.
5. **Simulator rules:** wrap avr8js write hooks, never replace them; rebuild analog signals from the compare-register write log, not pin edges; `cpu.tick()` after every instruction.
6. **Scope:** ATmega328P at 16 MHz on an Uno-compatible board. Anything else is a clear rejection, not a guess.
7. **Free tiers by default.** The site and models run on free tiers; hosting on Modal is capped monthly; a visitor may bring their own key and is billed directly.
8. **Secrets** live only in `.env` (ignored) and the hosts' secret stores. Never committed, logged or printed. The build service gets only its signing key; the compiler subprocess gets no environment beyond `PATH`, `LANG` and `TMPDIR`.
9. **External APIs change:** check the current documentation before writing integration code; model IDs live in `config/models.yaml`, never in code.
10. **Security:** treat every model output and client request as untrusted; the compiler runs only on signed code that passed the source policy inside resource limits; no `dangerouslySetInnerHTML`, no `eval`, no model text rendered as a template; the server never fetches user-supplied URLs; every endpoint has auth, validation and a test.
11. **Cost discipline:** every model call goes through `cm.llm.call()`, which caches, counts and caps.

### Third-party inputs

Inputs we did not write are listed with source URL, licence and sha256 in [data/SOURCES.md](../data/SOURCES.md): Microchip's ATmega328P datasheet (not redistributed; `scripts/fetch_inputs.sh` fetches and checks it), Microchip's device file, and Arduino's official Uno R3 schematic (CC BY-SA 4.0). Chip names and the AD9833 and similar parts mentioned in this README belong to their owners; the WFG-100 and PWX-20 devices in our tests are invented.
