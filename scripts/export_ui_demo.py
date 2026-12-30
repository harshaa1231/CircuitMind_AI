"""Export the committed demo cache to the web UI's offline demo (DEPLOY.md §4).

    data/boards/<board>/board.pdf     → <out>/<board>.pdf        (the real KiCad export; display + sha256 match only)
    data/demo_cache/<board>/**        → <out>/<board>.json       (one bundle per board, labelled with its date)
                                      → <out>/index.json         (boards, schematic sha256, cached prompts)

Nothing is computed for display here except two backend decisions, made by the same code the API runs:
  * a board whose parse needed human confirmations: the readiness gate (cm.planner.gate) on the parse as the
    model produced it, so the UI can show the real "needs confirmation" stop and its reasons;
  * a prompt cached with a user choice (option b, an assumed external RC): the spec → plan → gate outcome WITHOUT
    that choice (the planner's clarifying question and its options), so the UI asks before using the cached run. Cached verify reports
are NOT exported: the browser re-simulates every cached HEX with simverify on each run.

    .venv/bin/python scripts/export_ui_demo.py ["frontend/web/public/demo"]
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))
from cm.contracts import DeviceFacts, Netlist  # noqa: E402
from cm.graph import subsystems as subs_mod  # noqa: E402
from cm.pipeline import package_of  # noqa: E402
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod  # noqa: E402

NAMES = {"demo_a": "Board A", "demo_b": "Board B", "demo_c_mismatch": "Board C", "demo_d_no_oc": "Board D",
         "demo_e_no_mcu": "Board E", "real_uno_r3": "Arduino UNO R3"}
# What each board is for, in plain words (from DEMO_BOARDS.md); `kind` tells the UI how to frame the outcome
ABOUT = {
    "demo_a": ("works", "ATmega328P with an RC filter on D9. Sine, triangle and square waves verify."),
    "demo_b": ("asks", "The same circuit with the output moved to D3, so the same prompt gives different firmware. "
                       "The schematic reader is unsure of 2 pins and asks you to confirm them."),
    "demo_c_mismatch": ("safety", "Safety test: the chip is an ATmega328 (no P) but the datasheet is for the "
                                  "ATmega328P. CircuitMind refuses instead of guessing."),
    "demo_d_no_oc": ("safety", "Safety test: the output is wired to D2, a pin with no hardware PWM. CircuitMind "
                               "refuses and says which outputs it can drive."),
    "demo_e_no_mcu": ("safety", "Safety test: an NE555 timer circuit with nothing to program. CircuitMind refuses."),
    "real_uno_r3": ("works", "The official Arduino UNO R3 schematic, unmodified (not drawn for this tool)."),
}
SKIP_NOTES = ("device_facts: library", "netlist from ", "netlist: demo cache")


def bundle(board: str, out: Path) -> dict | None:
    d = ROOT / "data/demo_cache" / board
    pdf = ROOT / "data/boards" / board / "board.pdf"
    if not (d / "netlist.json").exists() or not pdf.exists():
        print(f"{board}: not cached or no board.pdf (not run)")
        return None
    load = lambda p: json.loads(p.read_text())                                         # noqa: E731
    cached_at = datetime.fromtimestamp((d / "netlist.json").stat().st_mtime, timezone.utc).date().isoformat()
    b = {"board": board, "name": NAMES.get(board, board), "cached_at": cached_at,
         "netlist": load(d / "netlist.json"), "device_facts": load(d / "device_facts.json"), "prompts": {}}
    if (d / "netlist_unconfirmed.json").exists():
        raw = Netlist.model_validate_json((d / "netlist_unconfirmed.json").read_text())
        facts = DeviceFacts.model_validate(b["device_facts"])
        pkg = package_of(raw, facts)
        g = gate_mod.gate(raw, facts, subs_mod.find(raw, facts, pkg), None, None, pkg)
        b["netlist_unconfirmed"] = raw.dump()
        b["confirmations"] = load(d / "confirmations.json")
        b["unconfirmed_gate"] = {"state": g.state, "reasons": g.reasons}
    facts_b = DeviceFacts.model_validate(b["device_facts"])
    for pd in sorted((d / "prompts").glob("*")) if (d / "prompts").exists() else []:
        entry = {p.stem: load(p) for p in sorted(pd.glob("*.json")) if p.stem not in ("report",)}
        if entry.get("prompt", {}).get("expect", {}).get("assume_external_rc") and entry.get("spec"):
            entry["unchosen"] = unchosen(Netlist.model_validate(b["netlist"]), facts_b, entry["prompt"]["prompt"], entry["spec"])
        notes = (pd / "notes.txt").read_text().splitlines() if (pd / "notes.txt").exists() else []
        entry["notes"] = [n for n in notes if n.strip() and not n.startswith(SKIP_NOTES)]
        b["prompts"][pd.name] = entry
    shutil.copyfile(pdf, out / f"{board}.pdf")
    (out / f"{board}.json").write_text(json.dumps(b, separators=(",", ":")))
    df = b["device_facts"]["document"]
    return {"board": board, "name": b["name"], "pdf": f"/demo/{board}.pdf",
            "schematic_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(), "cached_at": cached_at,
            "datasheet": {"sha256": df["sha256"], "title": f"{b['device_facts']['device']['mpn']['value']} · {df['id']['value']}{df['revision']['value'] or ''}"},
            "kind": ABOUT.get(board, ("works", ""))[0], "about": ABOUT.get(board, ("works", ""))[1],
            "prompts": [{"id": k, "prompt": v["prompt"]["prompt"], "state": v.get("run", {}).get("state", "not run"),
                         "expect": v["prompt"].get("expect", {}).get("state"),
                         "assume_external_rc": bool(v["prompt"].get("expect", {}).get("assume_external_rc"))}
                        for k, v in b["prompts"].items() if "prompt" in v],
            "has_disputes": bool(b.get("netlist_unconfirmed"))}


def unchosen(nl: Netlist, facts: DeviceFacts, prompt: str, spec: dict) -> dict:
    """The /plan outcome before the person picks option (b): same spec reading, no external RC assumed."""
    pkg = package_of(nl, facts)
    subs = subs_mod.find(nl, facts, pkg)
    cands = plan_mod.output_candidates(nl, facts, subs, pkg)
    f = lambda k: {"value": spec[k]["value"], "status": spec[k]["status"]} if spec[k]["status"] == "known" else {"status": "unknown"}  # noqa: E731
    raw = spec_mod.SpecOut.model_validate({"shape": f("shape"), "freq_hz": f("freq_hz"), "duty_pct": f("duty_pct"), "output_net": f("output_net")})
    sp, dec = spec_mod.build(prompt, raw, cands, run_id=spec["run_id"], parsed_by=spec.get("parsed_by", "model"))
    pl = plan_mod.make_plan(sp, dec, nl, facts, subs, pkg)
    g = gate_mod.gate(nl, facts, subs, sp, pl, pkg)
    return {"state": g.state, "reasons": g.reasons, "options": sp.clarification.options if sp.clarification else [],
            "choice": "assume_external_rc" if dec.get("assume_external_option") else None}


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "frontend/web/public/demo"
    out.mkdir(parents=True, exist_ok=True)
    index = [e for e in (bundle(b, out) for b in NAMES) if e]
    (out / "index.json").write_text(json.dumps(index, indent=1))
    for e in index:
        print(f"{e['board']:16s} {len(e['prompts'])} prompts  " + "  ".join(f"{p['id']}={p['state']}" for p in e["prompts"]))
