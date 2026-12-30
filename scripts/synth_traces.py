"""SYNTHETIC traces for the TS-vs-oracle agreement test (SIMVERIFY_SPEC.md §5). NOT simulator output.

They let the TypeScript verifier be checked against reference/verify.py on many shapes/frequencies without the
compiler. The real check is on tests/golden/*.trace.json (compiled firmware run in avr8js); the vitest runs both.
Each trace mimics the DDS firmware: an OVF ISR writes OCR = LUT[phase >> 24] ~60 cycles after each 256-cycle
period start; the pin is high for OCR timer ticks from each boundary (avr8js behaviour, ARCHITECTURE.md §4.9).

    python3 scripts/synth_traces.py    → tests/synthetic/<name>.trace.json + <name>.oracle.json
"""
import json
import math
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "synthetic"
sys.path.insert(0, str(ROOT / "services/api"))
from cm.codegen.lut import values  # noqa: E402

F = 16_000_000


def dds_trace(shape, f0, tuning=None, edges=True):
    k = min(40, max(4, math.floor(0.4 * f0)))
    ms = 10 + k * 1000 / f0 + 2
    end = int(ms / 1000 * F)
    lut = values(shape)
    m = tuning or round(f0 * 2**32 / 62500)
    c0, phase, ocr = 1562, 0, 128
    writes, ed = [[c0 - 256, 128]], []          # setup write one period before the first boundary
    b = c0
    while b < end:
        if edges and ocr > 0:
            ed += [[b, 1], [b + ocr, 0]]
        phase = (phase + m) & 0xFFFFFFFF
        nxt = lut[phase >> 24]
        writes.append([b + 61, nxt])
        ocr = nxt
        b += 256
    return {"schema": "trace/v1", "f_cpu": F, "ms": ms, "edges": ed, "writes": writes, "isr": {"max": 115, "mean": 115.0, "n": len(writes) - 1}}


def pwm_trace(f0, n, top, cmp, ms=22):
    per = n * (top + 1)
    hi = cmp * n                    # avr8js: OCR ticks (one tick short of the datasheet's OCR+1)
    ed, b = [], 2000
    while b < ms / 1000 * F:
        ed += [[b, 1], [b + hi, 0]]
        b += per
    return {"schema": "trace/v1", "f_cpu": F, "ms": ms, "edges": ed, "writes": [], "isr": {"max": 0, "mean": None, "n": 0}}


CASES = {
    "sine_1k": (dds_trace("sine", 1000), ["--shape", "sine", "--f0", "1000"]),
    "triangle_1k": (dds_trace("triangle", 1000), ["--shape", "triangle", "--f0", "1000"]),
    "sawtooth_1k": (dds_trace("sawtooth", 1000), ["--shape", "sawtooth", "--f0", "1000"]),
    "square_1k": (dds_trace("square", 1000), ["--shape", "square", "--f0", "1000"]),
    "sine_500": (dds_trace("sine", 500), ["--shape", "sine", "--f0", "500"]),
    "triangle_500": (dds_trace("triangle", 500), ["--shape", "triangle", "--f0", "500"]),
    "sine_37": (dds_trace("sine", 37), ["--shape", "sine", "--f0", "37"]),
    "sine_2k": (dds_trace("sine", 2000), ["--shape", "sine", "--f0", "2000"]),
    "sine_x2_tuning": (dds_trace("sine", 1000, tuning=137438954), ["--shape", "sine", "--f0", "1000"]),
    "pwm_mode14_1k": (pwm_trace(1000, 1, 15999, 7999), ["--domain", "digital", "--f0", "1000", "--duty", "50"]),
    "pwm_mode7_1k": (pwm_trace(1000, 64, 249, 124), ["--domain", "digital", "--f0", "1000", "--duty", "50"]),
    "pwm_mode14_50hz": (pwm_trace(50, 8, 39999, 9999, ms=402), ["--domain", "digital", "--f0", "50", "--duty", "25"]),
}

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (tr, args) in CASES.items():
        p = OUT / f"{name}.trace.json"
        p.write_text(json.dumps(tr))
        r = subprocess.run([sys.executable, "-I", str(ROOT / "reference/verify.py"), str(p), *args],
                           capture_output=True, text=True, check=True)
        (OUT / f"{name}.oracle.json").write_text(json.dumps({"args": args, "metrics": json.loads(r.stdout)}, indent=1))
        print(name, r.stdout.replace("\n", " ")[:160])
