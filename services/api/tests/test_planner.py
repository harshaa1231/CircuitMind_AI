"""Planner tests (TESTING_EVAL.md §2: strategies, plan, gate, spec). No network.

`SPEC` holds what a correct SPEC model call returns for each prompt (FIXTURES, not recorded model output).
Everything after it (domain rules, pin resolution, maths, gate) is the real deterministic code. Boards: the
DEMO_BOARDS.md tables (fixtures) and the real Uno R3 ground truth (Eagle).
"""
from pathlib import Path

import pytest

from cm.contracts import Netlist
from cm.graph import subsystems as S
from cm.planner import gate as G, plan as P, spec as SP, strategies as ST
from tests.fixtures import boards

ROOT = Path(__file__).resolve().parents[3]
FACTS = boards.device_facts_fixture()


# ---------- strategies: exact numbers (BACKEND_SPEC.md §5.3) ----------
def test_dds_tuning_words():
    assert ST.dds(1000)["tuning_word"] == 68_719_477
    assert ST.dds(100)["tuning_word"] == 6_871_948
    assert ST.dds(2000)["tuning_word"] == 137_438_953
    assert abs(ST.dds(1000)["f_actual_hz"] - 1000.0000038) < 1e-6
    with pytest.raises(ST.Infeasible):
        ST.dds(2500)


def test_hwpwm_numbers():
    assert {k: ST.hwpwm_t1_mode14(1000, 50)[k] for k in ("prescaler", "top", "cmp")} == {"prescaler": 1, "top": 15999, "cmp": 7999}
    assert (ST.hwpwm_t1_mode14(50, 50)["prescaler"], ST.hwpwm_t1_mode14(50, 50)["top"]) == (8, 39999)
    assert (ST.hwpwm_t1_mode14(1, 50)["prescaler"], ST.hwpwm_t1_mode14(1, 50)["top"]) == (256, 62499)
    assert {k: ST.hwpwm_t2_mode7(1000, 50)[k] for k in ("prescaler", "top", "cmp")} == {"prescaler": 64, "top": 249, "cmp": 124}


def test_rc_response():
    r = ST.rc_response(1000, 1000, 1e-7)
    assert round(r["fc_hz"], 2) == 1591.55 and round(r["gain_at_f"], 4) == 0.8467 and round(r["phase_deg"], 2) == -32.14


# ---------- prompts 1–10, R1–R3 ----------
def K(v):
    return {"value": v, "status": "known"}


U = {"status": "unknown"}
SPEC = {   # prompt → what a correct SPEC model returns
    "1 kHz sine on WAVE_OUT": {"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": K("WAVE_OUT")},
    "500 Hz triangle on the filtered output": {"shape": K("triangle"), "freq_hz": K(500), "duty_pct": U, "output_net": K("WAVE_OUT")},
    "1 kHz square wave, 50% duty, on the D9 pin": {"shape": K("square"), "freq_hz": K(1000), "duty_pct": K(50), "output_net": U},
    "1 kHz square, 50% duty, on PWM_OUT": {"shape": K("square"), "freq_hz": K(1000), "duty_pct": K(50), "output_net": K("PWM_OUT")},
    "10 kHz sine on WAVE_OUT": {"shape": K("sine"), "freq_hz": K(10000), "duty_pct": U, "output_net": K("WAVE_OUT")},
    "sine on D5": {"shape": K("sine"), "freq_hz": U, "duty_pct": U, "output_net": U},
    "generate a waveform": {"shape": U, "freq_hz": U, "duty_pct": U, "output_net": U},
    "1 kHz square wave, 50% duty, on D9": {"shape": K("square"), "freq_hz": K(1000), "duty_pct": K(50), "output_net": U},
    "1 kHz square, 50% duty, on D3": {"shape": K("square"), "freq_hz": K(1000), "duty_pct": K(50), "output_net": U},
    "1 kHz sine on D9": {"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": U},
    # Step 5.5: a correct reader still only fills these four fields; the rest of the request must not vanish
    "1 kHz sine on WAVE_OUT, 1 V peak-to-peak": {"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": K("WAVE_OUT")},
    "1 kHz sine on WAVE_OUT, then triangle when BTN_MODE is pressed": {"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": K("WAVE_OUT")},
    "1 kHz sine on WAVE_OUT sweeping to 2 kHz": {"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": K("WAVE_OUT")},
    "1 kHz square wave, 50% duty, on D9 for 5 seconds": {"shape": K("square"), "freq_hz": K(1000), "duty_pct": K(50), "output_net": U},
}


def board_nl(name):
    if name == "real_uno_r3":
        return Netlist.model_validate_json((ROOT / "data/boards/real_uno_r3/gt_netlist.json").read_text())
    return boards.table_netlist(name)


def run(board, prompt, assume=None):
    nl = board_nl(board)
    subs = S.find(nl, FACTS, "PDIP-28")
    cands = P.output_candidates(nl, FACTS, subs, "PDIP-28")
    raw = SP.SpecOut.model_validate(SPEC[prompt])
    spec, dec = SP.build(prompt, raw, cands, run_id="t", board_nets={n.name for n in nl.nets})
    if assume:
        spec = SP.apply_external_rc(spec)
    plan = P.make_plan(spec, dec, nl, FACTS, subs, "PDIP-28", assume_external_rc=assume)
    g = G.gate(nl, FACTS, subs, spec, plan, "PDIP-28")
    return spec, plan, g


def test_p1_sine_board_a():
    _, plan, g = run("demo_a", "1 kHz sine on WAVE_OUT")
    assert g.state == "ready_to_generate" and plan.strategy == "dds_pwm_rc"
    assert (plan.output.arduino, plan.output.function, plan.timer.name) == ("D9", "OC1A", "TIMER1")
    assert plan.dds.tuning_word == 68_719_477 and plan.rc.fc_hz == 1591.55 and plan.rc.gain_at_f == 0.8467


def test_p2_same_prompt_board_b_moves_to_timer2():
    _, plan, g = run("demo_b", "1 kHz sine on WAVE_OUT")
    assert g.state == "ready_to_generate"
    assert (plan.output.arduino, plan.output.function, plan.timer.name, plan.timer.ocr) == ("D3", "OC2B", "TIMER2", "OCR2B")


def test_p3_triangle():
    _, plan, g = run("demo_a", "500 Hz triangle on the filtered output")
    assert g.state == "ready_to_generate" and plan.waveform.shape == "triangle" and plan.dds.tuning_word == round(500 * 2**32 / 62500)


def test_p4_square_d9_mode14():
    _, plan, g = run("demo_a", "1 kHz square wave, 50% duty, on the D9 pin")
    assert g.state == "ready_to_generate" and plan.strategy == "hwpwm_t1_mode14"
    assert (plan.hwpwm.prescaler, plan.hwpwm.top, plan.hwpwm.cmp) == (1, 15999, 7999)


def test_p5_square_board_b_mode7():
    _, plan, g = run("demo_b", "1 kHz square, 50% duty, on PWM_OUT")
    assert plan.strategy == "hwpwm_t2_mode7" and (plan.hwpwm.prescaler, plan.hwpwm.top, plan.hwpwm.cmp) == (64, 249, 124)
    assert g.state == "ready_to_generate"


def test_p6_too_fast_rejected():
    _, plan, g = run("demo_a", "10 kHz sine on WAVE_OUT")
    assert g.state == "rejected" and "2 kHz analog range" in plan.reason


def test_p7_d5_rejected_timer0_and_not_connected():
    _, plan, g = run("demo_a", "sine on D5")
    assert g.state == "rejected" and "Timer0" in plan.reason and "not connected" in plan.reason


def test_p8_vague_needs_clarification():
    spec, plan, g = run("demo_a", "generate a waveform")
    assert g.state == "needs_confirmation" and plan.status == "needs_clarification"
    assert "shape and frequency" in spec.clarification.question


@pytest.mark.parametrize("prompt,what", [
    ("1 kHz sine on WAVE_OUT, 1 V peak-to-peak", "an amplitude or voltage"),
    ("1 kHz sine on WAVE_OUT, then triangle when BTN_MODE is pressed", "switching between waveforms"),
    ("1 kHz sine on WAVE_OUT sweeping to 2 kHz", "a sweep, burst or modulation"),
    ("1 kHz square wave, 50% duty, on D9 for 5 seconds", "a duration or count")])
def test_a_part_of_the_request_it_cant_do_is_asked_about_never_dropped(prompt, what):
    """Found by the Step 5.5 coverage run: "1 V peak-to-peak" was silently ignored and the run reported Verified."""
    spec, plan, g = run("demo_a", prompt)
    assert g.state == "needs_confirmation" and plan.status == "needs_clarification"
    assert what in spec.clarification.question and "Remove that part" in spec.clarification.question


def test_p9_board_c_blocked_identity(monkeypatch):
    from cm import llm
    from cm.schematic import parse
    monkeypatch.setattr(llm, "call", boards.fake_model("demo_c_mismatch"))
    nl, state, _ = parse.parse(b"%PDF-1.7", "application/pdf", FACTS, llm.RunAccount())
    g = G.gate(nl, FACTS, S.find(nl, FACTS, "PDIP-28"), None, None, "PDIP-28")
    assert state == "blocked" and g.state == "blocked" and "IDENTITY_MISMATCH" in g.reasons[0]


def test_p10_board_d_no_oc_rejected():
    _, plan, g = run("demo_d_no_oc", "1 kHz sine on WAVE_OUT")
    assert g.state == "rejected"
    assert plan.reason == ("WAVE_OUT is driven by D2 (PD2), which has no timer output-compare function. "
                           "PWM-capable pins on this MCU: D3, D9, D10, D11 (D5/D6 reserved by millis()).")


def test_r1_uno_square_d9():
    _, plan, g = run("real_uno_r3", "1 kHz square wave, 50% duty, on D9")
    assert g.state == "ready_to_generate" and plan.strategy == "hwpwm_t1_mode14"
    assert (plan.output.net, plan.output.package_pin, plan.output.function) == ("IO9", "15", "OC1A")


def test_r2_uno_square_d3_oc2b_from_datasheet():
    """The Uno symbol labels pin 5 '(INT1)PD3' with no OC2B; the function comes from the datasheet facts."""
    _, plan, g = run("real_uno_r3", "1 kHz square, 50% duty, on D3")
    assert g.state == "ready_to_generate" and plan.strategy == "hwpwm_t2_mode7" and plan.output.function == "OC2B"


def test_r3_uno_sine_needs_clarification_then_assumed_filter():
    spec, plan, g = run("real_uno_r3", "1 kHz sine on D9")
    assert g.state == "needs_confirmation" and "EXTERNAL first-order RC" in spec.clarification.options[1]
    spec2, plan2, g2 = run("real_uno_r3", "1 kHz sine on D9", assume=SP.DEFAULT_EXTERNAL_RC)
    assert g2.state == "ready_to_generate" and plan2.strategy == "dds_pwm_rc"
    assert plan2.rc.source == "assumed_external" and plan2.rc.fc_hz == 1591.55


def test_spec_rejects_sine_on_raw_pin_when_board_has_rc():
    _, plan, g = run("demo_a", "1 kHz sine on D9")
    assert g.state == "rejected" and "WAVE_OUT" in plan.reason


# ---------- gate conditions ----------
def test_gate_blocks_on_atdf_disagreement():
    facts = FACTS.model_copy(deep=True)
    next(r for r in facts.registers if r.name == "TCCR1A").atdf.agree = False
    nl = boards.table_netlist("demo_a")
    subs = S.find(nl, facts, "PDIP-28")
    spec, plan, _ = run("demo_a", "1 kHz sine on WAVE_OUT")
    assert G.gate(nl, facts, subs, spec, plan, "PDIP-28").state == "blocked"


def test_gate_figure_evidence_without_corroboration_needs_confirmation():
    facts = FACTS.model_copy(deep=True)
    facts.packages["PDIP-28"].pins[14].cite.corroborated_by = []
    nl = boards.table_netlist("demo_a")
    spec, plan, _ = run("demo_a", "1 kHz sine on WAVE_OUT")
    g = G.gate(nl, facts, S.find(nl, facts, "PDIP-28"), spec, plan, "PDIP-28")
    assert g.state == "needs_confirmation" and "figure" in g.reasons[0]
    facts.packages["PDIP-28"].pins[14].cite.corroborated_by = ["atdf"]
    assert G.gate(nl, facts, S.find(nl, facts, "PDIP-28"), spec, plan, "PDIP-28").state == "ready_to_generate"


def test_gate_ambiguous_output_pin_needs_confirmation():
    from cm.contracts import F
    nl = boards.table_netlist("demo_a")
    next(p for p in nl.components[0].pins if p.number == "15").net = F[str](status="ambiguous", candidates=["PWM_OUT", "NC"])
    spec, plan, _ = run("demo_a", "1 kHz sine on WAVE_OUT")
    assert G.gate(nl, FACTS, S.find(nl, FACTS, "PDIP-28"), spec, plan, "PDIP-28").state == "needs_confirmation"


def test_gate_crystal_not_16mhz_blocks():
    from cm.contracts import F
    nl = boards.table_netlist("demo_a")
    next(c for c in nl.components if c.refdes == "Y1").value = F.known("8MHz")
    assert G.gate(nl, FACTS, S.find(nl, FACTS, "PDIP-28"), None, None, "PDIP-28").state == "blocked"


def test_gate_missing_rc_value_is_digital_only():
    from cm.contracts import F
    nl = boards.table_netlist("demo_a")
    next(c for c in nl.components if c.refdes == "R1").value = F.unknown()
    subs = S.find(nl, FACTS, "PDIP-28")
    cands = P.output_candidates(nl, FACTS, subs, "PDIP-28")
    spec, dec = SP.build("1 kHz sine on WAVE_OUT", SP.SpecOut.model_validate(SPEC["1 kHz sine on WAVE_OUT"]), cands, run_id="t")
    plan = P.make_plan(spec, dec, nl, FACTS, subs, "PDIP-28")
    g = G.gate(nl, FACTS, subs, spec, plan, "PDIP-28")
    assert plan.status == "ok" and g.state == "ready_to_generate" and g.analog_claim is False


def test_gate_dispute_off_the_target_path_does_not_block():
    """BACKEND_SPEC §5.5 scope: ambiguity on the target's output/power/clock blocks; elsewhere it is listed only."""
    from cm.contracts import F
    nl = boards.table_netlist("demo_a")
    next(p for p in next(c for c in nl.components if c.refdes == "J1").pins if p.number == "2").net = \
        F[str](status="ambiguous", candidates=["VCC", "GND"])                    # ISP header, not on the output path
    spec, plan, _ = run("demo_a", "1 kHz sine on WAVE_OUT")
    assert G.gate(nl, FACTS, S.find(nl, FACTS, "PDIP-28"), spec, plan, "PDIP-28").state == "ready_to_generate"
    next(p for p in nl.components[0].pins if p.number == "7").net = F[str](status="ambiguous", candidates=["VCC", "GND"])
    assert G.gate(nl, FACTS, S.find(nl, FACTS, "PDIP-28"), spec, plan, "PDIP-28").state == "needs_confirmation"


@pytest.mark.parametrize("prompt,shape,freq,duty,net", [
    ("1 kHz sine on WAVE_OUT", "sine", 1000, None, "WAVE_OUT"),
    ("500 Hz triangle on the filtered output", "triangle", 500, None, "WAVE_OUT"),
    ("PWM 10 kHz 75% duty on PWM_OUT", "square", 10000, 75, "PWM_OUT"),
    ("give me a 2.5kHz sawtooth", "sawtooth", 2500, None, None),
    ("generate a waveform", None, None, None, None),
])
def test_rules_spec_parser(prompt, shape, freq, duty, net):
    nl = boards.table_netlist("demo_a")
    subs = S.find(nl, FACTS, "PDIP-28")
    raw = SP.extract_by_rules(prompt, P.output_candidates(nl, FACTS, subs, "PDIP-28"))
    assert (raw.shape.value, raw.freq_hz.value, raw.duty_pct.value, raw.output_net.value) == (shape, freq, duty, net)


def test_timer2_floor_is_explained():
    with pytest.raises(ST.Infeasible, match=r"61\.04 Hz .*Use D9 or D10"):
        ST.hwpwm_t2_mode7(60, 50)


def test_a_named_net_no_timer_pin_drives_is_rejected_never_rerouted():
    """Board D's VLM parse missed R1's link to PWM_OUT, so WAVE_OUT looked undriven; the planner then silently
    picked the board's only drivable net (MOSI) and asked about that. A request naming WAVE_OUT must be rejected
    with the reason, and must not switch to another output (live finding, 25 Nov 2026)."""
    gt = board_nl("demo_d_no_oc")
    cut = gt.model_copy(deep=True)
    for n in cut.nets:                                 # the parse miss: R1 detached from PWM_OUT
        n.members = [m for m in n.members if tuple(m) != ("R1", "1")]
    for nl in (gt, cut):
        subs = S.find(nl, FACTS, "PDIP-28")
        cands = P.output_candidates(nl, FACTS, subs, "PDIP-28")
        raw = SP.SpecOut.model_validate(SPEC["1 kHz sine on WAVE_OUT"])
        spec, dec = SP.build("1 kHz sine on WAVE_OUT", raw, cands, run_id="t", board_nets={n.name for n in nl.nets})
        plan = P.make_plan(spec, dec, nl, FACTS, subs, "PDIP-28")
        assert plan.status == "rejected", (plan.status, plan.reason)
        assert "WAVE_OUT" in plan.reason and "MOSI" not in (spec.output_net.value or "")
    assert "D2 (PD2)" in P.make_plan(*SP.build("1 kHz sine on WAVE_OUT", SP.SpecOut.model_validate(SPEC["1 kHz sine on WAVE_OUT"]),
                                             P.output_candidates(gt, FACTS, S.find(gt, FACTS, "PDIP-28"), "PDIP-28"), run_id="t",
                                             board_nets={n.name for n in gt.nets}),
                                    gt, FACTS, S.find(gt, FACTS, "PDIP-28"), "PDIP-28").reason


def test_an_rc_too_weak_to_smooth_the_carrier_is_refused():
    """Zero-call eval (EVAL.md step 4): with R1 = 100 R the cutoff is 15.9 kHz, the 62.5 kHz carrier passes, and the
    verifier measured the carrier (FREQ_WRONG). The planner now refuses with the physics; 470 R (3.39 kHz) plans."""
    def with_r1(value):
        nl = board_nl("demo_a").model_copy(deep=True)
        r1 = next(c for c in nl.components if c.refdes == "R1")
        r1.value = r1.value.__class__.known(value)
        subs = S.find(nl, FACTS, "PDIP-28")
        cands = P.output_candidates(nl, FACTS, subs, "PDIP-28")
        spec, dec = SP.build("1 kHz sine on WAVE_OUT", SP.SpecOut.model_validate(SPEC["1 kHz sine on WAVE_OUT"]), cands,
                             run_id="t", board_nets={n.name for n in nl.nets})
        return P.make_plan(spec, dec, nl, FACTS, subs, "PDIP-28")
    weak = with_r1("100R")
    assert weak.status == "rejected" and "too close" in weak.reason and "6.25 kHz" in weak.reason
    assert with_r1("470R").status == "ok"


# ---------- 25 Nov 2026: checks that don't trust the reader (EVAL.md "independent checks") ----------
def _run_raw(nl, prompt, raw):
    subs = S.find(nl, FACTS, "PDIP-28")
    cands = P.output_candidates(nl, FACTS, subs, "PDIP-28")
    spec, dec = SP.build(prompt, SP.SpecOut.model_validate(raw), cands, run_id="t", board_nets={n.name for n in nl.nets})
    plan = P.make_plan(spec, dec, nl, FACTS, subs, "PDIP-28")
    return spec, plan, G.gate(nl, FACTS, subs, spec, plan, "PDIP-28")


def test_a_misread_number_is_asked_about_never_verified_against_the_wrong_target():
    raw = {"shape": K("sine"), "freq_hz": K(2000), "duty_pct": U, "output_net": K("WAVE_OUT")}      # reader said 2 kHz
    spec, plan, g = _run_raw(boards.table_netlist("demo_a"), "1 kHz sine on WAVE_OUT", raw)
    assert g.state == "needs_confirmation" and "says 1000 Hz but it was read as 2000 Hz" in spec.clarification.question
    raw = {"shape": K("square"), "freq_hz": K(1000), "duty_pct": K(50), "output_net": U}           # 25 % read as 50 %
    spec, plan, g = _run_raw(boards.table_netlist("demo_a"), "1 kHz square wave, 25% duty, on D9", raw)
    assert g.state == "needs_confirmation" and "25% duty" in spec.clarification.question
    raw = {"shape": K("sine"), "freq_hz": U, "duty_pct": U, "output_net": K("WAVE_OUT")}             # reader missed it
    spec, plan, g = _run_raw(boards.table_netlist("demo_a"), "1 kHz sine on WAVE_OUT", raw)
    assert g.state == "ready_to_generate" and plan.waveform.freq_hz == 1000


def test_a_schematic_name_that_could_inject_code_never_reaches_a_plan():
    evil = 'X\n#include "/etc/passwd"'
    nl = boards.table_netlist("demo_a")
    d = nl.dump()
    for n in d["nets"]:
        if n["name"] == "WAVE_OUT":
            n["name"] = evil
    for c in d["components"]:
        for p in c["pins"]:
            if (p.get("net") or {}).get("value") == "WAVE_OUT":
                p["net"]["value"] = evil
    nl = Netlist.model_validate(d)
    raw = {"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": K(evil)}
    spec, plan, g = _run_raw(nl, "1 kHz sine on the filtered output", raw)
    assert plan.status != "ok" and g.state != "ready_to_generate"
    assert plan.status == "rejected" and "can't go into firmware" in plan.reason and "\n" not in plan.reason.split("\\n")[0]
    for ok_name in ("WAVE_OUT", "N$12", "Net-(R1-Pad2)", "/MCU/PWM_OUT", "~RESET", "+5V"):
        assert P.SAFE_NET.match(ok_name), ok_name
    for bad in ('A"B', "A B", "A\\B", "A//B", "A/*B", "A*/B", "", "x" * 49):
        assert not P.SAFE_NET.match(bad), bad


def test_no_clock_found_on_xtal_pins_asks_instead_of_assuming_16_mhz():
    nl = boards.table_netlist("demo_a")
    d = nl.dump()
    d["components"] = [c for c in d["components"] if c["refdes"] != "Y1"]
    spec, plan, g = _run_raw(Netlist.model_validate(d), "1 kHz sine on WAVE_OUT", SPEC["1 kHz sine on WAVE_OUT"])
    assert g.state == "needs_confirmation" and any("No crystal or resonator" in r for r in g.reasons)


def test_an_unreadable_part_number_asks_instead_of_found_unknown():
    from cm.schematic.identity import select_target
    r = select_target([{"refdes": "IC1", "part": None, "ic_class": "mcu"}], "ATmega328P", ["ATMEGA328P"])
    assert r.status == "IDENTITY_MISMATCH" and "couldn't be read" in r.message and "unknown" not in r.message.lower().split("couldn")[0]


def test_stacked_tqfp_power_pins_dont_block_when_a_sibling_is_read():
    """The Nano-class board (TQFP-32): GND 3/5/21 and VCC 4/6 are drawn stacked; only 3 and 4 are visible."""
    from cm.contracts import DeviceFacts
    F = DeviceFacts.model_validate_json((ROOT / "data/demo_cache/demo_a/device_facts.json").read_text())   # real facts: TQFP-32 too
    nl = Netlist.model_validate_json((ROOT / "data/boards/demo_nano/gt_netlist.json").read_text())
    d = nl.dump()
    for c in d["components"]:
        if c["refdes"] == "IC1":
            for p in c["pins"]:
                if p["number"] in ("5", "6", "21"):
                    p["net"] = {"status": "unknown"}
    nl = Netlist.model_validate(d)
    subs = S.find(nl, F, "TQFP-32")
    cands = P.output_candidates(nl, F, subs, "TQFP-32")
    raw = SP.SpecOut.model_validate({"shape": K("sine"), "freq_hz": K(1000), "duty_pct": U, "output_net": K("AUDIO_OUT")})
    spec, dec = SP.build("1 kHz sine on AUDIO_OUT", raw, cands, run_id="t", board_nets={n.name for n in nl.nets})
    plan = P.make_plan(spec, dec, nl, F, subs, "TQFP-32")
    g = G.gate(nl, F, subs, spec, plan, "TQFP-32")
    assert g.state == "ready_to_generate", g.reasons


def test_a_clock_the_reader_couldnt_trace_can_be_confirmed_by_the_person():
    nl = boards.table_netlist("demo_a")
    d = nl.dump()
    d["components"] = [c for c in d["components"] if c["refdes"] != "Y1"]
    nl = Netlist.model_validate(d)
    raw = SPEC["1 kHz sine on WAVE_OUT"]
    spec, plan, g = _run_raw(nl, "1 kHz sine on WAVE_OUT", raw)
    assert g.state == "needs_confirmation"
    subs = S.find(nl, FACTS, "PDIP-28")
    assert G.gate(nl, FACTS, subs, spec, plan, "PDIP-28", clock_confirmed=True).state == "ready_to_generate"
