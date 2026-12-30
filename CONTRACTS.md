# CONTRACTS.md — artifact schemas and API

Every pipeline stage reads and writes exactly these artifacts. Implement them as Pydantic v2 models in `services/api/cm/contracts.py`, and generate TypeScript types from them for the web app (`packages/contracts`). If a field isn't here, it doesn't exist. Change this file first, then the code.

## 0. Shared types

```text
Status      = "known" | "unknown" | "ambiguous" | "not_applicable"
Field<T>    = { value: T | null, status: Status, candidates?: T[] }      # candidates only when ambiguous
Cite        = { doc: "datasheet" | "schematic" | "atdf", page: int | null, section: str | null,
                quote: str | null, verified: bool,                        # verified = the quote passed the check for its evidence kind
                evidence: "text" | "table" | "figure" | "scan",           # where on the page the value was read (BACKEND_SPEC.md §2.4)
                figure: str | null,                                       # caption id for figure evidence, e.g. "Figure 1-1"
                corroborated_by: ("atdf" | "text" | "second_read" | "human")[],
                page_reported_by_client: bool | null }                    # upload mode: page numbers come from the browser
                # An empty cite {} is valid and means "no verified evidence" (verified = false).
NodeId      = str   # "comp:U1", "pin:U1.15", "net:PWM_OUT", "periph:OC1A", "reg:TCCR1A", "sub:power"
RunState    = "interpreting" | "needs_confirmation" | "blocked" | "rejected" | "ready_to_generate"
            | "generating" | "compiling" | "simulating" | "verified" | "verification_failed"
Strategy    = "dds_pwm_rc" | "hwpwm_t1_mode14" | "hwpwm_t2_mode7"
```

Rules:
- `value` is never filled in when `status` is `unknown`.
- Every artifact carries `schema` (e.g. `"netlist/v1"`) and `run_id`.

## 1. source_manifest.json
```json
{ "schema": "manifest/v1", "run_id": "r_20261124_101500_ab12",
  "inputs": { "schematic": {"name": "board_a.pdf", "sha256": "…", "bytes": 48211, "mime": "application/pdf"},
              "datasheet": {"name": "ATmega328P.pdf", "sha256": "…", "bytes": 0, "mime": "application/pdf"},
              "prompt": "1 kHz sine on WAVE_OUT" },
  "models": {"schematic": "<flash id>", "text": "<flash-lite id>"},
  "prompt_versions": {"A": "a1", "B1": "b1", "B2": "b2", "C": "c1", "DS": "d1", "SPEC": "s1", "GEN": "g1", "REP": "r1", "OV": "o1"},
  "source": "demo_cache" }
```
`source` is `"demo_cache"` or `"live"`.

## 2. netlist.json (schematic interpretation, after reconcile + validate)
```json
{ "schema": "netlist/v1", "run_id": "…",
  "components": [
    { "refdes": "U1", "part": {"value": "ATmega328P-P", "status": "known"},
      "value": {"value": null, "status": "not_applicable"},
      "package": {"value": "PDIP-28", "status": "known"}, "page": 1,
      "pins": [ { "number": "15", "name": "PB1",
                  "net": {"value": "PWM_OUT", "status": "known"},
                  "provenance": {"b1": "PWM_OUT", "b2": "PWM_OUT", "resolved_by": "agree"} } ] } ],
  "nets": [ { "name": "PWM_OUT", "kind": "signal", "members": [["U1","15"],["R1","1"]], "label_seen": true } ],
  "target": { "refdes": "U1", "part": "ATmega328P-P", "reason": "programmable IC matching the datasheet device" },
  "other_programmable": [ ],
  "disputes": [ { "refdes": "U1", "pin": "23", "candidates": ["BTN_MODE","NC"], "reason": "B1/B2 disagree; re-query: cannot_tell" } ],
  "validation": { "errors": [ {"code": "IDENTITY_MISMATCH", "message": "…", "refs": ["comp:U1"]} ], "warnings": [] },
  "stats": { "calls": 5, "passes": ["A","B1","B2","C"] } }
```
- `resolved_by`: `agree` | `requery` | `human`.
- `nets[].kind`: `signal` | `power` | `ground` | `nc`.
- Validation codes: `PIN_NOT_IN_PACKAGE`, `NET_SINGLE_MEMBER`, `POWER_SHORT`, `MISSING_POWER`, `FLOATING_NET`, `IDENTITY_MISMATCH`, `PACKAGE_UNKNOWN`, `VALUE_UNKNOWN`, `NO_PROGRAMMABLE_IC`, `UNSUPPORTED_DEVICE`.
- `stats.models`: `{pass: model id}`, the model that produced each answer actually used (the schematic passes fall back across Gemini Flash models with separate free quotas; scores are reported per model, never averaged). [added 24 Nov]
- `target`: the reprogrammable IC the firmware is for (BACKEND_SPEC.md §3.1). `other_programmable`: `[{refdes, part, note}]`, e.g. the Uno R3's ATmega16U2, "not targeted: no datasheet supplied".
- Components may also carry `ic_class` from Pass A (a hint only; `config/devices.yaml` decides).

## 3. device_facts.json
```json
{ "schema": "device_facts/v1", "run_id": "…", "mode": "datasheet+atdf",
  "device": { "mpn": {"value": "ATmega328P", "status": "known"}, "family": "megaAVR" },
  "document": { "id": {"value": "DS40002061", "status": "known"}, "revision": {"value": "…", "status": "known"}, "sha256": "…", "pages": 0 },
  "packages": { "PDIP-28": { "pins": [ { "number": "15", "name": "PB1", "alt": ["OC1A","PCINT1"],
                                         "cite": {"doc":"datasheet","page":0,"section":"Pin Configurations","quote":"…","verified":true} } ] },
                "TQFP-32": { "pins": [] } },
  "registers": [ { "name": "TCCR1A", "address": "0x80",
                   "bits": [ {"name":"COM1A1","bit":7}, {"name":"WGM11","bit":1}, {"name":"WGM10","bit":0} ],
                   "cite": {"doc":"datasheet","page":0,"section":"…","quote":"…","verified":true},
                   "atdf": { "address": "0x80", "agree": true } } ],
  "rules": [ { "id": "OCR_DOUBLE_BUFFERED_PWM",     "text": "…", "cite": {} },
             { "id": "FASTPWM_OCR_BOTTOM_SPIKE",   "text": "…", "cite": {} },
             { "id": "FASTPWM_OCR_TOP_CONSTANT",   "text": "…", "cite": {} },
             { "id": "OC_PIN_NEEDS_DDR",           "text": "…", "cite": {} } ],
  "scores": { "fields": 34, "citation_valid_pct": 100.0, "atdf_compared": 22, "atdf_agree_pct": 100.0,
              "by_evidence": {"text": 0, "table": 0, "figure": 0, "scan": 0}, "uncorroborated": 0 } }
```
- `mode`: `datasheet+atdf` | `datasheet_only`.
- Each package pin also carries `alt_cite: Cite | null`: the alternate-function list is cited separately (a table row on the alternate-functions page) from the pin number (the pinout figure). [added S3]
- Page numbers come from the extractor. **Never** type them by hand.
- Registers needed for codegen: TCCR1A, TCCR1B, TIMSK1, OCR1AL/H, OCR1BL/H, ICR1L/H, TCCR2A, TCCR2B, TIMSK2, OCR2A, OCR2B, DDRB, DDRD.

## 4. board_graph.json + subsystems.json
- `board_graph.json` = `{schema: "board_graph/v1", run_id}` + NetworkX `node_link_data(edges="links")` (`directed`, `multigraph`, `graph`, `nodes`, `links`). [header added S5]
  - Node attrs: `{id: NodeId, type: "component"|"pin"|"net"|"peripheral"|"register"|"subsystem", label, attrs}`.
  - Link attrs: `{source, target, type: "HAS_PIN"|"CONNECTED_TO"|"SUPPORTS_FUNCTION"|"USES_REGISTER"|"PART_OF"|"EVIDENCED_BY"}`.

```json
{ "schema": "subsystems/v1", "run_id": "…",
  "subsystems": [ { "id": "sub:output_stage", "kind": "rc_lowpass", "members": ["pin:U1.15","comp:R1","comp:C1","net:WAVE_OUT"],
                    "params": {"r_ohm": 1000, "c_f": 1e-7, "fc_hz": 1591.55, "drive_pin": "pin:U1.15"}, "rule": "OC pin → series R → node with C to GND" } ],
  "overview": { "claims": [ {"text": "D9 drives a first-order RC low-pass (fc ≈ 1.59 kHz) whose output is WAVE_OUT.", "node_ids": ["pin:U1.15","comp:R1","comp:C1"]} ],
                "dropped_claims": 0 } }
```
- Subsystem kinds: `power`, `clock`, `reset`, `programming`, `rc_lowpass`, `user_input`, `connector`.

## 5. spec.json
```json
{ "schema": "spec/v1", "run_id": "…", "raw_prompt": "1 kHz sine on WAVE_OUT",
  "shape": {"value": "sine", "status": "known"},
  "domain": {"value": "analog", "status": "known"},
  "freq_hz": {"value": 1000, "status": "known"},
  "duty_pct": {"value": null, "status": "not_applicable"},
  "output_net": {"value": "WAVE_OUT", "status": "known"},
  "tolerances": {"freq_pct": 0.5, "ncc_min": 0.98, "thd_max_pct": 5.0, "duty_abs_pct": 0.5, "amp_pct": 3.0},
  "clarification": null }
```
- `shape`: sine | square | triangle | sawtooth.
- `domain`: analog | digital.
- If `output_net` is unknown and the board has more than one candidate, `clarification` holds the question, and the run state becomes `needs_confirmation`.
- `clarification` = `{question: str, options: str[]}` or null. [shape fixed S6]

## 6. plan.json
```json
{ "schema": "plan/v1", "run_id": "…", "status": "ok", "strategy": "dds_pwm_rc",
  "output": { "net": "WAVE_OUT", "drive_net": "PWM_OUT", "arduino": "D9", "port": "PB1", "package_pin": "15", "function": "OC1A" },
  "timer": { "name": "TIMER1", "wgm": 5, "prescaler": 1, "top": 255, "isr": "TIMER1_OVF_vect", "ocr": "OCR1AL" },
  "carrier_hz": 62500,
  "dds": { "acc_bits": 32, "lut_size": 256, "tuning_word": 68719477, "f_actual_hz": 1000.0000038, "lut_clamp": [1, 254] },
  "hwpwm": null,
  "rc": { "source": "schematic", "r_ohm": 1000, "c_f": 1e-7, "fc_hz": 1591.55, "gain_at_f": 0.8467, "phase_deg": -32.14 },
  "budget": { "isr_cycles_gate": 200 },
  "rejected": [ { "option": "D5 / OC0B", "reason": "Timer0 drives millis()/delay()" } ],
  "evidence": ["pin:U1.15", "periph:OC1A", "reg:TCCR1A"],
  "explanation": "…" }
```
- `status`: `ok` | `rejected` | `needs_clarification`. When rejected, `reason` is required.
- `rc.source`: `schematic` (R and C read from the board) | `assumed_external` (user accepted an external filter that isn't on the schematic; every analog claim is labelled with this).
- For the `hwpwm_*` strategies, `hwpwm = {"prescaler": 1, "top_reg": "ICR1", "top": 15999, "cmp_reg": "OCR1A", "cmp": 7999, "f_actual_hz": 1000.0, "duty_actual_pct": 50.0}` and `dds = null`.
- `waveform = {shape, freq_hz, duty_pct}` (optional in the example; required when `status = ok`): the plan carries what it renders, so `/generate` needs nothing but the plan. [added S1]

## 7. codegen.json
```json
{ "schema": "codegen/v1", "run_id": "…", "generator": "llm", "model": "<id>", "attempt": 1,
  "sketch": "…full .cpp text…",
  "lint": [ {"rule": "ASSIGN_TCCR", "pass": true, "detail": ""} ],
  "explanations": [ {"lines": [12, 13], "text": "WGM 5 = 8-bit fast PWM…", "cites": ["reg:TCCR1A","reg:TCCR1B"]} ],
  "signature": { "alg": "HMAC-SHA256", "sketch_sha256": "…", "plan_sha256": "…", "expires": "2026-11-25T10:30:00Z", "mac": "…hex…" } }
```
- `signature` is added by the API **only after** lint passes and `source_policy.check()` returns no violations (SECURITY.md §4.1).
- `mac = HMAC-SHA256(BUILD_SIG_KEY, sketch_sha256 ‖ plan_sha256 ‖ expires)`, with a 15-minute expiry.
- The browser forwards `{sketch, signature}` unchanged to the build service.
- `generator`: `llm` | `template_fallback`.
- Lint rules: `ASSIGN_TCCR`, `DDR_SET`, `NO_CORE_IO_ON_OUTPUT_PIN`, `ISR_VECTOR_MATCHES_PLAN`, `LUT_CLAMPED`, `TOP_BEFORE_CLOCK`, `NO_DELAY_IN_ISR`, `PROGMEM_LUT`, `CONSTANTS_MATCH_PLAN`, `SOURCE_POLICY`.

## 8. build.json
```json
{ "schema": "build/v1", "run_id": "…", "ok": true, "stage": null, "toolchain": "avr-gcc 7.3.0 + core.a (ArduinoCore-avr <tag>)",
  "flash_bytes": 918, "ram_bytes": 17, "hex": "…intel hex text…", "hex_sha256": "…",
  "violations": [], "diagnostics": [ {"line": 14, "severity": "error", "message": "…"} ], "ms": 640 }
```
- `stage` on failure: `signature` | `policy` | `compile` | `link` | `size`.
- `violations`: source-policy messages (stage `policy`).
- `diagnostics`: **only** `sketch.cpp` lines; no source echo; each ≤ 300 characters; at most 20.

## 9. trace.json (produced in the browser Worker or Node CLI)
```json
{ "schema": "trace/v1", "run_id": "…", "f_cpu": 16000000, "ms": 60,
  "target": { "port": "B", "bit": 1, "ocr_addr": 136, "vector_word": 26 },
  "edges": [[1562, 0], [1827, 1]], "writes": [[2401, 140]],
  "isr": { "max": 115, "mean": 115.0, "n": 3743 }, "wall_ms": 74 }
```
- `ocr_addr`: 0x88 for OCR1AL, 0xB4 for OCR2B.
- `vector_word`: 0x1A for TIMER1_OVF, 0x12 for TIMER2_OVF.

## 10. report.json (verification)
```json
{ "schema": "verify/v1", "run_id": "…", "pass": true,
  "signal_contract": { "node": "WAVE_OUT", "domain": "analog", "circuit_model": "first-order RC, R=1000 Ω, C=100 nF (from netlist)",
                       "window": "skip 10 ms, 40 periods", "samples_from": "OCR write log + datasheet fast-PWM rule" },
  "metrics": [ { "name": "frequency_hz", "expected": 1000.0, "measured": 1000.0027, "gate": "±0.5%", "pass": true, "method": "4-parameter sine fit" },
               { "name": "ncc", "expected": ">=0.98", "measured": 0.99954, "gate": "≥0.98", "pass": true, "method": "vs ideal shape through same RC model, best circular lag" },
               { "name": "thd_pct_h2_h10", "expected": "<=5", "measured": 1.84, "gate": "≤5%", "pass": true, "method": "coherent DFT at harmonic bins" },
               { "name": "thdn_pct", "expected": null, "measured": 3.03, "gate": "report", "pass": true, "method": "4-param sine fit" },
               { "name": "carrier_hz", "expected": 62500, "measured": 62500.0, "gate": "±0.1%", "pass": true, "method": "median rising-edge period" },
               { "name": "isr_cycles_max", "expected": "<200", "measured": 115, "gate": "<200", "pass": true, "method": "vector→RETI" },
               { "name": "edge_write_agreement_cycles", "expected": "<=6", "measured": 3, "gate": "≤6", "pass": true, "method": "per-period |width−(OCR+1)|" },
               { "name": "amp_peak_v", "expected": 2.1086, "measured": 2.1062, "gate": "±3%", "pass": true, "method": "4-parameter sine fit" } ],
  "series": { "t_ms": [], "analog_v": [], "reference_v": [], "digital": [] },
  "limitations": ["Simulated, not measured on hardware.", "Edges lag ≤ 1 instruction in avr8js."],
  "verifier": "simverify-ts <version>" }
```
- `series` is downsampled to ≤ 4,000 points for plotting.
- `failure_class`: the first failing class by precedence (SIMVERIFY_SPEC.md §4), or null when `pass`. [added S1]
- The digital-domain report (`hwpwm_*` strategies) has `frequency_hz` (median edge period, ±0.5%) and `duty_pct` (median high/period, gate ±(one timer tick + 0.1%)). There is no ISR metric, because those strategies have no ISR. `signal_contract.domain = "digital"`, and `node` is the pin net.
- If the plan's R or C is not `known`, the analog metrics are not computed. The report is digital-only and carries the limitation "no analog claim: R/C unknown".

## 11. run.json
```json
{ "schema": "run/v1", "run_id": "…", "board": "demo_a", "state": "verified",
  "history": [ {"state": "interpreting", "t": "…"} ],
  "artifacts": ["source_manifest","netlist","device_facts","board_graph","subsystems","spec","plan","codegen","build","trace","report"],
  "cost": { "model_calls": 7, "tokens_in": 0, "tokens_out": 0, "usd": 0.0, "cache_hits": 4 },
  "latency_ms": { "parse": 0, "plan": 0, "generate": 0, "compile": 0, "simulate": 0, "verify": 0 },
  "repairs": 0 }
```

## 12. HTTP API (circuitmind-api, FastAPI; every endpoint is stateless)

| Method | Path | Body → Response | Model calls |
|---|---|---|---|
| GET | `/health` | → `{ok, toolchain, models}` | 0 |
| GET | `/demo/{board}` | → all cached artifacts for `demo_a` / `demo_b` / `demo_c_mismatch` / `demo_d_no_oc` / `demo_e_no_mcu` / `real_uno_r3` | 0 |
| POST | `/parse/schematic` | multipart file + `datasheet_facts` + `consent_third_party_model=true` (required; SECURITY.md §4.8) → `netlist` + `board_graph` + `subsystems` | 4–6 (passcode) |
| POST | `/parse/datasheet/locate` | `{sha256, pages:[{page,text}]}` → `{library_hit: true, device_facts}` or `{library_hit: false, targets: {target: [pages]}}` | 0 |
| POST | `/parse/datasheet/extract` | multipart `subset.pdf` (≤ 12 pages, ≤ 4 MB) **or** `whole` (the whole datasheet ≤ 60 MB when the browser can't cut a permissions-locked PDF; its sha256 must equal `sha256`; the server cuts `orig_pages`, ≤ 12) + `orig_pages` + `sha256` + `consent_third_party_model=true` → `device_facts` (`datasheet_only` unless library) | 1–3 (passcode) |
| POST | `/parse/datasheet` | multipart file ≤ 4 MB → `device_facts` (local/CLI and small datasheets) | 1–3 (passcode, cached by sha) |
| POST | `/confirm` | `{netlist, refdes, pin, net}` → updated `netlist` (resolved_by = human) | 0 |
| POST | `/plan` | `{prompt, netlist, device_facts, subsystems?, assume_external_rc?: {r_ohm, c_f}}` → `{state, reasons, analog_claim, spec, plan, subsystems}` (subsystems and validation are recomputed server-side) | 1 (0 if in the demo cache) |
| POST | `/generate` | `{plan, device_facts}` → `codegen` (signed) | 1 (cached) |
| POST | `/repair` | `{plan, codegen, build?, report?}` → `codegen` (attempt + 1, signed) | 1 |
| POST | `/mcp` | MCP 2026-07-28 streamable HTTP; read-only tools; no model calls | 0 |

**Build service** (`circuitmind-build`, a separate Vercel project; SECURITY.md §4.1):

| Method | Path | Body → Response | Notes |
|---|---|---|---|
| GET | `/health` | → `{ok, toolchain}` | Warms the toolchain |
| POST | `/build` | `{sketch, signature}` → `build` | Order: verify signature (401) → expiry → `sketch_sha256` matches → source policy (`stage: policy`) → sandboxed compile → filtered output. No other endpoint exists |

- Passcode: header `X-Demo-Key`. It's required only on endpoints that call a model. A missing or wrong key → 401 with a clear message.
- Errors: `{error: {code, message, stage}}`. No stack traces to the client.
- The browser orchestrates: demo or parse → plan → generate (API) → build (build service) → Worker sim + verify → (fail → repair → build → sim) at most 3 times.
- The API **re-validates** every artifact it receives from the browser (Pydantic `extra="forbid"`, validator, recomputed plan maths). Client-supplied artifacts are never trusted as-is.
- Input limits: upload ≤ 4 MB with magic bytes checked; `board` ∈ allowlist; net names `^[A-Za-z0-9_+\-/$]{1,32}$` (`$` added: Eagle names unlabeled nets `N$3`, as on the real UNO R3); prompt ≤ 500 characters.

## 13. Files per run
In the browser: IndexedDB key `run_id`. Downloadable as `run_<id>.zip`, containing every artifact above plus `sketch.cpp` and `firmware.hex`. In the CLI: `runs/<run_id>/`.


## §12 additions (25 Nov 2026, deployed on Modal)
- `POST /suggest` `{prompt, outcome, reasons[≤6, ≤400 chars], netlist, device_facts}` → `{suggestions: [{prompt, why, checked: {strategy, pin, net, shape, freq_hz}}], model}`; a live model call (public budget or demo key).
- `POST /parse/triage` multipart: `files[]` (one-page PDFs, ≤ 80, magic-byte checked, ≤ CM_MAX_UPLOAD_MB in all), `pages` (JSON list of distinct original page numbers, one per file), `datasheet_facts`, `consent_third_party_model=true` → `{triage: [TriPage], selection, calls, cost}`; live call (public budget or demo key). `selection = {state: ok|question|NO_PROGRAMMABLE_IC|UNSUPPORTED_DEVICE|IDENTITY_MISMATCH, message, candidates: [{page, refdes, part}], target: {page, refdes}|null, selected: [page], pages: [{page, kind, sheet, read, why}]}`.
- `POST /parse/select` `{triage: [TriPage] (≤ 80), mpn, target: "<page>:<refdes>"}` → `selection`; no model call (answers the router's one question).
- `POST /parse/schematic` takes an optional `orig_pages` form field (JSON list, ≤ 6): page i of the uploaded subset PDF is reported as `orig_pages[i-1]`.
- `?async=1` on `/parse/schematic`, `/parse/triage`, `/parse/datasheet/extract`, `/generate`, `/repair` → `202 {job_id}`; `GET /jobs/{job_id}` → `{status: running}` | `{status: done, result}` | `{status: error, http, error}`. Modal caps a web request at 150 s.
- Live model calls need **no key** when the server sets `PUBLIC_LIVE_PER_DAY` (300/day, 60 per visitor); the demo key still bypasses the budget.

## Additions for the I²C path (28 Nov 2026)
- `device_facts/v1.peripheral` (optional; present when the datasheet is an I²C chip's): `device`, `device_cite`,
  `bus: "i2c"`, `addresses[] {value, strap_pin?, strap_level?: low|high, cite}`, `registers[] {name, address, access: R|W|R/W,
  reset?, cite}`, `pins[] {number, name, direction, cite}`, `output_pins[]`, `counter? {clock_hz, clock_cite, period_regs[],
  period_offset, freq_cite, compare_regs[], compare_offset, duty_cite, big_endian, f_min_hz?, f_max_hz?, range_cite?,
  tolerance_pct?}` (register lists low byte first), `sequence[] {op: read|write, reg, value? | computed?: "PERIOD[i]"|"COMPARE[i]",
  expect?, mask, cite}`, `dropped[]` (claims that failed the citation check, never used). Names match `^[A-Za-z][A-Za-z0-9_]{0,31}$`.
- `netlist/v1.peripheral` (optional): `{refdes, part, reason}` of the chip; `target` is then its host.
- `plan/v1.strategy` adds `"i2c_peripheral"`, with `plan.peripheral {device, refdes, i2c_address, address_why, bus_hz,
  period, compare, freq_actual_hz, duty_actual_pct, clock_hz, period_regs, compare_regs, period_offset, compare_offset,
  big_endian, equation, steps[] {op, reg, address, value?, expect?, mask, page}, registers[], tolerance_pct?}`; `timer` is null.
- `verify/v1.failure_class` adds `BUS_SILENT`, `ADDRESS_WRONG`, `SEQUENCE_WRONG`; metric rows `i2c_transactions`,
  `i2c_address`, `sequence_steps`, `frequency_hz`, `duty_pct`, `other_outputs`, `spm_instructions`; `series.digital` is the
  modelled output.
- Unset `peripheral` fields are left out of the JSON, so every artifact made before is byte-identical.
- API: `POST /parse/select` takes optional `peripheral` (the chip's name); `/parse/datasheet/locate` may answer
  `kind: "peripheral"`; `/plan`, `/generate`, `/repair`, `/suggest`, `/suggest/tips` branch on `device_facts.peripheral`
  (suggestions and tips there are deterministic, no model call).
