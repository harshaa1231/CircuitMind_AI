"""Owner-approved paid test (25 Nov 2026, hard cap $2): the whole pipeline with every model step on Claude
(Haiku 5.5 first, Sonnet 5.5 only if Haiku errors), on the tough unseen cases. Real token usage is priced per call and
the run stops before COST_CAP. Prices from Anthropic's table (per 1M tokens): Haiku 5.5 $0.10 in / $0.50 out
(prompts ≤ 100K; $0.50 / $2.50 beyond), Sonnet 5.5 $2 / $10.

    .venv/bin/python eval/claude_test.py      → eval/results/claude_test.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))
for line in (ROOT / ".env").read_text().splitlines():           # keys into the environment, never printed
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        import os
        os.environ.setdefault(k.strip(), v.strip().strip('"'))

import pymupdf  # noqa: E402

from cm import llm  # noqa: E402
from cm.build.local import compile_source  # noqa: E402
from cm.codegen import generate as gen  # noqa: E402
from cm.contracts import Netlist  # noqa: E402
from cm.datasheet import extract, facts as facts_mod, locate as L  # noqa: E402
from cm.graph import subsystems as subs_mod  # noqa: E402
from cm.pipeline import package_of  # noqa: E402
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod  # noqa: E402
from cm.schematic import parse, router  # noqa: E402
from cm.sim import run as sim  # noqa: E402

COST_CAP = 1.80
CHAIN = [{"provider": "anthropic", "model_id": "claude-haiku-5-5"}, {"provider": "anthropic", "model_id": "claude-sonnet-5-5"}]
PRICE = {"claude-haiku-5-5": (0.10, 0.50, 0.50, 2.50), "claude-sonnet-5-5": (2.0, 10.0, 2.0, 10.0)}
spent = {"usd": 0.0, "calls": 0, "by_model": {}}
_real = llm.BACKENDS["anthropic"]


def metered(spec, system, parts, schema, max_tokens):
    if spent["usd"] >= COST_CAP:
        raise llm.ModelUnavailable(f"cost cap ${COST_CAP} reached")
    text, usage = _real(spec, system, parts, schema, max_tokens)
    i, o = usage.get("tokens_in", 0), usage.get("tokens_out", 0)
    pi, po, pi_long, po_long = PRICE[spec["model_id"]]
    long = i > 100_000
    usd = i / 1e6 * (pi_long if long else pi) + o / 1e6 * (po_long if long else po)
    spent["usd"] += usd
    spent["calls"] += 1
    m = spent["by_model"].setdefault(spec["model_id"], {"calls": 0, "in": 0, "out": 0, "usd": 0.0})
    m["calls"] += 1; m["in"] += i; m["out"] += o; m["usd"] += usd
    print(f"      {spec['model_id']}: {i} in / {o} out = ${usd:.4f} (total ${spent['usd']:.3f})", flush=True)
    return text, usage


llm.BACKENDS["anthropic"] = metered
llm._models_for = lambda key: CHAIN


def pages_of(path: Path) -> list[tuple[int, bytes]]:
    with pymupdf.open(path) as d:
        out = []
        for i in range(d.page_count):
            one = pymupdf.open(); one.insert_pdf(d, from_page=i, to_page=i); out.append((i + 1, one.tobytes()))
        return out


def subset(path: Path, pages: list[int]) -> bytes:
    with pymupdf.open(path) as d:
        out = pymupdf.open()
        for p in pages:
            out.insert_pdf(d, from_page=p - 1, to_page=p - 1)
        return out.tobytes()


def datasheet_facts(path: Path):
    full = path.read_bytes()
    with pymupdf.open(stream=full) as d:
        texts = [p.get_text() for p in d]
    groups = L.group_pages(L.locate(texts))
    orig = sorted({p for v in groups.values() for p in v})
    run = llm.RunAccount(max_calls=8)
    fields = extract.extract_groups(extract.subset_pdf(full, orig), orig, groups, mpn="ATmega328P", run=run, use_cache=False)
    df = facts_mod.assemble(fields, run_id="claude", sha256="c" * 64, pages=len(texts), first_page_text=texts[0],
                            mpn="ATmega328P", mode="datasheet_only", pages_from_client=True)
    return df


def run_case(cid, path, prompt, facts, target=None, gt=None):
    t0 = time.time()
    row = {"case": cid, "file": path.name, "prompt": prompt}
    run = llm.RunAccount(max_calls=20)
    data, mime = path.read_bytes(), "application/pdf" if path.suffix == ".pdf" else "image/png"
    if mime == "application/pdf" and pymupdf.open(path).page_count > 1:
        tri = router.triage(pages_of(path), run, use_cache=False)
        sel = router.select(tri, "ATmega328P", ["ATMEGA328P", "ATMEGA328PB"], target)
        row["router"] = {"state": sel["state"], "selected": sel["selected"], "message": sel["message"][:160]}
        if sel["state"] == "question" and target is None:
            row["outcome"] = "asked which chip"
            return row
        if sel["state"] != "ok":
            row["outcome"] = f"refused: {sel['message'][:120]}"
            return row
        data = subset(path, sel["selected"])
    nl, state, _ = parse.parse(data, mime, facts, run, use_cache=False)
    row["parse"] = {"state": state, "target": nl.target.refdes if nl.target else None, "models": dict(run.answered_by),
                    "errors": [e.code for e in nl.validation.errors], "disputes": len(nl.disputes)}
    if state in ("blocked", "rejected"):
        row["outcome"] = f"{state}: {[e.message[:100] for e in nl.validation.errors][:2]}"
        return row
    pkg = package_of(nl, facts)
    subs = subs_mod.find(nl, facts, pkg)
    cands = plan_mod.output_candidates(nl, facts, subs, pkg) if pkg else []
    raw, parsed_by = spec_mod.extract_or_rules(prompt, cands, run)
    spec, dec = spec_mod.build(prompt, raw, cands, run_id="c", parsed_by=parsed_by, board_nets={n.name for n in nl.nets})
    plan = plan_mod.make_plan(spec, dec, nl, facts, subs, pkg)
    g = gate_mod.gate(nl, facts, subs, spec, plan, pkg)
    row["plan"] = {"state": g.state, "reasons": g.reasons[:3],
                   "pin": plan.output.arduino if plan.output else None, "strategy": plan.strategy}
    if g.state != "ready_to_generate":
        row["outcome"] = g.state
        return row
    cg = gen.generate(plan, facts, run)
    b = compile_source(cg.sketch, "c")
    if not b.ok:
        row["outcome"] = f"compile failed ({b.stage})"
        return row
    report, _ = sim.simulate(b.hex, plan, spec, analog_claim=g.analog_claim)
    m = {x.name: x.measured for x in report.metrics}
    row["outcome"] = "Verified" if report.pass_ else f"Failed {report.failure_class}"
    row["metrics"] = {k: m.get(k) for k in ("frequency_hz", "duty_pct", "ncc", "register_bits_off")}
    row["generator"] = cg.generator
    if gt:                                                        # the same firmware against KiCad's netlist
        gnl = Netlist.model_validate_json((ROOT / gt).read_text())
        gp = package_of(gnl, facts); gs = subs_mod.find(gnl, facts, gp)
        gc = plan_mod.output_candidates(gnl, facts, gs, gp)
        gspec, gdec = spec_mod.build(prompt, spec_mod.extract_by_rules(prompt, gc), gc, run_id="g", parsed_by="rules",
                                     board_nets={n.name for n in gnl.nets})
        gplan = plan_mod.make_plan(gspec, gdec, gnl, facts, gs, gp)
        if gplan.status == "ok":
            gr, _ = sim.simulate(b.hex, gplan, gspec, analog_claim=True)
            row["vs_ground_truth"] = "Verified" if gr.pass_ else f"Failed {gr.failure_class}"
    row["seconds"] = round(time.time() - t0)
    return row


if __name__ == "__main__":
    D, B = ROOT / "eval/docs", ROOT / "data/boards"
    out = {"cap_usd": COST_CAP, "rows": []}
    print("datasheet_10p.pdf (unseen) → facts", flush=True)
    facts = datasheet_facts(D / "datasheet_10p.pdf")
    out["datasheet"] = {"registers": len(facts.registers), "rules": len(facts.rules)}
    print(f"   registers {len(facts.registers)}, rules {len(facts.rules)}", flush=True)
    cases = [
        ("kit_uno_unlabeled_clock", D / "arduino10.pdf", "1 kHz square wave, 50% duty, on D9", "9:U1", None),
        ("two_boards_one_pdf", D / "two_mcu.pdf", "1 kHz sine on WAVE_OUT", "2:U1", "data/boards/demo_b/gt_netlist.json"),
        ("noisy_rotated_photo", D / "a_noisy_rot.png", "1 kHz sine on WAVE_OUT", None, "data/boards/demo_a/gt_netlist.json"),
        ("nano_tqfp_new_design", B / "demo_nano/board.pdf", "500 Hz triangle on AUDIO_OUT", None, "data/boards/demo_nano/gt_netlist.json"),
        ("uno_r3_among_other_boards", D / "arduino5.pdf", "250 Hz square wave, 30% duty, on D3", None, "data/boards/real_uno_r3/gt_netlist.json"),
    ]
    for cid, path, prompt, target, gt in cases:
        if spent["usd"] >= COST_CAP:
            out["rows"].append({"case": cid, "outcome": "not run (cost cap)"}); continue
        print(f"{cid}: {prompt}", flush=True)
        try:
            row = run_case(cid, path, prompt, facts, target, gt)
        except Exception as e:                                    # noqa: BLE001 — recorded, the run continues
            row = {"case": cid, "outcome": f"error: {type(e).__name__}: {str(e)[:160]}"}
        print(f"   → {row.get('outcome')} {row.get('metrics', '')} {row.get('vs_ground_truth', '')}", flush=True)
        out["rows"].append(row)
    out["spent"] = spent
    (ROOT / "eval/results/claude_test.json").write_text(json.dumps(out, indent=1, default=str))
    print(f"TOTAL ${spent['usd']:.3f} over {spent['calls']} calls", flush=True)
