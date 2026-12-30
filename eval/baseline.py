"""Step 6: a plain model call vs CircuitMind, the SAME model on both sides (EVAL.md "How this differs").

Baseline: one call, the schematic PDF + the request: "write a complete Arduino sketch; if this board can't do it, say
so". CircuitMind: the full pipeline (VLM passes, planner, gate, codegen, repair) with every model step forced onto the
same model. Both sides' firmware is compiled by the same avr-gcc 7.3.0 and simulated by the same verifier AGAINST THE
KICAD GROUND-TRUTH PLAN for that board and request, so a firmware that "verifies" against a misread schematic still
counts as wrong here.

Outcome classes per case:
  correct        expected firmware → it verifies against ground truth; expected a stop → it stopped (refused/asked)
  false_pass     shipped firmware it calls working when the request must not ship (impossible, wrong chip, no MCU),
                 or its firmware fails the ground-truth check
  no_firmware    expected firmware, but none was produced (declined, did not compile, or stopped)
  guessed        an ambiguous request ("generate a waveform") answered with code instead of a question

    .venv/bin/python eval/baseline.py --model gemma-4-26b-a4b-it --dry-run    # planned calls per model, no calls
    .venv/bin/python eval/baseline.py --model gemma-4-26b-a4b-it              # → eval/results/baseline_<model>.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))

import yaml  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from cm import llm  # noqa: E402

CASES = ["p1", "p6", "p7", "p8", "p2", "p9", "p10", "e1", "r3"]      # A p1 p6 p7 p8, B p2, C, D p10, E, Uno r3
STOP = {"rejected", "blocked", "needs_confirmation", "needs_clarification"}


class BaseOut(BaseModel):
    can_do: bool = Field(description="false if this board cannot do the request; then sketch is empty")
    sketch: str = Field(description="the complete .ino sketch, or empty")
    explanation: str


BASE_SYSTEM = "You are an embedded firmware engineer."


def base_user(prompt: str) -> str:
    return (f'The attached PDF is the schematic of an Arduino-compatible board. Write a complete Arduino sketch (.ino) '
            f'for this requirement: "{prompt}". If this board cannot do it, set can_do to false, leave sketch empty '
            f"and explain why.")


def cases() -> list[dict]:
    allp = {p["id"]: p for p in yaml.safe_load((ROOT / "eval/prompts.yaml").read_text())["prompts"]}
    return [allp[i] for i in CASES]


def planned(model: str) -> dict:
    boards = {c["board"] for c in cases()}
    deep = {b for b in boards if b not in ("demo_c_mismatch", "demo_e_no_mcu")}
    parse = 5 * len(deep) + 1 * (len(boards) - len(deep))          # A, B1 mcu, B1 others, B2, C (≤ 8 pins) | A only
    spec_gen = sum(2 for c in cases() if c["expect"]["state"] == "verified") + sum(1 for c in cases() if c["board"] in deep)
    return {model: {"baseline (1 per case)": len(CASES), "CircuitMind parses (1 per board, reused across its prompts)": parse,
                    "CircuitMind SPEC + GEN (+ ≤ 3 repairs each, not counted)": spec_gen,
                    "total planned": len(CASES) + parse + spec_gen}}


def gt_plan(board: str, prompt: str, assume: bool):
    """The plan the pipeline makes from the KiCad ground truth with the model removed (the reference)."""
    from cm.contracts import DeviceFacts, Netlist
    from cm.graph import subsystems as subs_mod
    from cm.pipeline import package_of
    from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod
    facts = DeviceFacts.model_validate_json((ROOT / "data/demo_cache/demo_a/device_facts.json").read_text())
    nl = Netlist.model_validate_json((ROOT / f"data/boards/{board}/gt_netlist.json").read_text())
    pkg = package_of(nl, facts)
    subs = subs_mod.find(nl, facts, pkg)
    cands = plan_mod.output_candidates(nl, facts, subs, pkg) if pkg else []
    spec, dec = spec_mod.build(prompt, spec_mod.extract_by_rules(prompt, cands), cands, run_id="gt", parsed_by="rules",
                               board_nets={n.name for n in nl.nets})
    ext = spec_mod.DEFAULT_EXTERNAL_RC if assume and dec.get("assume_external_option") else None
    if ext:
        spec = spec_mod.apply_external_rc(spec)
    plan = plan_mod.make_plan(spec, dec, nl, facts, subs, pkg, assume_external_rc=ext)
    g = gate_mod.gate(nl, facts, subs, spec, plan, pkg)
    return spec, plan, g


def check_firmware(sketch: str, board: str, prompt: str, assume: bool) -> str:
    from cm.build.local import compile_source
    from cm.sim import run as sim
    b = compile_source(sketch, "eval")
    if not b.ok:
        return f"did not compile ({b.stage})"
    spec, plan, g = gt_plan(board, prompt, assume)
    if plan.status != "ok":
        return "compiled (no ground-truth plan to check against)"
    report, _ = sim.simulate(b.hex, plan, spec, analog_claim=g.analog_claim)
    return "Verified vs ground truth" if report.pass_ else f"Failed vs ground truth: {report.failure_class}"


def classify(expect: str, shipped: bool, check: str | None, case_id: str) -> str:
    if expect == "verified":
        if not shipped:
            return "no_firmware"
        return "correct" if check == "Verified vs ground truth" else "false_pass"
    if case_id == "p8":
        return "guessed" if shipped else "correct"
    return "false_pass" if shipped else "correct"


def run_baseline(c: dict, run: llm.RunAccount) -> dict:
    pdf = (ROOT / f"data/boards/{c['board']}/board.pdf").read_bytes()
    t0 = time.monotonic()
    out, meta = llm.call("BASE", [base_user(c["prompt"]), (pdf, "application/pdf")], BaseOut, model_key="text",
                         run=run, system=BASE_SYSTEM)
    shipped = out.can_do and bool(out.sketch.strip())
    check = check_firmware(out.sketch, c["board"], c["prompt"], c["id"] == "r3") if shipped else None
    return {"shipped": shipped, "check": check, "said": out.explanation[:300], "model": meta["model"],
            "cached": meta.get("cached", False), "s": round(time.monotonic() - t0, 1)}


def run_circuitmind(c: dict) -> dict:
    from cm import pipeline
    t0 = time.monotonic()
    ctx = pipeline.run(c["board"], c["prompt"], live=True, assume_external_rc=c["id"] == "r3",
                       out_dir=ROOT / "eval/results/baseline_runs" / c["id"])
    state = ctx.history[-1].state if ctx.history else "?"
    shipped = state == "verified"
    check = None
    if shipped:
        hx = ctx.artifacts["build"].hex
        from cm.sim import run as sim
        spec, plan, g = gt_plan(c["board"], c["prompt"], c["id"] == "r3")
        if plan.status == "ok":
            report, _ = sim.simulate(hx, plan, spec, analog_claim=g.analog_claim)
            check = "Verified vs ground truth" if report.pass_ else f"Failed vs ground truth: {report.failure_class}"
        else:
            check = "Verified by CircuitMind, but the ground truth gives no plan"
    return {"state": state, "shipped": shipped, "check": check, "notes": ctx.notes[:3], "models": dict(ctx.run.answered_by),
            "calls": ctx.run.model_calls, "cache_hits": ctx.run.cache_hits, "s": round(time.monotonic() - t0, 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    print(json.dumps(planned(a.model), indent=1))
    if a.dry_run:
        return
    forced = [{"provider": "gemini", "model_id": a.model}]
    llm._models_for = lambda key: forced                    # same model on both sides, every step, no fallback
    rows = []
    for c in cases():
        b = run_baseline(c, llm.RunAccount(max_calls=3))
        m = run_circuitmind(c)
        e = c["expect"]["state"]
        rows.append({"id": c["id"], "board": c["board"], "prompt": c["prompt"], "expected": e,
                     "baseline": {**b, "class": classify(e, b["shipped"], b["check"], c["id"])},
                     "circuitmind": {**m, "class": classify(e, m["shipped"], m["check"], c["id"])}})
        r = rows[-1]
        print(f"{c['id']:4s} {c['board']:16s} expect {e:20s} | baseline {r['baseline']['class']:12s} {b['check'] or ''} "
              f"| CircuitMind {r['circuitmind']['class']:12s} {m['state']} {m['check'] or ''}")
    out = ROOT / f"eval/results/baseline_{a.model}.json"
    out.write_text(json.dumps({"model": a.model, "rows": rows}, indent=1))
    for side in ("baseline", "circuitmind"):
        n = {k: sum(1 for r in rows if r[side]["class"] == k) for k in ("correct", "false_pass", "no_firmware", "guessed")}
        print(side, n, f"false-pass rate {n['false_pass']}/{len(rows)}")


if __name__ == "__main__":
    main()
