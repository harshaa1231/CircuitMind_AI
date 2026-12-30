"""graph.subsystems / graph.build (TESTING_EVAL.md §2). Boards from the DEMO_BOARDS.md tables (fixtures) until the
KiCad exports exist, plus the real Uno R3 ground truth from Eagle."""
import json
from pathlib import Path

from cm.contracts import Netlist
from cm.graph import build, subsystems as S
from tests.fixtures import boards

ROOT = Path(__file__).resolve().parents[3]


def kinds(subs, kind):
    return [s for s in subs.subsystems if s.kind == kind]


def test_demo_a_subsystems():
    subs = S.find(boards.table_netlist("demo_a"), boards.device_facts_fixture(), "PDIP-28")
    rc = kinds(subs, "rc_lowpass")
    assert len(rc) == 1
    p = rc[0].params
    assert p["drive_pin"] == "pin:U1.15" and p["r_ohm"] == 1000 and abs(p["c_f"] - 1e-7) < 1e-15
    assert abs(p["fc_hz"] - 1591.55) <= 0.01 and p["node"] == "WAVE_OUT"
    assert S.clock_hz(subs) == 16e6
    assert kinds(subs, "programming") and kinds(subs, "reset") and kinds(subs, "power")
    assert kinds(subs, "user_input")[0].members == ["comp:SW1", "pin:U1.23"]
    assert [s.id for s in kinds(subs, "connector")] == ["sub:connector_J2"]


def test_demo_b_drive_pin_moves():
    subs = S.find(boards.table_netlist("demo_b"), boards.device_facts_fixture(), "PDIP-28")
    assert kinds(subs, "rc_lowpass")[0].params["drive_pin"] == "pin:U1.5"


def test_uno_r3_real_board():
    gt = Netlist.model_validate_json((ROOT / "data/boards/real_uno_r3/gt_netlist.json").read_text())
    subs = S.find(gt, boards.device_facts_fixture(), "PDIP-28")
    assert S.clock_hz(subs) == 16e6                       # the CSTCE16M0V53-R0 resonator is accepted
    clk = kinds(subs, "clock")[0]
    assert "comp:Y2" in clk.members
    assert not kinds(subs, "rc_lowpass")                  # no RC filter on a bare Uno → assumed_external path


def test_graph_links_pin_to_peripheral_and_registers():
    nl = boards.table_netlist("demo_a")
    facts = boards.device_facts_fixture()
    subs = S.find(nl, facts, "PDIP-28")
    g = build.build(nl, facts, subs, "PDIP-28")
    assert g.has_edge("pin:U1.15", "periph:OC1A") and g.has_edge("pin:U1.15", "net:PWM_OUT")
    assert g.has_edge("comp:R1", "sub:output_stage")
    bg = build.export(g, "t")
    assert json.loads(bg.model_dump_json(by_alias=True))["schema"] == "board_graph/v1"
