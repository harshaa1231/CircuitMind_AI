# BACKEND_SPEC.md — Python backend (`services/api/cm`)

The backend is the product. Each module below lists its job, its inputs and outputs (artifact names from CONTRACTS.md), the algorithm, and the tests that prove it.

Conventions:
- Pure functions where possible.
- Model calls only through `cm.llm.call`.
- Everything typed with the Pydantic models in `cm/contracts.py`.

```
cm/
  contracts.py   config.py   llm.py   cache.py   manifest.py   errors.py
  datasheet/  anchors.py  locate.py  extract.py  citations.py  atdf.py  facts.py
  schematic/  inventory.py  connect.py  reconcile.py  validate.py  identity.py  score.py  kicad_gt.py
  graph/      build.py  subsystems.py  overview.py
  planner/    spec.py  uno_pins.py  strategies.py  plan.py  gate.py
  codegen/    generate.py  lint.py  templates.py
  security/   policy.py (= reference/security/source_policy.py)  sign.py
  build/      local.py        # CLI-only wrapper around the same safe_compile used by services/build
  sim/        run.py          # calls Node simverify CLI (local/CLI only; the browser runs it in the app)
  repair.py   pipeline.py   cli.py
```

---

## 1. `config.py`, `llm.py`, `cache.py`

**`config/models.yaml`**
```yaml
models:
  schematic: "<exact Gemini Flash id from AI Studio>"
  datasheet: "<exact Gemini Flash id>"
  text:      "<exact Gemini Flash-Lite id>"
media_resolution: "MEDIA_RESOLUTION_HIGH"   # schematic + datasheet pages
limits: { max_calls_per_run: 12, max_repairs: 3, max_output_tokens: 8192, requery_max_pins: 8 }
prompt_versions: { A: a1, B1: b1, B2: b2, C: c1, DS: d1, SPEC: s1, GEN: g1, REP: r1, OV: o1 }
```

**`llm.call(task, parts, schema, *, model_key, run) -> (obj, meta)`**
- `parts` is a list of `bytes` + mime pairs, or text.
- `schema` is a Pydantic model class; the response is validated against it.
- **Provider adapter** (MODELS.md §3): `provider: gemini` (google-genai SDK; PDF + images) or `provider: openai_compat` (OpenRouter / Ollama / vLLM; images only; used for the open-model ablation). Model IDs and providers come from `config/models.yaml`.
- **Security:** prompts never contain secrets; never log prompt or response bodies; uploads are passed as in-memory bytes (SECURITY.md §4.2–4.3).
- Gemini backend uses the `google-genai` SDK: `client.models.generate_content(model=…, contents=[…], config=GenerateContentConfig(response_mime_type="application/json", response_schema=<schema>, media_resolution=…, max_output_tokens=…))`. **Check the current SDK docs before coding. Structured output supports string enums only.**
- Cache key: `sha256(task, prompt_version, model, schema JSON, every part's bytes)`.
  - Cache backend: a local directory `.cache/llm/` (CLI), or the committed `data/demo_cache` read-only (API).
  - In the API, a cache miss on a demo board is a bug; log it.
- Retries: 2 on 429/5xx with backoff of 2 s then 8 s. After that, raise `QuotaExceeded` with a message the UI can show.
- Accounting: `run.cost.model_calls += 1` (and on cache hit, `cache_hits += 1`). Raise `CallBudgetExceeded` past `max_calls_per_run`.
- **Never** log prompt bodies that contain the API key. The key comes from the environment only.

**Tests:**
- Cache hit returns an identical object without a network call (monkeypatch the client).
- Invalid JSON from the model → one retry, then `ModelOutputInvalid`.
- Call budget enforced.

---

## 2. `datasheet/` → `device_facts.json`

Why the datasheet matters even though we know the chip:
- It's where pin alternate functions, register bit positions and the PWM edge cases come from.
- Non-public ICs have nothing else.
- The pipeline must work datasheet-first.

**2.1 `anchors.py`**
- Use `pymupdf4llm.to_markdown(path, page_chunks=True)` to get `[{page: int (1-based), text: str}]`. This is born-digital text extraction, **not OCR**.
- Also keep `pymupdf` page text (`page.get_text()`) for the citation check, because it's closer to the raw page.
- Normalize whitespace for matching: collapse runs of whitespace to one space; unify `–—` to `-`.

**2.2 `locate.py`**
Heading search over page text, case-insensitive. Patterns:

| Target | Pattern |
|---|---|
| `pinout` | `Pin Configurations?` / `Pinout` |
| `pin_alt` | `Alternate Functions of Port B` / `Port D` / `Port C` |
| `tc1` | `16-bit Timer/Counter1` |
| `tc1_regs` | `TCCR1A` near `Register Description` |
| `tc2` | `8-bit Timer/Counter2` |
| `tc2_regs` | `TCCR2A` |
| `fastpwm` | `Fast PWM Mode` |
| `reg_summary` | `Register Summary` |

Return `{target: [page numbers]}`. Take at most 3 pages per target. If a target isn't found, it stays empty and the dependent facts become `unknown`. Don't guess pages.

**2.3 `extract.py`**
- For each target group, build a **page-subset PDF** with `pymupdf` (`doc.select([...])` or insert pages into a new doc). Send it with the page text and prompt `DS` (PROMPTS.md).
- Map subset page indices back to the original page numbers in code. **Never ask the model for the page number of the original document.**
- Output per field: `{value, quote, page_in_subset}` → converted to `Cite`.
- Budget: at most 3 calls (pinout + alt functions; TC1 + fast PWM; TC2 + register summary).

**2.3b Tables, diagrams and scanned pages (no OCR anywhere)**

Datasheets aren't just prose. Register maps are **tables**, pinouts and timing are **figures**, and old or internal documents may be **scans** with no text layer. The answer is the same for all three: the VLM reads the page as a page (text, table and drawing together), so no OCR engine is needed. What changes is how we **check** the value, because a model can misread a digit or a line. Every extracted value carries `evidence`:

| `evidence` | How it's read | How it's checked | Can codegen use it alone? |
|---|---|---|---|
| `text` | Prose on a page with a text layer | Quote is a substring of the page text (normalized) | Yes |
| `table` | A row or cell of a table | **Table-tolerant match:** the quote's tokens appear on the page in the same order within a 400-character window. Text extraction can interleave columns, so an exact substring is too strict for tables, while ordered tokens still can't be invented | Yes |
| `figure` | A value read from a drawing (pinout figure, timing diagram, block diagram) | The figure's caption (e.g. "Figure 1-1") must be a substring of the page text, and the value is checked against the figure's own text labels if the figure is vector (born-digital figures usually are). If the value isn't in any text on the page, it needs **corroboration**: ATDF, the same fact in text elsewhere, a second independent read that agrees (different prompt framing), or a human | Only when verified or corroborated |
| `scan` | Page has no text layer (`len(page.get_text().strip()) < 50` and the page has images) | Nothing to substring-match against. Two independent reads must agree, **and** one more corroboration (ATDF, or a human). Labelled "transcribed from a scanned page" in the UI | Never without corroboration |

- **Gate:** a value that codegen uses with `figure` or `scan` evidence and no corroboration → `needs_confirmation` (BACKEND_SPEC.md §5.5), showing the page and the read value side by side.
- **Never OCR.** No pytesseract, no Azure Document Intelligence/Read, no PDF-to-image step in our code. The page-subset PDF goes to the VLM as a PDF.
- **Locating pages in a scanned document:** heading search needs text, so `locate.py` falls back in order: (1) the PDF's bookmarks/outline, if present; (2) one VLM call on the first 6 pages to read the table of contents into `{section: page}` (evidence `scan`; page targets only, never facts); (3) ask the user for the page range. Never page through the whole document with the model: it would burn the free quota.
- **Scores** report how many used facts came from each evidence kind and how many needed corroboration, so a reviewer can see how much depended on drawings.

**2.4 `citations.py`**
- `verify(cite, page_text) -> bool`, by `cite.evidence` (§2.3b): `text` → normalized substring; `table` → ordered-token match within a 400-character window, every token ≥ 2 characters, at least 3 tokens; `figure` → caption substring, plus value-in-page-text or corroboration; `scan` → never `verified` by this function (corroboration only).
- Allowed tolerance: a quote with ≥ 12 characters, and only whitespace and hyphenation differences.
- A failed citation → the field becomes `unknown` and is dropped from codegen context. Counted in `scores.citation_valid_pct` (computed **before** dropping).

**2.5 `atdf.py`** (scorer, not source)
- Parse `ATmega328P.atdf` (XML) with `xml.etree`.
- Collect `register name → offset`, and each `bitfield name → mask`.
- **ATDF bitfields are multi-bit fields** (e.g. a `COM1A` field with mask 0xC0), while the datasheet names single bits (COM1A1 = bit 7). A field can span registers: WGM1 is in both TCCR1A and TCCR1B.
- **Compare by position, not by name:**
  - For a datasheet bit `(register R, bit b, name N)`, strip N's trailing digit to get the prefix (COM1A1 → COM1A, WGM13 → WGM1).
  - Agree iff ATDF register R has the same address **and** a field whose name equals the prefix and whose mask includes bit b.
  - **[verify the exact field names by printing the TCCR1A/TCCR1B/TCCR2A/TCCR2B entries in S3]**
- Report `atdf: {address, agree}` per register and `scores.atdf_agree_pct`.
- **Disagreement on a field codegen uses → `blocked`** (show both values).
- `datasheet_only` mode skips this module and sets `atdf: null`.

**2.6 `facts.py`** — assembles `device_facts.json`.
- Required registers: listed in CONTRACTS.md §3.
- Required rules: `OCR_DOUBLE_BUFFERED_PWM`, `FASTPWM_OCR_BOTTOM_SPIKE`, `FASTPWM_OCR_TOP_CONSTANT`, `OC_PIN_NEEDS_DDR`, each with a verified cite.
- **Upload mode (hosted; the brief says “take data sheet of the IC”, so the user must be able to supply one).** A full datasheet is several MB and Vercel caps request bodies at 4.5 MB, so the browser sends only the pages that matter:
  1. Browser: compute the file's sha256; extract per-page text with pdf.js (born-digital text extraction, not OCR); `POST /parse/datasheet/locate {sha256, pages:[{page, text}]}` (gzip; text only, cap 2.5 MB, ≤ 800 pages).
  2. API: if `sha256` is a library entry → return the cached `device_facts` immediately (0 model calls, ATDF scoring included). Otherwise run `locate.py` on the supplied text → `{target: [pages]}` (0 model calls).
  3. Browser: copy those pages (≤ 12) into a new PDF with pdf-lib (`copyPages`; no rendering, no rasterizing) and `POST /parse/datasheet/extract` multipart: `subset.pdf` (≤ 4 MB) + `orig_pages` (JSON list) + `sha256` + `consent_third_party_model=true`.
  4. API: re-extract the text of `subset.pdf` itself with pymupdf and run `extract.py` + `citations.py` against **that** text, never against client-supplied text. Map subset index → `orig_pages` for display (page numbers are client-reported; labelled so in the cite). No ATDF for an unknown file → `datasheet_only` mode. Facts cached in memory for the request only; nothing written to disk.
  - It's also the right shape for the 5,000-datasheet story: move pages, not PDFs.
- **Library mode** (hosted demo): datasheets live server-side in `data/datasheets/`, keyed by sha256, with facts cached in `data/demo_cache/datasheets/<sha>.json`. This is how the hosted app avoids Vercel's request-body limit (DEPLOY.md). It's also the small version of the "5,000-datasheet library" in the architecture story.

**Tests:**
- Citation check on synthetic pages: exact quote passes, paraphrase fails, whitespace variant passes.
- ATDF comparison: a fabricated datasheet bit (`TCCR1A bit 7 = WGM10`) → disagree.
- Locate on the real datasheet finds every target (golden page list committed after the first run).
- `facts.py` refuses to mark a field `known` without a verified cite.

---

## 3. `schematic/` → `netlist.json`

**3.1 `identity.py`**
- **Target selection (the brief's “active IC which is reprogrammable”).** After Pass A, list every IC with `ic_class` in {mcu, fpga_cpld}, plus any IC whose normalized part is in `config/devices.yaml` (the model's class is a hint; the device table decides).
  - None → `NO_PROGRAMMABLE_IC` → `blocked`: “No reprogrammable IC found on this schematic (found: {parts}). This tool generates firmware for a microcontroller it can program.” Stop; no B1/B2/C calls.
  - The target is the programmable IC whose normalized part matches the datasheet's device. Others are listed in `netlist.other_programmable` with “not targeted: no datasheet supplied” (e.g. the ATmega16U2 USB bridge on an Uno R3).
  - Programmable ICs present but none matches the datasheet → `IDENTITY_MISMATCH` (existing behaviour).
  - The matching part isn't supported in this version (e.g. RA4M1 on an Uno R4, ESP32) → `UNSUPPORTED_DEVICE` → `rejected`: “Found {part}. This version supports ATmega328P; adding a device needs its datasheet, register map and a simulator (§10.2).”
  - **Never assume the MCU is U1.** The Uno R3 schematic calls it something else. Use `netlist.target.refdes` everywhere downstream.
- Normalize the MCU part:
  - Strip the ordering suffix: `-PU`/`-P` → PDIP-28; `-AU`/`-A` → TQFP-32; `-MU`/`-M` → MLF/QFN-32.
  - Uppercase; remove spaces.
- `ATMEGA328P` ≠ `ATMEGA328` (the non-P part is a different device) → `IDENTITY_MISMATCH`.
- If the package isn't printed and the symbol doesn't say, it stays `unknown` → `PACKAGE_UNKNOWN`. That blocks B1 for the MCU, because the pin enum depends on the package.
- **Identity runs right after Pass A.** A mismatch stops the parse before B1/B2/C, which saves 3–5 of the 20 daily Flash calls. Fail fast on source problems.

**3.2 `inventory.py`** (Pass A, 1 Flash call)
Input: the original file bytes. Output: components with refdes, part, value, package, visible pins (number + name), plus the lists of net labels and power symbols seen. Prompt `A`.

**3.3 `connect.py`** (Passes B1 and B2)
- **B1, component view.** Two calls:
  1. The MCU alone. `pin` is an enum of that package's pin numbers from `device_facts.packages[pkg]`.
  2. Every other component together. `pin` is an enum of the union of their visible pin numbers.

  After each call, check each `(refdes, pin)` pair against that component's own pin set. An invalid pair → dropped + warning.
- **B2, net view.** One call: for every label and power symbol seen (plus "any other net you see"), list the `(refdes, pin)` members. Prompt `B2`.

**3.4 `reconcile.py`**
1. Turn B2 into a `pin → net` map.
2. For every pin on any component:
   - B1 = B2 → `known`, `resolved_by=agree`.
   - B1 ≠ B2, or only one side has it → disputed.
3. **Targeted re-query (Pass C):** one call for up to `requery_max_pins` disputed pins, prioritised by MCU pins on output, power and clock nets first. Each question gives the candidate nets from B1 and B2 plus `NC` and `cannot_tell`.
   - An answer within the candidates that matches one side → `known`, `resolved_by=requery`.
   - `cannot_tell`, or out of candidates → `ambiguous` with candidates; the pin goes into `netlist.disputes`.
4. Build `nets[]` from the resolved pins. A net's `kind`:
   - `power` if its name is in {VCC, +5V, 5V, AVCC, 3V3, +3V3},
   - `ground` if GND/AGND,
   - `nc` if NC,
   - otherwise `signal`.

**3.5 `validate.py`** (deterministic; codes from CONTRACTS.md §2)
- `PIN_NOT_IN_PACKAGE`: a pin number not in the package pinout.
- `NET_SINGLE_MEMBER`: a signal net with one member, unless it ends at a connector pin (connectors count as members).
- `POWER_SHORT`: a net containing both a power-named and a ground-named label, or MCU VCC and GND pins on the same net.
- `MISSING_POWER`: MCU VCC, AVCC and the GND pins must be on power/ground nets.
- `FLOATING_NET`: a label that appears with zero resolved members.
- `IDENTITY_MISMATCH` / `PACKAGE_UNKNOWN`: from identity.py.
- `VALUE_UNKNOWN`: an R or C on the output path without a known value (warning; the analog claim is disabled later).

**3.6 `kicad_gt.py` + `score.py`** (evaluation only, never in the parse path)
- Parse the KiCad XML netlist (`kicad-cli sch export netlist --format kicadxml`):
  - `<components><comp ref=…><value>…`
  - `<nets><net code name><node ref pin pinfunction/>…`
- Normalize net names: strip a leading `/` (local labels on the root sheet) **[verify on your export]**. Write `gt_netlist.json` in the netlist contract shape.
- Metrics:
  - **Component F1:** over `(refdes, normalized part/value)`.
  - **Pin→net accuracy:** over the GT pins, comparing normalized names.
  - **Edge F1:** over unordered pin pairs that share a net.
  - **Exact connectivity match:** the *partition* of pins into nets is identical (net names ignored). With labelled pins, that's equivalent to SGAnalog's graph-isomorphism criterion.
  - **Critical-pin errors:** wrong or ambiguous pins on the output path, power or clock.
- **Tests:** GT vs GT = 1.0 everywhere. Swapping one pin's net drops the exact match to false and the edge F1 below 1. Renaming every net leaves the exact match true.

---

## 4. `graph/` → `board_graph.json`, `subsystems.json`

**4.1 `build.py`**
- Build a NetworkX `Graph` with nodes and edges as in CONTRACTS.md §4:
  - `comp:` —HAS_PIN→ `pin:`
  - `pin:` —CONNECTED_TO→ `net:`
  - `pin:` (MCU) —SUPPORTS_FUNCTION→ `periph:OC1A`, taken from `device_facts` alt functions
  - `periph:` —USES_REGISTER→ `reg:`
- Export with `nx.node_link_data`.

**4.2 `subsystems.py`** (rules, deterministic)

| Kind | Rule |
|---|---|
| `power` | Nets of kind power/ground, plus capacitors with one pin on a power net and the other on ground (decoupling) |
| `clock` | A crystal or resonator (refdes Y*, X* or Q*, or a value ending in Hz, case-insensitive: `16MHz`, `16MHZ`, `16M`) between the **target** MCU's XTAL1/XTAL2 pins (by pin name), plus the caps from those nets to GND. Record `f_cpu_hz` from the crystal value (a cross-check against the planner's 16 MHz assumption: a mismatch → `blocked`) |
| `reset` | Net on the MCU RESET pin (PC6), plus its pull-up R and its cap |
| `programming` | A 2×3 connector whose nets include MISO, MOSI, SCK and RESET → ISP header |
| `rc_lowpass` | MCU pin P → net N1 → R (two-pin) → net N2; N2 has a C whose other pin is ground → `{drive_pin: P, r, c, fc = 1/(2πRC), node: N2}`. Values are parsed with SI prefixes (k, M, n, u/µ, p) |
| `user_input` | A switch between an MCU pin and ground (internal pull-up assumed) or a pull-up resistor |
| `connector` | Every J* not already classified |

**4.3 `overview.py`** (1 Flash-Lite call, prompt `OV`)
- Input: the subsystems JSON + node IDs only. No raw file; the model can't see anything new.
- Output: `claims[{text, node_ids}]`.
- Validation: every node ID must exist in the graph, and a claim's numbers must appear in the subsystem params (regex check for numbers). Failing claims are dropped and counted.

**Tests:**
- On `gt_netlist.json` for board A: exactly one `rc_lowpass` (drive pin U1.15, fc = 1591.55 Hz ± 0.01), `clock` f_cpu = 16 MHz, `programming` found.
- Board B: drive pin U1.5 (PD3).

---

## 5. `planner/` → `spec.json`, `plan.json`, run state

**5.1 `spec.py`** (1 Flash-Lite call, prompt `SPEC`, then deterministic checks)
- If `output_net` isn't in the netlist → `needs_clarification` with a question listing the candidate output nets (RC nodes and OC-pin nets).
- **Domain rules** (override the model):
  - If the output net is an `rc_lowpass` node → `analog`.
  - If it's a net directly on an OC pin and the shape is square/PWM → `digital`.
  - Sine, triangle or sawtooth on a raw digital pin:
    - If the board has an RC-filtered node → `rejected`: "A digital pin can only output PWM. Choose WAVE_OUT (the RC-filtered node) or add a filter." Include the candidate nets.
    - If the board has **no** RC node (e.g. a bare Uno R3) and the pin has an OC function → `needs_clarification` with two options: (a) a square/PWM on that pin; (b) firmware for an **external** first-order RC you will add, default 1 kΩ + 100 nF (editable). Option (b) sets `plan.rc.source = "assumed_external"`; the verifier uses those values, and the report and UI say "assumed external filter, not on the schematic" next to every analog number. Never present an assumed filter as read from the board.

**5.2 `uno_pins.py`** (board knowledge: Arduino Uno variant `pins_arduino.h`, cited in comments)
- `D0 PD0, D1 PD1, D2 PD2, D3 PD3, D4 PD4, D5 PD5, D6 PD6, D7 PD7, D8 PB0, D9 PB1, D10 PB2, D11 PB3, D12 PB4, D13 PB5, A0–A5 PC0–PC5`.
- The OC function comes from device_facts; it's **not** hard-coded here.
- Core conflicts:
  - Timer0 → `millis()`/`delay()` (reject D5/D6).
  - Timer1 → Servo library (warn).
  - Timer2 → `tone()` (warn).
  - PD0/PD1 → UART (reject).
- `TARGETS` for the simulator, keyed by OC function:
  - `OC1A: {port:"B", bit:1, ocr_addr:0x88, ovf_vector_word:0x1A}`
  - `OC1B: {port:"B", bit:2, ocr_addr:0x8A, ovf_vector_word:0x1A}`
  - `OC2A: {port:"B", bit:3, ocr_addr:0xB3, ovf_vector_word:0x12}`
  - `OC2B: {port:"D", bit:3, ocr_addr:0xB4, ovf_vector_word:0x12}`
  - All four were checked against avr8js 0.21.1 configs.

**5.3 `strategies.py`** (pure maths; every constant cited in a comment)

`dds_pwm_rc` (analog):
- Timer1 (OC1A/OC1B) WGM 5 or Timer2 (OC2A/OC2B) WGM 3, prescaler 1, TOP 255. `carrier = 16e6/256 = 62_500`.
- `M = round(f * 2**32 / 62_500)`; `f_actual = M * 62_500 / 2**32`.
- Feasible iff `1 <= f <= 2000` (at least 31.25 samples per cycle; first-order RC with fc ≈ 1.6 kHz). Otherwise reject: "{f} Hz exceeds the 2 kHz analog limit of this board: 62.5 kHz update rate and RC cutoff {fc:.0f} Hz."
- Gain at f: `1/sqrt(1+(f/fc)^2)`; phase: `-degrees(atan(f/fc))`.
- ISR vector: TIMER1_OVF_vect / TIMER2_OVF_vect. ISR gate 200 cycles (measured 115).

`hwpwm_t1_mode14` (digital, OC1A/OC1B):
- For N in [1, 8, 64, 256, 1024] (CS1 = 1..5): `TOP = round(16e6/(N*f)) - 1`.
- Take the first N with `TOP <= 65535` **and** `TOP >= 99` (1% duty resolution), and check `|16e6/(N*(TOP+1)) - f|/f <= 0.5%`.
- `CMP = round(duty/100*(TOP+1)) - 1`, clamped to [0, TOP].
- Feasible f: 1 Hz … 100 kHz.

`hwpwm_t2_mode7` (digital, **OC2B only**):
- For N in [1, 8, 32, 64, 128, 256, 1024] (CS2 = 1..7): `TOP = round(16e6/(N*f)) - 1` with `TOP <= 255`, the same error check and `TOP >= 99`.
- OCR2A = TOP, OCR2B = CMP. For 1 kHz → N = 64, TOP = 249, CMP = 124.
- OC2A can't be both TOP and output → reject D11 for arbitrary frequency.

**Tests (exact numbers):**
- 1 kHz → M = 68_719_477.
- 100 Hz → M = 6_871_948.
- 2 kHz → M = 137_438_953.
- 2.5 kHz analog → rejected.
- Mode 14 at 1 kHz/50% → N = 1, TOP = 15999, CMP = 7999.
- Mode 14 at 50 Hz → N = 8, TOP = 39999.
- Mode 14 at 1 Hz → N = 256, TOP = 62499.
- Mode 7 at 1 kHz/50% → N = 64, TOP = 249, CMP = 124.
- D2 → rejected (no OC). D5 → rejected (Timer0).

**5.4 `plan.py`**
1. Resolve output net → drive pin:
   - If the net is an `rc_lowpass` node, walk back through R.
   - If it's an OC net, use it directly.
2. Pin → OC function (device_facts) → strategy by domain → maths → conflicts → `plan.json` with `rejected[]` and `explanation`.
3. The explanation is a template string filled from numbers. No model call.

**5.5 `gate.py`** → returns the next `RunState`.

| Outcome | Conditions |
|---|---|
| `blocked` | Any validation error; identity mismatch; ATDF disagreement on a used register; crystal ≠ 16 MHz |
| `needs_confirmation` | Any `ambiguous` pin or value on the output path, power or clock; a spec clarification; a codegen-used datasheet value with `figure` or `scan` evidence that isn't corroborated (§2.3b) |
| `rejected` | Plan status rejected |
| `ready_to_generate` | Otherwise |

If R or C is `unknown` → still `ready_to_generate`, but with `analog_claim = false` (the report is digital only).

---

## 6. `codegen/` → `codegen.json`

**6.1 `templates.py`**
- Jinja2 templates in `firmware/templates/`, rendered **only** from `plan.json` values.
- These are the deterministic fallback **and** the reference shown to the model.
- The golden sketches in `firmware/golden/` are the rendered templates for the demo plans. A test checks that rendering == golden.

Reference template `dds_t1.cpp.j2` (Timer2 is analogous: TCCR2A = COM2x1|WGM21|WGM20, TCCR2B = CS20, TIMSK2 = TOIE2, ISR(TIMER2_OVF_vect), OCR2x):

```cpp
// Generated by CircuitMind from plan {{ run_id }} — {{ shape }} {{ f_hz }} Hz on {{ arduino }} ({{ port }} / {{ func }})
#include <Arduino.h>
#include <avr/pgmspace.h>

static const uint8_t LUT[256] PROGMEM = { {{ lut_csv }} };   // {{ shape }}, clamped 1..254
static volatile uint32_t phase = 0;
static const uint32_t TUNING = {{ tuning_word }}UL;          // f = TUNING * 62500 / 2^32 = {{ f_actual }} Hz

ISR(TIMER1_OVF_vect) {                                       // fires every 256 CPU cycles (62.5 kHz)
  phase += TUNING;
  {{ ocr_low }} = pgm_read_byte(&LUT[(uint8_t)(phase >> 24)]);
}

void setup() {
  DDR{{ port_letter }} |= _BV(DD{{ port_letter }}{{ bit }});  // OC pin must be an output
  cli();
  TCCR1A = _BV({{ com_bit }}) | _BV(WGM10);                  // assign, don't OR: init() preset WGM10 + /64
  TCCR1B = _BV(WGM12) | _BV(CS10);                           // WGM 5 = 8-bit fast PWM, prescaler 1
  {{ ocr_low }} = 128;
  TIMSK1 = _BV(TOIE1);
  sei();
}

void loop() {}
```

`hwpwm_t1_mode14.cpp.j2`: `TCCR1A = 0; TCCR1B = 0; ICR1 = TOP; OCR1x = CMP; TCCR1A = _BV(COM1x1) | _BV(WGM11); TCCR1B = _BV(WGM13) | _BV(WGM12) | <CS bits>;` with the DDR bit set first.

`hwpwm_t2_mode7.cpp.j2`: `TCCR2A = 0; TCCR2B = 0; OCR2A = TOP; OCR2B = CMP; TCCR2A = _BV(COM2B1) | _BV(WGM21) | _BV(WGM20); TCCR2B = _BV(WGM22) | <CS2 bits>;`

The golden versions of all four were measured in the spike (ARCHITECTURE.md §4.10).

**6.2 `generate.py`** (1 Flash-Lite call, prompt `GEN`)
- Input: the plan, the relevant device facts (registers and bits with cites), the rendered template as **reference**, and the hard rules.
- Output: `{sketch, explanations[{lines, text, cites}]}`.
- The file is compiled as **.cpp**, not .ino, so Arduino's automatic prototypes don't apply. The prompt says so.

**6.3 `lint.py`** (strip comments and strings first; regex/AST-lite)

| Rule | Check |
|---|---|
| `ASSIGN_TCCR` | Every `TCCR[12][AB]` write in `setup` uses `=`; no `TCCRnx |=` |
| `DDR_SET` | `DDR<port> |= _BV(DD<port><bit>)` or an equivalent assignment is present for the planned pin |
| `NO_CORE_IO_ON_OUTPUT_PIN` | No `pinMode(N` / `digitalWrite(N` / `analogWrite(N` where N is the Arduino pin number or the `PIN_*` alias |
| `ISR_VECTOR_MATCHES_PLAN` | DDS: exactly one `ISR(<planned vector>)`. hwpwm: no ISR required |
| `LUT_CLAMPED` | Every LUT literal is in 1..254, there are 256 entries, and it's in PROGMEM |
| `TOP_BEFORE_CLOCK` | hwpwm: the ICR1/OCR2A assignment comes before the TCCRnB assignment that sets CS bits |
| `NO_DELAY_IN_ISR` | No `delay`/`Serial`/`millis` inside an ISR body |
| `CONSTANTS_MATCH_PLAN` | The tuning word / TOP / CMP literals equal the plan values |
| `SOURCE_POLICY` | `security.policy.check(sketch) == []`. Same allowlist the build service enforces (SECURITY.md §4.1). Code that fails is never signed |

A lint failure counts as a repair attempt (the diagnostics are lint messages).

---

## 7. Build service (`services/build/`) → `build.json` (SECURITY.md §4.1 is binding)

A separate Vercel project. Its environment holds **only** `BUILD_SIG_KEY`. At startup it asserts that `GEMINI_API_KEY` and `DEMO_KEY` are **absent** and refuses to start otherwise.

**Request flow** (`POST /build {sketch, signature}`):
1. **Signature:** recompute `HMAC-SHA256(BUILD_SIG_KEY, sha256(sketch) ‖ plan_sha256 ‖ expires)`; compare with `hmac.compare_digest`; check the expiry and that `sha256(sketch)` matches. Any failure → 401, `stage: signature`.
2. **Source policy:** port `reference/security/source_policy.py` unchanged (same tests). Violations → 200 with `ok:false, stage: policy, violations`.
3. **Sandboxed compile:** port `reference/security/safe_compile.py`:
   - Clean env `{PATH, LANG, TMPDIR}`; per-request temp dir as `cwd` and `TMPDIR`, removed in `finally`.
   - `-nostdinc` + `-isystem` for the toolchain's own include dirs; **`-I` (not `-isystem`) for the Arduino core and variant** (on AVR, `-isystem` gives implicit `extern "C"` and breaks the core **[measured]**).
   - `-ftemplate-depth=64 -fconstexpr-depth=64 -fno-diagnostics-show-caret -fdiagnostics-color=never`.
   - `RLIMIT_AS` 1 GiB, `RLIMIT_CPU` 20 s, `RLIMIT_FSIZE` 16 MiB, `RLIMIT_NOFILE` 256; stdin `/dev/null`; 25 s wall timeout; process group killed on timeout.
   - Flags otherwise identical to the spike: `-mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10819 -DARDUINO_AVR_UNO -DARDUINO_ARCH_AVR -Os -ffunction-sections -fdata-sections -std=gnu++11 -fno-exceptions -fno-threadsafe-statics`. No LTO.
   - Steps:
     1. `avr-g++ -c sketch.cpp`
     2. `avr-gcc … sketch.o core.a -lm`
     3. `avr-size -A`
     4. `avr-objcopy -O ihex -R .eeprom`
4. **Output filter:** only diagnostics matching `^sketch\.cpp:(\d+):(\d+): (error|warning): (.*)$` (≤ 300 characters each, ≤ 20). Otherwise a generic message. The HEX is returned only if flash ≤ 32,256 B and RAM ≤ 2,048 B.

**Toolchain:**
- Root: `CM_TOOLCHAIN`. Local: system avr-gcc. Vercel: `/tmp/avr`, extracted at cold start from `toolchain/avr-min.tar.xz`.
- **Verify the archive's sha256 before extracting**, and extract with `tarfile` `filter="data"` (Python ≥ 3.11.4).
- `core.a` + headers come from `toolchain/build_core.sh` at a pinned ArduinoCore-avr tag, recorded in `build.json.toolchain`.

**Templates and generated code must satisfy the policy:**
- Only `#include <Arduino.h>`, `<avr/io.h>`, `<avr/interrupt.h>`, `<avr/pgmspace.h>`, `<stdint.h>`.
- The LUT is **inlined** (no `#include "lut.inc"`).
- No `asm`, `#pragma`, `##` or raw strings.

**Tests:**
- All golden sketches compile through the full service path.
- A missing semicolon → `ok=false` with a `sketch.cpp` line number.
- The whole `reference/security/test_security.py` suite (25/25 attacks rejected; 4/4 legitimate sketches compile; policy-off containment).
- Signature tests: unsigned, wrong key, expired, sketch modified after signing → 401.
- Startup refuses if a forbidden env var is present.
- **The arduino-cli reference build of each golden sketch gives the same verification metrics** (TESTING_EVAL.md).

## 7b. `cm/security/sign.py` (in the API)
- `sign(sketch, plan) -> signature`. Called by `/generate` and `/repair` **only after** lint passes **and** `source_policy.check(sketch) == []`. The API runs the same policy, so bad code is caught before signing and before it ever crosses to the build service.
- `BUILD_SIG_KEY`: 32 random bytes, base64 in env. Rotate after any shared demo period.

---

## 8. `repair.py`

The diagnostic classes the verifier and compiler emit, and the hint for each:

| Class | Hint |
|---|---|
| `COMPILE_ERROR` | Line + message |
| `LINT:<rule>` | The rule text |
| `PIN_NOT_DRIVEN` | No edges on the planned pin: check COMnx1 and DDR |
| `CARRIER_WRONG` | Measured carrier ≠ 62.5 kHz: check WGM and CS bits |
| `FREQ_WRONG` | Measured vs expected: check the tuning word / TOP / prescaler |
| `SHAPE_WRONG` | NCC below 0.98: check the LUT and the phase index (top 8 bits) |
| `THD_HIGH` | — |
| `ISR_OVER_BUDGET` | — |
| `DUTY_WRONG` | Check CMP = round(duty·(TOP+1)) − 1 |
| `TRACE_INVALID` | — |

- Prompt `REP` gets: the plan, the previous sketch and the diagnostics (never the whole trace).
- At most 3 attempts (lint, compile and verify failures all count). Then `template_fallback`, which is compiled and verified like anything else.
- **Stop immediately** (no repair) on source problems: identity, ambiguity, an impossible spec.

---

## 9. `pipeline.py` + `cli.py`
The CLI runs exactly the same stages the browser orchestrates (CONTRACTS.md §12), writing to `runs/<run_id>/`.

| Command | What it does |
|---|---|
| `cm datasheet <pdf> [--datasheet-only]` | Writes device_facts |
| `cm schematic <file> --facts <device_facts.json>` | Writes netlist + graph + subsystems |
| `cm score --pred <netlist.json> --gt <gt_netlist.json>` | Scores a parse |
| `cm plan --board <dir or run> --prompt "<text>"` | Writes spec + plan |
| `cm run --board demo_a --prompt "<text>" [--live]` | Full loop; local sim via `node packages/simverify/dist/cli.js` |
| `cm demo-cache --board demo_a` | Runs live once and writes `data/demo_cache/demo_a/` |
| `cm eval` | TESTING_EVAL.md |
| `cm compile <sketch.cpp>` | Compiles one sketch |

`cm run` prints a one-screen summary: state, strategy, pin, key numbers, metrics with pass/fail, calls, cache hits, timings.

## 10. `app.py` (FastAPI, `circuitmind-api`). SECURITY.md §4.3 is binding

- Endpoints exactly as in CONTRACTS.md §12. **There's no compile endpoint here.** Compiling lives only in the build service.
- **Auth:** `X-Demo-Key` on model-calling endpoints (`/parse/*`, `/plan` when the spec isn't cached, `/generate` when not cached, `/repair`), compared with `hmac.compare_digest`. Missing or wrong → 401 "Live model calls need the demo key; cached demo boards work for everyone."
- **CORS:** only `WEB_ORIGIN` + localhost. CORS isn't auth; the key still applies.
- **Validation:**
  - Pydantic with `extra="forbid"` on every body.
  - Upload ≤ 4 MB; magic bytes (`%PDF-`, `\x89PNG`, `\xFF\xD8\xFF`); `consent_third_party_model` must be true.
  - `board` ∈ {demo_a, demo_b, demo_c_mismatch, demo_d_no_oc, demo_e_no_mcu, real_uno_r3}, mapped to constant paths (never joined from input).
  - Datasheet subset: ≤ 4 MB, ≤ 12 pages, `%PDF-` magic, opened by pymupdf inside a try with a time limit; documents with JavaScript, embedded files or encryption are rejected (`stage: upload`). Locate text body ≤ 2.5 MB, ≤ 800 pages, each page ≤ 20 k characters.
  - Net-name regex; prompt ≤ 500 characters.
- **Re-validation:** recompute the validator, gate and plan maths on client-supplied artifacts. A mismatch → 409.
- **Signing:** `/generate` and `/repair` return signed codegen (§7b) only when lint + policy pass. Otherwise they repair, or return `ok:false`.
- **Uploads:** read into memory, sent to the model, never written to disk, never cached server-side, never logged.
- **No outbound requests** except the model provider (no user-supplied URLs → no SSRF).
- **Errors:** `{error:{code,message,stage}}`, no stack traces. `QuotaExceeded` → 429: "Free model quota reached for today; demo boards still work from cache."
- **Headers:** `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on responses with user data.
- **Logs:** method, path, status, latency, run_id, call count. Never headers, bodies, files, prompts, code or keys.
- **Rate limiting:** best-effort per-IP token bucket in memory (per instance; documented residual risk).
- `/health` reports readiness only. It never echoes env or configuration.

## 11. `mcp_server.py` (MCP Python SDK 2.x, `MCPServer`, stateless Streamable HTTP, mounted at `/mcp`)

| Tool | Input | Output (always with citations / node IDs) |
|---|---|---|
| `board_list` | — | Demo boards available |
| `board_netlist` | `board` | Components + nets |
| `board_trace_net` | `board, net` | Members, the subsystem the net belongs to, connected MCU functions |
| `board_subsystems` | `board` | subsystems.json |
| `datasheet_lookup` | `query` (register/bit/pin name) | `{value, quote, page}` from device_facts |
| `plan_waveform` | `board, shape (enum), freq_hz (number, 0.1–100000), duty_pct (0–100, optional), output_net (regex)` | plan or rejection with reason. **Structured arguments, fully deterministic, no model call** |

- Read-only over the committed public demo artifacts. **No tool calls a model, compiles, or executes anything**, so there's no key and no consumption risk (SECURITY.md §4.6).
- Arguments are validated (enums, regexes, ranges, lengths); errors are returned as tool errors, never as exceptions. Tool descriptions are static strings. Datasheet quotes are returned inside a `data` field.
- The server holds no upstream tokens: no token passthrough.
- **Tests:** an MCP client from the SDK calls `board_trace_net("demo_a","WAVE_OUT")` and gets R1, C1, the drive pin U1.15 / OC1A, and fc.

---

## Verified / changed during the build (24 Nov 2026; the real source won)
- **§2.1** pymupdf `page.get_text()` is used for both locating and the citation check; pymupdf4llm took no part in either and is not used (logged S3).
- **§2.2** Heading = a line with a section number ("16.11.1 TCCR1A – …") or right after a number-only line; table-of-contents pages (dotted leaders) are skipped. Measured on DS40002061**B** (653 pages): pinout p12; alt functions B p91, D p97; TC1 Output Compare Units p128–129; TC1 Fast PWM p132–134; TCCR1A p140; Register Summary p621, rows used p622–624. The three extraction groups total exactly 12 pages.
- **§2.3b/2.4** In rev B the per-register bit drawing on p140 is NOT in the text layer, but the Register Summary is (one cell per line, bit 7 → 0). Register facts therefore use `table` evidence from the summary row, and `citations.register_row()` re-derives the bit positions from the quoted row, so a model that quotes the right row but shuffles the bits is caught (test).
- **§2.5 [verified]** ATDF field names: TCCR1A `COM1A` 0xC0, `COM1B` 0x30, `WGM1` 0x03; TCCR1B `ICNC1`, `ICES1`, `WGM1` 0x18, `CS1` 0x07; TCCR2B has a single-bit field **`WGM22`** (not `WGM2`) and `CS2`. So a bit agrees if a field is named the bit OR its prefix and the mask covers the bit. 16-bit registers are one entry (`OCR1A` size 2 at 0x88): OCR1AL = offset, OCR1AH = offset + 1. DDRx/OCR2x have no bitfields → address-only comparison. ATDF `<pinouts>` corroborates package pin numbers (PDIP28 pin 15 = PB1).
- **§2.6** Document id/revision and the covered devices are read from the page header by code (`DS40002061B-page N`, `ATmega48A/PA/88A/PA/168A/PA/328/P`), not by the model.
- **§3.1** Identity: a programmable part that the datasheet *covers* but that isn't the datasheet device (ATmega328 non-P) → `IDENTITY_MISMATCH`; a programmable part outside the family (RA4M1) → `UNSUPPORTED_DEVICE`. Families come from `config/devices.yaml`.
- **§3.4** A pin that B1 marks NC and no B2 net lists is consistent (B2 only lists drawn nets) → `agree`, not a dispute. Unlabeled nets keep B2's grouping (`UNLABELED_n`).
- **§3.5** Severity: errors = PIN_NOT_IN_PACKAGE, POWER_SHORT, MISSING_POWER, IDENTITY_MISMATCH, NO_PROGRAMMABLE_IC, UNSUPPORTED_DEVICE; warnings = NET_SINGLE_MEMBER, FLOATING_NET, VALUE_UNKNOWN, PACKAGE_UNKNOWN (→ needs_confirmation).
- **§4.2** Clock rule: a value counts as a frequency only if it says "Hz" or the part is Y/X/Q (the real UNO R3 has a 1 MΩ R2 across XTAL1/XTAL2 whose "1M" would otherwise read as 1 MHz). Target pins are matched by datasheet name OR alternate function (XTAL1 is an alternate function of PB6).
- **§5.1** A pin the user names ("D5") is read from the prompt with a regex and checked before any clarification: prompt 7 must be *rejected*, not asked for a frequency.
- **§6.1** The templates keep the measured reference structure (`volatile uint32_t tuning`, `OCR1A = 128`), so the goldens are code-identical to the sketches the spike measured (ISR 115 cycles). Template text is ASCII only: the source policy rejects non-ASCII, so the "—" in the reference header became ":".
- **§7b** The API refuses to sign without `BUILD_SIG_KEY` (503); the CLI signs with a per-process random key that the local compile verifies.
- **§10** The API never writes a model cache (read-only bundle; no cross-user data, LLM02). Demo prompts are served from the committed cache without the key (`cache_only`); a miss needs the key.
