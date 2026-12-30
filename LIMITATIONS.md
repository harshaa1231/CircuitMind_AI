# LIMITATIONS.md

What CircuitMind does not do, or does not prove. State these before anyone asks.

## Scope
- **One MCU:** ATmega328P @ 16 MHz on an Uno-class board. Anything else is rejected (`UNSUPPORTED_DEVICE`), with what adding it would need: datasheet, register map, simulator.
- **Outputs:** an output-compare pin, optionally through a first-order RC. Analog shapes run 1 Hz–2 kHz on a filtered node. No R-2R ladders, no DACs, no other peripherals (I2C/SPI/UART bring-up is the production story, not built).
- **Boards:** one-page schematics, and multi-page PDFs through the page router (25 Nov 2026): up to 80 pages are sorted by a fast model (8 per call), code picks the MCU's sheets by following labels, and at most **6 pages** are read in depth. A sheet joined to the MCU only through a net the triage didn't list, or the 7th connected sheet, is skipped, and the page map says so. Two candidate chips of the target device give one question. A wrong triage can only skip or add a page, never a pin or a net. The router's model-call checks are listed in EVAL.md (not run yet at the time of writing). Demo boards A–E label every net; the label effect is the optional board-X ablation, not run.
- **Requests:** one waveform per firmware: shape (sine, square, triangle, sawtooth), frequency, duty and output. Amplitude, offset, switching between waveforms (buttons), sweeps, bursts, modulation and durations are **not supported**; a request that asks for any of them gets a question naming that part instead of firmware that quietly ignores it (found by the Step 5.5 coverage run). The amplitude is whatever the 5 V supply and the filter give, measured and stated after verification.

## Reading schematics with a VLM
- VLMs read real PCB schematics poorly. OmniSch (arXiv 2604.00270) reports net F1 27.44 % for the best zero-shot LMM on 1,854 real schematics vs 98.67 % for a human engineer. SGAnalog (arXiv 2610.03934) reports 56.1 % exact graph isomorphism at best, and removing net labels drops claude-opus-5 from 51.5 % to 36.4 %. These are **their** numbers, not ours.
- That is why every stage is gated: per-package pin enums, two independent views (B1/B2) + targeted re-query, a deterministic validator, human confirmation for disputed output/power/clock pins, and simulation. Injected text can still make a wrong netlist *look* plausible; the gates reduce that risk, they don't remove it (SECURITY.md §6 item 5).
- Our own parse accuracy (per model, n stated): board A 54/56 pins (all gemini-3.6-flash); board D 52/56 (gemini-4-hydrogen + gemma-4-26b), which missed R1's link to PWM_OUT; the real Arduino UNO R3 9/9 key pins but 36.1 % full-board edge F1 (n = 299). When Gemini is overloaded the fallback models read worse; a live read on 25 Nov missed the same R1 link and the run refused with the reason (EVAL.md). Six boards are a demonstration, not an accuracy claim; the per-model comparison is EVAL.md step 6.

## Datasheets
- Facts come only from located pages, each with a quote checked against the page text the server extracts itself. Tables use an ordered-token check, and register bit positions are re-derived from the quoted row.
- **Figures** (the pinout) are verified only by caption + label presence. Pin *numbers* need corroboration: ATDF in `datasheet+atdf` mode. In `datasheet_only` mode an uncorroborated figure-read pin sends the run to `needs_confirmation`.
- **Locked PDFs:** many vendor datasheets (Microchip's included) carry a permissions lock. The browser can't copy their pages, so in upload mode the whole file (≤ 60 MB) goes to the API, which cuts the located pages on the server; a PDF that needs a password to open is refused.
- **Scanned** pages are never verified by a text check. Locating sections in a scan falls back to bookmarks, then a table-of-contents read, then asking the user (not built beyond the plan).
- In upload mode, page numbers are client-reported and labelled so.

## Simulation, not hardware
- Every "verified" is avr8js 0.21.1 simulation plus an exact first-order RC model rebuilt from the OCR write log. Nothing is measured on a board.
- Known avr8js deviations (ARCHITECTURE.md §4.9): OCR = 0 holds the pin high for a whole period (the LUT is clamped to 1..254); edges lag by ≤ 1 instruction; in fast PWM the pin is high for OCR ticks, not OCR+1. The digital duty gate allows one timer tick, so mode 7 at N = 64 measures 49.60 %.
- The RC model is ideal: no source impedance, no load, no component tolerance. The sine THD gate is 5 %, because a first-order RC on a 62.5 kHz carrier measures 1.84 %.

## Free tiers
- Google's free models get the lowest priority: when Google is busy (503), a first read can take minutes. Mitigations: one quick retry then the next of seven models; a new request on files already read reuses the reading (about 2 small calls); a visitor can paste their own Gemini or Claude key (only that provider runs, billed to them).
- Some real schematics connect the crystal with unlabeled wires; the reader then can't trace the clock and asks the person to confirm it (recorded as confirmed by the person, never as read).
- Gemini free tier: about 20 Flash and 500 Flash-Lite requests a day per project (check AI Studio). A fresh schematic parse is 4–6 Flash calls. Free-tier inputs may be used by Google to improve its products: the upload needs explicit consent, and the demo uses only public files.
- Hosting: the web page on Vercel Hobby; the API and build service on Modal (a card on file; the owner caps usage under $20/month with a Modal budget and a $0 spend limit). Modal caps a web request at 150 s, so long model work runs as spawned jobs that the page polls. Uploads up to 15 MB.

## Residual security risks (SECURITY.md §6)
Free-tier data use; non-global rate limiting; a shared demo key is not identity; `BUILD_SIG_KEY` sits in the build service (a leak still meets the policy, the sandbox, the output filter and an empty host); prompt injection can produce a plausible wrong netlist; simulator fidelity; the API parses an untrusted datasheet subset with pymupdf in the process that holds the Gemini key (size/page/active-content limits; production moves it to its own sandbox).

## Data retention (what is kept, where, for how long)
- **Uploaded files are never stored or logged.** They are read in memory, sent to Gemini only after the consent box, and dropped when the request ends. Request logs hold method, path, status and timing only.
- **Validated model answers** (never the files, never the prompts) are saved on the Modal volume `circuitmind-results`, filed under sha256(task, prompt version, model, schema, every input's bytes): only someone holding the identical inputs can hit an entry, and a retry resumes instead of paying twice. A malformed answer is never saved. They expire after **7 days** (daily `expire` job); one entry can be deleted at once with `modal run infra/modal/api.py::purge --key <key>` (locally: `cm cache-purge <key>`).
- **Job progress** (plain-word lines, the call id) is kept in the Modal Dict `circuitmind-jobs`; results are readable only with the job's 128-bit id.
- **Run logs** (one JSON line per step: models, live vs cached calls, fallbacks, latency, refusal codes, verdict, human confirmations; never prompts, files, model output or keys) are kept on the same volume for **30 days**.
- **Usage counters** for the public daily budget hold a count per day and per visitor, the visitor stored only as a salted hash.
- The committed demo cache holds public demo boards only.

## This build, today (25 Nov 2026)
- Live on https://circuitmind-web.vercel.app (`/` live, `/demo` demo boards); the brief runs end to end on the public site with no key.
- Not yet shown (EVAL.md): any raw schematic (multi-page documents, other designs, scans), datasheet upload mode on a non-library datasheet, the per-model read comparison, a baseline against a plain model call, and a false-pass rate.
- Phase 2, not built by decision: the MCP server and the subsystem overview text.

## External I²C chips (28 Nov 2026)
- Only I²C, 7-bit addresses, single-byte register writes; SPI or another bus is refused with the reason.
- Only chips whose datasheet gives the output as `f = clock / (PERIOD + n)` and `duty = (COMPARE + m) / (PERIOD + n)`
  (a counter and a compare). Other kinds (a DAC, a DDS chip with a phase accumulator, a chip that needs a table) are
  refused as "equations not found".
- The chip is modelled from its datasheet's register map; its output is computed from its equations on the bytes it
  received, not simulated. Status bits the chip itself would change keep their reset values.
- The timebase tolerance the datasheet states (e.g. ±2 %) is reported, not simulated.
- An Arduino board block paired with the ATmega328P's own datasheet (the MCU's own timers) asks for a schematic that
  draws the chip: header pins aren't package pins.

## Board blocks, amplifier stages and resistor DACs (28 Nov 2026)
- A board block needs its header pins readable on the drawing; boards other than the Uno / Nano / Pro Mini (5 V, 16 MHz)
  are refused (Uno R4, Nano Every / 33, Mega, Leonardo carry other chips; a 3.3 V / 8 MHz label means an 8 MHz clock).
- An amplifier stage isn't modelled: the waveform is verified at the filter node in front of it.
- A resistor DAC is taken as ideal: no load, no pin output impedance, no filter after it; 1 Hz to 2 kHz at 50 kHz updates.
  Needs ≥ 4 pins of one port; ladders using several ports are not recognised. A DAC on PD0/PD1 is allowed with a note
  (upload with it disconnected).
- NOT built yet (parked, in a git stash): SPI / 3-wire chips with an accumulator equation (AD9833), I²C DAC chips
  streaming samples (MCP4725), I²C PWM chips whose duty has a fixed denominator (PCA9685). These are refused with the reason.
