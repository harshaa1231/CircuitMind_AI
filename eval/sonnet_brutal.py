"""Owner-approved paid check (25 Nov 2026, cap $0.80): Claude Sonnet 5.5 for EVERY step, one 5-page unseen document read
once (arduino5.pdf + datasheet_10p.pdf), then messy real-world requests against that reading.

    .venv/bin/python eval/sonnet_brutal.py     → eval/results/sonnet_brutal.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_test as T  # noqa: E402  (loads .env, meters and caps every Claude call)

T.COST_CAP = 0.80
T.CHAIN[:] = [{"provider": "anthropic", "model_id": "claude-sonnet-5-5"}]

from cm import llm  # noqa: E402
from cm.build.local import compile_source  # noqa: E402
from cm.codegen import generate as gen  # noqa: E402
from cm.graph import subsystems as subs_mod  # noqa: E402
from cm.pipeline import package_of  # noqa: E402
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod  # noqa: E402
from cm.schematic import parse, router  # noqa: E402
from cm.sim import run as sim  # noqa: E402

PROMPTS = [
    "make the board beep",
    "can you get me a 50% duty 25khz signal on pin 3 for a fan",
    "output a smooth sine around 300hz on whatever pin works",
    "blink 13",
    "i need like a 1 kilohertz square wave, quarter duty, on the pin the servo would use (9)",
]

if __name__ == "__main__":
    D = T.ROOT / "eval/docs"
    out = {"model": "claude-sonnet-5-5 only", "rows": []}
    print("datasheet_10p.pdf → facts", flush=True)
    facts = T.datasheet_facts(D / "datasheet_10p.pdf")
    print(f"   registers {len(facts.registers)}, rules {len(facts.rules)}", flush=True)
    path = D / "arduino5.pdf"
    run = llm.RunAccount(max_calls=20)
    print("arduino5.pdf: sorting 5 pages", flush=True)
    tri = router.triage(T.pages_of(path), run, use_cache=False)
    sel = router.select(tri, "ATmega328P", ["ATMEGA328P", "ATMEGA328PB"])
    out["router"] = {"state": sel["state"], "selected": sel["selected"], "pages": [(r["page"], r["read"], r["why"]) for r in sel["pages"]]}
    print(f"   {sel['state']}: reading pages {sel['selected']}", flush=True)
    for r in sel["pages"]:
        print(f"   p{r['page']} {r['kind']:9s} {'READ' if r['read'] else 'skip'}: {r['why']}", flush=True)
    nl, state, _ = parse.parse(T.subset(path, sel["selected"]), "application/pdf", facts, run, use_cache=False)
    tgt = nl.target.refdes if nl.target else None
    weak = sum(p.net.status in ("ambiguous", "unknown") for c in nl.components if c.refdes == tgt for p in c.pins)
    out["parse"] = {"state": state, "target": tgt, "uncertain_target_pins": weak}
    print(f"   parse {state}, target {tgt}, uncertain target pins {weak}", flush=True)
    pkg = package_of(nl, facts)
    subs = subs_mod.find(nl, facts, pkg)
    cands = plan_mod.output_candidates(nl, facts, subs, pkg) if pkg else []
    for prompt in PROMPTS:
        if T.spent["usd"] >= T.COST_CAP:
            out["rows"].append({"prompt": prompt, "outcome": "not run (cost cap)"}); continue
        print(f"\n> {prompt}", flush=True)
        r2 = llm.RunAccount(max_calls=8)
        raw, by = spec_mod.extract_or_rules(prompt, cands, r2)
        spec, dec = spec_mod.build(prompt, raw, cands, run_id="b", parsed_by=by, board_nets={n.name for n in nl.nets})
        plan = plan_mod.make_plan(spec, dec, nl, facts, subs, pkg)
        g = gate_mod.gate(nl, facts, subs, spec, plan, pkg)
        row = {"prompt": prompt, "state": g.state, "reasons": g.reasons[:3]}
        if g.state == "ready_to_generate":
            cg = gen.generate(plan, facts, r2)
            b = compile_source(cg.sketch, "b")
            if b.ok:
                rep, _ = sim.simulate(b.hex, plan, spec, analog_claim=g.analog_claim)
                m = {x.name: x.measured for x in rep.metrics}
                row.update(outcome="Verified" if rep.pass_ else f"Failed {rep.failure_class}", pin=plan.output.arduino,
                           freq=m.get("frequency_hz"), duty=m.get("duty_pct"))
            else:
                row["outcome"] = f"compile failed ({b.stage})"
        else:
            row["outcome"] = g.state
        print(f"   → {row['outcome']} {row.get('pin', '')} {row.get('freq', '') or ''} {row.get('duty', '') or ''}", flush=True)
        for reason in row["reasons"]:
            print(f"     · {reason[:150]}", flush=True)
        out["rows"].append(row)
    out["spent"] = T.spent
    (T.ROOT / "eval/results/sonnet_brutal.json").write_text(json.dumps(out, indent=1, default=str))
    print(f"\nTOTAL ${T.spent['usd']:.3f} over {T.spent['calls']} calls (all claude-sonnet-5-5)", flush=True)
