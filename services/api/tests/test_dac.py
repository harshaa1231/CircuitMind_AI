"""Resistor DAC on port pins (gap (b), 28 Nov 2026): found by nodal analysis of the drawn resistors, any shape, firmware
rendered from the plan, linted and compiled. Simulation is in packages/simverify/test/dac.test.ts (fixtures from here)."""
import pytest

from cm import llm
from cm.codegen import generate as gen, r2r
from cm.contracts import Plan
from cm.graph import dac, subsystems as subs_mod
from cm.pipeline import package_of
from cm.planner import dac_plan, gate as gate_mod, plan as plan_mod, spec as spec_mod
from tests.fixtures import boards
from tests.fixtures.dac import PINS, r2r as ladder

FACTS = boards.device_facts_fixture()
PORT = {v: k for k, v in PINS.items()}


def plan_for(nl, prompt):
    pkg = package_of(nl, FACTS)
    subs = subs_mod.find(nl, FACTS, pkg)
    cands = plan_mod.output_candidates(nl, FACTS, subs, pkg)
    raw = spec_mod.extract_by_rules(prompt, cands)
    spec, dec = spec_mod.build(prompt, raw, cands, run_id="t", parsed_by="rules", board_nets={n.name for n in nl.nets})
    p = plan_mod.make_plan(spec, dec, nl, FACTS, subs, pkg)
    return p, gate_mod.gate(nl, FACTS, subs, spec, p, pkg, clock_confirmed=True), cands


def test_ladder_is_found_with_binary_weights():
    found = dac.find(ladder(), PORT)
    assert len(found) == 1
    d = found[0]
    assert d["node"] == "WAVE_OUT" and d["port"] == "PD" and [b["port_bit"] for b in d["bits"]] == [2, 3, 4, 5, 6, 7]
    w = [b["weight"] for b in d["bits"]]
    assert all(abs(w[i + 1] / w[i] - 2) < 0.02 for i in range(5)) and abs(w[-1] - 0.5) < 0.01


def test_reversed_wiring_still_orders_bits_by_weight():
    d = dac.find(ladder(bits=("PD7", "PD6", "PD5", "PD4", "PD3", "PD2")), PORT)[0]
    assert [b["port_bit"] for b in d["bits"]] == [7, 6, 5, 4, 3, 2]            # LSB is the pin on the far end


def test_a_plain_resistor_chain_is_not_a_dac():
    nl = ladder()
    for c in nl.components:
        if c.refdes.startswith("R") and c.refdes not in ("R1", "R7"):
            c.value = c.value.__class__.known("10000")                         # equal resistors: weights don't halve
    assert dac.find(nl, PORT) == []


@pytest.mark.parametrize("shape", ["sine", "triangle", "sawtooth", "square"])
def test_every_shape_plans_and_generates(shape):
    p, g, cands = plan_for(ladder(), f"500 Hz {shape} on WAVE_OUT")
    assert g.state == "ready_to_generate", g.reasons
    assert p.strategy == "r2r_dds" and p.dac.mask == 0xFC and len(p.dac.lut) == 256
    assert abs(p.dac.f_actual_hz - 500) / 500 < 1e-3
    cg = gen.fixed_template(p)
    assert cg.generator == "template_fallback" and cg.signature and all(x.pass_ for x in cg.lint), [x for x in cg.lint if not x.pass_]
    assert "DDRD |= MASK" in cg.sketch and "OCR1A = 319" in cg.sketch


def test_imperfect_ladder_still_makes_a_sine():
    nl = ladder(scale=1.3)                                                     # one 2R resistor 30 % high
    p, g, _ = plan_for(nl, "500 Hz sine on WAVE_OUT")
    d = p.dac
    volts = [dac_plan.code_voltage([b.model_dump() for b in d.bits], d.offset, sum(1 << j for j, b in enumerate(d.bits) if v >> b.port_bit & 1))
             for v in d.lut]
    mid = (max(volts) + min(volts)) / 2
    assert max(volts) - min(volts) > 0.9 * 0.97 and abs(volts[0] - mid) < 0.05 and abs(volts[64] - max(volts)) < 0.05


def test_out_of_range_and_tamper():
    p, g, _ = plan_for(ladder(), "10 kHz sine on WAVE_OUT")
    assert p.status == "rejected" and "25 samples" in p.reason
    p, g, _ = plan_for(ladder(), "500 Hz sine on WAVE_OUT")
    assert dac_plan.revalidate(p) is None
    d = p.model_dump(by_alias=True); d["dac"]["lut"][5] ^= 0x04
    assert "lut" in dac_plan.revalidate(Plan.model_validate(d))


def test_a_model_written_sketch_that_drops_the_table_is_caught():
    p, _, _ = plan_for(ladder(), "500 Hz sine on WAVE_OUT")
    sk = r2r.render(p).replace("PROGMEM", "").replace("TCCR1B = _BV(WGM12) | _BV(CS10)", "TCCR1B |= _BV(CS10)")
    bad = {x.rule for x in r2r.lint(sk, p) if not x.pass_}
    assert {"PROGMEM_TABLE", "ASSIGN_TCCR"} <= bad


def test_suggestions_offer_every_shape_on_the_dac():
    from cm.planner.suggest import board_requests
    _, _, cands = plan_for(ladder(), "x")
    texts = [t for t, _ in board_requests(cands)]
    assert any("sine on WAVE_OUT" in t for t in texts) and any("sawtooth on WAVE_OUT" in t for t in texts)
