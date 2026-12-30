"""The full loop on the command line (BACKEND_SPEC.md §9; ARCHITECTURE.md §4): the same stages the browser
orchestrates. parse (or cached parse) → graph/subsystems → spec → plan → gate → generate → lint → sign →
compile (local guard) → simulate → verify → repair ≤ 3 → template_fallback. Writes runs/<run_id>/.

Every input's origin is recorded in the manifest (`source`: demo_cache | live) and nothing is invented:
no facts without the extractor, no netlist without a parse (or an explicitly named ground-truth file,
which the summary labels as such).
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from cm import config, llm
from cm.build.local import compile_source
from cm.codegen import generate as gen
from cm.contracts import (Codegen, DeviceFacts, F, HistoryEntry, InputFile, Manifest, ManifestInputs, Netlist, Run, Cost)
from cm.errors import CMError, ModelOutputInvalid, ModelUnavailable, QuotaExceeded
from cm.graph import build as graph_build, subsystems as subs_mod
from cm.planner import gate as gate_mod, plan as plan_mod, spec as spec_mod
from cm.schematic.identity import normalize_part
from cm import repair as rep
from cm.security import sign as sign_mod
from cm.sim import run as sim

BOARDS = {"demo_a", "demo_b", "demo_c_mismatch", "demo_d_no_oc", "demo_e_no_mcu", "real_uno_r3"}
DATASHEET = config.DATA / "datasheets" / "ATmega328P.pdf"
RUNS = config.ROOT / "runs"


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("r_%Y%m%d_%H%M%S_") + hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:4]


@dataclass
class Ctx:
    run_id: str
    board: str
    run: llm.RunAccount
    history: list[HistoryEntry] = field(default_factory=list)
    artifacts: dict = field(default_factory=dict)
    latency: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    repairs: int = 0

    def state(self, s: str):
        self.history.append(HistoryEntry(state=s, t=datetime.now(timezone.utc).isoformat(timespec="seconds")))


def package_of(nl: Netlist, facts: DeviceFacts) -> str | None:
    t = next((c for c in nl.components if nl.target and c.refdes == nl.target.refdes), None)
    if t is None:
        return None
    for cand in (t.package.value, normalize_part(t.part.value)[1]):
        if cand in facts.packages and facts.packages[cand].pins:
            return cand
    return None


def load_facts(ctx: Ctx, facts_path: str | None, live: bool) -> DeviceFacts:
    from cm.datasheet import service
    if facts_path:
        ctx.notes.append(f"device_facts from {facts_path}")
        return DeviceFacts.model_validate_json(Path(facts_path).read_text())
    sha = hashlib.sha256(DATASHEET.read_bytes()).hexdigest()
    hit = service.library_facts(sha)
    if hit is not None:
        ctx.notes.append("device_facts: library (cached)")
        return hit
    if not live:
        raise CMError("No cached device facts for the datasheet; run `cm datasheet` (needs GEMINI_API_KEY) or pass --live.")
    df, _ = service.run_full(DATASHEET.read_bytes(), run=ctx.run, run_id=ctx.run_id)
    return df


def load_netlist(ctx: Ctx, facts: DeviceFacts, netlist_path: str | None, live: bool) -> tuple[Netlist, str]:
    from cm.schematic import parse
    if netlist_path:
        nl = Netlist.model_validate_json(Path(netlist_path).read_text())
        if nl.stats.calls or nl.stats.models:
            ctx.notes.append(f"netlist from {netlist_path} (VLM parse, models {nl.stats.models or 'see run log'})")
        else:
            ctx.notes.append(f"netlist from {netlist_path} (NOT a VLM parse: ground truth or fixture)")
        return nl, "interpreting" if not nl.validation.errors else "blocked"
    cached = config.DATA / "demo_cache" / ctx.board / "netlist.json"
    if cached.exists() and not live:
        ctx.notes.append("netlist: demo cache")
        nl = Netlist.model_validate_json(cached.read_text())
        codes = {e.code for e in nl.validation.errors}
        return nl, ("rejected" if codes == {"UNSUPPORTED_DEVICE"} else "blocked") if codes else "interpreting"
    pdf = config.DATA / "boards" / ctx.board / "board.pdf"
    if not pdf.exists():
        raise CMError(f"{pdf.relative_to(config.ROOT)} does not exist yet (draw/export the board, DEMO_BOARDS.md).")
    t0 = time.monotonic()
    nl, state, _ = parse.parse(pdf.read_bytes(), "application/pdf", facts, ctx.run, run_id=ctx.run_id)
    ctx.latency["parse"] = int((time.monotonic() - t0) * 1000)
    return nl, state


def run(board: str, prompt: str, *, live: bool = False, assume_external_rc: bool = False, netlist_path: str | None = None,
        facts_path: str | None = None, llm_codegen: bool = True, out_dir: Path | None = None) -> Ctx:
    if board not in BOARDS:
        raise CMError(f"unknown board {board!r}")
    ctx = Ctx(run_id=new_run_id(), board=board, run=llm.RunAccount.from_config())
    ctx.state("interpreting")
    try:
        _run(ctx, prompt, live, assume_external_rc, netlist_path, facts_path, llm_codegen)
    except CMError as e:
        ctx.notes.append(f"stopped: {e.code}: {e.message}")
        if not ctx.history or ctx.history[-1].state == "interpreting":
            ctx.state("blocked")
    write(ctx, out_dir or RUNS / ctx.run_id, prompt)
    return ctx


def _run(ctx: Ctx, prompt, live, assume_external, netlist_path, facts_path, llm_codegen):
    facts = load_facts(ctx, facts_path, live)
    ctx.artifacts["device_facts"] = facts
    nl, state = load_netlist(ctx, facts, netlist_path, live)
    ctx.artifacts["netlist"] = nl
    if state in ("blocked", "rejected", "needs_confirmation"):
        ctx.state(state)
        ctx.notes += [f"{e.code}: {e.message}" for e in nl.validation.errors + nl.validation.warnings][:5]
        return
    pkg = package_of(nl, facts)
    subs = subs_mod.find(nl, facts, pkg)
    ctx.artifacts["subsystems"] = subs
    ctx.artifacts["board_graph"] = graph_build.export(graph_build.build(nl, facts, subs, pkg), ctx.run_id)
    cands = plan_mod.output_candidates(nl, facts, subs, pkg)
    t0 = time.monotonic()
    raw, parsed_by = spec_mod.extract_or_rules(prompt, cands, ctx.run)
    if parsed_by == "rules":
        ctx.notes.append("spec parsed by rules (no model available)")
    spec, dec = spec_mod.build(prompt, raw, cands, run_id=ctx.run_id, parsed_by=parsed_by,
                                board_nets={n.name for n in nl.nets})
    ext = spec_mod.DEFAULT_EXTERNAL_RC if assume_external and dec.get("assume_external_option") else None
    if ext:
        spec = spec_mod.apply_external_rc(spec)
    plan = plan_mod.make_plan(spec, dec, nl, facts, subs, pkg, assume_external_rc=ext)
    ctx.latency["plan"] = int((time.monotonic() - t0) * 1000)
    ctx.artifacts.update(spec=spec, plan=plan)
    g = gate_mod.gate(nl, facts, subs, spec, plan, pkg)
    ctx.notes += g.reasons
    if g.state != "ready_to_generate":
        ctx.state(g.state)
        return
    ctx.state("ready_to_generate")
    _codegen_loop(ctx, plan, spec, facts, g.analog_claim, llm_codegen)


def _codegen_loop(ctx, plan, spec, facts, analog_claim, llm_codegen):
    max_rep = config.models_config()["limits"]["max_repairs"]
    ctx.state("generating")
    t0 = time.monotonic()
    use_llm = llm_codegen
    cg: Codegen
    try:
        cg = gen.generate(plan, facts, ctx.run) if use_llm else gen.template_fallback(plan, 1)
    except (ModelUnavailable, QuotaExceeded, ModelOutputInvalid) as e:
        # an unusable model answer (quota, overload, or schema-invalid output twice) → the labelled template
        ctx.notes.append(f"codegen model failed ({e.code}: {e.message}); using the template fallback")
        use_llm, cg = False, gen.template_fallback(plan, 1)
    ctx.latency["generate"] = int((time.monotonic() - t0) * 1000)
    while True:
        diags, build, report = None, None, None
        if cg.signature is None:
            diags = rep.from_lint(cg)
        else:
            sign_mod.verify(cg.sketch, cg.signature.model_dump(), key=gen.signing_key())     # same check as the build service
            ctx.state("compiling")
            t0 = time.monotonic()
            build = compile_source(cg.sketch, ctx.run_id)
            ctx.latency["compile"] = int((time.monotonic() - t0) * 1000)
            if not build.ok:
                diags = rep.from_build(build)
            else:
                ctx.state("simulating")
                t0 = time.monotonic()
                report, trace = sim.simulate(build.hex, plan, spec, analog_claim=analog_claim)
                ctx.latency["simulate"] = int((time.monotonic() - t0) * 1000)
                ctx.artifacts.update(trace_raw=trace, report=report)
                if not report.pass_:
                    diags = rep.from_report(report)
        ctx.artifacts.update(codegen=cg)
        if build is not None:
            ctx.artifacts["build"] = build
        if diags is None:
            ctx.state("verified")
            return
        if cg.generator == "template_fallback":
            ctx.state("verification_failed")
            ctx.notes.append(f"template fallback failed: {diags[:2]}")
            return
        if cg.attempt > max_rep or not use_llm:
            ctx.notes.append(f"{cg.attempt} LLM attempts failed; using the template fallback")
            cg = gen.template_fallback(plan, cg.attempt + 1)
            continue
        ctx.repairs += 1
        ctx.state("generating")
        try:
            cg = gen.repair(plan, cg, diags, ctx.run)
        except (ModelUnavailable, QuotaExceeded, ModelOutputInvalid) as e:
            ctx.notes.append(f"repair model failed ({e.code}: {e.message}); using the template fallback")
            cg = gen.template_fallback(plan, cg.attempt + 1)


def write(ctx: Ctx, d: Path, prompt: str) -> None:
    d.mkdir(parents=True, exist_ok=True)
    cfg = config.models_config()
    m = Manifest(run_id=ctx.run_id, inputs=ManifestInputs(
        datasheet=InputFile(name=DATASHEET.name, sha256=hashlib.sha256(DATASHEET.read_bytes()).hexdigest(),
                            bytes=DATASHEET.stat().st_size, mime="application/pdf"), prompt=prompt),
        models={"schematic": config.primary_model("schematic"), "text": config.primary_model("text")},
        prompt_versions=cfg["prompt_versions"], source="live" if ctx.run.model_calls else "demo_cache")
    ctx.artifacts["source_manifest"] = m
    names = []
    for k, a in ctx.artifacts.items():
        if k == "trace_raw":
            (d / "trace.json").write_text(json.dumps(a))
            names.append("trace")
            continue
        (d / f"{k}.json").write_text(json.dumps(a.dump(), indent=1))
        names.append(k)
    if "codegen" in ctx.artifacts:
        (d / "sketch.cpp").write_text(ctx.artifacts["codegen"].sketch)
    if "build" in ctx.artifacts and ctx.artifacts["build"].hex:
        (d / "firmware.hex").write_text(ctx.artifacts["build"].hex)
    r = Run(run_id=ctx.run_id, board=ctx.board, state=ctx.history[-1].state, history=ctx.history, artifacts=names,
            cost=Cost(model_calls=ctx.run.model_calls, tokens_in=ctx.run.tokens_in, tokens_out=ctx.run.tokens_out,
                      cache_hits=ctx.run.cache_hits), latency_ms=ctx.latency, repairs=ctx.repairs)
    ctx.artifacts["run"] = r
    (d / "run.json").write_text(json.dumps(r.dump(), indent=1))
    (d / "notes.txt").write_text("\n".join(ctx.notes) + "\n")


def summary(ctx: Ctx) -> str:
    a, r = ctx.artifacts, ctx.artifacts.get("run")
    lines = [f"run {ctx.run_id}  board {ctx.board}  state {r.state.upper()}"]
    p = a.get("plan")
    if p is not None and p.status == "ok":
        lines.append(f"plan  {p.strategy}  {p.output.arduino} ({p.output.port}/{p.output.function})  {p.timer.name} WGM {p.timer.wgm}  "
                     + (f"M={p.dds.tuning_word}" if p.dds else f"N={p.hwpwm.prescaler} TOP={p.hwpwm.top} CMP={p.hwpwm.cmp}")
                     + (f"  RC {p.rc.source} fc={p.rc.fc_hz} Hz" if p.rc else ""))
    elif p is not None:
        lines.append(f"plan  {p.status}: {p.reason or p.explanation}")
    cg = a.get("codegen")
    if cg is not None:
        lines.append(f"code  generator={cg.generator} attempt={cg.attempt} lint={'pass' if all(x.pass_ for x in cg.lint) else 'FAIL'} "
                     f"signed={'yes' if cg.signature else 'no'}")
    b = a.get("build")
    if b is not None:
        lines.append(f"build ok={b.ok} stage={b.stage} flash={b.flash_bytes} B  {b.ms} ms")
    rep_ = a.get("report")
    if rep_ is not None:
        lines.append(f"verify pass={rep_.pass_} class={rep_.failure_class}  ({rep_.verifier})")
        for mt in rep_.metrics:
            lines.append(f"   {'PASS' if mt.pass_ else 'FAIL'} {mt.name:30s} measured {mt.measured}  gate {mt.gate}")
    lines.append(f"cost  calls={r.cost.model_calls} cache_hits={r.cost.cache_hits}  latency {r.latency_ms}")
    lines += [f"note  {n}" for n in ctx.notes]
    return "\n".join(lines)
