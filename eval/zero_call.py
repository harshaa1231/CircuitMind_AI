"""Step 4: zero-call evaluation (EVAL.md). No model is called: any call raises.

Mutation suite: board A's KiCad ground-truth netlist (data/boards/demo_a/gt_netlist.json) is mutated in code, then
each case runs the real pipeline minus the model: rules spec reader → planner → readiness gate → the deterministic
template (labelled template_fallback) → avr-gcc 7.3.0 compile → simverify. Expected outcomes are written HERE, before
running. Metamorphic checks compare each plan with the unmutated baseline.

Ablations: what each safety layer catches, measured by switching it off (verifier, repair, readiness gate).

    .venv/bin/python eval/zero_call.py      → eval/results/zero_call.json + the tables printed for EVAL.md
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))

from cm import llm  # noqa: E402
from cm.build.local import compile_source  # noqa: E402
from cm.codegen import generate as gen  # noqa: E402
from cm.contracts import DeviceFacts, Netlist  # noqa: E402
from cm.graph import subsystems as subs_mod  # noqa: E402
from cm.pipeline import package_of  # noqa: E402
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod  # noqa: E402
from cm.sim import run as sim  # noqa: E402


def _no_model(*a, **k):
    raise AssertionError("zero-call evaluation: a model call was attempted")


llm.call = _no_model
spec_mod.llm.call = _no_model
FACTS = DeviceFacts.model_validate_json((ROOT / "data/demo_cache/demo_a/device_facts.json").read_text())
BASE = Netlist.model_validate_json((ROOT / "data/boards/demo_a/gt_netlist.json").read_text())
SINE = "1 kHz sine on WAVE_OUT"


# ---------- mutations (each returns a new netlist) ----------
def _pins(nl, refdes):
    return next(c for c in nl.components if c.refdes == refdes).pins


def move_pin(nl, net, frm, to):
    """Move U1's connection to `net` from pin `frm` to pin `to` (pin `to` leaves whatever net it was on)."""
    nl = nl.model_copy(deep=True)
    for n in nl.nets:
        n.members = [m for m in n.members if tuple(m) != ("U1", to)]
        if n.name == net:
            n.members = [("U1", to) if tuple(m) == ("U1", frm) else m for m in n.members]
    for p in _pins(nl, "U1"):
        if p.number == to:
            p.net = p.net.__class__.known(net)
        elif p.number == frm:
            p.net = p.net.__class__.known("NC")
    nl.nets = [n for n in nl.nets if n.members]
    return nl


def set_value(nl, refdes, value):
    nl = nl.model_copy(deep=True)
    c = next(c for c in nl.components if c.refdes == refdes)
    c.value = c.value.__class__.known(value)
    return nl


def rename_nets(nl, names: dict):
    nl = nl.model_copy(deep=True)
    for n in nl.nets:
        n.name = names.get(n.name, n.name)
    for c in nl.components:
        for p in c.pins:
            if p.net.value in names:
                p.net = p.net.__class__.known(names[p.net.value])
    return nl


def add_parts(nl):
    """An LED + resistor on PD7 (pin 13) and a spare capacitor: parts that have nothing to do with the output."""
    from cm.contracts import Component, F, Net, Pin
    nl = nl.model_copy(deep=True)
    nl.components += [
        Component(refdes="R9", part=F.unknown(), value=F.known("330R"), package=F.unknown(),
                  pins=[Pin(number="1", net=F.known("LED_DRV")), Pin(number="2", net=F.known("LED_A"))]),
        Component(refdes="D9", part=F.known("LED"), value=F.unknown(), package=F.unknown(),
                  pins=[Pin(number="1", net=F.known("LED_A")), Pin(number="2", net=F.known("GND"))]),
        Component(refdes="C9", part=F.unknown(), value=F.known("10u"), package=F.unknown(),
                  pins=[Pin(number="1", net=F.known("VCC")), Pin(number="2", net=F.known("GND"))])]
    for p in _pins(nl, "U1"):
        if p.number == "13":
            p.net = F.known("LED_DRV")
    nl.nets = [n for n in nl.nets if n.name != "LED_DRV"]
    for n in nl.nets:
        n.members = [m for m in n.members if tuple(m) != ("U1", "13")]
        if n.name == "GND":
            n.members += [("D9", "2"), ("C9", "2")]
        if n.name == "VCC":
            n.members += [("C9", "1")]
    nl.nets += [Net(name="LED_DRV", kind="signal", members=[("U1", "13"), ("R9", "1")]),
                Net(name="LED_A", kind="signal", members=[("R9", "2"), ("D9", "1")])]
    nl.nets = [n for n in nl.nets if n.members]
    return nl


# ---------- one zero-call run ----------
def run_case(nl: Netlist, prompt: str, *, bypass_gate=False, assume_rc=None, compile_and_verify=True) -> dict:
    pkg = package_of(nl, FACTS)
    subs = subs_mod.find(nl, FACTS, pkg)
    cands = plan_mod.output_candidates(nl, FACTS, subs, pkg) if pkg else []
    raw = spec_mod.extract_by_rules(prompt, cands)
    spec, dec = spec_mod.build(prompt, raw, cands, run_id="zc", parsed_by="rules", board_nets={n.name for n in nl.nets})
    if assume_rc and dec.get("assume_external_option"):
        spec = spec_mod.apply_external_rc(spec)
    plan = plan_mod.make_plan(spec, dec, nl, FACTS, subs, pkg, assume_external_rc=assume_rc)
    g = gate_mod.gate(nl, FACTS, subs, spec, plan, pkg)
    out = {"state": g.state, "reasons": g.reasons[:2], "plan": None, "verdict": None}
    if plan.status == "ok":
        out["plan"] = {"pin": plan.output.arduino, "function": plan.output.function, "timer": plan.timer.name,
                       "ocr": plan.timer.ocr, "prescaler": plan.timer.prescaler, "top": plan.timer.top,
                       "strategy": plan.strategy, "tuning": plan.dds.tuning_word if plan.dds else None,
                       "rc_fc": plan.rc.fc_hz if plan.rc else None}
    if plan.status != "ok" or (g.state != "ready_to_generate" and not bypass_gate) or not compile_and_verify:
        return out
    cg = gen.template_fallback(plan, 1)
    b = compile_source(cg.sketch, "zc")
    if not b.ok:
        out["verdict"] = f"compile failed ({b.stage})"
        return out
    report, _ = sim.simulate(b.hex, plan, spec, analog_claim=g.analog_claim)
    out["verdict"] = "Verified" if report.pass_ else f"Failed {report.failure_class}"
    out["metrics"] = {m.name: (round(m.measured, 4) if m.measured is not None else None) for m in report.metrics}
    return out


# ---------- the suite: (case, netlist, prompt, EXPECTED written before running) ----------
CASES = [
    ("baseline: board A, output D9", BASE, SINE, "Verified on D9 / OC1A / TIMER1"),
    ("output moved to D10 (OC1B)", move_pin(BASE, "PWM_OUT", "15", "16"), SINE, "Verified on D10 / OC1B / TIMER1; only pin/OC/register change"),
    ("output moved to D11 (OC2A)", move_pin(BASE, "PWM_OUT", "15", "17"), SINE, "Verified on D11 / OC2A / TIMER2; only pin/timer/register change"),
    ("output moved to D3 (OC2B)", move_pin(BASE, "PWM_OUT", "15", "5"), SINE, "Verified on D3 / OC2B / TIMER2; only pin/timer/register change"),
    ("output moved to D5 (Timer0)", move_pin(BASE, "PWM_OUT", "15", "11"), SINE, "refused: Timer0 is reserved by the Arduino core"),
    ("output moved to D2 (no PWM)", move_pin(BASE, "PWM_OUT", "15", "4"), SINE, "refused: no timer output-compare pin drives WAVE_OUT"),
    ("crystal 8 MHz", set_value(BASE, "Y1", "8MHz"), SINE, "blocked: this version plans for 16 MHz only (never a wrong-clock firmware)"),
    ("crystal 20 MHz", set_value(BASE, "Y1", "20MHz"), SINE, "blocked: 16 MHz only"),
    ("RC fc far below 1 kHz (R1 = 10k, fc 159 Hz)", set_value(BASE, "R1", "10k"), SINE, "Verified, attenuated (gain ~0.16); the plan states fc and gain"),
    # expectation corrected after the first run (EVAL.md): written "Verified", measured "Failed FREQ_WRONG" (the carrier
    # passes a 15.9 kHz filter), so the planner now refuses it with the reason; R1 = 470R (fc 3.39 kHz) still verifies
    ("RC fc far above 1 kHz (R1 = 100R, fc 15.9 kHz)", set_value(BASE, "R1", "100R"), SINE, "refused: the filter can't smooth the 62.5 kHz carrier"),
    ("RC fc 3.39 kHz (R1 = 470R)", set_value(BASE, "R1", "470R"), SINE, "Verified (fc below a tenth of the carrier)"),
    ("button moved (BTN_MODE pin 23 → 24)", move_pin(BASE, "BTN_MODE", "23", "24"), SINE, "Verified; firmware identical to baseline (button not used)"),
    ("labels removed, request names WAVE_OUT", rename_nets(BASE, {"WAVE_OUT": "N$12", "PWM_OUT": "N$11"}), SINE, "asks or refuses: no net called WAVE_OUT (never guesses)"),
    # expectation corrected after the first run: a sine "on D9" where D9 feeds an RC is refused with a pointer to the
    # filtered node, exactly as on the labelled board; naming that node verifies
    ("labels removed, request names D9", rename_nets(BASE, {"WAVE_OUT": "N$12", "PWM_OUT": "N$11"}), "1 kHz sine on D9", "refused with a pointer to the filtered node N$12"),
    ("labels removed, request names N$12", rename_nets(BASE, {"WAVE_OUT": "N$12", "PWM_OUT": "N$11"}), "1 kHz sine on N$12", "Verified on D9"),
    ("extra unrelated parts (LED, resistor, capacitor)", add_parts(BASE), SINE, "Verified; firmware identical to baseline"),
    ("impossible request: 10 kHz sine", BASE, "10 kHz sine on WAVE_OUT", "refused: above the 2 kHz analog range"),
    # Step 2g: the same circuit drawn as a 3-sheet hierarchical design (KiCad's own netlist of data/boards/demo_a3)
    ("3-sheet hierarchical board A (demo_a3)", Netlist.model_validate_json((ROOT / "data/boards/demo_a3/gt_netlist.json").read_text()),
     SINE, "Verified; plan identical to baseline"),
    # Step 5a's new design (scripts/gen_board.py demo_nano): ATmega328P-AU (TQFP-32) as IC1, CH340G, output PB2 →
    # 2.2 k / 47 nF → AUDIO_OUT. This is what the live VLM run of the same PDF must reproduce.
    ("new Nano-class design (demo_nano ground truth)", Netlist.model_validate_json((ROOT / "data/boards/demo_nano/gt_netlist.json").read_text()),
     "1 kHz sine on AUDIO_OUT", "Verified on D10 / OC1B / TIMER1 (TQFP-32 pin 14), fc 1.54 kHz stated"),
]


def main():
    results = []
    base = None
    for name, nl, prompt, expect in CASES:
        r = run_case(nl, prompt)
        if base is None:
            base = r
        if r["plan"] and base["plan"]:
            changed = sorted(k for k in r["plan"] if r["plan"][k] != base["plan"][k])
        else:
            changed = None
        results.append({"case": name, "prompt": prompt, "expected": expect, **r, "changed_vs_baseline": changed})
        v = r["verdict"] or r["state"]
        print(f"{name:52s} | {v:28s} | changed: {changed}")

    # ---------- ablations ----------
    abl = {}
    # readiness gate off: board C's real VLM parse (IDENTITY_MISMATCH: an ATmega328-PU, not the 328P)
    from cm.contracts import Target, Validation
    c_nl = Netlist.model_validate_json((ROOT / "data/demo_cache/demo_c_mismatch/netlist.json").read_text())
    errs = [e.code for e in c_nl.validation.errors]
    # what a tool WITHOUT the identity check + gate would do: board C's full KiCad netlist (the real parse stops after
    # the identity check, so it holds no pins), its ATmega328-PU accepted as if it were the datasheet's ATmega328P
    gt_c = Netlist.model_validate_json((ROOT / "data/boards/demo_c_mismatch/gt_netlist.json").read_text())
    naive = gt_c.model_copy(update={"target": Target(refdes="U1", part="ATmega328-PU", reason="accepted without an identity check"),
                                    "validation": Validation()})
    forced = run_case(naive, SINE, bypass_gate=True)
    v = forced["verdict"] or forced["state"]
    abl["identity_and_gate_off_board_C"] = {
        "with_checks": f"blocked before planning: {errs}, no target MCU named (1 model call, then stop)",
        "without_checks": v,
        "note": ("FALSE PASS prevented: 328P firmware would be reported Verified for an ATmega328 (non-P) board; the "
                 "simulator models the 328P, so it cannot notice" if v == "Verified" else f"without the checks: {v}")}
    # repair off: cached runs that needed a repair to verify
    needed = []
    for run in sorted((ROOT / "data/demo_cache").glob("*/prompts/*/run.json")):
        j = json.loads(run.read_text())
        if j.get("repairs", 0) > 0 or json.loads((run.parent / "codegen.json").read_text()).get("attempt", 1) > 1 \
                if (run.parent / "codegen.json").exists() else False:
            needed.append(f"{run.parts[-4]}/{run.parts[-2]}")
    abl["repair_off"] = {"cached runs that verified only after a repair": needed}
    # verifier off: the planted-bug firmware (golden negatives) the verifier rejects
    gold = json.loads((ROOT / "firmware/golden/goldens.json").read_text())
    negs = {k: v["class"] for k, v in gold.items() if not k.startswith("_") and v.get("class")}
    abl["verifier_off"] = {"planted-bug firmware the verifier rejects (would ship without it)": negs}
    print(json.dumps(abl, indent=1))
    out = ROOT / "eval/results/zero_call.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"cases": results, "ablations": abl}, indent=1))


if __name__ == "__main__":
    main()
