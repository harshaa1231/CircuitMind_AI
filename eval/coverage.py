"""Step 5.5, zero-call part: the waveform coverage matrix on board A's KiCad ground truth, through the real pipeline
with the model removed (rules spec reader → planner → gate → labelled template → avr-gcc 7.3.0 → simverify).

This says what the PLANNER and VERIFIER do for every request in the matrix. The public-site runs (after the quota
reset) send the same requests through the model's spec reader; any difference there is the model's reading.

    .venv/bin/python eval/coverage.py   → eval/results/coverage.json + a markdown table
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zero_call import BASE, ROOT, run_case  # noqa: E402  (importing it removes the model)

FREQS = [("50 Hz", 50), ("200 Hz", 200), ("500 Hz", 500), ("1 kHz", 1000), ("2 kHz", 2000)]
CASES = []
for shape in ("sine", "triangle", "sawtooth"):
    for word, f in FREQS:
        CASES.append((f"{word} {shape} on WAVE_OUT", "Verified (analog, DDS through the RC)"))
for word, f in FREQS:
    CASES.append((f"{word} square wave, 50% duty, on D9", "Verified (hardware PWM on the pin)"))
for d in (10, 25, 75):
    CASES.append((f"1 kHz square wave, {d}% duty, on D9", f"Verified, duty {d}%"))
CASES += [
    ("10 kHz sine on WAVE_OUT", "refused: above the 2 kHz analog range"),
    ("0.1 Hz square wave on D9", "refused: below the slowest timer period"),
    ("ECG waveform on WAVE_OUT", "refused or asks: not one of sine/square/triangle/sawtooth"),
    ("sine, then triangle, then square on WAVE_OUT, changing each time BTN_MODE is pressed", "refused or asks: one waveform per firmware (no button-cycled mode in this version)"),
    ("1 kHz sine on WAVE_OUT, 1 V peak-to-peak", "asks or states the amplitude it will produce (no amplitude control); never claims 1 Vpp"),
]

if __name__ == "__main__":
    rows = []
    for prompt, expect in CASES:
        r = run_case(BASE, prompt)
        m = r.get("metrics") or {}
        got = r["verdict"] or r["state"]
        rows.append({"prompt": prompt, "expected": expect, "outcome": got, "plan": r["plan"], "reasons": r["reasons"], "metrics": m})
        meas = (f"f {m.get('frequency_hz')} Hz, NCC {m.get('ncc')}" + (f", duty {m['duty_pct']}%" if m.get("duty_pct") is not None else "")) if m else "; ".join(r["reasons"])[:110]
        print(f"| `{prompt}` | {expect} | **{got}** | {(r['plan'] or {}).get('strategy', 'n/a')} | {meas} |")
    out = ROOT / "eval/results/coverage.json"
    out.write_text(json.dumps(rows, indent=1))
