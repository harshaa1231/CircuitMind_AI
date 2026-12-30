"""Firmware generation (BACKEND_SPEC.md §6.2, §7b; PROMPTS.md GEN/REP).

The LLM writes the sketch from the plan + cited facts + the rendered template as reference. Every sketch,
whoever wrote it, goes through lint (incl. SOURCE_POLICY) and is signed ONLY if every rule passes.
`template_fallback` is the deterministic render, labelled as such everywhere.
"""
from __future__ import annotations

import base64
import os
import secrets

from pydantic import BaseModel

from cm import llm, prompts
from cm.codegen import lint as lint_mod, templates
from cm.contracts import Codegen, DeviceFacts, Explanation, Plan, Signature
from cm.planner.gate import used_registers, used_rules
from cm.security import sign as sign_mod


class GenOut(BaseModel):
    sketch: str
    explanations: list[Explanation] = []


_EPHEMERAL: bytes | None = None


def signing_key() -> bytes:
    """BUILD_SIG_KEY from the environment; for local CLI runs without one, a per-process random key
    (the local compile verifies with the same key, so the flow is identical and nothing is persisted)."""
    global _EPHEMERAL
    raw = os.environ.get("BUILD_SIG_KEY")
    if raw:
        return base64.b64decode(raw)
    if os.environ.get("CM_STRICT_SIG") == "1":          # the API: the build service must be able to verify
        raise sign_mod.SignatureError("BUILD_SIG_KEY is not configured on this server")
    if _EPHEMERAL is None:
        _EPHEMERAL = secrets.token_bytes(32)
    return _EPHEMERAL


def facts_context(plan: Plan, facts: DeviceFacts) -> list[dict]:
    regs = {r.name: r for r in facts.registers}
    out = [{"id": f"reg:{n}", "address": regs[n].address, "bits": [b.model_dump() for b in regs[n].bits],
            "page": regs[n].cite.page} for n in used_registers(plan) if n in regs]
    rules = {r.id: r for r in facts.rules}
    out += [{"id": f"rule:{i}", "text": rules[i].text, "page": rules[i].cite.page} for i in used_rules(plan) if i in rules]
    return out


def finalize(plan: Plan, sketch: str, *, generator: str, model: str | None, attempt: int,
             explanations: list[Explanation] | None = None) -> Codegen:
    if plan.strategy == "i2c_peripheral":
        from cm.peripheral import firmware
        res = firmware.lint(sketch, plan)
    elif plan.strategy == "r2r_dds":
        from cm.codegen import r2r
        res = r2r.lint(sketch, plan)
    else:
        res = lint_mod.lint(sketch, plan)
    sig = None
    if lint_mod.passed(res):
        sig = Signature(**sign_mod.sign(sketch, plan.dump(), key=signing_key()))
    return Codegen(run_id=plan.run_id, generator=generator, model=model, attempt=attempt, sketch=sketch,
                   lint=res, explanations=explanations or [], signature=sig)


def template_fallback(plan: Plan, attempt: int) -> Codegen:
    if plan.strategy in ("i2c_peripheral", "r2r_dds"):
        return fixed_template(plan, attempt)
    return finalize(plan, templates.render(plan), generator="template_fallback", model=None, attempt=attempt,
                    explanations=[Explanation(lines=[1, 3], text="Deterministic template rendered from plan.json "
                                              "(template fallback, not model-written).", cites=[])])


def fixed_template(plan: Plan, attempt: int = 1) -> Codegen:
    """Strategies whose sketch is rendered from the plan's integers only (never model-written)."""
    return r2r_template(plan, attempt) if plan.strategy == "r2r_dds" else i2c_template(plan, attempt)


def r2r_template(plan: Plan, attempt: int = 1) -> Codegen:
    from cm.codegen import r2r
    d = plan.dac
    return finalize(plan, r2r.render(plan), generator="template_fallback", model=None, attempt=attempt, explanations=[
        Explanation(lines=[1, 3], text=f"Rendered from plan.json (not model-written): {plan.explanation}", cites=[]),
        Explanation(lines=[10, 10], text=f"The 256 PORT bytes: for each sample the resistor-network code whose voltage "
                    f"is closest to the {plan.waveform.shape}'s target, chosen from the weights solved from the drawn "
                    f"resistors (offset {d.offset:g} of VCC).", cites=[])])


def i2c_template(plan: Plan, attempt: int = 1) -> Codegen:
    """i2c_peripheral: a bare-metal TWI master rendered from the plan (cm/peripheral/firmware.py). Labelled as a
    template: a model never writes the bytes a chip is programmed with."""
    from cm.peripheral import firmware
    p = plan.peripheral
    sketch = firmware.render(plan)
    lines = sketch.split("\n")
    first = next(i for i, l in enumerate(lines, 1) if l.strip().startswith("if (!reg_") or l.strip().startswith("reg_read"))
    return finalize(plan, sketch, generator="template_fallback", model=None, attempt=attempt, explanations=[
        Explanation(lines=[1, 3], text=f"Rendered from plan.json (not model-written): the ATmega328P programs {p.device} "
                    f"({p.refdes}) at I2C address 0x{p.i2c_address:02X}; {p.address_why}.", cites=[]),
        Explanation(lines=[first, first + len(p.steps) - 1],
                    text=f"The datasheet's set-up sequence, one register access per line, with PERIOD = {p.period} and "
                         f"COMPARE = {p.compare} from {p.equation}.", cites=[])])


def _plan_for_prompt(plan: Plan) -> dict:
    """The plan as the model sees it: without run_id, so identical plans share one cache entry (demo cache)."""
    d = plan.dump()
    d.pop("run_id", None)
    return d


def generate(plan: Plan, facts: DeviceFacts, run: llm.RunAccount, **kw) -> Codegen:
    ref = templates.render(plan)
    obj, meta = llm.call("GEN", [prompts.gen_user(_plan_for_prompt(plan), facts_context(plan, facts), ref)], GenOut,
                         model_key="text", run=run, system=prompts.GEN_SYSTEM, **kw)
    return finalize(plan, obj.sketch, generator="llm", model=meta["model"], attempt=1, explanations=obj.explanations)


def repair(plan: Plan, prev: Codegen, diagnostics: list[dict], run: llm.RunAccount, **kw) -> Codegen:
    if plan.strategy in ("i2c_peripheral", "r2r_dds"):   # nothing model-written to repair: the same sketch
        return fixed_template(plan, prev.attempt + 1)
    obj, meta = llm.call("REP", [prompts.rep_user(_plan_for_prompt(plan), diagnostics, prev.sketch)], GenOut, model_key="text",
                         run=run, system=prompts.GEN_SYSTEM, **kw)
    return finalize(plan, obj.sketch, generator="llm", model=meta["model"], attempt=prev.attempt + 1,
                    explanations=obj.explanations)
