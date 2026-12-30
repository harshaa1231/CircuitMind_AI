"""Static firmware lint (BACKEND_SPEC.md §6.3; README rule 4). Runs on comment/string-stripped text.
Any failure counts as a repair attempt; code that fails is never signed.

ASSIGN_TCCR NO "|=" / "&=" / "^=" on TCCRnA/B, and the planned timer's TCCRnA and TCCRnB are assigned with "="
DDR_SET     the DDR bit of the planned pin is set
NO_CORE_IO_ON_OUTPUT_PIN  no pinMode/digitalWrite/analogWrite on the output pin
ISR_VECTOR_MATCHES_PLAN   DDS: exactly one ISR(<planned vector>) and no other ISR; hwpwm: no ISR needed
LUT_CLAMPED / PROGMEM_LUT DDS: one 256-entry table, every value in 1..254, declared PROGMEM
TOP_BEFORE_CLOCK          hwpwm: the TOP register is written before the TCCRnB assignment that sets CS bits
NO_DELAY_IN_ISR           no delay/Serial/millis/micros inside an ISR body
CONSTANTS_MATCH_PLAN      the tuning word / TOP / CMP literals equal the plan's
SOURCE_POLICY             cm.security.policy.check(sketch) == []
"""
from __future__ import annotations

import re

from cm.contracts import LintResult, Plan
from cm.security.policy import _split, check as policy_check

RULES = ["ASSIGN_TCCR", "DDR_SET", "NO_CORE_IO_ON_OUTPUT_PIN", "ISR_VECTOR_MATCHES_PLAN", "LUT_CLAMPED", "PROGMEM_LUT",
         "TOP_BEFORE_CLOCK", "NO_DELAY_IN_ISR", "CONSTANTS_MATCH_PLAN", "SOURCE_POLICY"]


def _code(sketch: str) -> str:
    """Comments → spaces, string/char literal contents removed (same tokenizer as the source policy)."""
    _, bare, _ = _split(sketch)
    return bare


def _isr_bodies(code: str) -> list[tuple[str, str]]:
    out = []
    for m in re.finditer(r"\bISR\s*\(\s*(\w+)[^)]*\)\s*\{", code):
        depth, i = 1, m.end()
        while i < len(code) and depth:
            depth += {"{": 1, "}": -1}.get(code[i], 0)
            i += 1
        out.append((m.group(1), code[m.end():i - 1]))
    return out


def _num(s: str) -> int | None:
    s = s.strip().rstrip("uUlL")
    try:
        return int(s, 0)
    except ValueError:
        return None


def lint(sketch: str, plan: Plan) -> list[LintResult]:
    code = _code(sketch)
    res: dict[str, tuple[bool, str]] = {}
    n = plan.timer.name[-1]                                  # "1" / "2"
    fn = plan.output.function                                 # OC1A …
    port, bit = plan.output.port[1], plan.output.port[2]      # "B", "1"
    dds = plan.strategy == "dds_pwm_rc"

    bad = re.findall(r"\bTCCR[0-2][AB]\s*[|&^]=", code)
    assigned = all(re.search(rf"\bTCCR{n}{x}\s*=(?!=)", code) for x in "AB")
    res["ASSIGN_TCCR"] = (not bad and assigned, f"compound assignment {bad[0].strip()}" if bad else
                          ("" if assigned else f"TCCR{n}A and TCCR{n}B must both be assigned with ="))

    ddr = [m.group(1) for m in re.finditer(rf"\bDDR{port}\s*(?:\|=|=)([^;]*);", code)]
    ok = any(re.search(rf"\b(DD{port}{bit}|P{port}{bit})\b|1\s*<<\s*{bit}\b|_BV\s*\(\s*{bit}\s*\)", e) for e in ddr)
    res["DDR_SET"] = (ok, "" if ok else f"DDR{port} bit {bit} ({plan.output.arduino}) is never set")

    num = plan.output.arduino[1:]
    alias = rf"(?:{num}|{plan.output.arduino}|PIN_{plan.output.arduino})"
    core = re.findall(rf"\b(pinMode|digitalWrite|analogWrite)\s*\(\s*{alias}\s*[,)]", code)
    res["NO_CORE_IO_ON_OUTPUT_PIN"] = (not core, f"{core[0]}() on {plan.output.arduino} clears COM{n}x" if core else "")

    isrs = _isr_bodies(code)
    if dds:
        vec = plan.timer.isr
        ok = [v for v, _ in isrs] == [vec]
        res["ISR_VECTOR_MATCHES_PLAN"] = (ok, "" if ok else f"expected exactly one ISR({vec}), found {[v for v, _ in isrs]}")
    else:
        res["ISR_VECTOR_MATCHES_PLAN"] = (True, "hardware PWM: no ISR required")

    if dds:
        tables = list(re.finditer(r"\b(?:const\s+)?(?:uint8_t|unsigned\s+char|byte)\s+(\w+)\s*\[\s*(\d*)\s*\]([^=;]*)=\s*\{([^}]*)\}", code))
        if len(tables) != 1:
            res["LUT_CLAMPED"] = (False, f"expected one uint8_t lookup table, found {len(tables)}")
            res["PROGMEM_LUT"] = (False, "no lookup table")
        else:
            t = tables[0]
            vals = [_num(v) for v in t.group(4).split(",") if v.strip()]
            ok = len(vals) == 256 and all(v is not None and 1 <= v <= 254 for v in vals)
            res["LUT_CLAMPED"] = (ok, "" if ok else f"{len(vals)} entries; out of 1..254: "
                                  f"{[v for v in vals if v is None or not 1 <= v <= 254][:5]}")
            res["PROGMEM_LUT"] = ("PROGMEM" in t.group(0), "" if "PROGMEM" in t.group(0) else "table is not in PROGMEM")
    else:
        res["LUT_CLAMPED"] = (True, "no table in hardware PWM")
        res["PROGMEM_LUT"] = (True, "no table in hardware PWM")

    if not dds:
        top_reg = plan.hwpwm.top_reg
        tw = re.search(rf"\b{top_reg}\s*=(?!=)", code)
        clk = [m for m in re.finditer(rf"\bTCCR{n}B\s*=(?!=)([^;]*);", code) if re.search(r"\bCS\d\d\b", m.group(1))]
        ok = bool(tw and clk and tw.start() < clk[0].start())
        res["TOP_BEFORE_CLOCK"] = (ok, "" if ok else f"{top_reg} must be written before TCCR{n}B starts the clock")
    else:
        res["TOP_BEFORE_CLOCK"] = (True, "DDS: TOP is fixed (0xFF)")

    bad_isr = [(v, w) for v, body in isrs for w in re.findall(r"\b(delay|delayMicroseconds|Serial|millis|micros)\b", body)]
    res["NO_DELAY_IN_ISR"] = (not bad_isr, f"{bad_isr[0][1]} inside ISR({bad_isr[0][0]})" if bad_isr else "")

    lits = {_num(x) for x in re.findall(r"\b(0x[0-9A-Fa-f]+|\d+)[uUlL]*\b", code)}
    if dds:
        ok = plan.dds.tuning_word in lits
        res["CONSTANTS_MATCH_PLAN"] = (ok, "" if ok else f"tuning word {plan.dds.tuning_word} not in the sketch")
    else:
        h = plan.hwpwm
        top_ok = re.search(rf"\b{h.top_reg}\s*=\s*{h.top}[uUlL]*\s*;", code)
        cmp_ok = re.search(rf"\b{h.cmp_reg}\s*=\s*{h.cmp}[uUlL]*\s*;", code)
        ok = bool(top_ok and cmp_ok)
        res["CONSTANTS_MATCH_PLAN"] = (ok, "" if ok else f"expected {h.top_reg} = {h.top} and {h.cmp_reg} = {h.cmp}")

    v = policy_check(sketch.encode("utf-8", "surrogatepass"))
    res["SOURCE_POLICY"] = (not v, "; ".join(v[:3]))
    return [LintResult(rule=r, pass_=res[r][0], detail=res[r][1]) for r in RULES]


def passed(results: list[LintResult]) -> bool:
    return all(r.pass_ for r in results)
