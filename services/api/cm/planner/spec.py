"""Requirement → spec.json (BACKEND_SPEC.md §5.1; PROMPTS.md SPEC). The model reads the request; code decides.

1. One Flash-Lite call extracts shape / freq / duty / output net from the prompt (never feasibility).
2. Deterministic rules then fix the domain and decide whether to ask:
   * output net unknown and > 1 candidate → needs_clarification listing the candidates
   * output net is an RC node → analog; a net directly on an OC pin with a square → digital
   * sine/triangle/sawtooth on a raw OC pin: board has an RC node → rejected (pick the filtered node);
     board has no RC node → needs_clarification: (a) square/PWM on the pin, (b) an ASSUMED external RC
     (default 1 kΩ + 100 nF), labelled as assumed everywhere.
A pin the user names ("D9", "A0") is read from the prompt text with a regex: it is the user's words, not
the schematic, and it lets the planner explain pins that aren't on the board at all.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel

from cm import llm, prompts
from cm.contracts import Clarification, F, Spec
from cm.planner.plan import cand_label

PIN_RX = re.compile(r"\b(D(?:1[0-3]|[0-9])|A[0-5])\b")
DEFAULT_EXTERNAL_RC = {"r_ohm": 1000.0, "c_f": 1e-7}


class FStr(BaseModel):
    value: Optional[str] = None
    status: Literal["known", "unknown"]


class FNum(BaseModel):
    value: Optional[float] = None
    status: Literal["known", "unknown"]


class SpecOut(BaseModel):
    shape: FStr
    freq_hz: FNum
    duty_pct: FNum
    output_net: FStr
    clarification: Optional[str] = None


def mentioned_pin(prompt: str) -> str | None:
    m = PIN_RX.search(prompt)
    return m.group(1) if m else None


_SHAPES = [("sawtooth", r"saw\s*tooth|sawtooth|\bsaw\b|\bramp\b"), ("triangle", r"triang"), ("sine", r"\bsine?\b|sinus"),
           ("square", r"\bsquare\b|\bpwm\b|\bclock\b")]
_FREQ = re.compile(r"(\d+(?:\.\d+)?)\s*(k|m)?\s*hz\b", re.I)
_DUTY = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)", re.I)
_FILTERED = re.compile(r"filtered|\brc\b|analog(ue)? out|low[- ]?pass", re.I)


def extract_by_rules(prompt: str, candidates: list[dict]) -> SpecOut:
    """Deterministic fallback when no model is available (quota, overload, no key). Labelled parsed_by = "rules"."""
    U = {"status": "unknown"}
    shape = next((name for name, rx in _SHAPES if re.search(rx, prompt, re.I)), None)
    f = _FREQ.search(prompt)
    freq = float(f.group(1)) * {"k": 1e3, "m": 1e6}.get((f.group(2) or "").lower(), 1.0) if f else None
    d = _DUTY.search(prompt)
    net = next((c["net"] for c in candidates if re.search(rf"(?<![A-Za-z0-9_]){re.escape(c['net'])}(?![A-Za-z0-9_])", prompt, re.I)), None)
    if net is None and _FILTERED.search(prompt):
        rc = [c["net"] for c in candidates if c["kind"] == "rc_filtered"]
        net = rc[0] if len(rc) == 1 else None
    return SpecOut.model_validate({
        "shape": {"value": shape, "status": "known"} if shape else U,
        "freq_hz": {"value": freq, "status": "known"} if freq else U,
        "duty_pct": {"value": float(d.group(1)), "status": "known"} if d else U,
        "output_net": {"value": net, "status": "known"} if net else U})


def extract_or_rules(prompt: str, candidates: list[dict], run: llm.RunAccount, *, allow_model: bool = True,
                     **kw) -> tuple[SpecOut, str]:
    """The model when available; the rule parser when it isn't. → (raw spec, "model" | "rules")."""
    from cm.errors import CacheMiss, ModelOutputInvalid, ModelUnavailable, QuotaExceeded
    try:
        if allow_model:
            return extract(prompt, candidates, run, **kw), "model"
        return extract(prompt, candidates, run, cache_only=True), "model"
    except (QuotaExceeded, ModelUnavailable, ModelOutputInvalid, CacheMiss):
        return extract_by_rules(prompt, candidates), "rules"


def extract(prompt: str, candidates: list[dict], run: llm.RunAccount, **kw) -> SpecOut:
    obj, _ = llm.call("SPEC", [prompts.spec_user(prompt, candidates)], SpecOut, model_key="text", run=run,
                      system=prompts.SPEC_SYSTEM, **kw)
    return obj


def _f(x, allowed=None) -> F:
    if x.status != "known" or x.value is None or (allowed and x.value not in allowed):
        return F.unknown()
    return F.known(x.value)


def named_unreachable_net(prompt: str, raw: SpecOut, candidates: list[dict], board_nets: set[str]) -> str | None:
    """A net the request names that exists on the board but no timer-output pin drives (directly or through an RC
    filter). Such a request is rejected; the planner never substitutes another output for the one asked for."""
    names = {c["net"] for c in candidates}
    v = raw.output_net.value if raw.output_net.status == "known" else None
    if v and v not in names and (not board_nets or v in board_nets):
        return v
    for n in sorted(board_nets - names, key=len, reverse=True):
        if n and re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", prompt):
            return n
    return None


# Parts of a request this version can't honour. Found in the person's own words (both readers, rules and model,
# only fill shape / frequency / duty / output), so they are never silently dropped: the run asks instead.
UNSUPPORTED = [
    ("an amplitude or voltage", re.compile(r"\b\d+(?:\.\d+)?\s*(?:m?v(?:pp|rms)?|volts?)\b|\bamplitude\b|\bpeak[- ]to[- ]peak\b"
                                         r"|\bvpp\b|\bvrms\b|\b(?:dc\s+)?offset\b", re.I)),
    ("switching between waveforms", re.compile(r"\bbutton\b|\bpress(?:ed|es|ing)?\b|\btoggl\w*|\balternat\w*|\bcycl\w* (?:through|between)"
                                              r"|\bthen\b[^.;]*\b(?:sine|square|triangle|sawtooth)\b|\bswitch\w* (?:between|to)\b", re.I)),
    ("a sweep, burst or modulation", re.compile(r"\bsweep\w*|\bchirp\w*|\bburst\w*|\bmodulat\w*|\bfade\w*|\bramp(?:s|ing)? up\b", re.I)),
    ("a duration or count", re.compile(r"\bfor \d+(?:\.\d+)?\s*(?:ms|s|sec\w*|min\w*)\b|\b\d+ (?:cycles|pulses|periods)\b", re.I)),
]


def unsupported_asks(prompt: str) -> list[str]:
    """→ ['an amplitude or voltage ("1 V peak-to-peak")', ...] for every part of the request this version can't do."""
    out = []
    for what, rx in UNSUPPORTED:
        m = rx.search(prompt)
        if m:
            out.append(f'{what} ("{m.group(0).strip()}")')
    return out


def build(prompt: str, raw: SpecOut, candidates: list[dict], *, run_id: str, parsed_by: str = "model",
          board_nets: set[str] | None = None) -> tuple[Spec, dict]:
    """→ (spec, decision). decision = {state, reason?, options?, pin?} for the planner and the gate.
    board_nets: every net name on the schematic, so a request naming an undriven net is rejected, not rerouted."""
    shape = _f(raw.shape, ("sine", "square", "triangle", "sawtooth"))
    freq = _f(raw.freq_hz)
    if freq.status == "known" and freq.value <= 0:
        freq = F.unknown()
    duty = _f(raw.duty_pct)
    names = {c["net"] for c in candidates}
    out = _f(raw.output_net) if raw.output_net.value in names else F.unknown()
    pin = mentioned_pin(prompt)
    by_pin = {c.get("arduino"): c for c in candidates if c.get("arduino")}
    if out.status != "known" and pin and pin in by_pin:
        out = F.known(by_pin[pin]["net"])
    # every frequency/duty the person wrote must be the one the reader parsed (a 2 kHz read of "1 kHz" would otherwise
    # verify perfectly against the wrong target): deterministic, from the request's own words
    said_f = {float(m.group(1)) * {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1.0) for m in _FREQ.finditer(prompt)}
    said_d = {float(m.group(1)) for m in _DUTY.finditer(prompt)}
    misread = None
    if said_f and freq.status == "known" and not any(abs(freq.value - x) <= 1e-3 * x for x in said_f):
        misread = f"the request says {', '.join(f'{x:g} Hz' for x in sorted(said_f))} but it was read as {freq.value:g} Hz"
    elif len(said_f) == 1 and freq.status != "known":
        freq = F.known(next(iter(said_f)))                     # the number is in the request: take it as written
    if not misread and said_d and duty.status == "known" and shape.status == "known" and shape.value == "square" \
            and not any(abs(duty.value - x) <= 1e-6 for x in said_d):
        misread = f"the request says {', '.join(f'{x:g}%' for x in sorted(said_d))} duty but it was read as {duty.value:g}%"
    if shape.status == "known" and shape.value == "square" and duty.status != "known":
        duty = F.known(50.0)                                   # a square wave is 50 % duty by definition
    if shape.status == "known" and shape.value != "square":
        duty = F.na()
    decision: dict = {"state": "ok", "pin": pin}
    unreachable = None if (out.status == "known" or pin) else named_unreachable_net(prompt, raw, candidates, board_nets or set())
    if unreachable:
        drivable = ", ".join(f"{c['net']} ({cand_label(c)})" for c in candidates) or "none found"
        decision = {"state": "rejected", "pin": pin,
                    "reason": f"{unreachable} is on the schematic, but no timer output-compare pin drives it (directly or "
                              f"through an RC filter), so firmware can't put a waveform there. Outputs this board can "
                              f"drive: {drivable}."}
        spec = Spec(run_id=run_id, raw_prompt=prompt, shape=shape, domain=F.unknown(), freq_hz=freq, duty_pct=duty,
                    output_net=F.unknown(), clarification=None, parsed_by=parsed_by)
        return spec, decision
    missing = [n for n, f in (("shape", shape), ("frequency", freq)) if f.status != "known"]
    clar = None
    if missing:
        clar = Clarification(question=f"Please give the waveform {' and '.join(missing)} (e.g. \"1 kHz sine on WAVE_OUT\").",
                             options=[])
        decision = {"state": "needs_clarification", "pin": pin}
    elif out.status != "known" and not pin:
        if len(candidates) == 1:
            out = F.known(candidates[0]["net"])
        else:
            clar = Clarification(question="Which output should carry the waveform?",
                                 options=[f"{c['net']} ({cand_label(c)})" for c in candidates])
            decision = {"state": "needs_clarification", "pin": pin}
    domain = F.unknown()
    if out.status == "known" and shape.status == "known":
        cand = next(c for c in candidates if c["net"] == out.value)
        rc_nodes = [c for c in candidates if c["kind"] == "rc_filtered"]
        if cand["kind"] in ("rc_filtered", "dac"):
            domain = F.known("analog")
        elif shape.value == "square":
            domain = F.known("digital")
        elif rc_nodes:
            decision = {"state": "rejected", "pin": pin,
                        "reason": f"A digital pin can only output PWM. Choose {rc_nodes[0]['net']} (the RC-filtered node) "
                                  f"or add a filter. Filtered outputs: {', '.join(c['net'] for c in rc_nodes)}."}
        else:
            clar = Clarification(question=f"{out.value} is a raw digital pin with no filter on the schematic. Choose:",
                                 options=[f"a) a square/PWM wave on {cand.get('arduino') or out.value}",
                                          "b) firmware for an EXTERNAL first-order RC you will add "
                                          "(assumed 1 kOhm + 100 nF; every analog number is labelled 'assumed filter')"])
            decision = {"state": "needs_clarification", "pin": pin, "assume_external_option": True}
    if misread and decision["state"] in ("ok", "needs_clarification"):
        clar = Clarification(question=f"Check the request: {misread}. Please restate it.", options=[])
        decision = {"state": "needs_clarification", "pin": pin, "misread": misread}
    asks = unsupported_asks(prompt)
    if asks and decision["state"] in ("ok", "needs_clarification") and not missing and not misread:
        clar = Clarification(question=("This version makes one fixed waveform per firmware: shape, frequency, duty and "
                                       "output only (the amplitude is set by the 5 V supply and the filter, and stated "
                                       f"after verification). The request also asks for {'; '.join(asks)}, which it "
                                       "can't do. Remove that part to run it."), options=[])
        decision = {"state": "needs_clarification", "pin": pin, "unsupported": asks}
    spec = Spec(run_id=run_id, raw_prompt=prompt, shape=shape, domain=domain, freq_hz=freq, duty_pct=duty,
                output_net=out, clarification=clar, parsed_by=parsed_by)
    return spec, decision


def apply_external_rc(spec: Spec) -> Spec:
    """User picked option (b): analog on the raw pin through an assumed external RC."""
    return spec.model_copy(update={"domain": F.known("analog"), "clarification": None})
