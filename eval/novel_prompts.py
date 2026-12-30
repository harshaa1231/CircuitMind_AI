"""15 novel prompts per board (10 valid, 5 impossible), never seen during development: the "type any prompt live"
test. Each runs end to end (spec → plan → gate → LLM code → compile → simulate → verify) on a REAL VLM parse.
Flash-Lite only for spec/codegen. Reports state, expected outcome, verdict and latency per prompt, with n.
    python eval/novel_prompts.py demo_a runs/demo_a_flash36_v1_netlist.json
    python eval/novel_prompts.py real_uno_r3 runs/uno_flash_netlist.json
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))
from cm import env, pipeline  # noqa: E402

PROMPTS = {
    "demo_a": [
        ("2 kHz sine on WAVE_OUT", "ok"), ("250 Hz sawtooth on the filtered output", "ok"),
        ("800 Hz triangle wave on WAVE_OUT", "ok"), ("50 Hz sine on WAVE_OUT", "ok"),
        ("1.5 kHz square wave on WAVE_OUT", "ok"), ("square wave 25% duty at 2 kHz on D9", "ok"),
        ("PWM 10 kHz 75% duty on PWM_OUT", "ok"), ("100 Hz square on D9 with 10 percent duty", "ok"),
        ("give me a 440 Hz sine on the RC output", "ok"), ("5 Hz triangle on WAVE_OUT", "ok"),
        ("5 kHz sine on WAVE_OUT", "reject"), ("sine on D2", "reject"), ("PWM on D5", "reject"),
        ("1 kHz square on D11", "reject"), ("triangle on PWM_OUT at 1 kHz", "reject")],
    "real_uno_r3": [
        ("2 kHz square wave on D9", "ok"), ("500 Hz square, 30% duty, on D3", "ok"), ("1 Hz square on D10", "ok"),
        ("20 kHz PWM, 50% duty, on D9", "ok"), ("100 Hz square wave, 80% duty, on D10", "ok"),
        ("750 Hz sine on D9", "ok"), ("300 Hz triangle on D10", "ok"), ("1 kHz sawtooth on D9", "ok"),
        # 60 Hz on D3 was first listed as valid; the system rejected it, correctly: Timer2's floor is
        # 16 MHz / (1024 * 256) = 61.04 Hz. The expectation was wrong, not the system .
        ("60 Hz square on D3", "reject"), ("4 kHz square on D3", "ok"),
        ("1 kHz sine on D2", "reject"), ("PWM on D6", "reject"), ("5 kHz sine on D9", "reject"),
        ("square on D1", "reject"), ("1 kHz square on D11", "reject")],
}

if __name__ == "__main__":
    env.load()
    board, netlist = sys.argv[1], sys.argv[2]
    rows = []
    for prompt, want in PROMPTS[board]:
        t0 = time.monotonic()
        ctx = pipeline.run(board, prompt, netlist_path=netlist, assume_external_rc=(board == "real_uno_r3"))
        r = ctx.artifacts["run"]
        rep = ctx.artifacts.get("report")
        p = ctx.artifacts.get("plan")
        cg = ctx.artifacts.get("codegen")
        got = "ok" if r.state == "verified" else "reject" if r.state in ("rejected", "blocked") else r.state
        rows.append({"prompt": prompt, "expected": want, "state": r.state, "match": got == want,
                     "strategy": p.strategy if p and p.status == "ok" else None,
                     "reason": (p.reason or p.explanation)[:110] if p and p.status != "ok" else None,
                     "generator": cg.generator if cg else None, "attempt": cg.attempt if cg else None,
                     "verify": None if rep is None else ("PASS" if rep.pass_ else f"FAIL {rep.failure_class}"),
                     "spec_by": ctx.artifacts["spec"].parsed_by if "spec" in ctx.artifacts else None,
                     "calls": r.cost.model_calls, "seconds": round(time.monotonic() - t0, 1)})
        print(json.dumps(rows[-1]), flush=True)
    n = len(rows)
    out = ROOT / "eval/results" / f"novel_{board}.json"
    out.write_text(json.dumps({"board": board, "netlist": netlist, "n": n, "rows": rows}, indent=1))
    print(f"SUMMARY {board}: expected outcome {sum(r['match'] for r in rows)}/{n}; valid verified "
          f"{sum(r['state'] == 'verified' for r in rows if r['expected'] == 'ok')}/{sum(r['expected'] == 'ok' for r in rows)}; "
          f"impossible rejected {sum(r['state'] in ('rejected', 'blocked') for r in rows if r['expected'] == 'reject')}/"
          f"{sum(r['expected'] == 'reject' for r in rows)}; median latency {sorted(r['seconds'] for r in rows)[n // 2]} s")
