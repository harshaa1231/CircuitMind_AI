"""Step 4 fault injection (EVAL.md): every way the model service can fail ends in a labelled fallback or a clear
error, never a hang and never a false pass. The real llm.call loop runs; only the provider backend is faked, and
the back-off sleep is patched out so a hang would show as a slow test.

Faults: 503 everywhere, 429 everywhere, malformed JSON, truncated JSON, a network timeout, no key for any provider.
"""
import base64
import time

import pytest
from fastapi.testclient import TestClient

from cm import llm
from cm.errors import ModelOutputInvalid, ModelUnavailable, QuotaExceeded
from tests.fixtures import boards

FACTS = boards.device_facts_fixture()
NL = boards.table_netlist("demo_a")
KEY = "test-demo-key"
H = {"X-Demo-Key": KEY}
CHAIN = [{"provider": "fake", "model_id": "fake-1"}, {"provider": "fake", "model_id": "fake-2"}]


def fault(kind):
    def backend(spec, system, parts, js, mt):
        if kind == "503":
            raise llm._Transient(503)
        if kind == "429":
            raise llm._Transient(429)
        if kind == "timeout":
            raise llm._Transient(599)          # what a dropped/timed-out connection is mapped to
        if kind == "malformed":
            return "this is not json", {}
        if kind == "truncated":
            return '{"sketch": "void setup() {\\n  DDRB |= ', {}
        raise AssertionError(kind)
    return backend


@pytest.fixture
def faulty(monkeypatch, tmp_path):
    from cm import cache as cache_mod
    monkeypatch.setattr(cache_mod, "WRITE_DIR", None)
    monkeypatch.setattr(cache_mod, "LOCAL_DIR", tmp_path / "none")
    monkeypatch.setattr(llm, "SLEEP", lambda s: None)
    monkeypatch.setattr(llm, "_models_for", lambda key: CHAIN)

    def use(kind):
        monkeypatch.setitem(llm.BACKENDS, "fake", fault(kind))
    return use


EXPECT = {"503": ModelUnavailable, "429": QuotaExceeded, "timeout": ModelUnavailable,
          "malformed": ModelOutputInvalid, "truncated": ModelOutputInvalid}


@pytest.mark.parametrize("kind", list(EXPECT))
def test_llm_call_fails_clearly_and_fast(faulty, kind):
    from cm.planner.spec import SpecOut
    faulty(kind)
    run = llm.RunAccount(max_calls=20)
    t0 = time.monotonic()
    with pytest.raises(EXPECT[kind]):
        llm.call("SPEC", ["1 kHz sine"], SpecOut, model_key="text", run=run)
    assert time.monotonic() - t0 < 2.0                       # no hang (back-off patched out, bounded retries)


def test_missing_keys_skip_every_provider_and_fail_clearly(monkeypatch, tmp_path):
    from cm import cache as cache_mod
    from cm.planner.spec import SpecOut
    monkeypatch.setattr(cache_mod, "LOCAL_DIR", tmp_path / "none")
    monkeypatch.setattr(llm, "_models_for", lambda key: [{"provider": "fake", "model_id": "k", "key_env": "NO_SUCH_KEY_ENV"}])
    monkeypatch.delenv("NO_SUCH_KEY_ENV", raising=False)
    with pytest.raises(ModelUnavailable):
        llm.call("SPEC", ["x"], SpecOut, model_key="text", run=llm.RunAccount(max_calls=5))


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_KEY", KEY)
    monkeypatch.setenv("BUILD_SIG_KEY", base64.b64encode(b"s" * 32).decode())
    import app as app_mod
    from cm.datasheet import service
    app_mod.LIMITER.state.clear()
    monkeypatch.setattr(service, "LIBRARY_DIR", tmp_path / "lib")
    return TestClient(app_mod.app)


@pytest.mark.parametrize("kind", list(EXPECT))
def test_every_fault_ends_labelled_never_a_silent_model_answer(client, faulty, kind):
    """The request is planned (the spec falls back to the labelled rules reader), and code generation falls back to
    the labelled deterministic template with the reason: nothing claims to be model output that isn't."""
    faulty(kind)
    t0 = time.monotonic()
    j = client.post("/plan", json={"prompt": "1 kHz sine on WAVE_OUT", "netlist": NL.dump(), "device_facts": FACTS.dump()}, headers=H).json()
    assert j["state"] == "ready_to_generate" and j["spec"]["parsed_by"] == "rules"
    g = client.post("/generate", json={"plan": j["plan"], "device_facts": FACTS.dump()}, headers=H).json()
    assert g["codegen"]["generator"] == "template_fallback" and g["note"].startswith("template fallback (")
    assert g["codegen"]["signature"] is not None                  # the template is checked and signed like any code
    assert time.monotonic() - t0 < 5.0
