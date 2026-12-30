"""circuitmind-api: FastAPI, stateless (CONTRACTS.md §12; BACKEND_SPEC.md §10; SECURITY.md §4.3).

There is NO compile endpoint here: compiling lives only in services/build (SECURITY.md §4.1).
Model calls need X-Demo-Key or a unit of the public daily budget (PUBLIC_LIVE_PER_DAY), except when the answer is
already in the committed demo cache.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from cm import cache as cache_mod, config, jobs, jobwork, llm, runlog
from cm.uploads import MAX_UPLOAD
from cm.api_support import (BOARDS, MAX_DATASHEET, APIError, RateLimiter, check_net, check_subset_pdf, read_upload, subset_locked_pdf,
                            require_live, revalidate_netlist, revalidate_plan)
from cm.codegen import generate as gen
from cm.contracts import Codegen, DeviceFacts, F, Netlist, Plan, Provenance, Report, Build, Subsystems
from cm.errors import CacheMiss, CMError
from cm.graph import build as graph_build, subsystems as subs_mod
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod
from cm.repair import from_build, from_lint, from_report
from cm.schematic import identity, router

# Model-answer store (SECURITY.md §4.2 LLM02, DEPLOY.md Modal). Default: the API never writes (read-only bundle).
# With CM_RESULT_STORE (the Modal results volume) the API keeps validated model ANSWERS (never files or prompts),
# filed under sha256(task, prompt version, model, schema, every input's bytes): only someone holding the identical
# inputs can hit an entry, a retry resumes where it stopped, and entries expire after RETENTION_DAYS.
RESULT_STORE = os.environ.get("CM_RESULT_STORE")
if RESULT_STORE:
    cache_mod.LOCAL_DIR = Path(RESULT_STORE) / "llm"
    cache_mod.WRITE_DIR = cache_mod.LOCAL_DIR
else:
    cache_mod.WRITE_DIR = None
log = logging.getLogger("circuitmind.api")
logging.basicConfig(level=logging.INFO, format="%(message)s")
app = FastAPI(title="circuitmind-api", docs_url=None, redoc_url=None, openapi_url=None)
DEMO = config.DATA / "demo_cache"
BOARD_DIRS = {b: DEMO / b for b in BOARDS}                       # constant paths; never joined from input
ORIGINS = [o for o in [os.environ.get("WEB_ORIGIN"), "http://localhost:3000", "http://127.0.0.1:3000"] if o]
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Demo-Key", "X-Run-Id", "X-User-Gemini-Key"], max_age=600)
LIMITER = RateLimiter()
MAX_JSON = 3 * 1024 * 1024


@app.middleware("http")
async def guard(request: Request, call_next):
    t0 = time.monotonic()
    ip = request.client.host if request.client else "?"
    if request.method == "POST":
        if not LIMITER.allow(ip):
            return _err(429, "RATE_LIMITED", "Too many requests; slow down.", "rate_limit")
        cl = request.headers.get("content-length")
        cap = MAX_DATASHEET if request.url.path == "/parse/datasheet/extract" else max(MAX_JSON, MAX_UPLOAD)
        if cl and cl.isdigit() and int(cl) > cap + 1024 * 1024:
            return _err(413, "BODY_TOO_LARGE", "Request body too large.", "upload")
    # a visitor's own Gemini key: this request (and the jobs it starts) only; format-checked; never logged or stored
    ukey = request.headers.get("x-user-gemini-key")
    if ukey is not None and not llm.USER_KEY_RX.match(ukey):
        return _err(400, "BAD_USER_KEY", "That doesn't look like an API key (a Gemini key, or a Claude key starting with sk-ant-).", "auth")
    token = llm.USER_GEMINI_KEY.set(ukey or None)
    try:
        resp = await call_next(request)
    except Exception:                                                     # never a stack trace to the client
        log.exception("unhandled error")
        resp = _err(500, "INTERNAL", "Internal error.", None)
    llm.USER_GEMINI_KEY.reset(token)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    # metadata only: never headers, bodies, files, prompts, code or keys
    log.info("%s %s %s %dms", request.method, request.url.path, resp.status_code, int((time.monotonic() - t0) * 1000))
    return resp


def _err(status, code, message, stage):
    return JSONResponse({"error": {"code": code, "message": message, "stage": stage}}, status_code=status)


@app.exception_handler(APIError)
async def _api_error(_, e: APIError):
    return JSONResponse(e.detail, status_code=e.status_code)


@app.exception_handler(CMError)
async def _cm_error(_, e: CMError):
    return JSONResponse(e.as_dict(), status_code=e.http)


@app.exception_handler(StarletteHTTPException)
async def _http(_, e: StarletteHTTPException):
    if isinstance(e.detail, dict) and "error" in e.detail:
        return JSONResponse(e.detail, status_code=e.status_code)
    return _err(e.status_code, f"HTTP_{e.status_code}", str(e.detail), None)


@app.exception_handler(RequestValidationError)
async def _invalid(_, e: RequestValidationError):
    first = e.errors()[0] if e.errors() else {}
    where = ".".join(str(x) for x in first.get("loc", []))
    return _err(422, "INVALID_REQUEST", f"{where}: {first.get('msg', 'invalid')}"[:300], "validation")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _progress(run: llm.RunAccount) -> list[dict]:
    """Per-pass timing for the UI: stage/task, model, status, seconds. Metadata only."""
    out = []
    for e in run.log:
        if "stage" in e and e.get("phase") == "done":
            out.append({"stage": e["stage"], "seconds": e["seconds"]})
        elif "task" in e:
            out.append({"call": e["task"], "model": e["model"], "status": e.get("status", "cache" if e.get("cached") else None),
                        "seconds": round(e.get("ms", 0) / 1000, 2)})
    return out


RUN_TAG = re.compile(r"^ui_[a-z0-9]{4,24}$")


def _run_tag(request: Request) -> str | None:
    """The browser's run id (X-Run-Id), only if it has the expected shape: it joins one run's log lines."""
    t = request.headers.get("x-run-id", "")
    return t if RUN_TAG.match(t) else None


def _maybe_async(request: Request, kind: str, payload: dict):
    """`?async=1`: start the named job (cm/jobwork.py) and return {job_id} (202); else run it now (cm/jobs.py)."""
    payload = {**payload, "run_tag": _run_tag(request), "user_key": llm.USER_GEMINI_KEY.get()}
    if request.query_params.get("async") == "1":
        return JSONResponse({"job_id": jobs.start(kind, payload)}, status_code=202)
    return jobwork.sync(kind, payload)


def _run() -> llm.RunAccount:
    return llm.RunAccount.from_config()


def _cached_or_live(request: Request, fn):
    """Try the committed demo cache first (no key needed); a miss needs the demo key for a live call."""
    try:
        return fn(cache_only=True)
    except CacheMiss:
        require_live(request)
        return fn(cache_only=False)


# ---------------------------------------------------------------- run outcome (browser → log, metadata only)
class VerdictBody(Body):
    run: str = Field(pattern=r"^ui_[a-z0-9]{4,24}$")
    mode: Literal["live", "cached"]
    board: str = Field(pattern=r"^(upload|demo_a|demo_b|demo_c_mismatch|demo_d_no_oc|demo_e_no_mcu|real_uno_r3)$")
    verdict: Literal["PASS", "FAIL", "rejected", "blocked", "needs_confirmation", "needs_clarification", "not_run", "error"]
    failure_class: Optional[str] = Field(default=None, pattern=r"^[A-Z_]{3,32}$")
    elapsed_ms: int = Field(ge=0, le=3_600_000)
    human_confirmations: int = Field(default=0, ge=0, le=20)


@app.post("/runlog")
def run_verdict(body: VerdictBody):
    """The browser reports how a run ended (the verdict is computed in the browser by simverify). Fixed fields only."""
    runlog.emit("verdict", run=body.run, mode=body.mode, board=body.board, verdict=body.verdict,
                failure_class=body.failure_class, elapsed_ms=body.elapsed_ms, human_confirmations=body.human_confirmations)
    return {"ok": True}


# ---------------------------------------------------------------- jobs (long model work, polled)
@app.get("/jobs/{job_id}")
def job_status(job_id: str):
    j = jobs.get(job_id)
    if j is None:
        raise APIError(404, "JOB_UNKNOWN", "No such job (it finished more than 30 minutes ago, or the id is wrong).", "jobs")
    return j


@app.post("/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    """Stop: cancels the running job server-side (the id is the capability, as for reading it)."""
    if not jobs.cancel(job_id):
        raise APIError(404, "JOB_UNKNOWN", "No such job.", "jobs")
    return {"cancelled": True}


# ---------------------------------------------------------------- read-only
@app.get("/health")
def health():
    cfg = config.models_config()
    return {"ok": True, "toolchain": "build service (separate)", "models": {"schematic": config.primary_model("schematic"),
                                                                        "text": config.primary_model("text")}}


@app.get("/demo/{board}")
def demo(board: str):
    if board not in BOARD_DIRS:
        raise APIError(400, "UNKNOWN_BOARD", f"board must be one of {', '.join(BOARDS)}", "validation")
    d = BOARD_DIRS[board]
    if not (d / "netlist.json").exists():
        raise APIError(404, "NOT_CACHED", f"{board} has no cached artifacts yet (not run).", "demo")
    out = {"board": board, "source": "demo_cache"}
    for name in ("source_manifest", "netlist", "subsystems", "board_graph", "device_facts"):
        p = d / f"{name}.json"
        if p.exists():
            out[name] = json.loads(p.read_text())
    out["prompts"] = {}
    for pd in sorted((d / "prompts").glob("*")) if (d / "prompts").exists() else []:
        out["prompts"][pd.name] = {p.stem: json.loads(p.read_text()) for p in sorted(pd.glob("*.json"))}
    return out


# ---------------------------------------------------------------- parse
def _page_list(raw: str | None, *, most: int) -> list[int] | None:
    """A JSON list of distinct page numbers 1..2000 from a form field (the browser's page split)."""
    if raw in (None, ""):
        return None
    try:
        v = json.loads(raw)
    except ValueError:
        v = None
    if not (isinstance(v, list) and 0 < len(v) <= most and all(type(x) is int and 1 <= x <= 2000 for x in v)
            and len(set(v)) == len(v)):
        raise APIError(400, "BAD_PAGES", f"pages must be a JSON list of up to {most} distinct page numbers.", "validation")
    return v


@app.post("/parse/schematic")
async def parse_schematic(request: Request, file: UploadFile = File(...), datasheet_facts: str = Form(...),
                          consent_third_party_model: str = Form(...), orig_pages: Optional[str] = Form(None),
                          host: Optional[str] = Form(None), chip: Optional[str] = Form(None)):
    require_live(request)
    for v in (host, chip):
        if v is not None and not re.fullmatch(r"[A-Za-z0-9_.\-]{1,16}", v):
            raise APIError(400, "BAD_HOST", "host and chip must be reference designators such as A1.", "validation")
    if consent_third_party_model != "true":
        raise APIError(400, "CONSENT_REQUIRED", "Tick the third-party model consent box to send this file to Gemini.", "consent")
    data, mime = await read_upload(file, allowed=("application/pdf", "image/png", "image/jpeg"))
    facts = DeviceFacts.model_validate_json(datasheet_facts)
    orig = _page_list(orig_pages, most=router.MAX_DEEP)
    # consented live uploads: answers are kept only when a result store is configured, so a retry resumes
    return _maybe_async(request, "parse_schematic", {"data": data, "mime": mime, "facts": facts.dump(),
                                                      "use_cache": bool(RESULT_STORE), "orig_pages": orig, "host": host,
                                                      "chip": chip})


TRIAGE_MAX_PAGES = 80


@app.post("/parse/triage")
async def parse_triage(request: Request, files: list[UploadFile] = File(...), pages: str = Form(...),
                       datasheet_facts: str = Form(...), consent_third_party_model: str = Form(...)):
    """Multi-page documents (cm/schematic/router.py): the browser splits the PDF into one-page PDFs (pdf-lib, bytes
    copied, never rendered); the cheap chain sorts them; deterministic code picks the MCU's pages."""
    require_live(request)
    if consent_third_party_model != "true":
        raise APIError(400, "CONSENT_REQUIRED", "Tick the third-party model consent box to send this file to Gemini.", "consent")
    nums = _page_list(pages, most=TRIAGE_MAX_PAGES)
    if nums is None or len(nums) != len(files):
        raise APIError(400, "BAD_PAGES", "Send one page number per page file.", "validation")
    got, total = [], 0
    for n, f in zip(nums, files):
        data, _ = await read_upload(f, allowed=("application/pdf",))
        total += len(data)
        if total > MAX_UPLOAD:
            raise APIError(413, "UPLOAD_TOO_LARGE", f"Uploads are limited to {MAX_UPLOAD // (1024 * 1024)} MB in all.", "upload")
        got.append((n, data))
    facts = DeviceFacts.model_validate_json(datasheet_facts)
    return _maybe_async(request, "triage", {"pages": got, "mpn": facts.device.mpn.value, "covered": identity.covered_for(facts.device.mpn.value),
                                             "peripheral": facts.peripheral.device if facts.peripheral else None,
                                             "use_cache": bool(RESULT_STORE)})


class SelectBody(Body):
    triage: list[router.TriPage] = Field(max_length=TRIAGE_MAX_PAGES)
    mpn: Optional[str] = Field(default=None, max_length=32)
    target: Optional[str] = Field(default=None, pattern=r"^\d{1,4}:[A-Za-z0-9_.\-]{1,16}$")
    peripheral: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,39}$")


@app.post("/parse/select")
def parse_select(body: SelectBody):
    """Answer the router's one question (which MCU) and recompute the page selection. No model call."""
    return router.select(body.triage, body.mpn, identity.covered_for(body.mpn), body.target, peripheral=body.peripheral)


class LocatePage(Body):
    page: int = Field(ge=1, le=800)
    text: str = Field(max_length=20_000)


class LocateBody(Body):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pages: list[LocatePage] = Field(max_length=800)


@app.post("/parse/datasheet/locate")
def datasheet_locate(body: LocateBody):
    from cm.datasheet import service
    return service.locate_from_text(body.sha256, [p.model_dump() for p in body.pages])


@app.post("/parse/datasheet/extract")
async def datasheet_extract(request: Request, orig_pages: str = Form(...), sha256: str = Form(...),
                            consent_third_party_model: str = Form(...), subset: Optional[UploadFile] = File(None),
                            whole: Optional[UploadFile] = File(None)):
    """`subset`: the located pages, cut in the browser. `whole`: the whole datasheet when the browser can't cut it
    (a permissions-locked PDF); the server cuts `orig_pages` from it and checks that subset the same way."""
    require_live(request)
    if consent_third_party_model != "true":
        raise APIError(400, "CONSENT_REQUIRED", "Tick the third-party model consent box.", "consent")
    if (subset is None) == (whole is None):
        raise APIError(400, "BAD_FILE", "Send either the page subset or the whole datasheet.", "validation")
    try:
        pages = [int(x) for x in json.loads(orig_pages)]
    except (ValueError, TypeError, json.JSONDecodeError):
        raise APIError(400, "BAD_PAGES", "orig_pages must be a JSON list of page numbers.", "validation") from None
    if whole is not None:
        if not (0 < len(pages) <= 12) or len(set(pages)) != len(pages) or not all(1 <= p <= 2000 for p in pages):
            raise APIError(400, "BAD_PAGES", "orig_pages must list up to 12 distinct page numbers.", "validation")
        full, _ = await read_upload(whole, allowed=("application/pdf",), limit=MAX_DATASHEET)
        if hashlib.sha256(full).hexdigest() != sha256[:64]:
            raise APIError(400, "SHA_MISMATCH", "The datasheet's sha256 doesn't match the file sent.", "validation")
        data = subset_locked_pdf(full, pages)
    else:
        data, _ = await read_upload(subset, allowed=("application/pdf",))
    n = check_subset_pdf(data)
    if len(pages) != n or len(set(pages)) != n or not all(1 <= p <= 2000 for p in pages):
        raise APIError(400, "BAD_PAGES", "orig_pages must list each subset page's original page number once.", "validation")
    # validated answers are kept only when a result store is configured (as for schematics): the same pages cost 0 calls
    return _maybe_async(request, "datasheet_extract", {"data": data, "pages": pages, "sha256": sha256[:64],
                                                        "use_cache": bool(RESULT_STORE)})


@app.post("/parse/datasheet")
async def parse_datasheet(request: Request, file: UploadFile = File(...)):
    data, _ = await read_upload(file, allowed=("application/pdf",))
    import hashlib
    from cm.datasheet import service
    hit = service.library_facts(hashlib.sha256(data).hexdigest())
    if hit is not None:
        return {"library_hit": True, "device_facts": hit.dump()}
    require_live(request)
    run = _run()
    df, _ = service.run_full(data, run=run, mode="datasheet_only", use_cache=False)
    return {"library_hit": False, "device_facts": df.dump(), "cost": {"model_calls": run.model_calls}}


# ---------------------------------------------------------------- confirm / plan / generate / repair
class ConfirmBody(Body):
    netlist: Netlist
    refdes: str = Field(max_length=16)
    pin: str = Field(max_length=8)
    net: str


@app.post("/confirm")
def confirm(request: Request, body: ConfirmBody):
    from cm.schematic.confirm import ConfirmError, confirm as do_confirm
    check_net(body.net)
    try:
        out = {"netlist": do_confirm(body.netlist, body.refdes, body.pin, body.net).dump()}
        runlog.emit("confirm", refdes=body.refdes, pin=body.pin, human_confirmations=1)
        return out
    except ConfirmError as e:
        code = "UNKNOWN_PIN" if "No such" in str(e) else "NOT_A_CANDIDATE"
        raise APIError(400, code, str(e), "validation") from None


class ExternalRc(Body):
    r_ohm: float = Field(gt=0, le=1e7)
    c_f: float = Field(gt=0, le=1e-2)


class PlanBody(Body):
    prompt: str = Field(min_length=1, max_length=500)
    netlist: Netlist
    device_facts: DeviceFacts
    subsystems: Optional[Subsystems] = None          # ignored: recomputed server-side from the netlist
    assume_external_rc: Optional[ExternalRc] = None
    # the person confirmed a 16 MHz crystal/resonator on XTAL1/XTAL2 after the reader couldn't trace it
    clock_confirmed: bool = False


def _server_facts(df: DeviceFacts) -> DeviceFacts:
    """Library facts are always replaced by the server's copy (the client can't forge them)."""
    from cm.datasheet import service
    lib = service.library_facts(df.document.sha256) if df.document.sha256 else None
    return lib or df


@app.post("/plan")
def plan(request: Request, body: PlanBody):
    from cm.pipeline import package_of
    facts = _server_facts(body.device_facts)
    if facts.peripheral is not None:           # the datasheet is an I²C chip's: its own planner (cm/peripheral/plan.py)
        return _plan_peripheral(request, body, facts)
    pkg = package_of(body.netlist, facts)
    nl = revalidate_netlist(body.netlist, facts, pkg)
    subs = subs_mod.find(nl, facts, pkg)
    if nl.validation.errors or pkg is None:
        g = gate_mod.gate(nl, facts, subs, None, None, pkg)
        runlog.emit("plan", run=_run_tag(request), state=g.state, codes=sorted({e.code for e in nl.validation.errors}))
        return {"state": g.state, "reasons": g.reasons or ["package unknown"], "spec": None, "plan": None, "netlist": nl.dump()}
    cands = plan_mod.output_candidates(nl, facts, subs, pkg)
    run = _run()
    from cm.api_support import live_ok
    raw, parsed_by = spec_mod.extract_or_rules(body.prompt, cands, run, allow_model=live_ok(request))
    spec, dec = spec_mod.build(body.prompt, raw, cands, run_id=nl.run_id, parsed_by=parsed_by,
                                board_nets={n.name for n in nl.nets})
    ext = body.assume_external_rc.model_dump() if body.assume_external_rc and dec.get("assume_external_option") else None
    if ext:
        spec = spec_mod.apply_external_rc(spec)
    p = plan_mod.make_plan(spec, dec, nl, facts, subs, pkg, assume_external_rc=ext)
    g = gate_mod.gate(nl, facts, subs, spec, p, pkg, clock_confirmed=body.clock_confirmed)
    if body.clock_confirmed:
        g.reasons.append("clock: 16 MHz confirmed by the person from the drawing (not read by the model)")
    runlog.emit("plan", run=_run_tag(request), state=g.state, strategy=p.strategy, parsed_by=parsed_by,
                codes=sorted({m.group(0) for r in g.reasons for m in re.finditer(r"\b[A-Z][A-Z_]{4,}\b", r)}),
                **runlog.model_summary(run))
    return {"state": g.state, "reasons": g.reasons, "analog_claim": g.analog_claim, "spec": spec.dump(), "plan": p.dump(),
            "subsystems": subs.dump(), "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits},
            "calls": jobwork.calls_of(run),
            # the clarification's option (b) is "firmware for an assumed external RC": re-POST with assume_external_rc
            "assume_external_option": bool(dec.get("assume_external_option")) and ext is None}


def _plan_peripheral(request: Request, body: PlanBody, facts: DeviceFacts) -> dict:
    from cm.api_support import live_ok
    from cm.peripheral import plan as pplan, schematic as psch
    nl = body.netlist
    picked, chip_pick = psch.hints(nl)
    status, msg, chip, host = psch.identify(nl.components, facts.peripheral, picked, chip_pick)   # recomputed
    if status != "ok" or nl.target is None or nl.peripheral is None or nl.target.refdes != host.refdes \
            or nl.peripheral.refdes != chip.refdes:
        if status == "ok":
            raise APIError(409, "TARGET_MISMATCH", "The netlist's chip and host don't match the identity check.", "validation")
        return {"state": "rejected" if status == "UNSUPPORTED_DEVICE" else "needs_confirmation" if status == "PICK_HOST"
                else "blocked", "reasons": [msg], "spec": None, "plan": None, "netlist": nl.dump()}
    run = _run()
    out = pplan.plan(body.prompt, nl, facts, run, allow_model=live_ok(request))
    runlog.emit("plan", run=_run_tag(request), state=out["state"], strategy="i2c_peripheral", **runlog.model_summary(run))
    return {**out, "subsystems": None, "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits},
            "calls": jobwork.calls_of(run), "assume_external_option": False}


class SuggestBody(Body):
    prompt: str = Field(min_length=1, max_length=500)
    outcome: str = Field(max_length=40)
    reasons: list[Annotated[str, Field(max_length=400)]] = Field(default=[], max_length=6)
    netlist: Netlist
    device_facts: DeviceFacts
    clock_confirmed: bool = False


class TipsBody(Body):
    prompt: str = Field(min_length=1, max_length=500)
    netlist: Netlist
    device_facts: DeviceFacts


@app.post("/suggest/tips")
def suggest_tips(body: TipsBody):
    """How to improve the request for THIS board, in plain words. Deterministic: no model call, no key, no budget."""
    from cm.pipeline import package_of
    from cm.planner.suggest import improve_tips
    facts = _server_facts(body.device_facts)
    if facts.peripheral is not None:
        from cm.peripheral.plan import tips
        return {"tips": tips(body.prompt, body.netlist, facts)}
    pkg = package_of(body.netlist, facts)
    nl = revalidate_netlist(body.netlist, facts, pkg)
    if nl.validation.errors or pkg is None:
        return {"tips": ["The board itself can't be planned for (see the reason above); changing the wording won't help."]}
    return {"tips": improve_tips(body.prompt, nl, facts, pkg)}


@app.post("/suggest")
def suggest_endpoint(request: Request, body: SuggestBody):
    """Corrected requests for a refused or unclear one (cm/planner/suggest.py): one model call (Groq first) on TEXT
    only, then every proposal re-planned deterministically; only proposals that would generate are returned."""
    from cm.pipeline import package_of
    from cm.planner.suggest import suggest
    facts = _server_facts(body.device_facts)
    if facts.peripheral is not None:           # deterministic: the I²C planner checks each one (no model call)
        from cm.peripheral.plan import suggestions, why_no_suggestions
        got = suggestions(body.prompt, body.netlist, facts)
        return {"suggestions": got, "model": None, "cost": {"model_calls": 0, "cache_hits": 0}, "calls": [],
                **({} if got else {"note": why_no_suggestions(body.netlist, facts)})}
    pkg = package_of(body.netlist, facts)
    nl = revalidate_netlist(body.netlist, facts, pkg)
    if nl.validation.errors or pkg is None:
        return {"suggestions": [], "model": None, "note": "this board can't be planned for (see the reason), so there is nothing to suggest"}
    require_live(request)
    run = _run()
    kept, model = suggest(body.prompt, body.outcome, body.reasons, nl, facts, pkg, run, clock_confirmed=body.clock_confirmed)
    runlog.emit("suggest", run=_run_tag(request), kept=len(kept), **runlog.model_summary(run))
    return {"suggestions": kept, "model": model, "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits},
            "calls": jobwork.calls_of(run)}


class GenerateBody(Body):
    plan: Plan
    device_facts: DeviceFacts


def _require_signing_key():
    """Never sign with an ephemeral key here: the build service must be able to verify (BACKEND_SPEC.md §7b)."""
    if not os.environ.get("BUILD_SIG_KEY"):
        raise APIError(503, "SIGNING_KEY_MISSING", "This server has no BUILD_SIG_KEY; it cannot sign code for the build service.", "config")


@app.post("/generate")
def generate(request: Request, body: GenerateBody):
    _require_signing_key()
    revalidate_plan(body.plan)
    facts = _server_facts(body.device_facts)
    from cm.api_support import LiveBudget, live_ok
    allowed = live_ok(request)
    no_live = ("no demo key: the model is not called" if LiveBudget.limits()[0] <= 0
               else "today's free live budget is used up: the model is not called")
    return _maybe_async(request, "generate", {"plan": body.plan.dump(), "facts": facts.dump(), "allowed": allowed,
                                              "no_live_reason": no_live})


class RepairBody(Body):
    plan: Plan
    codegen: Codegen
    build: Optional[Build] = None
    report: Optional[Report] = None


@app.post("/repair")
def repair(request: Request, body: RepairBody):
    _require_signing_key()
    revalidate_plan(body.plan)
    max_rep = config.models_config()["limits"]["max_repairs"]
    if body.codegen.attempt > max_rep or body.codegen.generator == "template_fallback":
        return {"codegen": gen.template_fallback(body.plan, body.codegen.attempt + 1).dump(), "note": "repair limit reached"}
    diags = (from_build(body.build) if body.build is not None and not body.build.ok else
             from_report(body.report) if body.report is not None and not body.report.pass_ else from_lint(body.codegen))
    if not diags:
        raise APIError(400, "NOTHING_TO_REPAIR", "The previous attempt has no failure to repair.", "validation")
    run = _run()
    try:                                       # a cached repair answers now; a live one may need the budget/key first
        cg = gen.repair(body.plan, body.codegen, diags, run, cache_only=True)
        return {"codegen": cg.dump(), "cost": {"model_calls": run.model_calls}, "calls": jobwork.calls_of(run)}
    except CacheMiss:
        require_live(request)
    return _maybe_async(request, "repair", {"plan": body.plan.dump(), "codegen": body.codegen.dump(), "diags": diags})
