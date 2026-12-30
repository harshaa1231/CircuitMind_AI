# CircuitMind

**Schematic + datasheet + one sentence in. Compiled Arduino firmware out, proven right in a simulator.**

A vision-language model (**VLM**) reads the schematic and the datasheet with **no OCR and no image processing**. Ordinary code plans the timers and registers. The firmware is compiled in a sandbox and run on a simulated ATmega328P, and only measured evidence earns the word *Verified*. When it can't be sure, it asks or refuses and says why. It never guesses.

*Keywords: VLM, GenAI, document understanding, structured output, LLM evaluation, embedded firmware, simulation.*

**Try it:** [Live app](https://circuitmind-web.vercel.app) (your own files) · [Instant demo](https://circuitmind-web.vercel.app/demo) (six saved boards, simulated again in your browser, no model calls) · [Full write-up](docs/FULL_WRITEUP.md)

| | |
|---|---|
| **Built** | From a one-paragraph problem statement to a deployed product in 5 days (24 to 28 Nov 2026), with GenAI coding assistants under my direction |
| **Results** | 23 of 23 feasible requests verified; **0 false passes** in 19 mutation cases; 14 of 14 demo requests gave their designed outcome |
| **Stack** | Python (FastAPI), TypeScript (Next.js), avr8js, avr-gcc 7.3.0, Gemini (free tier); hosted on Vercel and Modal |

## The problem

Firmware that makes a chip produce a signal depends on two documents read together: the schematic (what is wired to what) and the datasheet (what each pin and register does). A misread pin gives firmware that compiles, runs, and is wrong. Schematics are pictures, models misread differently on different days, and "it compiled" says nothing about the waveform.

## How it works

```mermaid
flowchart LR
  subgraph Browser["Browser (Vercel)"]
    UI["Workbench"]
    SIM["avr8js simulator<br/>+ verifier"]
  end
  subgraph API["API (Modal)"]
    READ["Schematic + datasheet<br/>readers"]
    PLAN["Planner + gate<br/>(no model)"]
    GEN["Firmware: lint + sign"]
  end
  BUILD["Build service (Modal)<br/>sandboxed avr-gcc, no keys"]
  MODELS[("Vision-language models<br/>free Gemini chain, or your key")]
  UI --> READ --> PLAN --> GEN -- "signed sketch" --> BUILD -- "HEX" --> SIM --> UI
  READ -.-> MODELS
```

```mermaid
flowchart LR
  A["Inputs"] --> B["Read twice,<br/>compare"] --> C{"Certain?"}
  C -- no --> Q["Ask or refuse<br/>with the reason"]
  C -- yes --> D["Plan"] --> E["Firmware,<br/>compile"] --> F["Simulate,<br/>measure"] --> G{"Within<br/>gates?"}
  G -- yes --> V["Verified"]
  G -- no --> R["Failed, repair<br/>(max 3)"]
```

## Key decisions ([reasoning in the full write-up](docs/FULL_WRITEUP.md#5-decisions-and-the-reasoning-behind-each))

1. **The VLM reads; code decides.** Arithmetic and rules are exact and testable in code; reading a messy drawing is what a model is for.
2. **No OCR, enforced by tests.** The schematic's bytes go to the model unchanged; a test fails if schematic code imports an imaging, OCR or PDF-reading library. The only transformation is splitting a multi-page PDF into pages.
3. **Read twice, compare.** One pass lists each pin's net, another each net's pins. Disagreements are re-asked; what stays unclear goes to the person.
4. **Every datasheet fact carries a quote verified on its page,** cross-checked against Microchip's device file. A fact that fails is dropped.
5. **Firmware is untrusted:** lint, an HMAC signature, a source allow-list and a sandbox guard the compiler. The build service holds no secrets.
6. **Two independent judges:** the measured waveform *and* the timer registers read back from the simulated chip must both pass.
7. **Ask or refuse, never guess,** and always offer a way forward: a runnable suggestion, checked by the planner first.

## Why Gemini, and why a fallback chain

- **I had no budget for paid model APIs,** so free tiers were a hard constraint. Gemini's free tier **reads PDFs natively**, so I never rasterize and the no-image-processing rule stays true; most free alternatives take images only.
- **Each free model has a small daily quota,** so one function tries a chain of seven in order of measured accuracy, caches answers by file bytes, and caps a run at 12 calls.
- **The cost:** slower runs and weaker fallbacks (one board read 52 of 56 pins; one model invented 12 pins on a 28-pin chip). Each failure became a question, a refusal or a blocked run, never a false *Verified*.
- **Optional:** paste your own Gemini or Claude key (all Claude testing cost about $1.50).

## My assumptions, and what measurement changed

- **"Right"** was fixed before building: frequency within 0.5 %, shape correlation at least 0.98, sine THD at most 5 %, registers matching the plan.
- **"The reprogrammable IC" = the microcontroller** proved too narrow: an Arduino can drive a separate waveform chip, so I widened it to resistor DACs, amplifier stages and external I²C chips.
- **"Any schematic"** became one MCU family (ATmega328P at 16 MHz); everything else is refused with a reason.
- **Measurement beat my estimates:** interrupt time 115 cycles (guessed 50 to 70), distortion 1.84 % (guessed under 1 %).

## How I measured success

Four layers: faithful reading, safe decisions (the one that matters most), correct output, usability.

| Layer | Measured result (n stated) |
|---|---|
| Reading | Pin accuracy 54/56, 56/56 (after the system asked a person about 2 pins) and 52/56 on three development boards. The official Uno R3: 28/28 microcontroller pins but only 36.1 % over the whole board, so the gate asks about the pins that matter |
| Decisions | **0 false passes** in 19 mutation cases; 3 of 3 planted-bug firmwares rejected; 5 of 5 impossible requests refused or asked |
| Output | 23 of 23 feasible requests verified; frequency error under 0.01 % |
| Datasheet | 96 of 96 facts passed the quote check; 16 of 16 registers agree with the device file |
| Tests | 382 backend, 52 simulator, 25 web unit, 18 browser end-to-end; 25 compiler attack files blocked |

**Not measured:** accuracy on documents I haven't seen, agreement with real hardware, reliability under real use. Details: [full write-up, section 8](docs/FULL_WRITEUP.md#8-how-we-define-and-measure-success) and [EVAL.md](EVAL.md).

## Status

- **Working end to end on the public site:** upload, read, plan, code, compile, simulate, verify; multi-page documents; four waveform shapes; suggestions on every output type.
- **Built, tested on fixtures, not yet confirmed on a new live schematic:** an Arduino drawn as one block, an amplifier stage, a resistor DAC, an external I²C chip.
- **Not built:** SPI and DDS chips such as the AD9833 (refused with the reason), I²C DAC chips, an MCP server, monitoring, real-hardware measurement.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
scripts/fetch_inputs.sh      # Microchip's datasheet (not redistributed); checks its sha256
npm --prefix reference ci && npm --prefix packages/simverify ci && npm --prefix packages/simverify run build
make test                    # backend + compiler attack suite + simulator
make dev-api                 # API on :8000 (copy .env.example to .env for live model calls)
npm --prefix frontend/web ci && npm --prefix frontend/web run dev      # workbench on :3000
```

Compiling needs `avr-gcc` 7.3.0 exactly as Arduino ships it; see [DEPLOY.md](DEPLOY.md).

## Where it could help

- **Bring-up teams:** a checked first draft of the firmware, with reasoning and citations, and a re-run to see what a schematic change affects.
- **Any team that must trust model-read documents:** the pattern (two readings, quote-checked facts, deterministic decisions, independent verification) carries over.

## Future scope

1. **A held-out evaluation set:** 30 to 50 unseen schematic and datasheet pairs, expected outcomes written first, with published pass rates. The biggest missing number.
2. **More chip families:** AD9833-style serial-word chips, I²C DACs, fixed-denominator PWM chips, all generic and quote-checked.
3. **Real-hardware comparison:** run verified firmware on an Uno and compare a logic analyzer with the simulator.
4. **A better reader, measured:** per-model scores, native netlists as a second reader, a model fine-tuned on EDA exports if it wins.
5. **Operations:** synthetic checks and alerts, visit analytics, an evaluation gate in CI, more MCUs as data files.

Why and how for each: [full write-up, section 13](docs/FULL_WRITEUP.md#13-future-scope).

## About the author

I build applied-AI systems where a model's output must be trusted before anything acts on it. Here that meant testable success criteria, a VLM used without hiding behind it (two readings, quote checks, a person in the loop), evaluating before optimising, and treating generated code as hostile. I learned the domain from datasheets and encoded it in checks.

**How it was built:** with GenAI coding assistants (LLM-based tools). I set the requirements, made the architecture and scoping decisions, designed the tests, ran the live tests on unseen documents, and decided what to fix or refuse; the assistants wrote much of the implementation. I aim at forward-deployed and applied-AI engineering; this repository is my evidence, including the unfinished parts.

*Contact: add your preferred links here.*

<details>
<summary>Rules the code enforces (code comments refer to these by number)</summary>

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

</details>

<details>
<summary>Repository map and documents</summary>

```
services/api/          FastAPI app and the cm package (readers, planner, codegen, peripherals)
services/build/        build service: signature check, source policy, sandboxed compile
packages/simverify/    avr8js runner and verifier (browser Worker and Node CLI)
frontend/web/          Next.js workbench
reference/             Python oracle for the verifier, compiler attack suite
firmware/  config/     templates and known-good sketches; model chains and supported devices (data, not code)
data/  eval/           KiCad test boards with ground truth, demo cache; evaluation scripts
infra/modal/  toolchain/   deployment; avr-gcc core build scripts
```

[docs/FULL_WRITEUP.md](docs/FULL_WRITEUP.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [SECURITY.md](SECURITY.md) · [MODELS.md](MODELS.md) · [CONTRACTS.md](CONTRACTS.md) · [BACKEND_SPEC.md](BACKEND_SPEC.md) · [SIMVERIFY_SPEC.md](SIMVERIFY_SPEC.md) · [PROMPTS.md](PROMPTS.md) · [TESTING_EVAL.md](TESTING_EVAL.md) · [EVAL.md](EVAL.md) · [DEPLOY.md](DEPLOY.md) · [LIMITATIONS.md](LIMITATIONS.md) · [DEMO_BOARDS.md](DEMO_BOARDS.md)

Third-party inputs (with source, licence and sha256) are in [data/SOURCES.md](data/SOURCES.md): Microchip's ATmega328P datasheet (not redistributed; fetched by `scripts/fetch_inputs.sh`) and device file, and Arduino's official Uno R3 schematic (CC BY-SA 4.0). The WFG-100 and PWX-20 devices in the tests are invented.

</details>
