"""Suggestions on the new paths (28 Nov 2026): an Arduino drawn as a board block (a), an amplifier after the RC filter
(e) and a resistor DAC on port pins (b). Whatever a user types wrong, /suggest must return runnable requests (each one
re-planned deterministically), never only an explanation; /suggest/tips must name the real outputs."""
import base64

import pytest
from fastapi.testclient import TestClient

from cm import llm
from cm.datasheet import service
from cm.errors import ModelUnavailable
from cm.schematic import parse
from tests.fixtures import boards
from tests.fixtures.dac import r2r as ladder
from tests.test_board_block import fake_passes

FACTS = boards.device_facts_fixture()
H = {"X-Demo-Key": "k"}
KNOWN = {"dds_pwm_rc", "hwpwm_t1_mode14", "hwpwm_t2_mode7", "r2r_dds"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_KEY", "k")
    monkeypatch.setenv("BUILD_SIG_KEY", base64.b64encode(b"s" * 32).decode())
    import app as app_mod
    app_mod.LIMITER.state.clear()
    monkeypatch.setattr(service, "LIBRARY_DIR", tmp_path / "lib")
    c = TestClient(app_mod.app)
    real = c.post
    c.post = lambda *a, **k: (app_mod.LIMITER.state.clear(), real(*a, **k))[1]      # many requests per test
    return c


def netlist_of(path, monkeypatch):
    if path == "dac":
        return ladder(), "WAVE_OUT", "dac"
    fake_passes(monkeypatch, amp=(path == "amp"))
    nl, _, _ = parse.parse(b"%PDF-", "application/pdf", FACTS, llm.RunAccount(max_calls=0), use_cache=False, sequential=True)
    return nl, ("SPK" if path == "amp" else "WAVE_OUT"), path


WRONG = ["make something", "1 kHz sine on NOWHERE", "30 kHz sine on {out}", "1 kHz sine on {out}, 3 V peak-to-peak", "sine on {out}",
         "a smooth wave"]


@pytest.mark.parametrize("path", ["board", "amp", "dac"])
@pytest.mark.parametrize("model", ["down", "junk"])
def test_wrong_requests_get_runnable_suggestions(client, monkeypatch, path, model):
    nl, out, _ = netlist_of(path, monkeypatch)
    if model == "down":
        def call(task, parts, schema, **kw):
            raise ModelUnavailable("down")
    else:                                         # a model that proposes things the planner must reject
        from cm.planner import suggest as SG

        def call(task, parts, schema, **kw):
            if task != "SUG":
                raise ModelUnavailable("only the suggestion step has a model here")
            return SG.SugOut.model_validate({"suggestions": [
                {"prompt": f"100 kHz sine on {out}", "why": "too fast"}, {"prompt": "1 kHz sine on D2", "why": "invented pin"},
                {"prompt": f"1 kHz sine on {out}", "why": "ok"}]}), {"model": "junk-test"}
    monkeypatch.setattr(llm, "call", call)
    for typed in WRONG:
        typed = typed.format(out=out)
        body = {"prompt": typed, "outcome": "needs_clarification", "reasons": ["x"], "netlist": nl.dump(),
                "device_facts": FACTS.dump(), "clock_confirmed": True}
        r = client.post("/suggest", json=body, headers=H)
        j = r.json()
        assert r.status_code == 200 and len(j["suggestions"]) >= 2, (path, typed, j)
        assert all(s["checked"]["strategy"] in KNOWN for s in j["suggestions"]), j
        assert not any(s["prompt"].startswith("100 kHz") or "D2" in s["prompt"] for s in j["suggestions"]), j
        for s in j["suggestions"]:               # each one must really run: re-plan it through the real endpoint
            p = client.post("/plan", json={"prompt": s["prompt"], "netlist": nl.dump(), "device_facts": FACTS.dump(),
                                           "clock_confirmed": True}, headers=H).json()
            assert p["state"] == "ready_to_generate", (path, typed, s["prompt"], p["reasons"])


@pytest.mark.parametrize("path", ["board", "amp", "dac"])
def test_tips_name_the_real_outputs(client, monkeypatch, path):
    nl, out, _ = netlist_of(path, monkeypatch)
    t = client.post("/suggest/tips", json={"prompt": "make something", "netlist": nl.dump(), "device_facts": FACTS.dump()}).json()["tips"]
    joined = " ".join(t)
    assert out in joined and "frequency" in joined and "shape" in joined, t
    assert "×" not in joined and "PD" not in joined.replace("PDF", ""), t          # no internal labels in advice
