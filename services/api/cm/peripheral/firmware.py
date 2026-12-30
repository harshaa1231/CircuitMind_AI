"""i2c_peripheral firmware: a bare-metal TWI master (ATmega328P datasheet §21; no Wire library, which the source
policy's include list doesn't allow) that runs the plan's register steps in order.

Rendered from the plan by plain string joins of INTEGERS and register names that match ^[A-Za-z][A-Za-z0-9_]*$
(contracts.py NAME), so no model or datasheet text can reach the code. Behaviour, from the datasheet's own sequence:
  * a read BEFORE the first write is a gate (an identity or ready check): a mismatch or a missing ACK stops before
    anything is written, so the chip's output stays as it was (disabled at reset);
  * every write must be ACKed, else the sketch stops there;
  * a read AFTER the writes is done (as the datasheet asks) but can't change what was written.
The host drives no output pin: SDA/SCL belong to the TWI module.
"""
from __future__ import annotations

import re

from cm.contracts import LintResult, Plan
from cm.security.policy import check as policy_check

F_CPU = 16_000_000
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")


def twbr(bus_hz: int) -> int:
    """SCL = F_CPU / (16 + 2·TWBR·prescaler), prescaler 1 (ATmega328P datasheet §21.5.2)."""
    return (F_CPU // bus_hz - 16) // 2


def render(plan: Plan) -> str:
    p = plan.peripheral
    for s in p.steps:
        if not NAME.match(s.reg):
            raise ValueError("register name not allowed in code")
    dev = re.sub(r"[^A-Za-z0-9_\-]", "", p.device)[:32]
    first_write = next((i for i, s in enumerate(p.steps) if s.op == "write"), len(p.steps))
    body = []
    for i, s in enumerate(p.steps):
        cite = f"  // datasheet p{s.page}" if s.page else ""
        if s.op == "write":
            body.append(f"  if (!reg_write(0x{s.address:02X}, 0x{s.value:02X})) halt();   // {s.reg} = 0x{s.value:02X}{cite}")
        elif i < first_write:
            if s.expect is not None:
                body.append(f"  if (!reg_read(0x{s.address:02X}, &v) || (v & 0x{s.mask:02X}) != 0x{s.expect:02X}) halt();"
                            f"   // {s.reg}: expect 0x{s.expect:02X}{cite}")
            else:
                body.append(f"  if (!reg_read(0x{s.address:02X}, &v)) halt();   // {s.reg}{cite}")
        else:
            body.append(f"  reg_read(0x{s.address:02X}, &v);   // {s.reg} after configuring (read as the datasheet asks){cite}")
    return "\n".join([
        f"// CircuitMind: {plan.output.function} of {dev} ({p.refdes}) as a {plan.waveform.freq_hz:g} Hz square wave,",
        f"// {plan.waveform.duty_pct:g}% duty. PERIOD = {p.period}, COMPARE = {p.compare} (achieved "
        f"{p.freq_actual_hz:g} Hz, {p.duty_actual_pct:g}%).",
        f"// This sketch runs on the ATmega328P and programs {dev} at I2C address 0x{p.i2c_address:02X}.",
        "#include <Arduino.h>",
        "#include <avr/io.h>",
        "",
        f"static const uint8_t DEV = 0x{p.i2c_address:02X};",
        "",
        "static void halt() { for (;;) {} }        // stop before writing anything more",
        "",
        "static bool twi_wait() {",
        "  uint16_t n = 0;",
        "  while (!(TWCR & (1 << TWINT))) { if (++n == 0) return false; }",
        "  return true;",
        "}",
        "",
        "static bool twi_start() {",
        "  TWCR = (1 << TWINT) | (1 << TWSTA) | (1 << TWEN);",
        "  if (!twi_wait()) return false;",
        "  uint8_t s = TWSR & 0xF8;",
        "  return s == 0x08 || s == 0x10;            // START or repeated START sent",
        "}",
        "",
        "static void twi_stop() {",
        "  TWCR = (1 << TWINT) | (1 << TWSTO) | (1 << TWEN);",
        "  uint16_t n = 0;",
        "  while ((TWCR & (1 << TWSTO)) && ++n) {}",
        "}",
        "",
        "static bool twi_send(uint8_t b, uint8_t ack_status) {",
        "  TWDR = b;",
        "  TWCR = (1 << TWINT) | (1 << TWEN);",
        "  return twi_wait() && (TWSR & 0xF8) == ack_status;",
        "}",
        "",
        "static bool reg_write(uint8_t reg, uint8_t val) {",
        "  bool ok = twi_start() && twi_send(DEV << 1, 0x18) && twi_send(reg, 0x28) && twi_send(val, 0x28);",
        "  twi_stop();",
        "  return ok;",
        "}",
        "",
        "static bool reg_read(uint8_t reg, uint8_t *val) {",
        "  bool ok = twi_start() && twi_send(DEV << 1, 0x18) && twi_send(reg, 0x28)",
        "            && twi_start() && twi_send((DEV << 1) | 1, 0x40);",
        "  if (ok) {",
        "    TWCR = (1 << TWINT) | (1 << TWEN);         // receive one byte, answer NACK (last byte)",
        "    ok = twi_wait() && (TWSR & 0xF8) == 0x58;",
        "    *val = TWDR;",
        "  }",
        "  twi_stop();",
        "  return ok;",
        "}",
        "",
        "void setup() {",
        "  TWSR = 0;                                   // TWI prescaler 1",
        f"  TWBR = {twbr(p.bus_hz)};                                 // {p.bus_hz // 1000} kHz SCL at 16 MHz",
        "  TWCR = (1 << TWEN);",
        "  uint8_t v = 0;",
        *body,
        "  (void)v;",
        "}",
        "",
        "void loop() {}",
        "",
    ])


RULES = ["NO_PIN_DRIVE", "ADDRESS_MATCHES_PLAN", "WRITES_MATCH_PLAN", "SOURCE_POLICY"]


def lint(sketch: str, plan: Plan) -> list[LintResult]:
    from cm.codegen.lint import _code
    code = _code(sketch)
    p = plan.peripheral
    res = {}
    bad = re.findall(r"\b(DDR[BCD]|pinMode|digitalWrite|analogWrite)\b", code)
    res["NO_PIN_DRIVE"] = (not bad, f"{bad[0]} in an I2C-only sketch (the host must drive no pin)" if bad else "")
    ok = re.search(rf"\bDEV\s*=\s*0x{p.i2c_address:02X}\b", code, re.I) is not None
    res["ADDRESS_MATCHES_PLAN"] = (ok, "" if ok else f"I2C address 0x{p.i2c_address:02X} not in the sketch")
    want = [(s.address, s.value) for s in p.steps if s.op == "write"]
    got = [(int(a, 16), int(v, 16)) for a, v in re.findall(r"reg_write\(\s*0x([0-9A-Fa-f]+)\s*,\s*0x([0-9A-Fa-f]+)\s*\)", code)]
    res["WRITES_MATCH_PLAN"] = (got == want, "" if got == want else f"register writes {got} differ from the plan's {want}")
    v = policy_check(sketch.encode("utf-8", "surrogatepass"))
    res["SOURCE_POLICY"] = (not v, "; ".join(v[:3]))
    return [LintResult(rule=r, pass_=res[r][0], detail=res[r][1]) for r in RULES]
