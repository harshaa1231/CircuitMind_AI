"""Deterministic planner + gate for the I²C path (no model; the request is read by the same SPEC step as elsewhere).

  wiring   the chip's SDA/SCL nets must be the host's SDA/SCL nets (A4/A5 on an Uno-class board, PC4/PC5 on the chip)
  address  from the datasheet's address rule and the net on its strap pin (ground → the "low" address)
  values   PERIOD and COMPARE solved from the datasheet's own equations; the achieved frequency and duty are reported
  steps    the datasheet's initialisation sequence with the computed bytes filled in, each step citing its page
Unknown stays unknown: a missing fact, an unread pin or an unwired bus stops the run with the reason.
"""
from __future__ import annotations

import re

from cm import llm
from cm.contracts import DeviceFacts, Netlist, PeripheralFacts, Plan, PlanOutput, PlanPeripheral, PlanStep, Waveform
from cm.planner import spec as spec_mod
from cm.schematic import nets as N

FREQ_TOL_PCT = 0.5
SDA = re.compile(r"(?<![A-Z0-9])(SDA|A4|PC4|ADC4)(?![A-Z0-9])")
SCL = re.compile(r"(?<![A-Z0-9])(SCL|A5|PC5|ADC5)(?![A-Z0-9])")


def _pins(nl: Netlist, refdes: str) -> list:
    return next((c.pins for c in nl.components if c.refdes == refdes), [])


def _net(pin) -> str | None:
    return pin.net.value if pin is not None and pin.net.status == "known" else None


def _p(cite) -> str:
    return f"datasheet p{cite.page}" if cite and cite.page else "datasheet"


def _find_chip_pin(nl: Netlist, chip: str, pf: PeripheralFacts, rx: re.Pattern):
    fact = next((p for p in pf.pins if rx.search(p.name.upper())), None)
    if fact is None:
        return None, None
    return fact, next((p for p in _pins(nl, chip) if p.number == fact.number), None)


def wiring(nl: Netlist, pf: PeripheralFacts) -> tuple[str, list[str], list[str]]:
    """→ (state, reasons, evidence). state: ok | needs_confirmation | blocked | rejected."""
    chip, host = nl.peripheral.refdes, nl.target.refdes
    hp = _pins(nl, host)
    reasons, evidence, state = [], [], "ok"
    disputed = {(d.refdes, d.pin) for d in nl.disputes}
    for label, rx in (("SDA", SDA), ("SCL", SCL)):
        fact, cpin = _find_chip_pin(nl, chip, pf, rx)
        if fact is None:
            return "blocked", [f"The datasheet's pin table (as verified) has no {label} pin for {pf.device}."], evidence
        cnet = _net(cpin)
        hpins = [p for p in hp if rx.search((p.name or "").upper()) or rx.search(f"{p.number}".upper())]
        hnets = {_net(p) for p in hpins} - {None}
        if cnet and hnets and any(N.norm(cnet) == N.norm(h) for h in hnets):
            hn = next(p for p in hpins if _net(p) and N.norm(_net(p)) == N.norm(cnet))
            evidence.append(f"{label}: {chip} pin {fact.number} and {host} {hn.name or 'pin ' + hn.number} share net {cnet} "
                            f"(schematic); {fact.name} = {label} ({_p(fact.cite)})")
            continue
        if (chip, fact.number) in disputed or any((host, p.number) in disputed for p in hpins):
            state = "needs_confirmation"
            reasons.append(f"{label}: the two readings disagree on the net of {chip} pin {fact.number} or of {host}'s {label} "
                           "pin; confirm it below.")
        elif cnet is None or not hpins or not hnets:
            state = "blocked" if state == "ok" else state
            who = f"{chip} pin {fact.number} ({fact.name})" if cnet is None else f"{host}'s {label} pin (A4/A5 on an Uno-class board)"
            reasons.append(f"{label}: the net of {who} couldn't be read from the drawing, so the bus wiring isn't traced.")
        else:
            return ("rejected", [f"{label} isn't wired: {chip} pin {fact.number} ({fact.name}) is on net {cnet}, but "
                                 f"{host}'s {label} pin is on {', '.join(sorted(hnets))}. The firmware couldn't reach "
                                 f"{pf.device}; fix the wiring or the drawing."], evidence)
    return state, reasons, evidence


def address(nl: Netlist, pf: PeripheralFacts) -> tuple[int | None, str]:
    """The 7-bit address and why, from the datasheet's address rule and the strap pin's net."""
    if not pf.addresses:
        return None, f"no bus address of {pf.device} passed the citation check"
    plain = [a for a in pf.addresses if not a.strap_pin]
    if len(pf.addresses) == 1 or (plain and len(plain) == len(pf.addresses)):
        a = pf.addresses[0]
        return a.value, f"0x{a.value:02X}, the only address the datasheet gives ({_p(a.cite)})"
    strap = next(a.strap_pin for a in pf.addresses if a.strap_pin)
    fact = next((p for p in pf.pins if p.name == strap), None)
    pin = next((p for p in _pins(nl, nl.peripheral.refdes) if fact and p.number == fact.number), None)
    net = _net(pin)
    if net is None:
        return None, (f"the net on {nl.peripheral.refdes}'s {strap} pin couldn't be read, and it selects the address "
                      f"({', '.join(f'0x{a.value:02X} when {a.strap_level}' for a in pf.addresses if a.strap_pin)})")
    kind = N.kind(net)
    level = "low" if kind == "ground" else "high" if kind == "power" else None
    if level is None:
        return None, f"{strap} is on {net}, neither ground nor supply, so the address it selects isn't fixed"
    a = next((x for x in pf.addresses if x.strap_level == level), None)
    if a is None:
        return None, f"{strap} is tied {level} ({net}), but the datasheet's verified addresses don't cover that level"
    return a.value, f"0x{a.value:02X}: {strap} is on {net} ({level}) on the schematic; {_p(a.cite)}: \"{a.cite.quote}\""


def candidates(nl: Netlist, pf: PeripheralFacts) -> list[dict]:
    chip = nl.peripheral.refdes
    out = []
    for name in pf.output_pins:
        fact = next(p for p in pf.pins if p.name == name)
        pin = next((p for p in _pins(nl, chip) if p.number == fact.number), None)
        net = _net(pin)
        if net and N.kind(net) == "signal":
            out.append({"net": net, "kind": "oc_pin", "drive_pin": f"pin:{chip}.{fact.number}", "arduino": None,
                        "function": name, "number": fact.number})
    return out


def solve(pf: PeripheralFacts, f: float, duty: float) -> tuple[dict | None, str | None]:
    c = pf.counter
    width = 8 * len(c.period_regs)
    n = round(c.clock_hz / f)
    period = n - c.period_offset
    if period < 0 or period >= 2 ** width or n == 0:
        return None, f"{f:g} Hz needs PERIOD = {period}, outside 0..{2 ** width - 1} ({_p(c.freq_cite)})"
    fa = c.clock_hz / (period + c.period_offset)
    err = abs(fa - f) / f * 100
    if err > FREQ_TOL_PCT:
        return None, (f"the closest frequency {pf.device} can make near {f:g} Hz is {fa:.6g} Hz ({err:.2f}% off; "
                      f"f = {c.clock_hz:g} / (PERIOD + {c.period_offset}), {_p(c.freq_cite)}). Ask for {fa:.6g} Hz.")
    if c.f_min_hz is not None and c.f_max_hz is not None and not c.f_min_hz <= f <= c.f_max_hz:
        return None, f"{f:g} Hz is outside {pf.device}'s range {c.f_min_hz:g}..{c.f_max_hz:g} Hz ({_p(c.range_cite)})"
    total = period + c.period_offset
    compare = round(duty / 100 * total) - c.compare_offset
    if compare < 0 or compare > period or compare >= 2 ** (8 * len(c.compare_regs)):
        return None, f"{duty:g}% duty needs COMPARE = {compare}, outside 0..PERIOD ({period}) ({_p(c.duty_cite)})"
    da = (compare + c.compare_offset) / total * 100
    return {"period": period, "compare": compare, "f": fa, "duty": da}, None


def _bytes(v: int, n: int) -> list[int]:
    return [(v >> (8 * i)) & 0xFF for i in range(n)]


def steps(pf: PeripheralFacts, period: int, compare: int) -> tuple[list[PlanStep], str | None]:
    regs = {r.name: r for r in pf.registers}
    c = pf.counter
    vals = {"PERIOD": _bytes(period, len(c.period_regs)), "COMPARE": _bytes(compare, len(c.compare_regs))}
    out = []
    for s in pf.sequence:
        r = regs[s.reg]
        if s.computed:
            m = re.fullmatch(r"(PERIOD|COMPARE)\[(\d)\]", s.computed)
            v = vals[m.group(1)][int(m.group(2))]
            out.append(PlanStep(op="write", reg=r.name, address=r.address, value=v, page=s.cite.page))
        elif s.op == "write":
            out.append(PlanStep(op="write", reg=r.name, address=r.address, value=s.value, page=s.cite.page))
        else:
            out.append(PlanStep(op="read", reg=r.name, address=r.address, expect=s.expect, mask=s.mask, page=s.cite.page))
    written = {s.reg for s in out if s.op == "write"}
    need = set(c.period_regs) | set(c.compare_regs)
    if not need <= written:
        return out, (f"the datasheet's sequence (as verified) never writes {', '.join(sorted(need - written))}, so the "
                     "computed values would not reach the chip")
    return out, None


def plan(prompt: str, nl: Netlist, facts: DeviceFacts, run: llm.RunAccount, *, allow_model: bool = True,
         rules_only: bool = False) -> dict:
    pf = facts.peripheral
    cands = candidates(nl, pf)
    if rules_only:                             # suggestions: deterministic reading, no model call at all
        raw, by = spec_mod.extract_by_rules(prompt, cands), "rules"
    else:
        raw, by = spec_mod.extract_or_rules(prompt, cands, run, allow_model=allow_model)
    spec, dec = spec_mod.build(prompt, raw, cands, run_id=nl.run_id, parsed_by=by, board_nets={n.name for n in nl.nets})

    def out(state: str, why: list[str], p: Plan | None = None) -> dict:
        return {"state": state, "reasons": why, "analog_claim": False, "spec": spec.dump(),
                "plan": (p or Plan(run_id=nl.run_id, status="rejected" if state in ("rejected", "blocked") else "needs_clarification",
                                   reason="; ".join(why)[:400] or state)).dump()}

    w_state, w_reasons, evidence = wiring(nl, pf)
    if w_state != "ok":
        return out(w_state, w_reasons)
    if not cands:
        named = ", ".join(pf.output_pins) or "none verified"
        return out("blocked", [f"No output of {pf.device} with a readable net (datasheet outputs: {named})."])
    if pf.counter is None:
        return out("blocked", [f"{pf.device}'s frequency/duty equations weren't found in the datasheet with a quote that "
                               f"checks out ({'; '.join(pf.dropped[:3]) or 'not stated'}), so no register value can be computed."])
    unchecked = [d for d in pf.dropped if "is kept, not checked" in d]
    if not pf.sequence:
        why = "; ".join(d for d in pf.dropped if d.startswith("step")) or "the datasheet gives no set-up steps"
        return out("blocked", [f"{pf.device}'s set-up sequence couldn't be used, so the order of register writes isn't "
                               f"known ({why})."])
    addr, why = address(nl, pf)
    if addr is None:
        return out("needs_confirmation" if "couldn't be read" in why else "blocked", [f"I²C address: {why}."])
    if dec["state"] == "rejected":
        return out("rejected", [dec["reason"]])
    shape = spec.shape.value if spec.shape.status == "known" else None
    if shape and shape != "square":
        return out("rejected", [f"{pf.device}'s output is digital (a counter and a compare, {_p(pf.counter.duty_cite)}), so it "
                                f"can make a square/PWM wave, not a {shape}. Ask for a square wave, or use a board with a filter."])
    if spec.clarification or dec["state"] != "ok":
        q = spec.clarification.question if spec.clarification else "Please restate the request."
        return out("needs_clarification", [q])
    f, duty = float(spec.freq_hz.value), float(spec.duty_pct.value if spec.duty_pct.status == "known" else 50.0)
    sol, err = solve(pf, f, duty)
    if err:
        return out("needs_clarification" if "Ask for" in err else "rejected", [err])
    st, err = steps(pf, sol["period"], sol["compare"])
    if err:
        return out("blocked", [err])
    c = pf.counter
    cand = next(x for x in cands if x["net"] == spec.output_net.value) if spec.output_net.status == "known" else cands[0]
    eq = (f"f = {c.clock_hz:g} / (PERIOD + {c.period_offset}) → PERIOD = {sol['period']}; duty = (COMPARE + "
          f"{c.compare_offset}) / (PERIOD + {c.period_offset}) → COMPARE = {sol['compare']}")
    evidence += [f"note: {u}" for u in unchecked]
    evidence += [f"address {why}", f"{eq} ({_p(c.freq_cite)}, {_p(c.duty_cite)})",
                 f"timebase {c.clock_hz:g} Hz ({_p(c.clock_cite)})",
                 f"sequence of {len(st)} register accesses from the datasheet (pages {sorted({s.page for s in st if s.page})})"]
    p = Plan(run_id=nl.run_id, status="ok", strategy="i2c_peripheral",
             waveform=Waveform(shape="square", freq_hz=f, duty_pct=duty),
             output=PlanOutput(net=cand["net"], drive_net=cand["net"], arduino=f"{nl.target.refdes} I²C (A4/A5)",
                               port="TWI", package_pin=cand["number"], function=cand["function"]),
             peripheral=PlanPeripheral(device=pf.device, refdes=nl.peripheral.refdes, i2c_address=addr, address_why=why,
                                       period=sol["period"], compare=sol["compare"], freq_actual_hz=round(sol["f"], 6),
                                       duty_actual_pct=round(sol["duty"], 4), clock_hz=c.clock_hz, period_regs=c.period_regs,
                                       compare_regs=c.compare_regs, period_offset=c.period_offset,
                                       compare_offset=c.compare_offset, big_endian=c.big_endian, equation=eq, steps=st,
                                       registers=pf.registers, tolerance_pct=c.tolerance_pct),
             evidence=evidence,
             explanation=(f"{nl.target.refdes} programs {pf.device} ({nl.peripheral.refdes}) at 0x{addr:02X} over I²C: "
                          f"{len(st)} register accesses in the datasheet's order. {pf.device} then makes the waveform on "
                          f"{cand['function']} ({cand['net']}) itself; the microcontroller drives no output pin."))
    return {"state": "ready_to_generate", "reasons": evidence, "analog_claim": False, "spec": spec.dump(), "plan": p.dump()}


def revalidate(p: Plan) -> str | None:
    """Recompute an i2c_peripheral plan's numbers from its own inputs (a tampered byte → the reason, else None)."""
    pp = p.peripheral
    total = pp.period + pp.period_offset
    if total <= 0 or pp.compare < 0 or pp.compare > pp.period:
        return "PERIOD/COMPARE out of range"
    f = pp.clock_hz / total
    if abs(f - pp.freq_actual_hz) > 1e-6 * f or abs(f - p.waveform.freq_hz) / p.waveform.freq_hz * 100 > FREQ_TOL_PCT:
        return "PERIOD doesn't give the planned frequency"
    if p.waveform.duty_pct is None or pp.compare != round(p.waveform.duty_pct / 100 * total) - pp.compare_offset:
        return "COMPARE doesn't give the planned duty"
    addr = {r.name: r.address for r in pp.registers}
    vals = {}
    for names, v in ((pp.period_regs, pp.period), (pp.compare_regs, pp.compare)):
        for j, n in enumerate(names):                    # low byte first
            vals[n] = (v >> (8 * j)) & 0xFF
    for s in pp.steps:
        if addr.get(s.reg) != s.address:
            return f"{s.reg}'s address doesn't match the register map"
        if s.op == "write" and s.reg in vals and s.value != vals[s.reg]:
            return f"{s.reg} = 0x{s.value:02X} doesn't match the computed value"
    return None


def suggestions(prompt: str, nl: Netlist, facts: DeviceFacts) -> list[dict]:
    """Requests this chip can do, each checked by the planner above (rules only: no model call)."""
    pf = facts.peripheral
    if nl.peripheral is None or nl.target is None or host_status(nl, pf) != "ok":
        return []
    cands = candidates(nl, pf)
    if not cands or pf.counter is None:
        return []
    c = pf.counter
    lo, hi = c.f_min_hz or 1.0, c.f_max_hz or c.clock_hz / 4
    picks = [f for f in (1000.0, 100.0, 5000.0, 50.0) if lo <= f <= hi] or [round((lo * hi) ** 0.5)]
    net = cands[0]["net"]
    texts = [(f"{picks[0]:g} Hz square wave on {net}", f"{pf.device}'s output is digital: a square/PWM wave"),
             (f"{picks[min(1, len(picks) - 1)]:g} Hz square wave, 25% duty, on {net}", "a different duty (COMPARE)"),
             (f"{picks[-1]:g} Hz square wave on {net}", f"inside the datasheet's {lo:g}-{hi:g} Hz range")]
    out, seen = [], set()
    for text, why in texts:
        if text.lower() in seen or text.lower() == prompt.strip().lower():
            continue
        seen.add(text.lower())
        r = plan(text, nl, facts, llm.RunAccount(max_calls=0), rules_only=True)
        if r["state"] == "ready_to_generate":
            p = r["plan"]
            out.append({"prompt": text, "why": why, "checked": {"strategy": "i2c_peripheral", "pin": p["output"]["function"],
                        "net": p["output"]["net"], "shape": "square", "freq_hz": p["waveform"]["freq_hz"], "then": []}})
    return out


def tips(prompt: str, nl: Netlist, facts: DeviceFacts) -> list[str]:
    pf = facts.peripheral
    out = [f"{pf.device} makes a digital square/PWM wave on {', '.join(pf.output_pins) or 'its output'}; "
           "ask for a frequency and, if not 50%, a duty."]
    if pf.counter and pf.counter.f_min_hz is not None:
        out.append(f"Stay inside {pf.counter.f_min_hz:g}-{pf.counter.f_max_hz:g} Hz (datasheet p{pf.counter.range_cite.page}).")
    if pf.counter:
        c = pf.counter
        out.append(f"Exact frequencies are {c.clock_hz:g} / (PERIOD + {c.period_offset}) for a whole-number PERIOD; "
                   "others are rounded to the nearest one.")
    return out


def host_status(nl: Netlist, pf: PeripheralFacts) -> str:
    """The identity check, recomputed from the netlist's parts (a host the person picked is honoured)."""
    from cm.peripheral.schematic import hints, identify
    return identify(nl.components, pf, *hints(nl))[0]


def why_no_suggestions(nl: Netlist, facts: DeviceFacts) -> str:
    """Plain words for an empty suggestion list (a request change can't fix a board-level stop)."""
    pf = facts.peripheral
    if nl.target is None or host_status(nl, pf) != "ok":
        return (f"Requests for {pf.device} can be checked once the microcontroller that programs it is known: pick it "
                "above. Rewording the request won't change that.")
    if not candidates(nl, pf):
        return f"No output of {pf.device} with a readable net on this schematic, so no request can be checked yet."
    if pf.counter is None or not pf.sequence:
        return (f"{pf.device}'s equations or set-up steps weren't found in its datasheet with quotes that check out, "
                "so no frequency can be computed.")
    return "The board's wiring check stopped the run (see the reason above); a different request won't pass it."
