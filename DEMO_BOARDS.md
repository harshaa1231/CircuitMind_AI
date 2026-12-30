# DEMO_BOARDS.md — the boards to draw, and their ground truth

**Board A is drawn by hand in KiCad.** Boards B, C and D are derived from A's `.kicad_sch` text (they're one-change copies) and each is proved: ERC 0 errors, and the exported netlist equals the pin→net table here. Each exported PDF is also opened and checked by eye (the VLM reads the picture, so a stray wire or overlapping label matters even if the netlist is right). Board E (NE555) is drawn by hand or derived the same way.

The boards are then exported and scored (`scripts/export_boards.sh`).

## Common rules (all boards)

- **KiCad 8 or 9**, one sheet, A4.
- **Every net gets a label.** On SGAnalog, removing labels dropped exact transcription from 51.5% to 36.4%. The demo states this choice openly; board X (optional) tests the unlabelled case.
- **All pins visible.** If the ATmega symbol hides power pins, make sure VCC/GND/AVCC are shown and wired. A hidden pin is invisible to the VLM but present in the ground truth, which would make a correct parse score as wrong.
- **No-connect flag (X) on every unused MCU pin.** ERC passes, and the VLM gets an explicit "NC" mark.
- Add **PWR_FLAG** on VCC and GND so ERC is clean (there's no regulator on the sheet).
- `kicad-cli sch erc board.kicad_sch` must report **0 errors** before export.
- Values as KiCad writes them: `1k`, `10k`, `100n`, `22p`, `16MHz`.

**Symbols** (KiCad standard libraries; **[verify the names in your KiCad version]**):

| Part | Symbol |
|---|---|
| MCU | `MCU_Microchip_ATmega:ATmega328P-P` (PDIP-28) |
| R / C | `Device:R`, `Device:C` |
| Crystal | `Device:Crystal` |
| ISP header | `Connector_Generic:Conn_02x03_Odd_Even` |
| Output connector | `Connector_Generic:Conn_01x02` |
| Button | `Switch:SW_Push` |
| Power | `power:VCC`, `power:GND`, `power:PWR_FLAG` |

## ATmega328P PDIP-28 pinout (to check your wiring against)

| Pin | Name | Pin | Name |
|---|---|---|---|
| 1 | PC6/RESET | 15 | PB1 (OC1A, D9) |
| 2 | PD0 (RXD, D0) | 16 | PB2 (OC1B, D10) |
| 3 | PD1 (TXD, D1) | 17 | PB3 (MOSI/OC2A, D11) |
| 4 | PD2 (D2) | 18 | PB4 (MISO, D12) |
| 5 | PD3 (OC2B, D3) | 19 | PB5 (SCK, D13) |
| 6 | PD4 (D4) | 20 | AVCC |
| 7 | VCC | 21 | AREF |
| 8 | GND | 22 | GND |
| 9 | PB6/XTAL1 | 23 | PC0 (A0) |
| 10 | PB7/XTAL2 | 24–28 | PC1–PC5 (A1–A5) |
| 11 | PD5 (OC0B, D5) | | |
| 12 | PD6 (OC0A, D6) | | |
| 13 | PD7 (D7) | | |
| 14 | PB0 (D8) | | |

Check it against the datasheet's Pin Configurations page while drawing.

## Board A — `demo_a` (output on D9 / OC1A / Timer1)

| Ref | Value | Pins → nets |
|---|---|---|
| U1 | ATmega328P-PU | 1→RESET, 7→VCC, 8→GND, 9→XTAL1, 10→XTAL2, 15→PWM_OUT, 17→MOSI, 18→MISO, 19→SCK, 20→VCC, 21→AREF, 22→GND, 23→BTN_MODE; every other pin NC |
| Y1 | 16MHz | 1→XTAL1, 2→XTAL2 |
| C2, C3 | 22p | C2: 1→XTAL1, 2→GND · C3: 1→XTAL2, 2→GND |
| R2 | 10k | 1→VCC, 2→RESET (reset pull-up) |
| C4 | 100n | 1→VCC, 2→GND (decoupling at pin 7, drawn next to U1) |
| C5 | 100n | 1→VCC, 2→GND (decoupling at AVCC pin 20) |
| C6 | 100n | 1→AREF, 2→GND |
| R1 | 1k | 1→PWM_OUT, 2→WAVE_OUT |
| C1 | 100n | 1→WAVE_OUT, 2→GND |
| J1 | ISP (2×3) | 1→MISO, 2→VCC, 3→SCK, 4→MOSI, 5→RESET, 6→GND (standard AVR ISP pinout) |
| J2 | OUT (1×2) | 1→WAVE_OUT, 2→GND |
| SW1 | MODE | 1→BTN_MODE, 2→GND (uses the internal pull-up) |

Nets: VCC, GND, RESET, XTAL1, XTAL2, AREF, MOSI, MISO, SCK, PWM_OUT, WAVE_OUT, BTN_MODE.

Expected subsystems:
- `power`
- `clock` (16 MHz)
- `reset`
- `programming` (J1)
- `rc_lowpass` (drive U1.15, R = 1 kΩ, C = 100 nF, fc = 1591.55 Hz, node WAVE_OUT)
- `user_input` (SW1)
- `connector` (J2)

## Board B — `demo_b` (output on D3 / OC2B / Timer2)

A copy of A with one change: **PWM_OUT moves from U1 pin 15 to U1 pin 5 (PD3)**. Pin 15 gets a no-connect flag. Keep the net names identical, so **the same prompt** produces different firmware. That's the demo's key moment.

## Board C — `demo_c_mismatch` (identity check)

A copy of A with U1's Value field changed to **`ATmega328-PU`** (the non-P part, a real and different device). Ground truth stays the same.

Expected: `IDENTITY_MISMATCH` → `blocked`, with the message "Schematic shows ATmega328 (non-P); the datasheet facts are for ATmega328P. Confirm the part or supply the matching datasheet."

## Board D — `demo_d_no_oc` (planner rejection)

A copy of A with PWM_OUT on **U1 pin 4 (PD2 / D2)**, which has no output-compare function.

Expected, for "1 kHz sine on WAVE_OUT": `rejected` — "WAVE_OUT is driven by D2 (PD2), which has no timer output-compare function. PWM-capable pins on this MCU: D3, D9, D10, D11 (D5/D6 reserved by millis())."

## Board E — `demo_e_no_mcu` (no reprogrammable IC; 5 minutes)

An NE555 astable (symbol `Timer:NE555P`, two resistors, two capacitors, VCC/GND). It tests the brief's line “should have active IC on it which is reprogrammable”.

Expected: after Pass A only (1 call), `NO_PROGRAMMABLE_IC` → `blocked`: “No reprogrammable IC found on this schematic (found: NE555P). This tool generates firmware for a microcontroller it can program.”

## Board R — `real_uno_r3` (a real schematic you did not draw) — **required**

Every other board is drawn by you for the tool, with every net labelled. That alone can't answer “any **raw** schematic”. Board R is the **official Arduino UNO R3 schematic, unmodified**: `https://docs.arduino.cc/resources/schematics/A000066-schematics.pdf` (CC BY-SA 4.0; keep the PDF exactly as downloaded, and put the URL, licence, download date and sha256 in `data/boards/real_uno_r3/SOURCE.md`).

Why it's a strong test:
- **Two reprogrammable ICs**: ATMEGA328P-PU and ATMEGA16U2-MU (the USB bridge). Expected: target = the 328P (matches the datasheet); the 16U2 listed as “not targeted: no datasheet supplied”.
- **A ceramic resonator, not a crystal** (CSTCE16M0V53-R0, 16 MHz). Expected: clock rule accepts it; f_cpu = 16 MHz.
- **Legacy symbol pin names.** The symbol appears to show pin 15 as `(OC1)PB1` and pin 5 as `(INT1)PD3` with no OC2B **[verify on the PDF]**. Pin functions come from the datasheet, not the drawing, so D3 still resolves to OC2B. This is the reason that design rule exists.
- **No RC filter** and no tidy labels on the output pins. Analog requests on D9 take the `assumed_external` path (BACKEND_SPEC.md §5.1).

Ground truth: Arduino publishes the UNO R3 **Eagle design files** (the schematic `.sch` is XML with every net and pin reference). If you can get the Eagle zip for **the same revision as the PDF** (check the revision text on both), a script parses the `.sch` XML into `gt_netlist.json` for the whole board, in code. Otherwise, **hand-label a partial ground truth** for the planner-critical pins only: 328P pins 1 (RESET), 5 (PD3/D3), 7 (VCC), 8 (GND), 9–10 (XTAL1/2), 15 (PB1/D9), 20 (AVCC), 22 (GND). Record each with the net it reaches on the drawing. Report it as “partial ground truth, n = 9 pins”, never as a full-board score. (With the Eagle file, report the full-board score instead, and still list these 9 pins separately.)

Expected prompts:
| # | Prompt | Expected |
|---|---|---|
| R1 | "1 kHz square wave, 50% duty, on D9" | hwpwm mode 14, verified |
| R2 | "1 kHz square, 50% duty, on D3" | hwpwm mode 7 (OC2B from the datasheet, though the symbol doesn't show it), verified |
| R3 | "1 kHz sine on D9" | needs_clarification → choose the assumed external 1 kΩ/100 nF → dds, verified, every analog number labelled “assumed filter” |

Honesty rule: this board is denser and wasn't drawn for the tool, so expect more disputes. If the 328P's output, power or clock pins come back ambiguous, `needs_confirmation` is the correct result. **Never edit the PDF or the prompts to make it pass**; report what happened.

## Board X — optional, only if time allows (`demo_x_unlabelled`)

Board A with the labels removed from PWM_OUT and WAVE_OUT (the wires drawn directly instead). It measures the label effect on your own data. Report it as an ablation, not as a demo.

## Export (`scripts/export_boards.sh`)
```bash
for b in demo_a demo_b demo_c_mismatch demo_d_no_oc demo_e_no_mcu; do   # real_uno_r3 is not exported: it's the downloaded PDF
  d=data/boards/$b
  kicad-cli sch erc --exit-code-violations "$d/board.kicad_sch"
  kicad-cli sch export pdf --output "$d/board.pdf" "$d/board.kicad_sch"
  kicad-cli sch export netlist --format kicadxml --output "$d/gt.xml" "$d/board.kicad_sch"
  python -m cm.schematic.kicad_gt "$d/gt.xml" > "$d/gt_netlist.json"
done
```
- **[verify]** the exact flag spellings with `kicad-cli sch export pdf --help` on your version.
- `kicad_gt` maps nets named `unconnected-(…)` to `NC`, and strips a leading `/` from local labels.

## Datasheet
- Microchip document **DS40002061** (ATmega48A/PA/88A/PA/168A/PA/328/P), downloaded from microchip.com → `data/datasheets/ATmega328P.pdf`. Record the revision letter from the first page in `device_facts.document.revision`.
- If it's larger than 4 MB, that's fine: the hosted app uses library mode (BACKEND_SPEC.md §2.6). Don't compress or alter the file.
- ATDF: from packs.download.microchip.com, download the Atmel ATmega Device Family Pack (`.atpack` = zip). Extract `atdf/ATmega328P.atdf` → `data/atdf/ATmega328P.atdf`. Record the pack version.

## Demo prompts (also in `eval/prompts.yaml`)

| # | Board | Prompt | Expected |
|---|---|---|---|
| 1 | A | "1 kHz sine on WAVE_OUT" | dds, D9/Timer1, M = 68,719,477, verified |
| 2 | B | "1 kHz sine on WAVE_OUT" | dds, **D3/Timer2**, verified (same prompt, different code) |
| 3 | A | "500 Hz triangle on the filtered output" | dds triangle, verified |
| 4 | A | "1 kHz square wave, 50% duty, on the D9 pin" | hwpwm mode 14, N = 1, ICR1 = 15999, OCR1A = 7999, verified |
| 5 | B | "1 kHz square, 50% duty, on PWM_OUT" | hwpwm mode 7, N = 64, OCR2A = 249, OCR2B = 124, verified |
| 6 | A | "10 kHz sine on WAVE_OUT" | rejected: above the 2 kHz analog limit |
| 7 | A | "sine on D5" | rejected: Timer0 / millis(); not connected to the output stage |
| 8 | A | "generate a waveform" | needs_clarification (shape, frequency) |
| 9 | C | any | blocked: identity mismatch |
| 10 | D | "1 kHz sine on WAVE_OUT" | rejected: D2 has no OC function |

---

## Verified during the build (24 Nov 2026)
- **Board R:** the downloaded PDF's title block reads **UNO-TH_Rev3e, 06/03/19**, and `UNO-TH_Rev3e.zip` (Eagle) is the same revision → a **full-board** ground truth parsed in code by `cm/schematic/eagle_gt.py`: 116 components, 61 nets (`data/boards/real_uno_r3/gt_netlist.json`). The 9 planner-critical 328P pins are still listed separately.
- [verified] The 328P symbol shows pin 15 as `(OC1)PB1` and pin 5 as `(INT1)PD3` (no OC2B). The MCU's refdes is **ZU4**, the 16U2 is **U3**, the 328P's resonator is **Y2** (`CSTCE16M0V53-R0 16MHZ`, 3 pins, middle to GND), and a 1 MΩ **R2** sits across XTAL1/XTAL2. Net names: D9 → `IO9`, D3 → `IO3`, VCC → `+5V`, AVCC → `AVCC` (through L2), AGND → `GND`.
- Boards A–E are not drawn yet (KiCad isn't installed on this machine). Until they are, tests use the pin→net tables above as clearly labelled fixtures (`services/api/tests/fixtures/boards.py`), never as artifacts.
