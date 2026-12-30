"""Pass/fail gates and failure classes over verifier metrics (SIMVERIFY_SPEC.md §4, CONTRACTS.md §10).

Used on the Python oracle's metrics (reference/verify.py) until/alongside the TS verifier.
Precedence (first failing class is reported; every failing metric is listed):
PIN_NOT_DRIVEN > TRACE_INVALID > CARRIER_WRONG > FREQ_WRONG / DUTY_WRONG > SHAPE_WRONG > THD_HIGH > ISR_OVER_BUDGET
"""
from __future__ import annotations

import math

PRECEDENCE = ["PIN_NOT_DRIVEN", "TRACE_INVALID", "CARRIER_WRONG", "FREQ_WRONG", "DUTY_WRONG",
              "SHAPE_WRONG", "THD_HIGH", "ISR_OVER_BUDGET"]
CARRIER_HZ, CARRIER_TOL = 62_500.0, 0.001
EDGE_AGREEMENT_MAX = 6
EDGE_LAG_CYCLES = 4          # avr8js renders edges at instruction granularity (≤ one AVR instruction late)


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def analog(m: dict, *, shape: str, f0: float, n_edges: int, n_writes: int, isr_gate: int = 200,
           tol: dict | None = None, expected_amp: float | None = None) -> tuple[list[dict], list[str]]:
    """Returns (metric rows, failing classes in precedence order). `m` = oracle/TS metrics."""
    t = {"freq_pct": 0.5, "ncc_min": 0.98, "thd_max_pct": 5.0, "amp_pct": 3.0, **(tol or {})}
    rows, fails = [], set()

    def row(name, expected, measured, gate, ok, method, cls):
        rows.append({"name": name, "expected": expected, "measured": measured, "gate": gate, "pass": bool(ok),
                     "method": method})
        if not ok and cls:
            fails.add(cls)

    if n_edges == 0:
        fails.add("PIN_NOT_DRIVEN")
    if n_writes < 2 or m.get("error") == "TRACE_TOO_SHORT":
        fails.add("TRACE_INVALID")
    if "frequency_hz" not in m:
        return rows, [c for c in PRECEDENCE if c in fails] or ["TRACE_INVALID"]
    f = m["frequency_hz"]
    row("frequency_hz", f0, f, f"±{t['freq_pct']}%", _ok(f) and abs(f - f0) / f0 * 100 <= t["freq_pct"],
        "4-parameter sine fit" if shape == "sine" else "hysteresis zero-crossing, least-squares period", "FREQ_WRONG")
    row("ncc", f">={t['ncc_min']}", m.get("ncc"), f"≥{t['ncc_min']}", _ok(m.get("ncc")) and m["ncc"] >= t["ncc_min"],
        "vs ideal shape through same RC model, best circular lag", "SHAPE_WRONG")
    if shape == "sine":
        row("thd_pct_h2_h10", f"<={t['thd_max_pct']}", m.get("thd_pct_h2_h10"), f"≤{t['thd_max_pct']}%",
            _ok(m.get("thd_pct_h2_h10")) and m["thd_pct_h2_h10"] <= t["thd_max_pct"],
            "coherent DFT at harmonic bins", "THD_HIGH")
        rows.append({"name": "thdn_pct", "expected": None, "measured": m.get("thdn_pct"), "gate": "report",
                     "pass": True, "method": "4-param sine fit"})
        exp_amp = expected_amp if expected_amp is not None else m.get("expected_amp_peak_v")
        if _ok(exp_amp):
            a = m.get("amp_peak_v")
            # amplitude has no class of its own in SIMVERIFY_SPEC §4; a wrong amplitude is a wrong shape
            row("amp_peak_v", exp_amp, a, f"±{t['amp_pct']}%", _ok(a) and abs(a - exp_amp) / exp_amp * 100 <= t["amp_pct"],
                "4-parameter sine fit", "SHAPE_WRONG")
    c = m.get("carrier_hz")
    row("carrier_hz", CARRIER_HZ, c, "±0.1%", _ok(c) and abs(c - CARRIER_HZ) / CARRIER_HZ <= CARRIER_TOL,
        "median rising-edge period", "CARRIER_WRONG")
    isr = m.get("isr_cycles_max")
    row("isr_cycles_max", f"<{isr_gate}", isr, f"<{isr_gate}", _ok(isr) and 0 < isr < isr_gate, "vector→RETI",
        "ISR_OVER_BUDGET")
    agr = m.get("edge_write_agreement_max_cycles")
    # a sim/model mismatch means the rebuilt signal can't be trusted → TRACE_INVALID
    # NaN = no period in the checkable OCR range (a square LUT holds only 1 and 254): not applicable, not a failure
    agr_na = not _ok(agr)
    agr_ok = agr_na or agr <= EDGE_AGREEMENT_MAX
    row("edge_write_agreement_cycles", f"<={EDGE_AGREEMENT_MAX}", agr,
        "n/a: every period at an extreme OCR" if agr_na else f"≤{EDGE_AGREEMENT_MAX}", agr_ok,
        "per-period |width−(OCR+1)|", None)
    if not agr_ok and not fails:
        fails.add("TRACE_INVALID")       # a sim/model mismatch is reported only when nothing more specific failed
    return rows, [cl for cl in PRECEDENCE if cl in fails]


def digital(m: dict, *, f0: float, duty: float, top: int, n_rising: int, prescaler: int = 1,
            tol: dict | None = None) -> tuple[list[dict], list[str]]:
    t = {"freq_pct": 0.5, **(tol or {})}
    rows, fails = [], set()
    if n_rising < 3:
        return rows, ["PIN_NOT_DRIVEN"]
    f, d = m.get("frequency_hz"), m.get("duty_pct")
    # one timer tick + the simulator's edge lag (one instruction, 4 cycles) + 0.1 %
    duty_gate = 100 / (top + 1) + 100 * EDGE_LAG_CYCLES / (prescaler * (top + 1)) + 0.1
    ok_f = _ok(f) and abs(f - f0) / f0 * 100 <= t["freq_pct"]
    ok_d = _ok(d) and abs(d - duty) <= duty_gate
    rows.append({"name": "frequency_hz", "expected": f0, "measured": f, "gate": f"±{t['freq_pct']}%", "pass": ok_f,
                 "method": "median rising-edge period"})
    rows.append({"name": "duty_pct", "expected": duty, "measured": d, "gate": f"±{duty_gate:.3f}%", "pass": ok_d,
                 "method": "median high/period"})
    if not ok_f:
        fails.add("FREQ_WRONG")
    if not ok_d:
        fails.add("DUTY_WRONG")
    return rows, [cl for cl in PRECEDENCE if cl in fails]
