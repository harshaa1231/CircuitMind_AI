"""r2r_dds firmware: Timer1 CTC compare interrupt advances a 32-bit phase accumulator and writes one PORT byte from a
256-entry table per sample. Rendered from the plan's integers only (no model text); lint checks the sketch against
the plan. Same rules as the PWM sketches where they apply (README rule 4): TCCR1A/B assigned with =, DDR bits set,
no core I/O on the pins, table in PROGMEM, TOP (OCR1A) written before the clock starts, no delay/Serial in the ISR.
"""
from __future__ import annotations

import re

from cm.contracts import LintResult, Plan
from cm.security.policy import check as policy_check

RULES = ["ASSIGN_TCCR", "DDR_SET", "NO_CORE_IO_ON_DAC_PINS", "ISR_VECTOR_MATCHES_PLAN", "PROGMEM_TABLE",
         "TOP_BEFORE_CLOCK", "NO_DELAY_IN_ISR", "CONSTANTS_MATCH_PLAN", "SOURCE_POLICY"]


def render(plan: Plan) -> str:
    d, w = plan.dac, plan.waveform
    L = d.port[1]                                                  # "D" from "PD"
    rows = ",\n".join("  " + ", ".join(f"0x{v:02X}" for v in d.lut[k:k + 16]) for k in range(0, 256, 16))
    bits = ", ".join(f"{d.port}{b.port_bit}" for b in sorted(d.bits, key=lambda b: b.port_bit))
    return "\n".join([
        f"// CircuitMind: {w.shape} {w.freq_hz:g} Hz from a resistor DAC on {bits} ({d.node}).",
        f"// Timer1 compare interrupt at {d.fs_hz / 1000:g} kHz; 32-bit phase accumulator, tuning word {d.tuning_word}",
        f"// (actual {d.f_actual_hz:.7f} Hz). Each sample is one PORT{L} byte from a 256-entry table.",
        "#include <Arduino.h>",
        "#include <avr/io.h>",
        "#include <avr/interrupt.h>",
        "#include <avr/pgmspace.h>",
        "",
        f"static const uint8_t TABLE[256] PROGMEM = {{\n{rows}\n}};",
        "",
        f"static const uint32_t TUNING = {d.tuning_word}UL;",
        f"static const uint8_t MASK = 0x{d.mask:02X};",
        "static volatile uint32_t phase = 0;",
        "",
        f"ISR({plan.timer.isr}) {{",
        "  phase += TUNING;",
        f"  PORT{L} = (PORT{L} & ~MASK) | pgm_read_byte(&TABLE[phase >> 24]);",
        "}",
        "",
        "void setup() {",
        f"  DDR{L} |= MASK;                  // the DAC pins are outputs",
        f"  PORT{L} &= ~MASK;",
        "  TCCR1A = 0;                     // CTC: TOP = OCR1A",
        f"  OCR1A = {d.ocr1a};                   // TOP before the clock starts",
        "  TIMSK1 = _BV(OCIE1A);",
        "  TCCR1B = _BV(WGM12) | _BV(CS10); // prescaler 1",
        "}",
        "",
        "void loop() {}",
        "",
    ])


def _isr_bodies(code: str) -> list[tuple[str, str]]:
    out = []
    for m in re.finditer(r"\bISR\s*\(\s*(\w+)[^)]*\)\s*\{", code):
        depth, i = 1, m.end()
        while i < len(code) and depth:
            depth += {"{": 1, "}": -1}.get(code[i], 0)
            i += 1
        out.append((m.group(1), code[m.end():i - 1]))
    return out


def lint(sketch: str, plan: Plan) -> list[LintResult]:
    from cm.codegen.lint import _code
    code = _code(sketch)
    d = plan.dac
    L = d.port[1]
    res: dict[str, tuple[bool, str]] = {}
    bad = re.findall(r"\bTCCR[0-2][AB]\s*[|&^]=", code)
    ok = not bad and all(re.search(rf"\bTCCR1{x}\s*=(?!=)", code) for x in "AB")
    res["ASSIGN_TCCR"] = (ok, "" if ok else "TCCR1A and TCCR1B must both be assigned with = (never |=)")
    ddr = re.search(rf"\bDDR{L}\s*\|?=([^;]*);", code)
    res["DDR_SET"] = (bool(ddr) and ("MASK" in ddr.group(1) or f"0x{d.mask:02X}".lower() in ddr.group(1).lower()),
                      "" if ddr else f"DDR{L} is never set for the DAC pins")
    core = re.findall(r"\b(pinMode|digitalWrite|analogWrite|digitalRead|tone)\b", code)
    res["NO_CORE_IO_ON_DAC_PINS"] = (not core, f"{core[0]}() would change the DAC pins or Timer1" if core else "")
    isrs = _isr_bodies(code)
    res["ISR_VECTOR_MATCHES_PLAN"] = ([v for v, _ in isrs] == [plan.timer.isr],
                                      f"expected exactly one ISR({plan.timer.isr}), found {[v for v, _ in isrs]}")
    tab = re.search(r"\b(?:uint8_t|byte)\s+\w+\s*\[\s*256\s*\][^=;]*PROGMEM[^=;]*=\s*\{([^}]*)\}", code) \
        or re.search(r"PROGMEM[^=;]*\b\w+\s*\[\s*256\s*\][^=;]*=\s*\{([^}]*)\}", code)
    vals = [int(v, 0) for v in re.findall(r"0x[0-9A-Fa-f]+|\b\d+\b", tab.group(1))] if tab else []
    res["PROGMEM_TABLE"] = (bool(tab) and vals == d.lut,
                            "" if tab and vals == d.lut else "the 256-entry PROGMEM table is missing or differs from the plan's")
    top = re.search(r"\bOCR1A\s*=(?!=)", code)
    clk = [m for m in re.finditer(r"\bTCCR1B\s*=(?!=)([^;]*);", code) if re.search(r"\bCS1\d\b", m.group(1))]
    res["TOP_BEFORE_CLOCK"] = (bool(top and clk and top.start() < clk[0].start()),
                               "" if top and clk and top.start() < clk[0].start() else "OCR1A must be written before TCCR1B starts the clock")
    bad_isr = [(v, w) for v, body in isrs for w in re.findall(r"\b(delay|delayMicroseconds|Serial|millis|micros)\b", body)]
    res["NO_DELAY_IN_ISR"] = (not bad_isr, f"{bad_isr[0][1]} inside ISR({bad_isr[0][0]})" if bad_isr else "")
    lits = {int(x.rstrip("uUlL"), 0) for x in re.findall(r"\b(0x[0-9A-Fa-f]+|\d+)[uUlL]*\b", code)}
    ok = d.tuning_word in lits and d.mask in lits and d.ocr1a in lits
    res["CONSTANTS_MATCH_PLAN"] = (ok, "" if ok else f"tuning word {d.tuning_word}, mask 0x{d.mask:02X} or OCR1A {d.ocr1a} not in the sketch")
    v = policy_check(sketch.encode("utf-8", "surrogatepass"))
    res["SOURCE_POLICY"] = (not v, "; ".join(v[:3]))
    return [LintResult(rule=r, pass_=res[r][0], detail=res[r][1]) for r in RULES]
