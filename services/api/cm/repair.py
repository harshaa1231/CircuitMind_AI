"""Repair diagnostics (BACKEND_SPEC.md §8). Turns a lint, compile or verify failure into the structured
diagnostics the REP prompt gets: never the whole trace, only the class, the measured-vs-expected detail and a hint."""
from __future__ import annotations

from cm.contracts import Build, Codegen, Report

HINTS = {
    "PIN_NOT_DRIVEN": "No edges on the planned pin: check COMnx1 and the DDR bit.",
    "CARRIER_WRONG": "Measured carrier != 62.5 kHz: check the WGM and CS bits (assign TCCRnA/B, don't OR).",
    "FREQ_WRONG": "Check the tuning word / TOP / prescaler against the plan.",
    "SHAPE_WRONG": "NCC below 0.98: check the LUT and the phase index (top 8 bits).",
    "DUTY_WRONG": "Check CMP = round(duty*(TOP+1)) - 1.",
    "THD_HIGH": "", "ISR_OVER_BUDGET": "Shorten the ISR: one accumulate, one table read, one OCR write.",
    "TRACE_INVALID": "",
}


def from_lint(cg: Codegen) -> list[dict]:
    return [{"class": f"LINT:{r.rule}", "detail": r.detail} for r in cg.lint if not r.pass_]


def from_build(b: Build) -> list[dict]:
    if b.stage == "policy":
        return [{"class": "LINT:SOURCE_POLICY", "detail": v} for v in b.violations]
    return [{"class": "COMPILE_ERROR", "line": d.line, "detail": d.message} for d in b.diagnostics] or \
           [{"class": "COMPILE_ERROR", "detail": f"failed at {b.stage}"}]


def from_report(r: Report) -> list[dict]:
    out = []
    for m in r.metrics:
        if not m.pass_:
            out.append({"metric": m.name, "detail": f"measured {m.measured}, expected {m.expected} ({m.gate})"})
    cls = r.failure_class or "TRACE_INVALID"
    return [{"class": cls, "hint": HINTS.get(cls, ""), "failing": out}]


def is_source_problem(state: str) -> bool:
    """Stop immediately (no repair) on identity, ambiguity or an impossible spec."""
    return state in ("blocked", "rejected", "needs_confirmation")
