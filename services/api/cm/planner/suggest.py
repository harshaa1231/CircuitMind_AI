"""Suggestions for a refused or unclear request (PROMPTS.md SUG; SECURITY.md LLM01/LLM05).

The model proposes; the deterministic planner decides. One call (Groq first, then Flash-Lite: config `suggest`) gets
up to 3 rewritten requests from TEXT only: the person's request, the planner's reason, and the board's drivable
outputs with the timer limits (never file contents). Each proposal is then treated as untrusted input:
  1. length and character checks (it becomes a button label and a prompt, never markup or a template);
  2. re-planned with the RULES spec reader (no further model call), the same planner and readiness gate the run uses;
  3. kept only if it would reach `ready_to_generate`; the plan's own strategy, pin and frequency are attached.
So nothing a model invents (a pin, a limit, a register) can reach the screen unverified.
"""
from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, Field

from cm import llm, prompts
from cm.contracts import DeviceFacts, Netlist
from cm.graph import subsystems as subs_mod
from cm.planner.plan import cand_label
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod
from cm.planner.strategies import ANALOG_F_MAX, ANALOG_F_MIN, F_CPU, T1_PRESCALERS, T2_PRESCALERS, TOP_MIN

SAFE = re.compile(r"^[A-Za-z0-9 .,%/()+\-_]{3,80}$")


class Suggestion(BaseModel):
    prompt: str = Field(max_length=200)
    why: str = Field(max_length=300)


class SugOut(BaseModel):
    suggestions: list[Suggestion] = Field(default_factory=list, max_length=6)


def limits_text() -> list[str]:
    """The planner's own limits, from its constants (strategies.py), so the model is told nothing invented."""
    t1_min = F_CPU / (max(T1_PRESCALERS) * 65536)
    t2_min = F_CPU / (max(T2_PRESCALERS) * 256)
    f_max = F_CPU / (min(T1_PRESCALERS) * (TOP_MIN + 1))
    return [f"sine/triangle/sawtooth only on an RC-filtered output, {ANALOG_F_MIN:g}-{ANALOG_F_MAX:g} Hz",
            f"square on a Timer1 pin (D9, D10): {t1_min:.2f} Hz to {f_max / 1000:g} kHz, any duty 1-99 %",
            f"square on a Timer2 pin (D3, D11): {t2_min:.2f} Hz to {f_max / 1000:g} kHz",
            "D5/D6 (Timer0) are reserved by the Arduino core"]


def _short(reason: str) -> str:
    """A board question in a few words, for the line under a suggestion."""
    if reason.startswith("No crystal or resonator"):
        return "confirm the 16 MHz clock"
    m = re.match(r"(\S+) pin (\S+) is ambiguous", reason)
    if m:
        return f"pick the net of {m.group(1)} pin {m.group(2)}"
    return reason[:60]


def board_requests(cands: list[dict]) -> list[tuple[str, str]]:
    """Requests built from the board's own outputs (no model): a sine and a triangle on each filtered net, a square on
    each PWM pin. Every one still goes through the planner and gate before it is offered."""
    out = []
    for c in cands:
        pin = cand_label(c)
        if c["kind"] == "dac":
            out += [(f"1 kHz sine on {c['net']}", f"{c['net']} is a resistor DAC ({pin}): any shape, straight from the pins"),
                    (f"200 Hz triangle on {c['net']}", f"a triangle on the DAC output {c['net']}"),
                    (f"500 Hz sawtooth on {c['net']}", f"a sawtooth on the DAC output {c['net']}")]
        elif c["kind"] == "rc_filtered":
            out += [(f"1 kHz sine on {c['net']}", f"{c['net']} is filtered ({pin}), so it can carry a smooth sine"),
                    (f"200 Hz triangle on {c['net']}", f"another smooth shape on the filtered output {c['net']}")]
        else:
            out.append((f"1 kHz square wave, 50% duty, on {pin}", f"{pin} has a timer output, so it can make a square wave"))
    return out


def improve_tips(prompt: str, nl: Netlist, facts: DeviceFacts, package: Optional[str]) -> list[str]:
    """Plain-word advice on what the request is missing, for THIS board (no model call)."""
    subs = subs_mod.find(nl, facts, package)
    cands = plan_mod.output_candidates(nl, facts, subs, package)
    raw = spec_mod.extract_by_rules(prompt, cands)
    tips = []
    filtered = [c["net"] for c in cands if c["kind"] in ("rc_filtered", "dac")]
    pins = sorted({c.get("arduino") or c["drive_pin"] for c in cands if c["kind"] == "oc_pin"})   # real PWM pins only
    pwm = bool(pins)
    if raw.shape.status != "known":
        tips.append("Say the shape: " + ("sine, triangle or sawtooth on a smooth (filtered) output, or " if filtered else "")
                    + "square for a beep, blink, clock or PWM.")
    if raw.freq_hz.status != "known":
        tips.append("Give a frequency with units, e.g. 2 kHz (smooth shapes 1 Hz to 2 kHz; square waves 0.24 Hz to 160 kHz)."
                    if pwm else "Give a frequency with units, e.g. 1 kHz (1 Hz to 2 kHz on this board's outputs).")
    if raw.output_net.status != "known" and not spec_mod.mentioned_pin(prompt):
        tips.append("Name the output: " + ", ".join([f"{n} (smooth)" for n in filtered] + pins) + ".")
    if raw.shape.status == "known" and raw.shape.value != "square" and not filtered:
        tips.append("This board has no filter on its outputs: ask for a square wave, or add 'through an external RC filter'.")
    for ask in spec_mod.unsupported_asks(prompt):
        tips.append(f"Remove {ask}: this version makes one fixed waveform (shape, frequency, duty, output).")
    if not tips:
        tips.append("The request is complete; if it still stops, the reason above is about the board, not the wording.")
    return tips


def suggest(prompt: str, outcome: str, reasons: list[str], nl: Netlist, facts: DeviceFacts, package: Optional[str],
            run: llm.RunAccount, clock_confirmed: bool = False) -> tuple[list[dict], str | None]:
    subs = subs_mod.find(nl, facts, package)
    cands = plan_mod.output_candidates(nl, facts, subs, package)
    outputs = [{"net": c["net"], "pin": cand_label(c), "filtered": c["kind"] in ("rc_filtered", "dac")} for c in cands]
    proposals: list[tuple[str, str]] = []
    meta = None
    try:
        out, meta = llm.call("SUG", [prompts.sug_user(prompt, outcome, reasons, outputs, limits_text())], SugOut,
                             model_key="suggest", run=run, system=prompts.SUG_SYSTEM)
        proposals = [(s.prompt, s.why) for s in out.suggestions]
    except Exception:                      # noqa: BLE001 — no model (quota, key): the board's own requests still work
        pass
    proposals += board_requests(cands)      # always executable fallbacks, checked like the model's
    board_nets = {n.name for n in nl.nets}
    kept: list[dict] = []
    seen: set[str] = set()
    for prop, why in proposals:
        text = " ".join(prop.split())
        if not SAFE.match(text) or text.lower() in seen or text.lower() == prompt.strip().lower():
            continue
        seen.add(text.lower())
        raw = spec_mod.extract_by_rules(text, cands)                 # deterministic reading: no model call
        spec, dec = spec_mod.build(text, raw, cands, run_id=nl.run_id, parsed_by="rules", board_nets=board_nets)
        plan = plan_mod.make_plan(spec, dec, nl, facts, subs, package)
        g = gate_mod.gate(nl, facts, subs, spec, plan, package, clock_confirmed=clock_confirmed)
        if plan.status != "ok":
            continue
        # a complete, doable REQUEST is kept even while the BOARD still has a question open (an untraced clock, an
        # uncertain pin): that question is answered after the click, so the suggestion says what will be asked
        board_only = g.state == "needs_confirmation" and spec.clarification is None
        if g.state != "ready_to_generate" and not board_only:
            continue
        kept.append({"prompt": text, "why": " ".join(why.split())[:200],
                     "checked": {"strategy": plan.strategy, "pin": plan.output.arduino, "net": plan.output.net,
                                 "shape": plan.waveform.shape, "freq_hz": plan.waveform.freq_hz,
                                 "then": [_short(r) for r in g.reasons[:2]] if board_only else []}})
        if len(kept) == 3:
            break
    return kept, (meta or {}).get("model")
