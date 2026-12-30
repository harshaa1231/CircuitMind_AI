"""An Arduino drawn as one board block (gap (a), 28 Nov 2026): its header pins are read like any part's and mapped to
the ATmega328P's pins as wired on that board (pins_arduino.h); the clock is the board's documented crystal, labelled.
Model passes are fixtures (no network)."""
import pytest

from cm import llm
from cm.graph import subsystems as subs_mod
from cm.pipeline import package_of
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod
from cm.schematic import board, parse, passes
from tests.fixtures import boards

FACTS = boards.device_facts_fixture()


def FS(v):
    return {"value": v, "status": "known"} if v else {"status": "unknown"}


def fake_passes(monkeypatch, label="Arduino Uno R3", d9_net="PWM9", amp=False):
    inv = passes.Inventory.model_validate({
        "components": [
            {"refdes": "A1", "part": FS(label), "value": FS(None), "package": FS(None), "ic_class": "mcu", "page": 1,
             "pins_visible": [{"number": "1", "name": "5V"}, {"number": "2", "name": "GND"},
                              {"number": "3", "name": "D9 (PWM)"}, {"number": "4", "name": "D10"}]},
            {"refdes": "R1", "part": FS(None), "value": FS("1k"), "package": FS(None), "page": 1,
             "pins_visible": [{"number": "1"}, {"number": "2"}]},
            {"refdes": "C1", "part": FS(None), "value": FS("100nF"), "package": FS(None), "page": 1,
             "pins_visible": [{"number": "1"}, {"number": "2"}]}],
        "net_labels_seen": ["WAVE_OUT", d9_net], "power_symbols_seen": ["+5V", "GND"]})
    conn = [("A1", "1", "+5V"), ("A1", "2", "GND"), ("A1", "3", d9_net), ("R1", "1", d9_net), ("R1", "2", "WAVE_OUT"),
            ("C1", "1", "WAVE_OUT"), ("C1", "2", "GND")]
    if amp:                                   # WAVE_OUT → C2 → LM386 input; its VOUT drives SPK
        inv.components += passes.Inventory.model_validate({"components": [
            {"refdes": "C2", "part": FS(None), "value": FS("10uF"), "package": FS(None), "page": 1,
             "pins_visible": [{"number": "1"}, {"number": "2"}]},
            {"refdes": "U3", "part": FS("LM386"), "value": FS(None), "package": FS(None), "ic_class": "analog", "page": 1,
             "pins_visible": [{"number": "3", "name": "+IN"}, {"number": "4", "name": "GND"},
                              {"number": "5", "name": "VOUT"}, {"number": "6", "name": "VS"}]}]}).components
        conn += [("C2", "1", "WAVE_OUT"), ("C2", "2", "AMP_IN"), ("U3", "3", "AMP_IN"), ("U3", "4", "GND"),
                 ("U3", "5", "SPK"), ("U3", "6", "+5V")]
    B1 = passes.b1_schema(["1", "2", "3", "4", "5", "6"])
    monkeypatch.setattr(passes, "pass_a", lambda *a, **k: inv)
    monkeypatch.setattr(passes, "pass_b1_others", lambda *a, **k: B1.model_validate(
        {"assignments": [{"refdes": r, "pin": p, "net": n} for r, p, n in conn]}).assignments)
    nets = {}
    for r, p, n in conn:
        nets.setdefault(n, []).append({"refdes": r, "pin": p})
    monkeypatch.setattr(passes, "pass_b2", lambda *a, **k: passes.B2Out.model_validate(
        {"nets": [{"name": n, "members": m} for n, m in nets.items()]}))
    monkeypatch.setattr(passes, "pass_c", lambda *a, **k: passes.COut(answers=[]))
    monkeypatch.setattr(passes, "pass_b1_mcu", lambda *a, **k: pytest.fail("B1:mcu must not run for a board block"))


def plan_for(nl, prompt):
    pkg = package_of(nl, FACTS)
    subs = subs_mod.find(nl, FACTS, pkg)
    cands = plan_mod.output_candidates(nl, FACTS, subs, pkg)
    raw = spec_mod.extract_by_rules(prompt, cands)
    spec, dec = spec_mod.build(prompt, raw, cands, run_id="t", parsed_by="rules", board_nets={n.name for n in nl.nets})
    p = plan_mod.make_plan(spec, dec, nl, FACTS, subs, pkg)
    return p, gate_mod.gate(nl, FACTS, subs, spec, p, pkg), cands


def test_header_labels():
    assert [board.header_of(n, None) for n in ("D10 (SS / FSYNC)", "A4/SDA", "~9", "5V", "D13 (SCK)")] == \
        ["D10", "A4", "D9", None, "D13"]
    assert board.clock_hz("Arduino Uno R3") == 16e6 and board.clock_hz("Arduino Pro Mini 3.3V 8MHz") == 8e6


def test_board_block_plans_and_verifies_on_d9(monkeypatch):
    fake_passes(monkeypatch)
    nl, state, _ = parse.parse(b"%PDF-", "application/pdf", FACTS, llm.RunAccount(max_calls=0), use_cache=False,
                               sequential=True)
    assert state == "interpreting" and nl.target.refdes == "A1" and board.is_board_target(nl.target.reason)
    a1 = next(c for c in nl.components if c.refdes == "A1")
    assert {(p.number, p.name, p.net.value) for p in a1.pins} >= {("15", "PB1", "PWM9"), ("7", "VCC", "+5V"), ("8", "GND", "GND")}
    p, g, cands = plan_for(nl, "1 kHz sine on WAVE_OUT")
    assert g.state == "ready_to_generate", g.reasons
    assert p.output.arduino == "D9" and p.output.function == "OC1A" and p.rc.source == "schematic"
    assert any("board's own crystal" in r for r in g.reasons)


def test_board_with_3v3_label_is_refused_for_its_8mhz_clock(monkeypatch):
    fake_passes(monkeypatch, label="Arduino Pro Mini 3.3V")
    nl, state, _ = parse.parse(b"%PDF-", "application/pdf", FACTS, llm.RunAccount(max_calls=0), use_cache=False,
                               sequential=True)
    p, g, _ = plan_for(nl, "1 kHz sine on WAVE_OUT")
    assert g.state == "blocked" and "8 MHz" in g.reasons[0]


def test_amplifier_after_the_filter(monkeypatch):
    fake_passes(monkeypatch, amp=True)
    nl, state, _ = parse.parse(b"%PDF-", "application/pdf", FACTS, llm.RunAccount(max_calls=0), use_cache=False,
                               sequential=True)
    p, g, cands = plan_for(nl, "1 kHz sine on SPK")
    assert any(c["net"] == "SPK" and c["verified_at"] == "WAVE_OUT" for c in cands)
    assert g.state == "ready_to_generate", g.reasons
    assert p.output.net == "WAVE_OUT" and "U3 (LM386)" in p.explanation and "not claimed" in p.explanation
