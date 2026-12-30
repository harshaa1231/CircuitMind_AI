"""Build the committed demo cache from the chosen REAL VLM parses (DEPLOY.md §4).

Which parse each board uses, and why, is recorded here and in every run's notes:
  demo_a       first parse, all gemini-3.6-flash (54/56; its 2 misses were the $SW1 bug, SW1 is off the output path)
  demo_b       chain parse + 2 HUMAN confirmations through cm.schematic.confirm (the same code as the UI button):
               R1.1 → PWM_OUT (candidates MOSI/PWM_OUT), U1.22 → GND (pin hidden under pin 8 in KiCad's symbol)
  demo_c/d/e   chain parses as produced    ·    real_uno_r3   gemini-3.6-flash parse (9/9 key pins)
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))
from cm import demo_cache, env  # noqa: E402
from cm.contracts import Netlist  # noqa: E402
from cm.schematic.confirm import confirm  # noqa: E402

OUT = ROOT / "runs" / "demo_netlists"
SOURCES = {"demo_a": "runs/demo_a_flash36_v1_netlist.json", "demo_b": "runs/demo_b_chain_netlist.json",
           "demo_c_mismatch": "runs/demo_c_mismatch_chain_netlist.json", "demo_d_no_oc": "runs/demo_d_no_oc_chain_netlist.json",
           "demo_e_no_mcu": "runs/demo_e_no_mcu_chain_netlist.json", "real_uno_r3": "runs/uno_flash_netlist.json"}
CONFIRMATIONS = {"demo_b": [("R1", "1", "PWM_OUT"), ("U1", "22", "GND")]}


def save_unconfirmed(board: str) -> None:
    """Keep the parse as the model produced it, before the human confirmations, plus the confirmations: the UI
    shows the disputed pins and the confirm step from these (scripts/export_ui_demo.py)."""
    if board not in CONFIRMATIONS:
        return
    import json
    d = ROOT / "data/demo_cache" / board
    raw = Netlist.model_validate_json((ROOT / SOURCES[board]).read_text())
    (d / "netlist_unconfirmed.json").write_text(raw.model_dump_json(by_alias=True, indent=1))
    (d / "confirmations.json").write_text(json.dumps([{"refdes": r, "pin": p, "net": n} for r, p, n in CONFIRMATIONS[board]], indent=1))


if __name__ == "__main__":
    env.load()
    OUT.mkdir(parents=True, exist_ok=True)
    chosen = {}
    for board, src in SOURCES.items():
        nl = Netlist.model_validate_json((ROOT / src).read_text())
        for refdes, pin, net in CONFIRMATIONS.get(board, []):
            nl = confirm(nl, refdes, pin, net)
            print(f"{board}: human confirmation {refdes}.{pin} → {net}")
        p = OUT / f"{board}.json"
        p.write_text(nl.model_dump_json(by_alias=True, indent=1))
        chosen[board] = str(p)
    for board in [b for b in sys.argv[1:]] or SOURCES:
        shutil.rmtree(ROOT / "data/demo_cache" / board, ignore_errors=True)
        demo_cache.build(board, chosen)
        save_unconfirmed(board)

