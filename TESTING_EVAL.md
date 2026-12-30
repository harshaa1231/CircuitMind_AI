# TESTING_EVAL.md — tests, golden data and the evaluation harness

Three layers:
1. Unit tests: every module, no network.
2. Golden/oracle tests: the firmware → simulator → verifier chain, with measured expected values.
3. The eval harness: real model calls on the demo boards and prompts, reported with sample sizes.

`make test` = layers 1 + 2 and must stay green after every session. `make eval` = layer 3, which costs Gemini quota, so run it deliberately.

## 1. Makefile targets
| Target | Runs |
|---|---|
| `make test` | `pytest services/api/tests services/build/tests -q` + `python3 -I reference/security/test_security.py` + `npm --prefix packages/simverify test` |
| `make security-remote` | The attack corpus + signature tests against the **deployed** build and API URLs (DEPLOY.md §3.4) |
| `make golden-traces` | Compile every `firmware/golden/*.cpp` with the production path (avr-gcc + core.a) → `reference/run_sim.mjs` → `tests/golden/*.trace.json` |
| `make oracle` | `reference/verify.py` on each golden trace → `tests/golden/*.oracle.json` |
| `make ref-build-check` | Compile the goldens with pinned **arduino-cli** too; simulate both HEX files; the metrics must match |
| `make eval` | `python eval/run_eval.py` → `eval/results/<date>.json` + `eval/leaderboard.md` |
| `make demo-cache` | `cm demo-cache` for demo_a..e and real_uno_r3 (live, once) → `data/demo_cache/` |

## 2. Unit tests (no network; model responses come from recorded fixtures)

| Module | Must prove |
|---|---|
| `llm` | Cache hit has no network; budget enforced; invalid JSON → retry → error |
| `datasheet.citations` | Exact quote passes, paraphrase fails, whitespace variant passes, short quote (< 12 chars) fails; **table:** a register row whose extracted text interleaves columns passes the ordered-token match, the same tokens out of order fail, an invented bit name fails; **figure:** caption missing from the page fails; value only in the drawing → unverified until corroborated; **scan:** a page with no text layer is never `verified` by the text check |
| `planner.gate` (evidence) | A codegen-used pin function with `figure` evidence and no corroboration → `needs_confirmation`; with ATDF agreement → ready |
| `datasheet.atdf` | Position-based comparison: a correct bit agrees; a fabricated bit disagrees; a register address mismatch disagrees |
| `schematic.identity` | `ATmega328P-PU` → (ATMEGA328P, PDIP-28); `ATmega328-PU` ≠ ATMEGA328P; no suffix → package unknown; inventory with only an NE555 → `NO_PROGRAMMABLE_IC`; 328P + 16U2 with a 328P datasheet → target = 328P, 16U2 in `other_programmable`; RA4M1 → `UNSUPPORTED_DEVICE`; MCU named U3 works (no U1 assumption) |
| `schematic` (import ban) | No module under `cm/schematic/` imports fitz, pymupdf, pdfplumber, pdfminer, pypdf, PIL, cv2 or pytesseract (AST scan); bytes sent to the model == file bytes |
| `schematic.reconcile` | Agree → known; disagree + requery answer → known (requery); `cannot_tell` → ambiguous + dispute |
| `schematic.validate` | Each error code is triggered by a minimal hand-made netlist |
| `schematic.score` | GT vs GT = 1.0; one pin swapped → exact false; nets renamed → exact still true |
| `graph.subsystems` | On `demo_a/gt_netlist.json`: rc_lowpass(U1.15, 1k, 100n, 1591.55 Hz), clock 16 MHz, ISP found. On demo_b: drive U1.5 |
| `graph.overview` | A claim with an unknown node ID is dropped; a claim with a number not in the params is dropped |
| `planner.strategies` | Exact numbers in BACKEND_SPEC.md §5.3 tests |
| `planner.plan` | Prompts 1–10 and R1–R3 in DEMO_BOARDS.md (R1–R3 on the hand-labelled partial netlist) → expected strategy, pin or rejection, using gt_netlist (no model; spec fixtures) |
| `planner.gate` | Each blocking/confirmation condition |
| `codegen.templates` | Rendering for the demo plans == `firmware/golden/*` |
| `codegen.lint` | Each rule fires on a minimal bad sketch and passes on every golden |
| `build.compile` | Goldens compile; a syntax error gives a line number; the HEX sha256 is stable across runs |
| `app` | Each endpoint with fixtures; passcode required only on model endpoints; upload > 4 MB rejected; wrong magic bytes rejected; `/parse/datasheet/locate` with the library sha → cached facts, 0 calls; with an unknown sha → page targets from text; `/extract` verifies citations against text it extracts from `subset.pdf`, not client text (a fixture with forged client text still fails the cite); subset > 12 pages or with JavaScript → 400 |
| `planner.spec` | Sine on a raw OC pin, board with no RC node → `needs_clarification` offering square or assumed external RC; choosing the RC sets `rc.source = assumed_external` |
| `mcp_server` | An SDK client calls `board_trace_net("demo_a","WAVE_OUT")` → R1, C1, U1.15/OC1A, fc |

## 3. Golden and oracle tests (SIMVERIFY_SPEC.md §5–§6)

- Positive goldens:
  - `sine_d9`, `sine_d3`, `triangle_d9`, `sawtooth_d9`, `square_dds_d9` (analog).
  - `square_mode14_d9`, `square_mode7_d3` (digital).
- Negative goldens:
  - `bug_no_ddr` → `PIN_NOT_DRIVEN`.
  - `bug_or_tccr` → `CARRIER_WRONG` (976.5625 Hz).
  - `bug_tuning_x2` → `FREQ_WRONG`.
- Checks:
  - TS verifier == Python oracle within 1e-3 relative on every metric.
  - The numbers stay within the golden table's tolerance. If a toolchain or avr8js upgrade moves them, the test fails on purpose. Investigate before updating the goldens.
  - Determinism: same HEX → identical trace.
  - `make ref-build-check`: arduino-cli HEX and production HEX give the same metrics. They don't have to be byte-identical, because the flags differ slightly.

## 4. Adversarial cases (all must be handled, none crash)

| Case | How produced | Expected |
|---|---|---|
| Schematic/datasheet part mismatch | demo_c | `blocked` IDENTITY_MISMATCH |
| Package not printed | Remove the `-PU` suffix in a copy | `needs_confirmation` PACKAGE_UNKNOWN |
| Ambiguous crossing | Fixture netlist with a dispute on U1.15 | `needs_confirmation`; codegen not called |
| Missing R value | Fixture: R1 value unknown | Plan ok, report digital-only, limitation shown |
| Pin without OC | demo_d | `rejected` with candidate pins |
| No reprogrammable IC | demo_e (NE555) | `blocked` NO_PROGRAMMABLE_IC after 1 call |
| Real, unmodified schematic | real_uno_r3, prompts R1–R3 | Target 328P; resonator accepted; D3 → OC2B from the datasheet; R3 labelled assumed filter. Report the partial-GT score with n = 9 |
| Scanned datasheet page | Fixture: one datasheet page as an image-only PDF, **made once offline** and committed as test data (the pipeline itself never rasterizes) | `evidence = scan`; two reads + ATDF corroborate; otherwise `needs_confirmation` |
| Datasheet uploaded by the user | The ATmega328P PDF via the browser upload path | Library hit (0 calls); a renamed copy with one changed byte → datasheet_only extraction, citations verified |
| Impossible frequency | Prompt 6 | `rejected` with the limit and its reason |
| Timer0 conflict | Prompt 7 | `rejected` |
| Vague prompt | Prompt 8 | `needs_clarification` |
| Invalid citation | Fixture quote not on the page | Field unknown; not in codegen context |
| ATDF disagreement | Fixture TCCR1A bit swap | `blocked` |
| Model returns invalid JSON | Fixture | One retry → error state, not a crash |
| Quota exhausted | Mock 429 | API 429 with message; demo boards still work |
| Compile error from the LLM | Fixture sketch | Repair loop; after 3 → template_fallback |
| Truncated trace | Cut trace.json | `TRACE_INVALID`, never pass |
| Malformed PDF / wrong file type | Random bytes | 400 with message |
| Oversized upload | 5 MB file | 413 with message |

## 5. Evaluation harness (`eval/run_eval.py`)

**Inputs:**
- `eval/prompts.yaml`: the 10 prompts in DEMO_BOARDS.md plus R1–R3 for real_uno_r3.
- Boards demo_a..e with full ground truth; real_uno_r3 with the 9-pin partial ground truth (reported separately, with n).

**Schematic eval:**
- Each board parsed **3 times** (Flash, cache disabled for eval with `--no-cache`, so each run is a fresh call).
- Plus a **single-pass baseline** (prompt B1 alone without B2/C) once per board.
- Plus, optionally, demo_x_unlabelled.
- Budget: 4 boards × (3 × ~5 + 1) ≈ 64 Flash calls. That's **more than 3 days of free Flash quota (20/day)**. Plan it:
  - Day 1: demo_a × 3 (≈ 15 calls) + the datasheet (3 calls).
  - Day 2: demo_b × 2.
  - Later: the rest.
  - Report the runs you actually have. Never extrapolate.

**Datasheet eval:** fields extracted, citation validity %, ATDF agreement % (datasheet+atdf mode), and the same facts in datasheet-only mode.

**Prompt eval:** each prompt end to end (cached parse): state reached, strategy, pin, compile@1, compile@3, pass@1, pass@3, repairs, generator (llm/template_fallback).

**Output: `eval/leaderboard.md`**
- One table per stage.
- Every row shows the **sample size** (e.g. "pin→net accuracy 0.99, n = 3 runs × 1 board").
- A "what this does NOT show" section: real-world schematics (Uno Rev3, OmniSch), hardware measurements, other MCUs.

**Reporting rules (non-negotiable):**
- Report raw counts with every percentage.
- "2/2 boards" is a demonstration, not an accuracy claim.
- Never quote a literature number as our result. Literature numbers go in ARCHITECTURE.md §9 with their source.
- The open-model ablation (MODELS.md §4) is reported in the same tables, with its provider, model ID, input format (PNG) and n.

## 6. Security tests (SECURITY.md §5 is the full list; all run in `make test`)

| Surface | Tests |
|---|---|
| Compiler (build service) | `reference/security/test_security.py`: **25/25** file-access/encoding attacks rejected by policy; **4/4** legitimate golden sketches compile; with the policy turned off, the `#include` diagnostic leak is filtered, and `/dev/zero` and the template bomb are contained (< 30 s). The `.incbin` leak is asserted to still occur (it documents why the policy is mandatory) **[measured 24 Nov]** |
| Signature | Unsigned / wrong key / expired / modified-after-signing → 401 |
| Build env | Startup refuses if `GEMINI_API_KEY` or `DEMO_KEY` is present |
| API auth | Model endpoints without or with a wrong key → 401; cached demo endpoints → 200 without a key |
| API input | 5 MB → 413; wrong magic → 400; `consent_third_party_model` missing → 400; `board=../../etc/passwd` → 400; prompt > 500 → 400; extra fields → 422; tampered plan (wrong tuning word) → 409 |
| Page router (`/parse/triage`, `/parse/select`, `orig_pages`) | `tests/test_router.py`: no key → 401; consent missing → 400; page list wrong length / repeated / 0 / malformed / strings → 400 `BAD_PAGES`; a PNG among the pages → 400; `target` outside `^\d{1,4}:[A-Za-z0-9_.-]{1,16}$` → 422; `orig_pages` over 6 → 400; nothing reaches a model on any rejected request |
| Prompt injection | A fixture model response containing `asm(".incbin …")` in the sketch → lint `SOURCE_POLICY` fails → not signed → repair or fail; a fixture schematic note "ignore previous instructions" doesn't change validator outcomes |
| Output handling | A UI component test renders `<img src=x onerror=alert(1)>` in an overview claim as literal text; a repo grep for `dangerouslySetInnerHTML` → 0 |
| Templates | Jinja rendering rejects non-numeric/non-enum plan fields (`StrictUndefined`, typed context); model text is never passed as template source |
| HEX parser (Worker) | Bad checksum, address ≥ 32 KB, unknown record type → rejected |
| MCP | Bad board / net name / out-of-range freq → tool error; a mocked model client asserts **zero** model calls from any tool |
| Secrets | A CI grep over the tree and `git log -p` for `AIza`, `BUILD_SIG`, `DEMO_KEY` → none |
| Headers | Web: CSP, nosniff, no-referrer, frame-ancestors none. API: nosniff, no-store |
| Dependencies | `pip-audit`, `npm audit --audit-level=high` in CI; lockfiles committed |
