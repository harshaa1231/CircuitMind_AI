"""cm.llm (TESTING_EVAL.md §2): cache hit has no network; budget enforced; invalid JSON → retry → error; 429 → QuotaExceeded."""
import pytest
from pathlib import Path
from pydantic import BaseModel

from cm import llm
from cm.cache import Cache
from cm.errors import CallBudgetExceeded, ModelOutputInvalid, QuotaExceeded


class Out(BaseModel):
    answer: str


@pytest.fixture
def fake(monkeypatch, tmp_path):
    calls = []
    script = []

    def backend(spec, system, parts, schema, max_tokens):
        calls.append(parts)
        r = script.pop(0)
        if isinstance(r, int):
            raise llm._Transient(r)
        return r, {"tokens_in": 10, "tokens_out": 5}
    monkeypatch.setitem(llm.BACKENDS, "gemini", backend)
    monkeypatch.setattr(llm, "SLEEP", lambda s: None)
    monkeypatch.setattr(llm, "_models_for", lambda k: [{"provider": "gemini", "model_id": "test-model"}])
    return calls, script, Cache(read_dirs=[tmp_path], write_dir=tmp_path)


def test_cache_hit_makes_no_network_call(fake):
    calls, script, cache = fake
    script += ['{"answer": "42"}']
    run = llm.RunAccount()
    a, m1 = llm.call("SPEC", ["q"], Out, model_key="text", run=run, cache=cache)
    b, m2 = llm.call("SPEC", ["q"], Out, model_key="text", run=run, cache=cache)
    assert a == b and len(calls) == 1 and m2["cached"] and run.cache_hits == 1 and run.model_calls == 1


def test_cache_key_depends_on_bytes(fake):
    calls, script, cache = fake
    script += ['{"answer": "1"}', '{"answer": "2"}']
    run = llm.RunAccount()
    llm.call("A", [(b"%PDF-1", "application/pdf")], Out, model_key="schematic", run=run, cache=cache)
    llm.call("A", [(b"%PDF-2", "application/pdf")], Out, model_key="schematic", run=run, cache=cache)
    assert len(calls) == 2


def test_parts_sent_unchanged(fake):
    calls, script, cache = fake
    script += ['{"answer": "x"}']
    data = b"%PDF-1.7 exact bytes \x00\xff"
    llm.call("A", [(data, "application/pdf"), "text"], Out, model_key="schematic", run=llm.RunAccount(), cache=cache)
    assert calls[0][0] == (data, "application/pdf")


def test_invalid_json_retries_once_then_errors(fake):
    calls, script, cache = fake
    script += ["not json", '{"wrong": 1}']
    with pytest.raises(ModelOutputInvalid):
        llm.call("SPEC", ["q"], Out, model_key="text", run=llm.RunAccount(), cache=cache)
    assert len(calls) == 2


def test_invalid_then_valid(fake):
    calls, script, cache = fake
    script += ["{", '{"answer": "ok"}']
    obj, _ = llm.call("SPEC", ["q"], Out, model_key="text", run=llm.RunAccount(), cache=cache)
    assert obj.answer == "ok"


def test_budget_enforced(fake):
    calls, script, cache = fake
    script += ['{"answer": "a"}', '{"answer": "b"}']
    run = llm.RunAccount(max_calls=1)
    llm.call("SPEC", ["q1"], Out, model_key="text", run=run, cache=cache)
    with pytest.raises(CallBudgetExceeded):
        llm.call("SPEC", ["q2"], Out, model_key="text", run=run, cache=cache)


def test_429_moves_on_without_retrying_then_quota_exceeded(fake):
    """429 = this model's daily quota is gone: no backoff retries on it (each would fail the same way)."""
    calls, script, cache = fake
    script += [429]
    with pytest.raises(QuotaExceeded):
        llm.call("SPEC", ["q"], Out, model_key="text", run=llm.RunAccount(), cache=cache)
    assert len(calls) == 1


def test_503_retries_once_then_moves_on(fake):
    """One short retry per model, then the next model (25 Nov 2026: long waits on an overloaded model cost minutes)."""
    calls, script, cache = fake
    script += [503, '{"answer": "ok"}']
    obj, _ = llm.call("SPEC", ["q"], Out, model_key="text", run=llm.RunAccount(), cache=cache)
    assert obj.answer == "ok" and len(calls) == 2 and llm.BACKOFF == (3,)


def test_fallback_chain_on_429(monkeypatch, tmp_path):
    seen = []
    def backend(spec, system, parts, schema, max_tokens):
        seen.append(spec["model_id"])
        if spec["model_id"] == "m1":
            raise llm._Transient(429)
        return '{"answer": "from m2"}', {}
    monkeypatch.setitem(llm.BACKENDS, "gemini", backend)
    monkeypatch.setattr(llm, "_models_for", lambda k: [{"provider": "gemini", "model_id": "m1"}, {"provider": "gemini", "model_id": "m2"}])
    run = llm.RunAccount()
    obj, meta = llm.call("A", ["q"], Out, model_key="schematic", run=run, cache=Cache(read_dirs=[tmp_path], write_dir=tmp_path))
    assert obj.answer == "from m2" and seen == ["m1", "m2"] and run.answered_by["A"] == "m2" and meta["model"] == "m2"


def test_schema_is_inlined():
    s = llm.inline_schema(Out)
    assert "$defs" not in s and s["properties"]["answer"]["type"] == "string"


def test_cache_only_never_calls_the_model(fake):
    from cm.errors import CacheMiss
    calls, script, cache = fake
    with pytest.raises(CacheMiss):
        llm.call("SPEC", ["q"], Out, model_key="text", run=llm.RunAccount(), cache=cache, cache_only=True)
    assert calls == []


def test_quota_message_names_the_reset_time():
    from datetime import datetime, timezone
    from cm.errors import quota_message
    m = quota_message(datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc))      # 04:00 PT / 17:30 IST
    assert m == ("Live parsing is out of free quota until 13:30 IST tomorrow (00:00 PT); "
                 "the demo boards below run from cache.")


def test_all_models_429_raises_friendly_quota(monkeypatch, tmp_path):
    monkeypatch.setitem(llm.BACKENDS, "gemini", lambda *a: (_ for _ in ()).throw(llm._Transient(429)))
    monkeypatch.setattr(llm, "_models_for", lambda k: [{"provider": "gemini", "model_id": "m1"}, {"provider": "gemini", "model_id": "m2"}])
    with pytest.raises(QuotaExceeded, match="out of free quota until .* IST .* PT"):
        llm.call("A", ["q"], Out, model_key="schematic", run=llm.RunAccount(), cache=Cache(read_dirs=[tmp_path], write_dir=tmp_path))


def test_model_rejecting_request_falls_to_next(monkeypatch, tmp_path):
    from cm.errors import ModelUnavailable
    def backend(spec, *a):
        if spec["model_id"] == "m1":
            raise ModelUnavailable("model request rejected (400)")
        return '{"answer": "m2"}', {}
    monkeypatch.setitem(llm.BACKENDS, "gemini", backend)
    monkeypatch.setattr(llm, "_models_for", lambda k: [{"provider": "gemini", "model_id": "m1"}, {"provider": "gemini", "model_id": "m2"}])
    obj, _ = llm.call("A", ["q"], Out, model_key="schematic", run=llm.RunAccount(), cache=Cache(read_dirs=[tmp_path], write_dir=tmp_path))
    assert obj.answer == "m2"


def test_network_drop_is_transient(monkeypatch, tmp_path):
    class RemoteProtocolError(Exception):
        pass
    seen = []
    def backend(spec, *a):
        seen.append(spec["model_id"])
        if len(seen) == 1:
            raise llm._Transient(599) if llm._is_network_error(RemoteProtocolError()) else RemoteProtocolError()
        return '{"answer": "ok"}', {}
    monkeypatch.setitem(llm.BACKENDS, "gemini", backend)
    monkeypatch.setattr(llm, "SLEEP", lambda s: None)
    monkeypatch.setattr(llm, "_models_for", lambda k: [{"provider": "gemini", "model_id": "m1"}])
    obj, _ = llm.call("A", ["q"], Out, model_key="schematic", run=llm.RunAccount(), cache=Cache(read_dirs=[tmp_path], write_dir=tmp_path))
    assert obj.answer == "ok" and len(seen) == 2


def test_schematic_model_override_has_no_fallback(monkeypatch):
    monkeypatch.setenv("CM_SCHEMATIC_MODEL", "gemma-4-26b-a4b-it")
    assert [m["model_id"] for m in llm._models_for("schematic")] == ["gemma-4-26b-a4b-it"]


def test_only_validated_answers_are_cached_and_one_can_be_purged(tmp_path, monkeypatch):
    """Step 3: a malformed model answer (twice) is never written to the cache; a valid one is, keyed by its inputs,
    holding the response only (no input bytes); `cache.purge(key)` removes exactly that entry."""
    from pydantic import BaseModel
    from cm import cache as cache_mod, llm
    from cm.errors import ModelOutputInvalid

    class Out(BaseModel):
        x: int
    monkeypatch.setattr(cache_mod, "WRITE_DIR", tmp_path)
    monkeypatch.setattr(cache_mod, "LOCAL_DIR", tmp_path)
    monkeypatch.setattr(llm, "_models_for", lambda key: [{"provider": "fake", "model_id": "m1"}])
    answers = iter(['{"x": "not an int"}', "{broken", '{"x": 7}'])
    monkeypatch.setitem(llm.BACKENDS, "fake", lambda spec, system, parts, js, mt: (next(answers), {}))
    run = llm.RunAccount(max_calls=10)
    secret_input = (b"%PDF-1.7 SECRET-SCHEMATIC-BYTES", "application/pdf")
    import pytest
    with pytest.raises(ModelOutputInvalid):
        llm.call("SPEC", [secret_input], Out, model_key="text", run=run)
    assert list(tmp_path.glob("*.json")) == []                     # invalid twice: nothing cached
    obj, meta = llm.call("SPEC", [secret_input, "again"], Out, model_key="text", run=run)
    files = list(tmp_path.glob("*.json"))
    assert obj.x == 7 and len(files) == 1 and files[0].stem == meta["key"]
    assert b"SECRET-SCHEMATIC-BYTES" not in files[0].read_bytes()   # answers only, never the uploaded file
    assert cache_mod.purge(meta["key"], dirs=[tmp_path]) == [files[0]] and not files[0].exists()
    with pytest.raises(ValueError):
        cache_mod.purge("../../etc/passwd", dirs=[tmp_path])


def test_a_claude_own_key_routes_every_step_to_claude_and_a_gemini_key_does_not():
    tok = llm.USER_GEMINI_KEY.set("sk-ant-" + "x" * 90)
    try:
        assert llm._models_for("schematic") == llm.CLAUDE_CHAIN and llm._models_for("text") == llm.CLAUDE_CHAIN
    finally:
        llm.USER_GEMINI_KEY.reset(tok)
    tok = llm.USER_GEMINI_KEY.set("AQ.Ab8RN6" + "x" * 40)
    try:
        assert llm._models_for("schematic")[0]["provider"] == "gemini"
    finally:
        llm.USER_GEMINI_KEY.reset(tok)
    schema = llm._claude_schema({"type": "object", "properties": {"title": {"type": "string", "maxLength": 3}}})
    assert schema == {"type": "object", "properties": {"title": {"type": "string"}}, "additionalProperties": False, "required": ["title"]}


def test_a_pasted_key_uses_only_its_own_provider_and_a_weak_haiku_reading_is_redone_on_sonnet():
    from cm import jobwork
    from tests.fixtures import boards
    tok = llm.USER_GEMINI_KEY.set("AQ.Ab8RN6" + "x" * 40)
    try:
        assert {c["provider"] for c in llm._models_for("text")} == {"gemini"}          # no shared Groq/OpenRouter
        assert {c["provider"] for c in llm._models_for("suggest")} == {"gemini"}
    finally:
        llm.USER_GEMINI_KEY.reset(tok)
    tok = llm.USER_GEMINI_KEY.set("sk-ant-" + "x" * 90)
    try:
        assert {c["provider"] for k in ("schematic", "datasheet", "triage", "text", "suggest") for c in llm._models_for(k)} == {"anthropic"}
    finally:
        llm.USER_GEMINI_KEY.reset(tok)
    nl = boards.table_netlist("demo_a")
    assert not jobwork.weak_reading(nl)
    d = nl.dump()
    for c in d["components"]:
        if c["refdes"] == "U1":
            for p in c["pins"][:12]:
                p["net"] = {"status": "unknown"}
    assert jobwork.weak_reading(type(nl).model_validate(d))


def test_the_parallel_schematic_passes_see_the_visitors_key(monkeypatch):
    """Bug found on the public site (25 Nov 2026): with a Claude key, Pass A ran on Claude but the parallel B1/B2 passes
    ran on Gemini, because worker threads start with empty context variables."""
    from cm.schematic import parse
    seen = []
    monkeypatch.setattr(parse, "_timed", lambda run, k, f: seen.append((k, llm.USER_GEMINI_KEY.get(), llm._models_for("schematic")[0]["provider"])))
    import concurrent.futures as cf
    tok = llm.USER_GEMINI_KEY.set("sk-ant-" + "x" * 90)
    try:
        with cf.ThreadPoolExecutor(max_workers=2) as pool:             # the same submit form parse.parse uses
            import contextvars
            for k in ("B1:mcu", "B2"):
                pool.submit(contextvars.copy_context().run, parse._timed, None, k, None).result()
    finally:
        llm.USER_GEMINI_KEY.reset(tok)
    assert [x[2] for x in seen] == ["anthropic", "anthropic"]
    src = (Path(parse.__file__)).read_text()
    assert "pool.submit(contextvars.copy_context().run, _timed" in src            # parse.parse really uses it
