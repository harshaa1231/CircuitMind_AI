"""Readiness gate → next RunState (BACKEND_SPEC.md §5.5; ARCHITECTURE.md §4.6).

blocked            any validation error; ATDF disagreement on a register codegen uses; a register/rule codegen
                   needs that isn't known with a verified cite; crystal ≠ 16 MHz
needs_confirmation an ambiguous pin or value on the output path, power or clock; a spec clarification; a
                   codegen-used datasheet value with figure/scan evidence and no corroboration
rejected           plan status rejected
ready_to_generate  otherwise (analog_claim = False when R or C is unknown: the report is digital only)
"""
from __future__ import annotations

from cm.schematic import board as board_mod

from dataclasses import dataclass, field

from cm.contracts import DeviceFacts, Netlist, Plan, Spec, Subsystems
from cm.graph.subsystems import clock_hz

F_CPU = 16_000_000


def used_registers(plan: Plan) -> list[str]:
    fn, s = plan.output.function, plan.strategy
    if s == "r2r_dds":
        return ["TCCR1A", "TCCR1B", "TIMSK1", "OCR1AL", "OCR1AH", "DDR" + plan.dac.port[1]]
    port = {"OC1A": "DDRB", "OC1B": "DDRB", "OC2A": "DDRB", "OC2B": "DDRD"}[fn]
    if s == "dds_pwm_rc":
        if plan.timer.name == "TIMER1":
            return ["TCCR1A", "TCCR1B", "TIMSK1", f"OCR1{fn[-1]}L", port]
        return ["TCCR2A", "TCCR2B", "TIMSK2", f"OCR2{fn[-1]}", port]
    if s == "hwpwm_t1_mode14":
        return ["TCCR1A", "TCCR1B", "ICR1L", "ICR1H", f"OCR1{fn[-1]}L", f"OCR1{fn[-1]}H", port]
    return ["TCCR2A", "TCCR2B", "OCR2A", "OCR2B", port]


def used_rules(plan: Plan) -> list[str]:
    r = ["OC_PIN_NEEDS_DDR"]
    if plan.strategy == "dds_pwm_rc":
        r += ["OCR_DOUBLE_BUFFERED_PWM", "FASTPWM_OCR_BOTTOM_SPIKE", "FASTPWM_OCR_TOP_CONSTANT"]
    return r


@dataclass
class GateResult:
    state: str
    reasons: list[str] = field(default_factory=list)
    analog_claim: bool = True


def gate(nl: Netlist, facts: DeviceFacts, subs: Subsystems, spec: Spec | None, plan: Plan | None,
         package: str | None, clock_confirmed: bool = False) -> GateResult:
    """clock_confirmed: the person checked the drawing and confirmed a 16 MHz crystal/resonator on XTAL1/XTAL2 (asked
    when the reader couldn't trace it, e.g. unlabeled wires); recorded as a human confirmation, never as read."""
    blocked, confirm = [], []
    blocked += [f"{e.code}: {e.message}" for e in nl.validation.errors]
    f = clock_hz(subs)
    board_clock = None
    if f is None and nl.target is not None and board_mod.is_board_target(nl.target.reason):
        f = board_clock = board_mod.clock_hz(nl.target.part)     # the board's own crystal (not drawn; its definition)
    if f is not None and f != F_CPU:
        blocked.append(f"clock is {f / 1e6:g} MHz on the schematic; this version plans for 16 MHz")
    if blocked:
        return GateResult("blocked", blocked)
    if f is None and package and nl.target is not None and not clock_confirmed:
        # the firmware's timing assumes 16 MHz and the simulator runs at 16 MHz, so a missing clock would verify while
        # being wrong on the real board: ask, never assume
        confirm.append("No crystal or resonator was found on the MCU's XTAL1/XTAL2 pins (pin names from the datasheet), "
                       "so the clock is unknown and the firmware would assume 16 MHz. Check the clock on the drawing; "
                       "if a 16 MHz crystal is there, it was missed in reading: run again.")
    # ambiguity on the output path, power or clock OF THE TARGET (BACKEND_SPEC.md §5.5): the target MCU's own pins,
    # the parts of its clock and RC-output subsystems, and the planned output pin. Disputes elsewhere on the board
    # (e.g. the UNO R3's USB power switch or its 16U2) stay listed in netlist.disputes but don't block this firmware.
    t = nl.target.refdes if nl.target else None
    crit_pins: set[tuple[str, str]] = set()
    for s in subs.subsystems:
        if s.kind in ("clock", "rc_lowpass"):
            for m in s.members:
                if m.startswith("pin:"):
                    r, p = m[4:].split(".", 1)
                    crit_pins.add((r, p))
                if m.startswith("comp:"):
                    crit_pins.update((m[5:], p.number) for c in nl.components if c.refdes == m[5:] for p in c.pins)
    if t and not board_mod.is_board_target(nl.target.reason):
        crit_pins.update((t, p.number) for c in nl.components if c.refdes == t for p in c.pins)
    elif t:                     # a board block: most header pins are unused; only its supply pins (and the output) matter
        crit_pins.update((t, p.number) for c in nl.components if c.refdes == t for p in c.pins
                         if (p.name or "").upper() in ("VCC", "AVCC", "GND"))
    if plan is not None and plan.output is not None and t:
        crit_pins.add((t, plan.output.package_pin))
    # a TQFP symbol draws GND 3/5/21 and VCC 4/6 stacked: only one of each is visible. An unreadable power pin is fine
    # when another target pin with the same datasheet name was read onto a net (measured 25 Nov 2026, Nano board)
    names = {pf.number: pf.name for pf in facts.packages[package].pins} if package in facts.packages else {}
    xtal_pins = {pf.number for pf in (facts.packages[package].pins if package in facts.packages else [])
                 if any("XTAL" in x for x in [pf.name, *pf.alt])}
    seen_power = {names.get(p.number) for c in nl.components if c.refdes == t for p in c.pins
                  if p.net.status == "known" and names.get(p.number) in ("VCC", "AVCC", "GND")}
    for c in nl.components:
        for p in c.pins:
            if (c.refdes, p.number) not in crit_pins:
                continue
            if c.refdes == t and names.get(p.number) in seen_power and names.get(p.number) in ("VCC", "GND"):
                continue
            if clock_confirmed and c.refdes == t and p.number in xtal_pins:
                continue                                  # the person confirmed the clock on these pins
            if p.net.status == "ambiguous":
                confirm.append(f"{c.refdes} pin {p.number} is ambiguous between {', '.join(p.net.candidates or [])}")
            elif p.net.status == "unknown" and c.refdes == t:
                confirm.append(f"{c.refdes} pin {p.number} connection is unknown")
    if any(w.code == "PACKAGE_UNKNOWN" for w in nl.validation.warnings):
        confirm.append("the MCU package is not printed; confirm it")
    if spec is not None and spec.clarification is not None and (plan is None or plan.status != "ok"):
        confirm.append(spec.clarification.question)
    confirm = list(dict.fromkeys(confirm))                 # one line per problem (two U1s gave each line twice)
    if plan is None:
        return GateResult("needs_confirmation" if confirm else "interpreting", confirm)
    if plan.status == "rejected":
        return GateResult("rejected", [plan.reason])
    if plan.status == "needs_clarification":
        return GateResult("needs_confirmation", confirm or [plan.explanation])
    # datasheet facts codegen relies on
    regs = {r.name: r for r in facts.registers}
    for name in used_registers(plan):
        r = regs.get(name)
        if r is None or not r.cite.verified:
            blocked.append(f"datasheet fact missing: register {name} is not known with a verified citation")
        elif r.atdf is not None and not r.atdf.agree:
            blocked.append(f"ATDF disagrees with the datasheet on {name} (address {r.address} vs ATDF {r.atdf.address})")
    have_rules = {r.id for r in facts.rules if r.cite.verified}
    blocked += [f"datasheet rule missing: {x}" for x in used_rules(plan) if x not in have_rules]
    pf = next((p for p in facts.packages.get(package or "", None).pins if p.number == plan.output.package_pin), None) \
        if package in facts.packages else None
    if pf is None:
        blocked.append(f"no datasheet fact for package pin {plan.output.package_pin}")
    elif pf.cite.evidence in ("figure", "scan") and not pf.cite.corroborated_by:
        confirm.append(f"pin {pf.number} = {pf.name} was read from a {pf.cite.evidence} with no corroboration; confirm it")
    if blocked:
        return GateResult("blocked", blocked)
    if confirm:
        return GateResult("needs_confirmation", confirm)
    if board_clock:
        confirm_notes = [f"clock: {board_clock / 1e6:g} MHz, the {nl.target.part} board's own crystal (board definition, "
                         "not drawn on this schematic)"]
    else:
        confirm_notes = []
    analog = plan.strategy == "dds_pwm_rc" and plan.rc is not None and plan.rc.r_ohm is not None and plan.rc.c_f is not None
    return GateResult("ready_to_generate", confirm_notes, analog_claim=analog or plan.strategy != "dds_pwm_rc")
