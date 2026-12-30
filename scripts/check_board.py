"""Prove a generated board: its KiCad netlist must equal the DEMO_BOARDS.md pin→net table, pin for pin (S2 step 4).

    python scripts/check_board.py demo_a      (needs data/boards/demo_a/gt.xml from kicad-cli)
Also writes gt_netlist.json (cm/schematic/kicad_gt.py). The table lives in services/api/tests/fixtures/boards.py.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "services/api"), str(ROOT / "services/api/tests/..")]
from cm.schematic.kicad_gt import parse_kicad_xml  # noqa: E402
from tests.fixtures.boards import board as table  # noqa: E402

board = sys.argv[1]
TABLE_OF = {"demo_a3": "demo_a"}
NO_TABLE = {"demo_nano", "demo_stm32", "demo_esp32"}   # EVAL.md Step 5: designs drawn only for upload tests
d = ROOT / "data/boards" / board
gt = parse_kicad_xml((d / "gt.xml").read_text(), run_id=f"gt_{board}")
(d / "gt_netlist.json").write_text(json.dumps(gt.dump(), indent=1) + "\n")
got = {(c.refdes, p.number): p.net.value for c in gt.components for p in c.pins}
if board in NO_TABLE:          # a board drawn only for upload tests: KiCad's own netlist is the ground truth
    print(f"{board}: {len(gt.components)} components, {len(gt.nets)} nets, {len(got)} netlist pins (no DEMO_BOARDS.md table: "
          "KiCad's netlist is the ground truth)")
    sys.exit(0)
want = {(ref, pin): net for ref, (_, _, pins) in table(TABLE_OF.get(board, board)).items() for pin, net in pins.items()}
values = {c.refdes: c.part.value if c.value.status != "known" else c.value.value for c in gt.components}
bad = [(k, want.get(k), got.get(k)) for k in sorted(set(want) | set(got)) if want.get(k) != got.get(k)]
print(f"{board}: {len(gt.components)} components, {len(gt.nets)} nets, {len(want)} table pins, {len(got)} netlist pins")
for k, w, g in bad:
    print(f"  MISMATCH {k[0]}.{k[1]}: table {w} | netlist {g}")
exp_vals = {ref: (value or part) for ref, (part, value, _) in table(TABLE_OF.get(board, board)).items()}
vbad = {r: (exp_vals.get(r), values.get(r)) for r in exp_vals if exp_vals.get(r) != values.get(r)}
for r, (w, g) in vbad.items():
    print(f"  VALUE {r}: table {w} | netlist {g}")
print("PASS: every pin→net and value matches DEMO_BOARDS.md" if not bad and not vbad else f"FAIL: {len(bad)} pin and {len(vbad)} value mismatches")
sys.exit(1 if bad or vbad else 0)
