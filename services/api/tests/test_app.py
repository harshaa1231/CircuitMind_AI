"""API tests (TESTING_EVAL.md §2 `app`, §6 API auth / input / prompt injection; SECURITY.md §5). Model calls are fakes."""
import base64
import hashlib
import io
import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from cm import llm
from cm.datasheet import service
from tests.fixtures import boards
from tests.test_planner import SPEC

ROOT = Path(__file__).resolve().parents[3]
KEY = "test-demo-key"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_KEY", KEY)
    monkeypatch.setenv("BUILD_SIG_KEY", base64.b64encode(b"s" * 32).decode())
    import app as app_mod
    app_mod.LIMITER.state.clear()
    monkeypatch.setattr(service, "LIBRARY_DIR", tmp_path / "lib")
    return TestClient(app_mod.app)


FACTS = boards.device_facts_fixture()
NL = boards.table_netlist("demo_a")
H = {"X-Demo-Key": KEY}


def spec_llm(prompt):
    def call(task, parts, schema, cache_only=False, **kw):
        from cm.errors import CacheMiss
        if cache_only:
            raise CacheMiss("miss")
        if task == "SPEC":
            return schema.model_validate(SPEC[prompt]), {"model": "fake"}
        from cm.codegen import golden_plans as G, templates
        return schema.model_validate({"sketch": templates.render(G.plan("sine_d9")), "explanations": []}), {"model": "fake"}
    return call


def plan_body(prompt="1 kHz sine on WAVE_OUT", **kw):
    return {"prompt": prompt, "netlist": NL.dump(), "device_facts": FACTS.dump(), **kw}


# ---------- read-only ----------
def test_health_has_no_secrets(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["ok"]
    assert KEY not in r.text and "BUILD_SIG" not in r.text
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_demo_board_allowlist(client):
    assert client.get("/demo/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)
    assert client.get("/demo/etc").status_code == 400
    assert client.get("/demo/demo_a").status_code in (200, 404)          # 404 = honest "not cached yet"


# ---------- auth ----------
def test_no_key_never_reaches_a_model(client, monkeypatch):
    """Passcode is required only where a model is called (CONTRACTS §12). Without it, /plan parses by rules and
    /generate renders the labelled template: 0 model calls, never a live request."""
    seen = []
    def call(task, parts, schema, cache_only=False, **kw):
        from cm.errors import CacheMiss
        seen.append((task, cache_only))
        raise CacheMiss("miss")
    monkeypatch.setattr(llm, "call", call)
    for hdr in ({}, {"X-Demo-Key": "wrong"}):
        r = client.post("/plan", json=plan_body(), headers=hdr)
        j = r.json()
        assert r.status_code == 200 and j["spec"]["parsed_by"] == "rules" and j["cost"]["model_calls"] == 0
        g = client.post("/generate", json={"plan": j["plan"], "device_facts": FACTS.dump()}, headers=hdr).json()
        assert g["codegen"]["generator"] == "template_fallback" and "no demo key" in g["note"]
    assert all(cache_only for _, cache_only in seen)                        # only cache lookups, never a live call
    pdf = b"%PDF-1.7\n"
    r = client.post("/parse/schematic", files={"file": ("a.pdf", pdf, "application/pdf")},
                    data={"datasheet_facts": FACTS.model_dump_json(by_alias=True), "consent_third_party_model": "true"})
    assert r.status_code == 401


def test_quota_on_plan_falls_back_to_rules(client, monkeypatch):
    from cm.errors import QuotaExceeded, quota_message
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(QuotaExceeded(quota_message())))
    j = client.post("/plan", json=plan_body(), headers=H).json()
    assert j["state"] == "ready_to_generate" and j["spec"]["parsed_by"] == "rules" and j["plan"]["dds"]["tuning_word"] == 68719477


def test_plan_with_key(client, monkeypatch):
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    r = client.post("/plan", json=plan_body(), headers=H)
    j = r.json()
    assert r.status_code == 200 and j["state"] == "ready_to_generate" and j["plan"]["dds"]["tuning_word"] == 68719477


# ---------- input validation ----------
def test_upload_limits_and_magic(client):
    big = b"%PDF-" + b"0" * (5 * 1024 * 1024)
    form = {"datasheet_facts": FACTS.model_dump_json(by_alias=True), "consent_third_party_model": "true"}
    r = client.post("/parse/schematic", files={"file": ("a.pdf", big, "application/pdf")}, data=form, headers=H)
    assert r.status_code == 413
    r = client.post("/parse/schematic", files={"file": ("a.pdf", b"MZ\x90\x00 not a pdf", "application/pdf")}, data=form, headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_FILE_TYPE"
    r = client.post("/parse/schematic", files={"file": ("a.pdf", b"%PDF-1.7", "application/pdf")},
                    data={**form, "consent_third_party_model": "false"}, headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "CONSENT_REQUIRED"


def test_prompt_too_long_and_extra_fields(client):
    assert client.post("/plan", json=plan_body(prompt="x" * 501), headers=H).status_code == 422
    assert client.post("/plan", json={**plan_body(), "evil": 1}, headers=H).status_code == 422
    r = client.post("/plan", json={**plan_body(), "netlist": {**NL.dump(), "x": 1}}, headers=H)
    assert r.status_code == 422 and "stack" not in r.text.lower() and "Traceback" not in r.text


def test_client_validation_is_ignored(client, monkeypatch):
    """A client that deletes the IDENTITY_MISMATCH error still gets blocked: the server recomputes it."""
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    nl = boards.table_netlist("demo_c_mismatch").dump()
    nl["validation"] = {"errors": [], "warnings": []}
    r = client.post("/plan", json={**plan_body(), "netlist": nl}, headers=H)
    assert r.json()["state"] == "blocked" and "IDENTITY_MISMATCH" in r.json()["reasons"][0]


def test_tampered_plan_is_409(client, monkeypatch):
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    p = client.post("/plan", json=plan_body(), headers=H).json()["plan"]
    p["dds"]["tuning_word"] += 1
    r = client.post("/generate", json={"plan": p, "device_facts": FACTS.dump()}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "PLAN_TAMPERED"


def test_generate_signs_clean_code_only(client, monkeypatch):
    from cm.security import sign
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    p = client.post("/plan", json=plan_body(), headers=H).json()["plan"]
    cg = client.post("/generate", json={"plan": p, "device_facts": FACTS.dump()}, headers=H).json()["codegen"]
    assert cg["signature"] is not None
    sign.verify(cg["sketch"], cg["signature"], key=b"s" * 32)


def test_injected_asm_is_never_signed(client, monkeypatch):
    """A model response that smuggles .incbin fails SOURCE_POLICY lint → unsigned (SECURITY.md §5 prompt injection)."""
    from cm.codegen import golden_plans as G, templates
    evil = templates.render(G.plan("sine_d9")) + '\nasm(".incbin \\"/proc/self/environ\\"");\n'
    def call(task, parts, schema, cache_only=False, **kw):
        from cm.errors import CacheMiss
        if cache_only:
            raise CacheMiss("miss")
        if task == "SPEC":
            return schema.model_validate(SPEC["1 kHz sine on WAVE_OUT"]), {"model": "fake"}
        return schema.model_validate({"sketch": evil, "explanations": []}), {"model": "fake"}
    monkeypatch.setattr(llm, "call", call)
    p = client.post("/plan", json=plan_body(), headers=H).json()["plan"]
    cg = client.post("/generate", json={"plan": p, "device_facts": FACTS.dump()}, headers=H).json()["codegen"]
    assert cg["signature"] is None and not next(x for x in cg["lint"] if x["rule"] == "SOURCE_POLICY")["pass"]


def test_confirm_sets_human_and_checks_net(client):
    nl = NL.model_copy(deep=True)
    from cm.contracts import F
    next(p for p in nl.components[0].pins if p.number == "23").net = F[str](status="ambiguous", candidates=["BTN_MODE", "NC"])
    r = client.post("/confirm", json={"netlist": nl.dump(), "refdes": "U1", "pin": "23", "net": "BTN_MODE"})
    pin = next(p for p in r.json()["netlist"]["components"][0]["pins"] if p["number"] == "23")
    assert pin["net"]["value"] == "BTN_MODE" and pin["provenance"]["resolved_by"] == "human"
    assert client.post("/confirm", json={"netlist": nl.dump(), "refdes": "U1", "pin": "23", "net": "../../x"}).status_code == 400


# ---------- datasheet upload mode ----------
def test_locate_library_hit_zero_calls(client, monkeypatch, tmp_path):
    service.LIBRARY_DIR.mkdir(parents=True)
    (service.LIBRARY_DIR / f"{'a' * 64}.json").write_text(json.dumps(FACTS.dump()))
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("model called")))
    r = client.post("/parse/datasheet/locate", json={"sha256": "a" * 64, "pages": [{"page": 1, "text": "x"}]})
    assert r.json()["library_hit"] is True


def test_locate_unknown_sha_gives_targets(client):
    pdf = ROOT / "data/datasheets/ATmega328P.pdf"
    with pymupdf.open(pdf) as doc:
        pages = [{"page": i + 1, "text": doc[i].get_text()[:20000]} for i in range(doc.page_count)]
    r = client.post("/parse/datasheet/locate", json={"sha256": "b" * 64, "pages": pages})
    j = r.json()
    assert r.status_code == 200 and j["library_hit"] is False and j["targets"]["pins"] == [12, 91, 97]


def _subset(pages):
    from cm.datasheet.extract import subset_pdf
    return subset_pdf((ROOT / "data/datasheets/ATmega328P.pdf").read_bytes(), pages)


def test_extract_checks_cites_against_server_text(client, monkeypatch):
    """The model 'quotes' text that only a forging client would supply; the cite fails on the server's own text."""
    def call(task, parts, schema, **kw):
        return schema.model_validate({"fields": [
            {"key": "rule:OC_PIN_NEEDS_DDR", "value": "DDR", "quote": "must be set in order to enable the output driver",
             "subset_page": 1, "evidence": "text", "status": "known"},
            {"key": "rule:FASTPWM_OCR_TOP_CONSTANT", "value": "x", "quote": "forged text the client claimed was on the page",
             "subset_page": 1, "evidence": "text", "status": "known"}]}), {"model": "fake"}
    monkeypatch.setattr(llm, "call", call)
    data = _subset([140])
    r = client.post("/parse/datasheet/extract", headers=H, files={"subset": ("s.pdf", data, "application/pdf")},
                    data={"orig_pages": "[140]", "sha256": "c" * 64, "consent_third_party_model": "true"})
    df = r.json()["device_facts"]
    assert [x["id"] for x in df["rules"]] == ["OC_PIN_NEEDS_DDR"] and df["mode"] == "datasheet+atdf"   # an uploaded ATmega328P datasheet is cross-checked with the ATDF
    assert df["rules"][0]["cite"]["page"] == 140


def test_extract_rejects_big_or_active_pdfs(client):
    form = {"orig_pages": json.dumps(list(range(1, 14))), "sha256": "c" * 64, "consent_third_party_model": "true"}
    r = client.post("/parse/datasheet/extract", headers=H, files={"subset": ("s.pdf", _subset(list(range(100, 113))), "application/pdf")}, data=form)
    assert r.status_code == 400 and r.json()["error"]["code"] == "TOO_MANY_PAGES"
    doc = pymupdf.open()
    doc.new_page()
    doc.set_xml_metadata("")
    doc.xref_set_key(doc.pdf_catalog(), "OpenAction", "<</S/JavaScript/JS(app.alert(1))>>")
    js = doc.tobytes()
    r = client.post("/parse/datasheet/extract", headers=H, files={"subset": ("s.pdf", js, "application/pdf")},
                    data={**form, "orig_pages": "[1]"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PDF_ACTIVE_CONTENT"


def test_a_locked_datasheet_is_cut_on_the_server_and_checked_like_any_subset(client, monkeypatch):
    """Microchip's datasheet is permissions-locked, which pdf-lib refuses, so the browser sends the whole file and the
    server cuts the located pages (datasheet path only). The sha256 must match; a password-protected PDF is refused;
    the cut subset is the same bytes the browser path would have produced and gets the same checks."""
    seen = []

    def call(task, parts, schema, **kw):
        seen.append(parts)
        return schema.model_validate({"fields": [
            {"key": "rule:OC_PIN_NEEDS_DDR", "value": "DDR", "quote": "must be set in order to enable the output driver",
             "subset_page": 1, "evidence": "text", "status": "known"}]}), {"model": "fake"}
    monkeypatch.setattr(llm, "call", call)
    full = (ROOT / "data/datasheets/ATmega328P.pdf").read_bytes()
    with pymupdf.open(stream=full, filetype="pdf") as d:
        assert d.metadata["encryption"] and not d.needs_pass             # the real file: RC4 permissions lock, empty user password
    sha = hashlib.sha256(full).hexdigest()
    form = {"orig_pages": "[140]", "sha256": sha, "consent_third_party_model": "true"}
    r = client.post("/parse/datasheet/extract", headers=H, files={"whole": ("d.pdf", full, "application/pdf")}, data=form)
    assert r.status_code == 200, r.text
    assert r.json()["device_facts"]["rules"][0]["cite"]["page"] == 140
    same = client.post("/parse/datasheet/extract", headers=H, files={"subset": ("s.pdf", _subset([140]), "application/pdf")}, data=form)
    assert seen[0] == seen[1]                                    # the model got exactly what the browser path sends
    assert same.json()["device_facts"]["rules"] == r.json()["device_facts"]["rules"]
    r = client.post("/parse/datasheet/extract", headers=H, files={"whole": ("d.pdf", full, "application/pdf")},
                    data={**form, "sha256": "d" * 64})
    assert r.json()["error"]["code"] == "SHA_MISMATCH"
    r = client.post("/parse/datasheet/extract", headers=H, files={"whole": ("d.pdf", full, "application/pdf")},
                    data={**form, "orig_pages": json.dumps(list(range(1, 14)))})
    assert r.json()["error"]["code"] == "BAD_PAGES"
    r = client.post("/parse/datasheet/extract", headers=H, data=form)
    assert r.json()["error"]["code"] == "BAD_FILE"
    doc = pymupdf.open()
    doc.new_page()
    pw = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="o")
    r = client.post("/parse/datasheet/extract", headers=H, files={"whole": ("d.pdf", pw, "application/pdf")},
                    data={**form, "orig_pages": "[1]", "sha256": hashlib.sha256(pw).hexdigest()})
    assert r.json()["error"]["code"] == "PDF_ENCRYPTED"
    assert client.post("/parse/datasheet/extract", files={"whole": ("d.pdf", full, "application/pdf")}, data=form).status_code == 401


def test_quota_exhausted_is_429_with_friendly_message(client, monkeypatch):
    from cm.errors import QuotaExceeded, quota_message
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(QuotaExceeded(quota_message())))
    r = client.post("/parse/schematic", headers=H, files={"file": ("a.pdf", b"%PDF-1.7 x", "application/pdf")},
                    data={"datasheet_facts": FACTS.model_dump_json(by_alias=True), "consent_third_party_model": "true"})
    e = r.json()["error"]
    assert r.status_code == 429 and e["code"] == "QUOTA_EXCEEDED" and "IST" in e["message"] and "PT)" in e["message"]
    assert "demo boards below run from cache" in e["message"] and "Traceback" not in r.text


def test_rate_limit(client):
    import app as app_mod
    app_mod.LIMITER.state["testclient"] = (0, __import__("time").monotonic())
    assert client.post("/confirm", json={}).status_code == 429


def test_generate_refuses_without_signing_key(client, monkeypatch):
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    p = client.post("/plan", json=plan_body(), headers=H).json()["plan"]
    monkeypatch.delenv("BUILD_SIG_KEY")
    r = client.post("/generate", json={"plan": p, "device_facts": FACTS.dump()}, headers=H)
    assert r.status_code == 503 and r.json()["error"]["code"] == "SIGNING_KEY_MISSING"


def test_unknown_route_uses_error_shape(client):
    r = client.get("/nope/..%2f..%2fetc%2fpasswd")
    assert r.status_code == 404 and r.json()["error"]["code"] == "HTTP_404"


def test_plan_offers_and_applies_the_external_rc_option(client, monkeypatch):
    """A sine on a raw pin of a board with no RC node: /plan asks (option a / b) and says option b is available;
    re-POSTing with assume_external_rc plans it, labelled assumed (the UI's "Choose b" button)."""
    from cm.errors import QuotaExceeded, quota_message
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(QuotaExceeded(quota_message())))
    from cm import config
    nl = json.loads((config.DATA / "demo_cache/real_uno_r3/netlist.json").read_text())     # the committed Uno VLM parse
    body = {"prompt": "1 kHz sine on D9", "netlist": nl, "device_facts": FACTS.dump()}
    j = client.post("/plan", json=body, headers=H).json()
    assert j["state"] == "needs_confirmation" and j["assume_external_option"] is True
    assert [o[:2] for o in j["spec"]["clarification"]["options"]] == ["a)", "b)"]
    j = client.post("/plan", json={**body, "assume_external_rc": {"r_ohm": 1000, "c_f": 1e-7}}, headers=H).json()
    assert j["state"] == "ready_to_generate" and j["plan"]["rc"]["source"] == "assumed_external"
    assert j["assume_external_option"] is False


def test_result_store_is_off_by_default_and_keeps_answers_when_configured(monkeypatch, tmp_path):
    """Default: the API never writes model answers. With CM_RESULT_STORE (Modal volume), validated answers are
    kept under the store, the commit hook runs after each write, and a consented live parse uses the cache so a
    retry resumes (SECURITY.md §4.2 LLM02; infra/modal/api.py)."""
    import importlib
    import sys
    from cm import cache
    monkeypatch.delenv("CM_RESULT_STORE", raising=False)
    sys.modules.pop("app", None)
    import app as app_mod
    assert app_mod.RESULT_STORE is None and cache.WRITE_DIR is None
    monkeypatch.setenv("CM_RESULT_STORE", str(tmp_path))
    app_mod = importlib.reload(app_mod)
    try:
        assert cache.WRITE_DIR == tmp_path / "llm" and cache.LOCAL_DIR == tmp_path / "llm"
        commits = []
        monkeypatch.setattr(cache, "ON_PUT", lambda: commits.append(1))
        c = cache.Cache()
        c.put("k" * 64, {"answer": 1})
        assert c.get("k" * 64) == {"answer": 1} and commits == [1]
        assert not list(tmp_path.rglob("*.pdf"))                     # answers only, never input files
    finally:
        monkeypatch.delenv("CM_RESULT_STORE")
        importlib.reload(app_mod)
        cache.LOCAL_DIR = cache.config.ROOT / ".cache" / "llm"
    assert cache.WRITE_DIR is None


def test_public_live_budget_needs_no_key_and_stops_at_the_caps(client, monkeypatch, tmp_path):
    """PUBLIC_LIVE_PER_DAY > 0: visitors make live model calls with no key, up to the per-IP and daily caps
    (persisted in the result store); then a friendly 429. With the budget off, the demo key is required (401)."""
    from cm import api_support as A
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    monkeypatch.setattr(A, "BUDGET", A.LiveBudget())
    monkeypatch.setenv("PUBLIC_LIVE_PER_DAY", "3")
    monkeypatch.setenv("PUBLIC_LIVE_PER_IP", "2")
    monkeypatch.setenv("CM_RESULT_STORE", str(tmp_path))
    req = lambda: type("R", (), {"headers": {}, "client": type("C", (), {"host": "1.2.3.4"})()})()   # noqa: E731
    assert A.live_ok(req()) and A.live_ok(req())
    assert not A.live_ok(req())                                     # per-IP cap
    other = type("R", (), {"headers": {}, "client": type("C", (), {"host": "5.6.7.8"})()})()
    assert A.live_ok(other) and not A.live_ok(other)                # daily total cap (3)
    usage = json.loads(next(tmp_path.glob("usage/*.json")).read_text())
    assert usage["total"] == 3 and "1.2.3.4" not in json.dumps(usage)  # IPs stored only as hashes
    import pytest as _pt
    with _pt.raises(A.APIError) as e:
        A.require_live(req())
    assert e.value.status_code == 429 and e.value.detail["error"]["code"] == "PUBLIC_LIVE_SPENT"
    monkeypatch.setenv("PUBLIC_LIVE_PER_DAY", "0")
    with _pt.raises(A.APIError) as e:
        A.require_live(req())
    assert e.value.status_code == 401


def test_async_jobs_return_202_then_the_same_result_and_keep_errors(client, monkeypatch):
    """Modal caps a web request at 150 s, so slow endpoints accept ?async=1 and the browser polls /jobs/{id}
    (cm/jobs.py, cm/jobwork.py). The polled result equals the synchronous one and lists its model calls (cached
    or live, which model); an error keeps its status and body; Stop cancels server-side; progress is in plain
    words; ids are unguessable and unknown ids are 404."""
    import threading
    import time
    from cm import jobs, jobwork
    from cm.api_support import APIError
    monkeypatch.setattr(jobs, "BACKEND", jobs.ThreadBackend())
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    p = client.post("/plan", json=plan_body(), headers=H).json()["plan"]
    body = {"plan": p, "device_facts": FACTS.dump()}
    sync = client.post("/generate", json=body, headers=H).json()

    def poll(jid):
        for _ in range(200):
            j = client.get(f"/jobs/{jid}").json()
            if j["status"] != "running":
                return j
            time.sleep(0.02)
        return j
    r = client.post("/generate?async=1", json=body, headers=H)
    assert r.status_code == 202 and len(r.json()["job_id"]) >= 20
    j = poll(r.json()["job_id"])
    assert j["status"] == "done" and j["result"]["codegen"]["sketch"] == sync["codegen"]["sketch"]
    assert "calls" in j["result"] and isinstance(j["result"]["calls"], list)

    def boom(payload, run):
        raise APIError(429, "PUBLIC_LIVE_SPENT", "spent", "quota")
    started = threading.Event()

    def slow(payload, run):
        run.event(task="B2", model="gemini-3.6-flash", phase="trying", n=1, of=5, attempt=1)
        run.event(task="B2", model="gemini-3.6-flash", status=503, ms=900, n=1, of=5)
        run.event(task="B2", model="gemini-3.6-flash", status=429, ms=100, n=1, of=5)
        run.event(task="B2", model="gemma-4-26b-a4b-it", phase="trying", n=3, of=5, attempt=1)
        started.set()
        for _ in range(500):
            if run.cancelled.is_set():
                from cm.errors import RunCancelled
                raise RunCancelled("stopped")
            time.sleep(0.01)
        return {"never": True}
    monkeypatch.setitem(jobwork.KINDS, "boom", boom)
    monkeypatch.setitem(jobwork.KINDS, "slow", slow)
    e = poll(jobs.start("boom", {}))
    assert e["status"] == "error" and e["http"] == 429 and e["error"] == {"code": "PUBLIC_LIVE_SPENT", "message": "spent", "stage": "quota"}
    jid = jobs.start("slow", {})
    assert started.wait(5)
    running = client.get(f"/jobs/{jid}").json()
    lines = " | ".join(running["progress"])
    assert running["status"] == "running" and "reading the nets: asking gemini-3.6-flash" in lines
    assert "overloaded (503)" in lines and "out of free quota today (429), trying the next model" in lines
    assert "asking gemma-4-26b-a4b-it, 3 of 5" in lines
    assert client.post(f"/jobs/{jid}/cancel").json() == {"cancelled": True}
    assert poll(jid)["error"]["code"] == "CANCELLED"
    assert client.get("/jobs/AAAAAAAAAAAAAAAAAAAAAA").status_code == 404
    assert client.post("/jobs/AAAAAAAAAAAAAAAAAAAAAA/cancel").status_code == 404
    assert client.get("/jobs/..%2F..%2Fetc").status_code == 404

def test_suggest_shows_only_what_the_planner_accepts(client, monkeypatch):
    """The model proposes; the deterministic planner decides (cm/planner/suggest.py). A feasible fix is returned with
    the planner's own pin and strategy; an infeasible one (10 kHz analog), an invented pin, markup and a duplicate
    of the original request are dropped. The model only ever sees text: request, reason, outputs, limits."""
    from cm.planner import suggest as SG
    seen = {}

    def fake_call(task, parts, schema, **kw):
        if task == "SUG":
            seen["text"] = parts[0]
            return SG.SugOut.model_validate({"suggestions": [
                {"prompt": "2 kHz sine on WAVE_OUT", "why": "the highest analog frequency this RC allows"},
                {"prompt": "10 kHz sine on WAVE_OUT", "why": "too fast, must be dropped"},
                {"prompt": "1 kHz sine on D7", "why": "invented pin, must be dropped"},
                {"prompt": "<script>alert(1)</script> 1 kHz sine", "why": "markup, must be dropped"},
                {"prompt": "10 kHz square wave, 50% duty, on D9", "why": "square can go faster"}]}), {"model": "groq-test"}
        return spec_llm("1 kHz sine on WAVE_OUT")(task, parts, schema, **kw)
    monkeypatch.setattr(llm, "call", fake_call)
    body = {"prompt": "10 kHz sine on WAVE_OUT", "outcome": "rejected", "reasons": ["10000 Hz is outside the analog range"],
            "netlist": NL.dump(), "device_facts": FACTS.dump()}
    r = client.post("/suggest", json=body, headers=H)
    j = r.json()
    assert r.status_code == 200 and j["model"] == "groq-test"
    got = {s["prompt"]: s["checked"] for s in j["suggestions"]}
    assert list(got)[:2] == ["2 kHz sine on WAVE_OUT", "10 kHz square wave, 50% duty, on D9"]   # the model's valid ones first
    assert len(got) == 3 and all(v["strategy"] for v in got.values())       # a board-derived request fills the third slot
    assert got["2 kHz sine on WAVE_OUT"]["strategy"] == "dds_pwm_rc" and got["10 kHz square wave, 50% duty, on D9"]["pin"] == "D9"
    assert "%PDF" not in seen["text"] and "WAVE_OUT" in seen["text"]                 # text only, never file bytes
    assert client.post("/suggest", json={**body, "evil": 1}, headers=H).status_code == 422
    assert client.post("/suggest", json={**body, "reasons": ["x" * 401]}, headers=H).status_code == 422


def test_suggestions_still_come_when_the_model_fails_and_tips_say_whats_missing(client, monkeypatch):
    """No model (quota, a bad key): the board's own requests are still offered, each checked by the planner. The tips
    endpoint needs no model and no key, and names exactly what the request lacks for this board."""
    from cm.errors import ModelUnavailable
    def no_model(task, parts, schema, **kw):
        raise ModelUnavailable("down")
    monkeypatch.setattr(llm, "call", no_model)
    body = {"prompt": "make it beep", "outcome": "needs_clarification", "reasons": [], "netlist": NL.dump(), "device_facts": FACTS.dump()}
    j = client.post("/suggest", json=body, headers=H).json()
    assert j["suggestions"] and all(s["checked"]["strategy"] for s in j["suggestions"])
    assert any("WAVE_OUT" in s["prompt"] for s in j["suggestions"])
    t = client.post("/suggest/tips", json={"prompt": "make it beep", "netlist": NL.dump(), "device_facts": FACTS.dump()}).json()["tips"]
    assert any("shape" in x for x in t) and any("frequency" in x for x in t) and any("Name the output" in x for x in t)
    t2 = client.post("/suggest/tips", json={"prompt": "1 kHz sine on WAVE_OUT, 1 V peak-to-peak", "netlist": NL.dump(),
                                             "device_facts": FACTS.dump()}).json()["tips"]
    assert any(x.startswith("Remove an amplitude") for x in t2)


def test_run_logs_are_metadata_only(client, monkeypatch, tmp_path):
    """Step 7: JSON-line run logs carry the step, models, live/cached calls, fallbacks, state and verdict, never the
    prompt, file contents or keys; the browser's verdict report accepts fixed fields only; the run id joins lines."""
    import json as _json
    monkeypatch.setenv("CM_RUNLOG_DIR", str(tmp_path))
    monkeypatch.setattr(llm, "call", spec_llm("1 kHz sine on WAVE_OUT"))
    hdr = {**H, "X-Run-Id": "ui_abc123"}
    client.post("/plan", json=plan_body(prompt="1 kHz sine on WAVE_OUT"), headers=hdr)
    ok = client.post("/runlog", json={"run": "ui_abc123", "mode": "live", "board": "upload", "verdict": "PASS",
                                      "elapsed_ms": 1234, "human_confirmations": 0})
    assert ok.status_code == 200
    bad = client.post("/runlog", json={"run": "ui_abc123", "mode": "live", "board": "my secret board", "verdict": "PASS", "elapsed_ms": 1})
    assert bad.status_code == 422
    assert client.post("/runlog", json={"run": "x", "mode": "live", "board": "upload", "verdict": "PASS", "elapsed_ms": 1}).status_code == 422
    lines = [_json.loads(x) for f in tmp_path.glob("*.jsonl") for x in f.read_text().splitlines()]
    events = {r["event"]: r for r in lines}
    assert events["plan"]["run"] == "ui_abc123" and events["plan"]["state"] == "ready_to_generate"
    assert events["verdict"] == {**events["verdict"], "verdict": "PASS", "board": "upload", "elapsed_ms": 1234}
    text = "\n".join(f.read_text() for f in tmp_path.glob("*.jsonl"))
    assert "1 kHz sine" not in text and KEY not in text and "%PDF" not in text


def test_a_visitors_own_gemini_key_is_used_for_their_run_only_and_never_kept(client, monkeypatch, tmp_path, capsys):
    """X-User-Gemini-Key (SECURITY.md §4.3): format-checked; used for that request's and its jobs' Gemini calls; lets a
    run go ahead with the public budget off; never in the job record, progress, run log or saved answers."""
    import time
    from cm import cache as cache_mod, jobs
    monkeypatch.setenv("PUBLIC_LIVE_PER_DAY", "0")
    monkeypatch.setenv("CM_RUNLOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(cache_mod, "WRITE_DIR", tmp_path / "c")
    monkeypatch.setattr(jobs, "BACKEND", jobs.ThreadBackend())
    key = "AIza" + "Q" * 35
    seen = []

    def fake(spec, system, parts, schema, max_tokens):
        seen.append(llm.USER_GEMINI_KEY.get())
        return '{"shape": {"value": "sine", "status": "known"}, "freq_hz": {"value": 1000, "status": "known"}, ' \
               '"duty_pct": {"status": "unknown"}, "output_net": {"value": "WAVE_OUT", "status": "known"}}', {}
    monkeypatch.setitem(llm.BACKENDS, "gemini", fake)
    monkeypatch.setattr(llm, "_models_for", lambda k: [{"provider": "gemini", "model_id": "m"}])
    for ok_shape in ("AQ.Ab8RN6" + "x" * 40, "AIza" + "Q" * 35):
        assert llm.USER_KEY_RX.match(ok_shape)
    bad = client.post("/plan", json=plan_body(), headers={"X-User-Gemini-Key": "not a key; drop table"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "BAD_USER_KEY"
    r = client.post("/plan", json=plan_body(), headers={"X-User-Gemini-Key": key})
    assert r.status_code == 200 and r.json()["spec"]["parsed_by"] == "model" and seen == [key]
    assert llm.USER_GEMINI_KEY.get() is None                              # reset after the request
    # a job (code generation) started with the key uses it in its own thread, and the record never holds it
    j = client.post("/generate?async=1", json={"plan": r.json()["plan"], "device_facts": FACTS.dump()},
                    headers={"X-User-Gemini-Key": key})
    assert j.status_code == 202
    for _ in range(200):
        st = client.get(f"/jobs/{j.json()['job_id']}").json()
        if st["status"] != "running":
            break
        time.sleep(0.02)
    logs = list((tmp_path / "log").glob("*"))
    blobs = [json.dumps(st), capsys.readouterr().out] + [p.read_text() for p in logs] \
        + [p.read_text() for p in (tmp_path / "c").glob("*")]
    assert logs and len(blobs) >= 3                                          # the check really looked at something
    assert all(key not in b for b in blobs)
    assert seen[-1] == key


def test_a_suggestion_is_kept_while_the_board_still_has_a_question_open(client, monkeypatch):
    """Owner's live test (25 Nov 2026): the Uno R3's clock is untraced, so every suggestion failed the board check and
    none was shown. A complete request is now kept, and says what the board will still ask."""
    from cm.errors import ModelUnavailable
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(ModelUnavailable("down")))
    d = NL.dump()
    d["components"] = [c for c in d["components"] if c["refdes"] != "Y1"]         # the clock can't be traced
    body = {"prompt": "make it beep", "outcome": "needs_clarification", "reasons": [], "netlist": d, "device_facts": FACTS.dump()}
    j = client.post("/suggest", json=body, headers=H).json()
    assert j["suggestions"] and all("confirm the 16 MHz clock" in s["checked"]["then"] for s in j["suggestions"])
    j2 = client.post("/suggest", json={**body, "clock_confirmed": True}, headers=H).json()
    assert j2["suggestions"] and all(not s["checked"]["then"] for s in j2["suggestions"])
