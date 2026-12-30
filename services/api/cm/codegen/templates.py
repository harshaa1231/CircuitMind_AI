"""Deterministic firmware templates (BACKEND_SPEC.md §6.1; SECURITY.md §4.2 LLM05).

Templates render ONLY typed values derived from a validated plan.json: integers, formatted floats
and strings from fixed allowlists. Model text is never a template source or a template value
(no SSTI). StrictUndefined makes a missing value an error, not an empty string.
"""
from __future__ import annotations

import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from cm import config
from cm.contracts import Plan
from cm.codegen.lut import table_text
from cm.planner.strategies import T1_PRESCALERS, T2_PRESCALERS
from cm.planner.uno_pins import TARGETS

TEMPLATE_DIR = config.ROOT / "firmware" / "templates"
_ENV = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), undefined=StrictUndefined,
                   autoescape=False, keep_trailing_newline=True)
_ARDUINO = re.compile(r"^(D(1[0-3]|[0-9])|A[0-5])$")
_PORT = re.compile(r"^P[BCD][0-7]$")


class TemplateInputError(ValueError):
    pass


def _check(cond: bool, what: str):
    if not cond:
        raise TemplateInputError(what)


def template_name(plan: Plan) -> str:
    if plan.strategy == "dds_pwm_rc":
        return "dds_t1.cpp.j2" if plan.timer.name == "TIMER1" else "dds_t2.cpp.j2"
    return f"{plan.strategy}.cpp.j2"


def context(plan: Plan) -> dict:
    """Typed, allowlisted context. Raises TemplateInputError on anything unexpected."""
    _check(plan.status == "ok" and plan.strategy is not None, "plan is not ok")
    o, w = plan.output, plan.waveform
    _check(w is not None, "plan has no waveform")
    _check(o.function in TARGETS, f"unsupported OC function {o.function!r}")
    _check(bool(_PORT.match(o.port)) and bool(_ARDUINO.match(o.arduino)), "bad port or arduino pin")
    tgt = TARGETS[o.function]
    _check(o.port == f"P{tgt['port']}{tgt['bit']}", "port does not match the OC function")
    ctx = {"shape": w.shape, "f_hz": f"{w.freq_hz:g}", "arduino": o.arduino, "port": o.port,
           "func": o.function, "ch": o.function[-1], "port_letter": tgt["port"], "bit": int(tgt["bit"])}
    _check(ctx["shape"] in ("sine", "square", "triangle", "sawtooth"), "bad shape")
    if plan.strategy == "dds_pwm_rc":
        _check(isinstance(plan.dds.tuning_word, int) and 0 < plan.dds.tuning_word < 2**32, "bad tuning word")
        ctx.update(lut_table=table_text(w.shape), tuning_word=int(plan.dds.tuning_word),
                   f_actual=f"{plan.dds.f_actual_hz:.7f}")
    else:
        h = plan.hwpwm
        table = T1_PRESCALERS if plan.strategy == "hwpwm_t1_mode14" else T2_PRESCALERS
        _check(h.prescaler in table, "bad prescaler")
        _check(isinstance(h.top, int) and isinstance(h.cmp, int) and 0 <= h.cmp <= h.top, "bad TOP/CMP")
        if plan.strategy == "hwpwm_t2_mode7":
            _check(o.function == "OC2B" and h.top <= 255, "mode 7 drives OC2B only, TOP <= 255")
        ctx.update(prescaler=int(h.prescaler), top=int(h.top), cmp=int(h.cmp),
                   cs_expr=" | ".join(f"_BV({b})" for b in table[h.prescaler]),
                   f_actual=f"{h.f_actual_hz:g}", duty=f"{w.duty_pct:g}", duty_actual=f"{h.duty_actual_pct:.2f}")
    return ctx


def render(plan: Plan) -> str:
    return _ENV.get_template(template_name(plan)).render(**context(plan))
