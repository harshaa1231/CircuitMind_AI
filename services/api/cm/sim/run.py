"""Local simulate + verify for the CLI (BACKEND_SPEC.md §9; SIMVERIFY_SPEC.md). The browser runs the same TS code.

Preferred: `node packages/simverify/dist/cli.js` (the TS port; one engine for CLI and browser).
Fallback (until simverify is built): reference/run_sim.mjs + reference/verify.py (the oracle) + cm.sim.gates.
Both return a CONTRACTS.md §10 report.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

from cm import config
from cm.contracts import Plan, Report, Spec
from cm.sim import gates

SIMVERIFY = config.ROOT / "packages/simverify/dist/cli.js"
REF_TARGET = {"OC1A": "d9", "OC2B": "d3"}


def sim_ms(plan: Plan) -> float:
    """SIMVERIFY_SPEC.md §2 duration."""
    f0 = plan.waveform.freq_hz
    if plan.strategy == "dds_pwm_rc":
        k = min(40, max(4, math.floor(0.4 * f0)))
        return min(5000.0, 10 + k * 1000 / f0 + 2)
    return min(5000.0, max(20.0, 2 + 20 * 1000 / f0))


def simulate(hex_text: str, plan: Plan, spec: Spec | None, *, analog_claim: bool = True) -> tuple[Report, dict]:
    with tempfile.TemporaryDirectory(prefix="cm-sim-") as d:
        hx, pj, sj, rj, tj = (Path(d) / n for n in ("fw.hex", "plan.json", "spec.json", "report.json", "trace.json"))
        hx.write_text(hex_text)
        pj.write_text(json.dumps(plan.dump()))
        if spec is not None:
            sj.write_text(json.dumps(spec.dump()))
        if SIMVERIFY.exists():
            args = ["node", str(SIMVERIFY), "--hex", str(hx), "--plan", str(pj), "--out", str(rj), "--trace", str(tj)]
            if spec is not None:
                args += ["--spec", str(sj)]
            subprocess.run(args, check=True, capture_output=True, text=True, timeout=120)
            return Report.model_validate_json(rj.read_text()), json.loads(tj.read_text())
        return _reference(hx, tj, plan, spec, analog_claim)


def _reference(hx: Path, tj: Path, plan: Plan, spec: Spec | None, analog_claim: bool) -> tuple[Report, dict]:
    tgt = REF_TARGET.get(plan.output.function)
    if tgt is None:
        raise RuntimeError(f"the reference runner only supports OC1A/OC2B; build packages/simverify for {plan.output.function}")
    subprocess.run(["node", str(config.ROOT / "reference/run_sim.mjs"), str(hx), str(tj), str(sim_ms(plan)), tgt],
                   check=True, capture_output=True, text=True, timeout=120)
    tr = json.loads(tj.read_text())
    f0, dds = plan.waveform.freq_hz, plan.strategy == "dds_pwm_rc"
    args = [sys.executable, "-I", str(config.ROOT / "reference/verify.py"), str(tj), "--f0", str(f0)]
    tol = spec.tolerances.model_dump() if spec else {}
    rc = plan.rc
    analog = dds and analog_claim and rc is not None and rc.r_ohm and rc.c_f
    if analog:
        args += ["--domain", "analog", "--shape", plan.waveform.shape, "--top", "255", "--r", str(rc.r_ohm), "--c", str(rc.c_f)]
    else:
        args += ["--domain", "digital", "--duty", str(plan.waveform.duty_pct or 50)]
    r = subprocess.run(args, capture_output=True, text=True)
    m = json.loads(r.stdout) if r.returncode == 0 else {"error": "TRACE_TOO_SHORT" if "TRACE_TOO_SHORT" in r.stderr + r.stdout else "ORACLE_FAILED"}
    limitations = ["Simulated, not measured on hardware.", "Edges lag ≤ 1 instruction in avr8js."]
    if analog:
        rows, fails = gates.analog(m, shape=plan.waveform.shape, f0=f0, n_edges=len(tr["edges"]), n_writes=len(tr["writes"]),
                                   isr_gate=plan.budget.isr_cycles_gate or 200, tol=tol)
        contract = {"node": plan.output.net, "domain": "analog",
                    "circuit_model": f"first-order RC, R={rc.r_ohm:g} Ω, C={rc.c_f:g} F ({rc.source})",
                    "window": f"skip 10 ms, {min(40, max(4, math.floor(0.4 * f0)))} periods",
                    "samples_from": "OCR write log + datasheet fast-PWM rule"}
        if rc.source == "assumed_external":
            limitations.append("Assumed external filter, not on the schematic.")
    else:
        top = plan.hwpwm.top if plan.hwpwm else 255
        n_rising = sum(1 for _, s in tr["edges"] if s == 1)
        # judge the firmware against what the PLAN can achieve (duty is quantized to TOP+1 steps), not the raw request
        duty = plan.hwpwm.duty_actual_pct if plan.hwpwm else (plan.waveform.duty_pct or 50)
        rows, fails = gates.digital(m, f0=f0, duty=duty, top=top, n_rising=n_rising,
                                    prescaler=plan.hwpwm.prescaler if plan.hwpwm else 1, tol=tol)
        contract = {"node": plan.output.drive_net, "domain": "digital", "circuit_model": "pin edges",
                    "window": "rising edges after 2 ms", "samples_from": "pin edges"}
        if dds:
            limitations.append("no analog claim: R/C unknown")
    report = Report(run_id=plan.run_id, **{"pass": not fails}, failure_class=fails[0] if fails else None,
                    signal_contract=contract, metrics=rows, limitations=limitations,
                    verifier="reference/verify.py (oracle)")
    return report, tr
