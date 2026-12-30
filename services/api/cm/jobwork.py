"""The long-running work, as named jobs with plain-data payloads (cm/jobs.py runs them; DEPLOY.md §0).

Plain data in and out (bytes, dicts, lists), so a job can run in this process (a thread: local, tests) or in a
separate spawned Modal function (production: a restart or redeploy of the web container doesn't lose it).

execute() returns the same shapes the HTTP API returns:
    {"status": "done", "result": {...}}  |  {"status": "error", "http": int, "error": {code, message, stage}}
Every result carries `calls`: one row per model step, "cached model answer" or "live model call", and the model
that answered. `describe()` turns llm events into plain-word progress lines for the person waiting.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from cm import llm
from cm.contracts import Codegen, DeviceFacts, Plan

log = logging.getLogger("circuitmind.jobs")

TASK_WORDS = {"A": "listing the parts", "B1:mcu": "reading the MCU's pins", "B1:others": "reading the other parts' pins",
              "B2": "reading the nets", "C": "re-checking disputed pins", "DS": "reading the datasheet pages",
              "SPEC": "reading the request", "GEN": "writing the sketch", "REP": "repairing the sketch",
              "SUG": "suggesting requests", "TRI": "sorting the pages",
              "PER": "reading the I²C chip's datasheet (address, registers, equations, set-up steps)",
              "RE": "the reading was unsure on most of the chip's pins, reading again with the stronger model"}


def _words(task: str) -> str:
    return TASK_WORDS.get(task, TASK_WORDS.get(task.split(":")[0], task))


def describe(e: dict) -> str | None:
    """llm.RunAccount event → one plain sentence, or None for events not worth showing."""
    if "task" not in e:
        return None
    what, model = _words(e["task"]), e.get("model", "?")
    pos = f", {e['n']} of {e['of']}" if e.get("n") and e.get("of", 1) > 1 else ""
    if e.get("cached"):
        return f"{what}: cached model answer ({model})"
    if e.get("phase") == "trying":
        return f"{what}: asking {model}{pos}" + (f" (retry {e['attempt'] - 1})" if e.get("attempt", 1) > 1 else "")
    st = e.get("status")
    if st == 200:
        return f"{what}: answered by {model} in {e.get('ms', 0) / 1000:.1f} s"
    if st == 429:
        return f"{what}: {model} is out of free quota today (429), trying the next model"
    if st in (500, 502, 503, 504):
        return f"{what}: {model} is overloaded ({st}), waiting, then retrying or trying the next model"
    if st == 599:
        return f"{what}: the connection to {model} dropped, retrying"
    if st == "rejected":
        return f"{what}: {model} can't take this request, trying the next model"
    if e.get("invalid"):
        return f"{what}: {model} returned malformed output, asking again"
    return None


def calls_of(run: llm.RunAccount) -> list[dict]:
    """The model steps that produced an answer: cached or live, and which model."""
    out = []
    for e in run.log:
        if "task" in e and (e.get("cached") or e.get("status") == 200):
            out.append({"task": e["task"], "what": _words(e["task"]), "model": e.get("model"),
                        "source": "cached model answer" if e.get("cached") else "live model call",
                        "seconds": round(e.get("ms", 0) / 1000, 1)})
    return out


def _parse_schematic(p: dict, run: llm.RunAccount) -> dict:
    from cm.graph import build as graph_build, subsystems as subs_mod
    from cm.pipeline import package_of
    from cm.schematic import parse
    facts = DeviceFacts.model_validate(p["facts"])
    nl, state, _ = parse.parse(p["data"], p["mime"], facts, run, use_cache=p.get("use_cache", False), host=p.get("host"),
                               chip=p.get("chip"))
    if llm.user_is_claude() and len(llm.CLAUDE_CHAIN) > 1 and weak_reading(nl):   # only when a stronger model exists
        # the cheap model left most of the target chip's pins uncertain: read again with the stronger model before
        # asking the person anything (Claude Haiku 5.5 → Sonnet 5.5; measured 25 Nov 2026 on the Nano-class board)
        strong = llm.CLAUDE_CHAIN[-1]
        run.event(task="RE", model=strong["model_id"], phase="trying", n=2, of=2, attempt=1)
        tok = llm.FORCE_MODELS.set([strong])
        try:
            nl, state, _ = parse.parse(p["data"], p["mime"], facts, run, use_cache=p.get("use_cache", False))
        finally:
            llm.FORCE_MODELS.reset(tok)
    if p.get("orig_pages"):                    # a subset of a longer document: report the original page numbers
        nl = remap_pages(nl, p["orig_pages"])
    if facts.peripheral is not None:           # an I²C chip and its host: no timer subsystems to find (cm/peripheral)
        return {"state": state, "netlist": nl.dump(), "subsystems": None, "board_graph": None,
                "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}
    pkg = package_of(nl, facts)
    subs = subs_mod.find(nl, facts, pkg)
    g = graph_build.export(graph_build.build(nl, facts, subs, pkg), nl.run_id)
    return {"state": state, "netlist": nl.dump(), "subsystems": subs.dump(), "board_graph": g.dump(),
            "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}


def weak_reading(nl, share: float = 0.3) -> bool:
    """True when at least `share` of the target chip's pins came back ambiguous or unknown."""
    t = nl.target.refdes if nl.target else None
    pins = [p for c in nl.components if c.refdes == t for p in c.pins]
    return bool(pins) and sum(p.net.status in ("ambiguous", "unknown") for p in pins) / len(pins) >= share


def remap_pages(nl, orig: list[int]):
    """Page i of the subset PDF is page orig[i-1] of the document the person uploaded."""
    def m(pg):
        return orig[pg - 1] if isinstance(pg, int) and 1 <= pg <= len(orig) else pg
    d = nl.dump()
    for c in d.get("components", []):
        c["page"] = m(c.get("page"))
    return type(nl).model_validate(d)


def _triage(p: dict, run: llm.RunAccount) -> dict:
    from cm.schematic import router
    run.max_calls = -(-len(p["pages"]) // router.BATCH) * 2 + 2      # one call per 8 pages, one fallback each
    tri = router.triage([(n, b) for n, b in p["pages"]], run, use_cache=p.get("use_cache", False))
    sel = router.select(tri, p.get("mpn"), p.get("covered"), peripheral=p.get("peripheral"))
    return {"triage": [t.model_dump(mode="json") for t in tri], "selection": sel,
            "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}


def _datasheet_extract(p: dict, run: llm.RunAccount) -> dict:
    from cm.datasheet import service
    df = service.upload(p["data"], p["pages"], p["sha256"], "", run=run, use_cache=p.get("use_cache", False))
    return {"device_facts": df.dump(), "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}


def _generate(p: dict, run: llm.RunAccount) -> dict:
    from cm.codegen import generate as gen
    from cm.errors import CMError
    plan, facts = Plan.model_validate(p["plan"]), DeviceFacts.model_validate(p["facts"])
    if plan.strategy in ("i2c_peripheral", "r2r_dds"):   # rendered from the plan's numbers, never model-written
        return {"codegen": gen.fixed_template(plan).dump(), "note": "template: every number from the plan",
                "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}
    try:
        cg = gen.generate(plan, facts, run, cache_only=not p["allowed"])
    except CMError as e:                       # no budget / quota / model down → the labelled deterministic template
        if e.code == "CANCELLED":
            raise
        cg = gen.template_fallback(plan, 1)
        why = (e.message if e.code != "CACHE_MISS" else p.get("no_live_reason", "a live model call isn't allowed"))
        return {"codegen": cg.dump(), "note": f"template fallback ({why})",
                "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}
    return {"codegen": cg.dump(), "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}


def _repair(p: dict, run: llm.RunAccount) -> dict:
    from cm.codegen import generate as gen
    plan, prev = Plan.model_validate(p["plan"]), Codegen.model_validate(p["codegen"])
    cg = gen.repair(plan, prev, p["diags"], run, cache_only=False)
    return {"codegen": cg.dump(), "cost": {"model_calls": run.model_calls, "cache_hits": run.cache_hits}}


KINDS: dict[str, Callable[[dict, llm.RunAccount], dict]] = {
    "parse_schematic": _parse_schematic, "datasheet_extract": _datasheet_extract, "triage": _triage,
    "generate": _generate, "repair": _repair}


def execute(kind: str, payload: dict, *, progress: Callable[[str], None] | None = None,
            cancelled: threading.Event | None = None) -> dict:
    """Run one job to completion. Never raises: errors come back in the API's error shape."""
    from cm.api_support import APIError
    from cm.errors import CMError
    # the visitor's own key, if any: set for this job's model calls only, then dropped (never logged or stored)
    llm.USER_GEMINI_KEY.set(payload.pop("user_key", None))
    run = llm.RunAccount.from_config()
    if cancelled is not None:
        run.cancelled = cancelled
    t0 = time.monotonic()

    def on_event(e: dict) -> None:
        line = describe(e)
        if line and progress:
            progress(f"{time.monotonic() - t0:5.0f} s  {line}")
    run.on_event = on_event
    # say which key this job really received, first thing, so a visitor never discovers it halfway through
    who = ("your Claude key: Claude Sonnet 5.5 only" if llm.user_is_claude()
           else "your Gemini key: Gemini only" if llm.USER_GEMINI_KEY.get()
           else "no key of yours reached the server: the shared free tier (Gemini, then Groq/OpenRouter for text)")
    if progress:
        progress(f"{0:5.0f} s  running on {who}")
    from cm import runlog
    try:
        result = KINDS[kind](payload, run)
        result["calls"] = calls_of(run)
        out = {"status": "done", "result": result}
    except APIError as e:
        out = {"status": "error", "http": e.status_code, **e.detail}
    except CMError as e:
        out = {"status": "error", "http": e.http, **e.as_dict()}
    except Exception:                                          # noqa: BLE001 — logged, never shown
        log.exception("job %s failed", kind)
        out = {"status": "error", "http": 500, "error": {"code": "INTERNAL", "message": "Internal error.", "stage": None}}
    res = out.get("result", {})
    runlog.emit("job", run=payload.get("run_tag"), kind=kind, status=out["status"], error=out.get("error", {}).get("code"),
                state=res.get("state"), generator=(res.get("codegen") or {}).get("generator"),
                ms=int((time.monotonic() - t0) * 1000), **runlog.model_summary(run))
    return out


def sync(kind: str, payload: dict) -> dict:
    """Run now and return the HTTP response body (errors raise, as the endpoint would)."""
    from cm.api_support import APIError
    out = execute(kind, payload)
    if out["status"] == "done":
        return out["result"]
    raise APIError(out["http"], out["error"]["code"], out["error"]["message"], out["error"].get("stage"))

