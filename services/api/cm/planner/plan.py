"""Planner: output net → drive pin → OC function → strategy → maths → plan.json (BACKEND_SPEC.md §5.4).

Deterministic: pin and timer choice are facts about the board and the chip, not judgement.
The explanation is a template string filled from numbers; no model call.
"""
from __future__ import annotations

import re

import json

from cm.contracts import (Plan, PlanBudget, PlanDds, PlanHwpwm, PlanOutput, PlanRc, PlanTimer,
                          RejectedOption, Waveform)
from cm.planner import dac_plan, strategies as S
from cm.planner.uno_pins import OC_TIMER, REJECT_PORT, REJECT_TIMER, WARN_TIMER

ISR_GATE_CYCLES = 200
DDS_TIMER = {"TIMER1": {"wgm": 5, "isr": "TIMER1_OVF_vect"}, "TIMER2": {"wgm": 3, "isr": "TIMER2_OVF_vect"}}
DDS_OCR = {"OC1A": "OCR1AL", "OC1B": "OCR1BL", "OC2A": "OCR2A", "OC2B": "OCR2B"}
HW_OCR = {"OC1A": "OCR1A", "OC1B": "OCR1B", "OC2B": "OCR2B"}


def rejected(run_id: str, reason: str, rejected_opts: list[RejectedOption] | None = None,
             evidence: list[str] | None = None) -> Plan:
    return Plan(run_id=run_id, status="rejected", reason=reason, rejected=rejected_opts or [],
                evidence=evidence or [], explanation=reason)


def plan_for_drive(run_id: str, waveform: Waveform, domain: str, output: PlanOutput,
                   rc: PlanRc | None, evidence: list[str] | None = None,
                   rejected_opts: list[RejectedOption] | None = None) -> Plan:
    """Build plan.json for a resolved drive pin. `output.function` must be the pin's OC function
    as cited in device_facts (or '' when the pin has none)."""
    ev = list(evidence or [])
    rej = list(rejected_opts or [])
    fn = output.function
    if output.port in REJECT_PORT:
        return rejected(run_id, REJECT_PORT[output.port], rej, ev)
    timer = OC_TIMER.get(fn)
    if timer is None:
        return rejected(run_id, f"{output.net} is driven by {output.arduino} ({output.port}), which has no timer "
                                f"output-compare function.", rej, ev)
    if timer in REJECT_TIMER:
        return rejected(run_id, f"{output.arduino} ({output.port} / {fn}): {REJECT_TIMER[timer]}.", rej, ev)
    warn = WARN_TIMER.get(timer, "")
    try:
        if domain == "analog":
            fc = rc.fc_hz if rc and rc.fc_hz else None
            d = S.dds(waveform.freq_hz, fc)
            t = DDS_TIMER[timer]
            rc_out = None
            if rc is not None and rc.r_ohm and rc.c_f:
                resp = S.rc_response(waveform.freq_hz, rc.r_ohm, rc.c_f)
                rc_out = PlanRc(source=rc.source, r_ohm=rc.r_ohm, c_f=rc.c_f, fc_hz=round(resp["fc_hz"], 2),
                                gain_at_f=round(resp["gain_at_f"], 4), phase_deg=round(resp["phase_deg"], 2))
            elif rc is not None:
                rc_out = rc
            # the RC must smooth the 62.5 kHz carrier into a waveform: a cutoff above a tenth of the carrier lets
            # it through (zero-call eval, 25 Nov: R1 = 100 R gave fc 15.9 kHz and the verifier measured the carrier)
            if rc_out and rc_out.fc_hz and rc_out.fc_hz > S.CARRIER_HZ / 10:
                return rejected(run_id, f"The RC filter on {output.net} has its cutoff at {rc_out.fc_hz:g} Hz, too close "
                                        f"to the {S.CARRIER_HZ / 1000:g} kHz PWM carrier to smooth it into a waveform "
                                        f"(it needs fc ≤ {S.CARRIER_HZ / 10 / 1000:g} kHz: a larger R or C).", rej, ev)
            expl = (f"{waveform.shape} {waveform.freq_hz:g} Hz on {output.net}:{output.arduino} ({output.port}/{fn}) "
                    f"drives it, so {timer} runs 8-bit fast PWM (WGM {t['wgm']}) at prescaler 1 = 62.5 kHz carrier. "
                    f"DDS tuning word M = round(f*2^32/62500) = {d['tuning_word']} gives {d['f_actual_hz']:.7f} Hz.")
            if rc_out and rc_out.fc_hz:
                expl += (f" RC {rc_out.r_ohm:g} ohm / {rc_out.c_f:g} F ({rc_out.source}): fc {rc_out.fc_hz} Hz, "
                         f"gain {rc_out.gain_at_f} at f.")
            if warn:
                expl += f" Note: {warn}."
            return Plan(run_id=run_id, status="ok", strategy="dds_pwm_rc", waveform=waveform, output=output,
                        timer=PlanTimer(name=timer, wgm=t["wgm"], prescaler=1, top=255, isr=t["isr"], ocr=DDS_OCR[fn]),
                        carrier_hz=d["carrier_hz"],
                        dds=PlanDds(tuning_word=d["tuning_word"], f_actual_hz=d["f_actual_hz"]),
                        rc=rc_out, budget=PlanBudget(isr_cycles_gate=ISR_GATE_CYCLES), rejected=rej,
                        evidence=ev, explanation=expl)
        # digital
        duty = waveform.duty_pct if waveform.duty_pct is not None else 50.0
        if timer == "TIMER1":
            h, strat, wgm, top_reg = S.hwpwm_t1_mode14(waveform.freq_hz, duty), "hwpwm_t1_mode14", 14, "ICR1"
        elif fn == "OC2B":
            h, strat, wgm, top_reg = S.hwpwm_t2_mode7(waveform.freq_hz, duty), "hwpwm_t2_mode7", 7, "OCR2A"
        else:
            return rejected(run_id, f"{output.arduino} ({fn}): OC2A cannot be both TOP and the output, so an "
                                    f"arbitrary frequency is not possible on this pin. Use D3 (OC2B) or D9/D10.", rej, ev)
        expl = (f"square {waveform.freq_hz:g} Hz, {duty:g}% on {output.arduino} ({output.port}/{fn}): {timer} mode {wgm} "
                f"(fast PWM, TOP = {top_reg}). Smallest prescaler with {S.TOP_MIN} <= TOP: N = {h['prescaler']}, "
                f"TOP = {h['top']}, CMP = {h['cmp']} -> {h['f_actual_hz']:g} Hz, {h['duty_actual_pct']:.2f}%.")
        if warn:
            expl += f" Note: {warn}."
        return Plan(run_id=run_id, status="ok", strategy=strat, waveform=Waveform(shape="square", freq_hz=waveform.freq_hz,
                    duty_pct=duty), output=output,
                    timer=PlanTimer(name=timer, wgm=wgm, prescaler=h["prescaler"], top=h["top"], isr=None, ocr=HW_OCR[fn]),
                    carrier_hz=None, dds=None,
                    hwpwm=PlanHwpwm(prescaler=h["prescaler"], top_reg=top_reg, top=h["top"], cmp_reg=HW_OCR[fn],
                                    cmp=h["cmp"], f_actual_hz=h["f_actual_hz"], duty_actual_pct=h["duty_actual_pct"]),
                    rc=None, budget=PlanBudget(), rejected=rej, evidence=ev, explanation=expl)
    except S.Infeasible as e:
        return rejected(run_id, str(e), rej, ev)


# ---------------------------------------------------------------------------------------------------------
# Resolution from the board: output net → drive pin → OC function (device_facts) → plan (BACKEND_SPEC.md §5.4)
# ---------------------------------------------------------------------------------------------------------
from cm.contracts import DeviceFacts, Netlist, Spec, Subsystems  # noqa: E402
from cm.planner.uno_pins import ARDUINO_BY_PORT, PORT_BY_ARDUINO  # noqa: E402

TIMER0_OPTIONS = [RejectedOption(option="D5 / OC0B", reason="Timer0 drives millis()/delay()"),
                  RejectedOption(option="D6 / OC0A", reason="Timer0 drives millis()/delay()")]


class BoardView:
    """The target MCU's pins as the planner sees them: number → (port name, OC function, net)."""

    def __init__(self, nl: Netlist, facts: DeviceFacts, package: str):
        self.t = nl.target.refdes
        self.pkg = {p.number: p for p in facts.packages[package].pins}
        comp = next(c for c in nl.components if c.refdes == self.t)
        self.net = {p.number: p.net for p in comp.pins}

    def oc(self, number: str) -> str:
        p = self.pkg.get(number)
        return next((a for a in (p.alt if p else []) if a in OC_TIMER), "")

    def by_port(self, port: str) -> str | None:
        return next((n for n, p in self.pkg.items() if p.name.upper() == port), None)

    def pin_on(self, net: str) -> str | None:
        return next((n for n, f in self.net.items() if f.status == "known" and f.value == net), None)

    def output(self, number: str, net: str) -> PlanOutput:
        port = self.pkg[number].name.upper()
        drive = self.net[number].value if self.net.get(number) and self.net[number].status == "known" else net
        return PlanOutput(net=net, drive_net=drive, arduino=ARDUINO_BY_PORT.get(port, port), port=port,
                          package_pin=number, function=self.oc(number))

    def pwm_capable(self) -> str:
        ok = sorted({ARDUINO_BY_PORT[p.name.upper()] for n, p in self.pkg.items()
                     if self.oc(n) and OC_TIMER[self.oc(n)] != "TIMER0" and p.name.upper() in ARDUINO_BY_PORT},
                    key=lambda d: int(d[1:]))
        return ", ".join(ok)


def cand_label(c: dict) -> str:
    """How an output candidate is described to a person (never the internal pin list)."""
    if c["kind"] == "dac":
        d = c["dac"]
        return f"resistor DAC, {len(d['bits'])} bits on {d['port']}"
    if c.get("via"):
        return f"after {c['via']}"
    return c.get("arduino") or c["drive_pin"]


OUT_PIN = re.compile(r"(?<![A-Z0-9])(V?OUT[A-D12]?|OUTPUT)(?![A-Z0-9])")


def amp_stages(nl: Netlist, subs: Subsystems) -> list[dict]:
    """An amplifier or buffer after an RC filter (op-amp, LM386 …): an IC (not the MCU) with a pin on the filter's
    node, directly or through one series R or C, and a pin whose drawn name is an output (OUT, VOUT, OUTA…). The
    waveform is verified at the filter node (the amplifier isn't modelled) and the request may name the amp's output.
    Gap (e), 28 Nov 2026."""
    t = nl.target.refdes if nl.target else None
    comps = {c.refdes: c for c in nl.components}
    on_net: dict[str, list[tuple[str, str]]] = {}
    for c in nl.components:
        for p in c.pins:
            if p.net.status == "known":
                on_net.setdefault(p.net.value, []).append((c.refdes, p.number))
    two_pin = {r for r, c in comps.items() if len(c.pins) == 2 and re.match(r"^(R|C)\d", r)}
    out = []
    for s in subs.subsystems:
        if s.kind != "rc_lowpass":
            continue
        node = s.params["node"]
        nets = {node}
        for r, _ in on_net.get(node, []):            # one series R or C away from the node
            if r in two_pin:
                nets |= {p.net.value for p in comps[r].pins if p.net.status == "known"}
        for n in nets:
            for r, _ in on_net.get(n, []):
                c = comps[r]
                if r == t or r in two_pin or len(c.pins) < 3:
                    continue
                for p in c.pins:
                    if OUT_PIN.search((p.name or "").upper()) and p.net.status == "known" and p.net.value not in nets:
                        out.append({"net": p.net.value, "kind": "rc_filtered", "drive_pin": s.params["drive_pin"],
                                    "arduino": None, "verified_at": node,
                                    "via": f"{r} ({c.part.value or c.value.value or 'amplifier'})"})
    return [dict(x) for x in {d["net"]: d for d in out}.values()]


def dac_outputs(nl: Netlist, facts: DeviceFacts, package: str) -> list[dict]:
    """Resistor DACs (R-2R, binary-weighted …) on the MCU's port pins, found by circuit maths (cm/graph/dac.py)."""
    from cm.graph import dac
    from cm.planner.uno_pins import port_of
    ports = {p.number: port_of(p.name) for p in facts.packages[package].pins}
    return dac.find(nl, {n: v for n, v in ports.items() if v})


def output_candidates(nl: Netlist, facts: DeviceFacts, subs: Subsystems, package: str) -> list[dict]:
    bv = BoardView(nl, facts, package)
    out = []
    dacs = dac_outputs(nl, facts, package)
    dac_pins = {b["pin"] for d in dacs for b in d["bits"]}
    for d in dacs:                       # a resistor DAC: any shape, from the pins' bits (strategy r2r_dds)
        out.append({"net": d["node"], "kind": "dac", "drive_pin": f"pin:{bv.t}.{d['bits'][-1]['pin']}",
                    "arduino": f"{d['port']} ×{len(d['bits'])}", "dac": d})
    for s in subs.subsystems:
        if s.kind == "rc_lowpass":
            num = s.params["drive_pin"].split(".")[-1]
            out.append({"net": s.params["node"], "kind": "rc_filtered", "drive_pin": s.params["drive_pin"],
                        "arduino": None})
    for num, f in sorted(bv.net.items(), key=lambda x: int(x[0])):
        if num in dac_pins:
            continue                     # a DAC bit's net isn't a waveform output by itself
        if bv.oc(num) and f.status == "known" and f.value not in ("NC",) and not any(c["net"] == f.value for c in out):
            port = bv.pkg[num].name.upper()
            out.append({"net": f.value, "kind": "oc_pin", "drive_pin": f"pin:{bv.t}.{num}", "arduino": ARDUINO_BY_PORT.get(port)})
    out += [a for a in amp_stages(nl, subs) if not any(c["net"] == a["net"] for c in out)]
    return out


def pin_problem(pin: str, bv: BoardView) -> str | None:
    """Why a pin the user named can't carry a waveform, or None."""
    port = PORT_BY_ARDUINO.get(pin)
    num = bv.by_port(port) if port else None
    if num is None:
        return f"{pin} is not a pin of this MCU package."
    reasons = []
    if port in REJECT_PORT:
        reasons.append(REJECT_PORT[port])
    fn = bv.oc(num)
    if fn and OC_TIMER[fn] in REJECT_TIMER:
        reasons.append(f"{pin} ({port}/{fn}): {REJECT_TIMER[OC_TIMER[fn]]}")
    elif not fn and port not in REJECT_PORT:
        reasons.append(f"{pin} ({port}) has no timer output-compare function. PWM-capable pins on this MCU: "
                       f"{bv.pwm_capable()} (D5/D6 reserved by millis())")
    f = bv.net.get(num)
    if f is None or f.status != "known" or f.value == "NC":
        reasons.append(f"{pin} is not connected to the output stage on this board")
    return "; ".join(reasons) + "." if reasons else None


# A schematic name that can reach generated code (comments, the code-generation prompt) must be a plain label: no
# whitespace or newlines, quotes, backslashes or comment markers (SECURITY.md §4.6). KiCad's own unnamed nets
# ("Net-(R1-Pad2)") and hierarchical names ("/MCU/PWM_OUT") pass.
SAFE_NET = re.compile(r"^(?!.*(?://|/\*|\*/))[A-Za-z0-9_+\-.$~()/]{1,48}$")


def make_plan(spec: Spec, decision: dict, nl: Netlist, facts: DeviceFacts, subs: Subsystems, package: str,
              *, assume_external_rc: dict | None = None) -> Plan:
    rid = spec.run_id
    bv = BoardView(nl, facts, package)
    if decision.get("pin"):
        prob = pin_problem(decision["pin"], bv)
        if prob:
            return rejected(rid, prob, TIMER0_OPTIONS)
    if decision["state"] == "rejected":
        return rejected(rid, decision["reason"], TIMER0_OPTIONS)
    if assume_external_rc is not None and decision.get("assume_external_option"):
        decision = {**decision, "state": "ok"}
    if decision["state"] == "needs_clarification" or spec.clarification is not None and assume_external_rc is None:
        q = spec.clarification.question if spec.clarification else "clarification needed"
        return Plan(run_id=rid, status="needs_clarification", explanation=q, rejected=TIMER0_OPTIONS)
    net = spec.output_net.value
    bad = [n for n in (net,) if not SAFE_NET.match(n or "")]
    if bad:
        return rejected(rid, f"The output net's name {json.dumps(bad[0])[:60]} has characters that can't go into "
                             "firmware (only letters, digits and _+-.$~()/ are allowed). Rename the net on the schematic.",
                        TIMER0_OPTIONS)
    dac_c = next((d for d in dac_outputs(nl, facts, package) if d["node"] == net), None)
    if dac_c:                    # a resistor DAC: Timer1 + phase accumulator + PORT writes (cm/planner/dac_plan.py)
        wf = Waveform(shape=spec.shape.value, freq_hz=spec.freq_hz.value, duty_pct=None)
        r = dac_plan.build(rid, wf, dac_c, net, [f"pin:{bv.t}.{b['pin']}" for b in dac_c["bits"]])
        return rejected(rid, r, TIMER0_OPTIONS) if isinstance(r, str) else r
    amp = next((a for a in amp_stages(nl, subs) if a["net"] == net), None)
    if amp:                     # after an amplifier stage: drive and verify the filter node in front of it
        net = amp["verified_at"]
    rc_sub = next((s for s in subs.subsystems if s.kind == "rc_lowpass" and s.params["node"] == net), None)
    if rc_sub:
        num = rc_sub.params["drive_pin"].split(".")[-1]
        rc = PlanRc(source="schematic", r_ohm=rc_sub.params["r_ohm"], c_f=rc_sub.params["c_f"])
    else:
        num = bv.pin_on(net)
        rc = PlanRc(source="assumed_external", **assume_external_rc) if assume_external_rc else None
    if num is None:
        return rejected(rid, f"{net} is not driven by a pin of {bv.t}.", TIMER0_OPTIONS)
    out = bv.output(num, net)
    if not out.function:
        return rejected(rid, f"{net} is driven by {out.arduino} ({out.port}), which has no timer output-compare "
                             f"function. PWM-capable pins on this MCU: {bv.pwm_capable()} (D5/D6 reserved by millis()).",
                        TIMER0_OPTIONS, [f"pin:{bv.t}.{num}"])
    domain = "analog" if (rc_sub or rc) else spec.domain.value
    wf = Waveform(shape=spec.shape.value, freq_hz=spec.freq_hz.value,
                  duty_pct=spec.duty_pct.value if spec.duty_pct.status == "known" else None)
    ev = [f"pin:{bv.t}.{num}", f"periph:{out.function}"]
    p = plan_for_drive(rid, wf, domain, out, rc, ev, TIMER0_OPTIONS)
    if amp and p.status == "ok":
        p.evidence.append(f"stage:{amp['via']}")
        p.explanation = (p.explanation + f" {spec.output_net.value} is after {amp['via']}, an amplifier stage that isn't "
                         f"modelled: the waveform is verified at its input, {net}; gain and amplitude at "
                         f"{spec.output_net.value} are not claimed.").strip()
    return p
