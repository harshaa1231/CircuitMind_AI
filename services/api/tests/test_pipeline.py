"""Pipeline orchestration (BACKEND_SPEC.md §8–9): repair loop, template fallback, early stops. The model, compiler
and simulator are FAKES here (their real behaviour is tested in test_llm / test_compile_guard / test_golden)."""
import json

import pytest

from cm import llm, pipeline
from cm.codegen import templates
from cm.contracts import Build, Report, SignalContract
from cm.errors import ModelUnavailable
from cm.sim import run as sim_run
from tests.fixtures import boards
from tests.test_planner import SPEC


@pytest.fixture
def setup(tmp_path, monkeypatch):
    fp, npth = tmp_path / "facts.json", tmp_path / "nl.json"
    fp.write_text(json.dumps(boards.device_facts_fixture().dump()))
    npth.write_text(json.dumps(boards.table_netlist("demo_a").dump()))
    monkeypatch.setattr(pipeline, "RUNS", tmp_path / "runs")
    compiled = []
    monkeypatch.setattr(pipeline, "compile_source", lambda s, rid: compiled.append(s) or
                        Build(run_id=rid, ok=True, hex=":00000001FF\n", hex_sha256="x", flash_bytes=900, ms=1))
    monkeypatch.setattr(sim_run, "simulate", lambda hx, plan, spec, analog_claim=True: (
        Report(run_id=plan.run_id, **{"pass": True}, signal_contract=SignalContract(node="WAVE_OUT", domain="analog",
               circuit_model="fake", window="fake", samples_from="fake"), metrics=[], verifier="fake"), {"edges": [], "writes": []}))
    return str(fp), str(npth), compiled


def fake_llm(script):
    def call(task, parts, schema, **kw):
        if task == "SPEC":
            return schema.model_validate(SPEC["1 kHz sine on WAVE_OUT"]), {"model": "fake"}
        r = script.pop(0)
        if isinstance(r, Exception):
            raise r
        return schema.model_validate({"sketch": r, "explanations": []}), {"model": "fake-llm"}
    return call


def good():
    from cm.codegen import golden_plans as G
    return templates.render(G.plan("sine_d9"))


def test_lint_failure_is_repaired(setup, monkeypatch):
    fp, npth, compiled = setup
    bad = good().replace("TCCR1A = _BV(COM1A1)", "TCCR1A |= _BV(COM1A1)")
    monkeypatch.setattr(llm, "call", fake_llm([bad, good()]))
    ctx = pipeline.run("demo_a", "1 kHz sine on WAVE_OUT", facts_path=fp, netlist_path=npth)
    assert ctx.artifacts["run"].state == "verified" and ctx.repairs == 1
    assert ctx.artifacts["codegen"].generator == "llm" and ctx.artifacts["codegen"].attempt == 2
    assert len(compiled) == 1                         # the unsigned (lint-failing) sketch never reached the compiler


def test_model_unavailable_uses_labelled_template(setup, monkeypatch):
    fp, npth, _ = setup
    monkeypatch.setattr(llm, "call", fake_llm([ModelUnavailable("no key")]))
    ctx = pipeline.run("demo_a", "1 kHz sine on WAVE_OUT", facts_path=fp, netlist_path=npth)
    assert ctx.artifacts["run"].state == "verified" and ctx.artifacts["codegen"].generator == "template_fallback"
    assert any("template fallback" in n for n in ctx.notes)


def test_three_failures_then_template(setup, monkeypatch):
    fp, npth, _ = setup
    bad = good().replace("68719477UL", "1UL")
    monkeypatch.setattr(llm, "call", fake_llm([bad, bad, bad, bad]))
    ctx = pipeline.run("demo_a", "1 kHz sine on WAVE_OUT", facts_path=fp, netlist_path=npth)
    cg = ctx.artifacts["codegen"]
    assert cg.generator == "template_fallback" and ctx.repairs == 3 and ctx.artifacts["run"].state == "verified"


def test_rejected_prompt_never_reaches_codegen(setup, monkeypatch):
    fp, npth, compiled = setup
    monkeypatch.setattr(llm, "call", lambda task, parts, schema, **kw: (schema.model_validate(SPEC["10 kHz sine on WAVE_OUT"]), {}))
    ctx = pipeline.run("demo_a", "10 kHz sine on WAVE_OUT", facts_path=fp, netlist_path=npth)
    assert ctx.artifacts["run"].state == "rejected" and "codegen" not in ctx.artifacts and not compiled


def test_run_dir_has_every_artifact(setup, monkeypatch, tmp_path):
    fp, npth, _ = setup
    monkeypatch.setattr(llm, "call", fake_llm([good()]))
    ctx = pipeline.run("demo_a", "1 kHz sine on WAVE_OUT", facts_path=fp, netlist_path=npth)
    d = tmp_path / "runs" / ctx.run_id
    for f in ("source_manifest", "netlist", "device_facts", "board_graph", "subsystems", "spec", "plan", "codegen", "build",
              "report", "run"):
        assert (d / f"{f}.json").exists(), f
    assert (d / "sketch.cpp").exists() and (d / "firmware.hex").exists()
    assert "NOT a VLM parse" in (d / "notes.txt").read_text()
