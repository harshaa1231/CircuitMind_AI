"""Schematic → netlist.json: A → identity/target (stop early) → B1 (MCU, others) ∥ B2 → reconcile + C → validate.
(BACKEND_SPEC.md §3; ARCHITECTURE.md §4.1). Returns the netlist and the run state it implies.

B1:mcu, B1:others and B2 each need only Pass A's inventory, so they run in a pool of MAX_IN_FLIGHT = 2 (the free
tier's RPM limit). C needs their disputes and runs after. Every stage emits a progress event (stage, seconds).
"""
from __future__ import annotations

import time
import contextvars
from concurrent.futures import ThreadPoolExecutor

from cm import config, llm
from cm.contracts import Component, DeviceFacts, F, Issue, Netlist, NetlistStats, OtherProgrammable, Pin, Target, Validation
from cm.schematic import board as board_mod, identity, passes, reconcile, validate
from cm.schematic import nets as N


def _f(fs: passes.FS) -> F:
    """A model answer that says "known" but gives no value is unknown, never a crash (measured 25 Nov 2026: Pass A on a
    never-seen Nano-class board returned {"status": "known", "value": null} for one field)."""
    if fs.status == "known" and (fs.value is None or (isinstance(fs.value, str) and not fs.value.strip())):
        return F(value=None, status="unknown")
    return F(value=fs.value if fs.status == "known" else None, status=fs.status)


def _components(inv: passes.Inventory) -> list[Component]:
    out = []
    for c in inv.components:
        part = _f(c.part)
        if part.status != "known" and c.ic_class not in (None, "not_applicable") and _f(c.value).status == "known":
            part = _f(c.value)          # KiCad prints an IC's part number as its Value (measured 25 Nov 2026, Nano board)
        out.append(Component(refdes=c.refdes, part=part, value=_f(c.value), package=_f(c.package), page=c.page,
                             pins=[], ic_class=c.ic_class if c.ic_class != "not_applicable" else None))
    return out


def _comp_pins(c: passes.InvComp) -> list[str]:
    pins = [p.number for p in c.pins_visible]
    return pins or ["1", "2"]


MAX_IN_FLIGHT = 2


def _timed(run: llm.RunAccount, stage: str, fn):
    t0 = time.monotonic()
    run.event(stage=stage, phase="start")
    out = fn()
    run.event(stage=stage, phase="done", seconds=round(time.monotonic() - t0, 2))
    return out


def parse(data: bytes, mime: str, facts: DeviceFacts, run: llm.RunAccount, *, run_id: str = "schematic",
          use_cache: bool = True, sequential: bool = False, host: str | None = None, chip: str | None = None) -> tuple[Netlist, str, dict]:
    """→ (netlist, state, debug). state ∈ interpreting | needs_confirmation | blocked | rejected."""
    kw = {"use_cache": use_cache}
    passes_done = ["A"]
    t_start = time.monotonic()
    inv = _timed(run, "A", lambda: passes.pass_a(data, mime, run, **kw))
    comps = _components(inv)
    if facts.peripheral is not None:          # the datasheet is an I²C chip's: find it and its host (cm/peripheral)
        from cm.peripheral import schematic as psch
        return psch.parse_pair(data, mime, inv, comps, facts.peripheral, run, run_id=run_id, use_cache=use_cache,
                               sequential=sequential, host_hint=host, chip_hint=chip)
    mpn = facts.device.mpn.value
    covered = identity.covered_for(mpn)
    ident = identity.select_target([{"refdes": c.refdes, "part": c.part.value, "package": c.package.value,
                                     "ic_class": c.ic_class} for c in comps], mpn, covered)

    def stop(code: str, msg: str, state: str, warn: bool = False):
        v = Validation(errors=[] if warn else [Issue(code=code, message=msg, refs=[])],
                       warnings=[Issue(code=code, message=msg, refs=[])] if warn else [])
        nl = Netlist(run_id=run_id, components=comps, nets=[],
                     target=Target(refdes=ident.target["refdes"], part=ident.target["part"], reason=ident.message) if ident.target else None,
                     other_programmable=[OtherProgrammable(**o) for o in ident.others], validation=v,
                     stats=NetlistStats(calls=run.model_calls, passes=passes_done, models=dict(run.answered_by)))
        return nl, state, {"inventory": inv.model_dump()}

    if ident.status == "NO_PROGRAMMABLE_IC":
        return stop(ident.status, ident.message, "blocked")
    if ident.status == "IDENTITY_MISMATCH":
        return stop(ident.status, ident.message, "blocked")
    if ident.status == "UNSUPPORTED_DEVICE":
        return stop(ident.status, ident.message, "rejected")
    t = ident.target
    _, suffix_pkg = identity.normalize_part(t["part"])
    pkg = t["package"] if t["package"] in facts.packages else suffix_pkg
    # an Arduino drawn as one block: read its header pins, then map them to the chip's pins (cm/schematic/board.py)
    is_board = identity.is_board(t["part"]) and pkg not in facts.packages and board_mod.BOARD_PACKAGE in facts.packages
    inv_by_ref = {c.refdes: c for c in inv.components}
    board_pins: dict[str, str] = {}
    if is_board:
        pkg = board_mod.BOARD_PACKAGE
        board_pins = {p.number: p.name for p in inv_by_ref[t["refdes"]].pins_visible}
        if not board_pins:
            return stop("PACKAGE_UNKNOWN", f"{t['refdes']} is drawn as a {t['part']} board block, but its header pins "
                                           "couldn't be read from the drawing, so the output pin can't be traced. Upload a "
                                           "clearer schematic.", "needs_confirmation", warn=True)
    if pkg not in facts.packages or not facts.packages[pkg].pins:
        return stop("PACKAGE_UNKNOWN", f"{t['refdes']} ({t['part']}): package not printed or not in the datasheet "
                                       f"facts; confirm the package before pins can be traced.", "needs_confirmation", warn=True)
    pkg_pins = {p.number: p.name for p in facts.packages[pkg].pins}
    nets_known = list(dict.fromkeys(inv.net_labels_seen + inv.power_symbols_seen))
    others = {c.refdes: _comp_pins(c) for c in inv.components if c.refdes != t["refdes"]}
    if is_board:                                  # the block's header pins are read like any other part's
        others[t["refdes"]] = list(board_pins)

    limits = config.models_config()["limits"]
    # B2 first: it is the longest pass (measured), so B1:others and B1:mcu share the other slot behind it
    jobs = {
        "B2": lambda: passes.pass_b2(data, mime, run, nets_known, list(inv_by_ref), **kw),
        "B1:others": (lambda: passes.pass_b1_others(data, mime, run, others, nets_known, **kw)) if others else (lambda: []),
        "B1:mcu": (lambda: []) if is_board else lambda: passes.pass_b1_mcu(data, mime, run, t["refdes"], t["part"], pkg,
                                             sorted(pkg_pins.items(), key=lambda x: int(x[0])), nets_known, **kw),
    }
    if sequential:
        res = {k: _timed(run, k, f) for k, f in jobs.items()}
    else:
        with ThreadPoolExecutor(max_workers=MAX_IN_FLIGHT) as pool:       # ≤ 2 requests in flight (free-tier RPM)
            # each pass runs in a copy of THIS request's context: the visitor's own key (llm.USER_GEMINI_KEY) and any
            # forced chain must reach the worker threads (bug found 25 Nov 2026: a Claude key's B1/B2 passes fell back
            # to the shared Gemini chain because new threads start with empty context variables)
            futs = {k: pool.submit(contextvars.copy_context().run, _timed, run, k, f) for k, f in jobs.items()}
            res = {k: f.result() for k, f in futs.items()}
    b1, b1_o, b2 = res["B1:mcu"], res["B1:others"], res["B2"]
    passes_done += ["B1", "B2"]

    valid = {t["refdes"]: set(pkg_pins), **{r: set(p) for r, p in others.items()}}   # (a board: its header pins)
    warnings: list[Issue] = []
    b1_all = []
    for a in list(b1) + list(b1_o):
        if str(a.pin) in valid.get(a.refdes, set()):
            b1_all.append(a)
        else:
            warnings.append(Issue(code="B1_INVALID_PAIR", message=f"dropped {a.refdes} pin {a.pin} (not one of its pins)"))
    raw_b2 = [(n.name, m.refdes, str(m.pin)) for n in b2.nets for m in n.members]
    for n in b2.nets:
        n.members = [m for m in n.members if str(m.pin) in valid.get(m.refdes, set())]
    views = reconcile.build_views(b1_all, b2.nets)
    all_pins = ([] if is_board else [(t["refdes"], p) for p in sorted(pkg_pins, key=int)]) \
        + [(r, p) for r, ps in others.items() for p in ps]
    pin_names = {} if is_board else {(t["refdes"], n): nm for n, nm in pkg_pins.items()}
    for c in inv.components:
        for p in c.pins_visible:
            pin_names.setdefault((c.refdes, p.number), p.name)
    resolved, disputes = reconcile.first_pass(views, all_pins)
    left = []
    if disputes:
        clock_nets = {N.norm(n) for n in nets_known if "XTAL" in N.norm(n) or "XT" == N.norm(n)[:2]}
        qs = reconcile.requery_questions(disputes, t["refdes"], pin_names, clock_nets, limits["requery_max_pins"])
        answers = {}
        if qs:
            c_out = _timed(run, "C", lambda: passes.pass_c(data, mime, run, qs, **kw))
            passes_done.append("C")
            answers = {a.q: a.answer for a in c_out.answers}
        left = reconcile.apply_answers(resolved, disputes, qs, answers)
    pins_by_ref, nets = reconcile.to_pins_and_nets(all_pins, resolved, left, pin_names, views)
    for c in comps:
        c.pins = pins_by_ref.get(c.refdes, [])
    reason = "programmable IC matching the datasheet device"
    if is_board:                                  # header pins → the chip's pins as wired on that board
        tc = next(c for c in comps if c.refdes == t["refdes"])
        tc.pins, mapping = board_mod.to_chip_pins(tc.pins, facts.packages[pkg].pins)
        tc.package = F.known(pkg)
        for d in left:
            if d.refdes == t["refdes"]:
                d.pin = mapping.get(d.pin, d.pin)
        raw_b2 = [(n, r, mapping[p]) if r == t["refdes"] else (n, r, p) for n, r, p in raw_b2
                  if r != t["refdes"] or p in mapping]
        reason = board_mod.reason(t["part"])
    nl = Netlist(run_id=run_id, components=comps, nets=nets,
                 target=Target(refdes=t["refdes"], part=t["part"], reason=reason),
                 other_programmable=[OtherProgrammable(**o) for o in ident.others], disputes=left,
                 stats=NetlistStats(calls=run.model_calls, passes=passes_done, models=dict(run.answered_by)))
    errs, warns = validate.validate(nl, pkg_pins, labels_seen=inv.net_labels_seen, raw_b2_pins=raw_b2)
    nl.validation = Validation(errors=errs, warnings=warnings + warns)
    state = "blocked" if errs else "interpreting"     # disputes are judged by the gate (output/power/clock only)
    wall = round(time.monotonic() - t_start, 2)
    run.event(stage="parse", phase="done", seconds=wall)
    return nl, state, {"inventory": inv.model_dump(), "package": pkg, "wall_s": wall}
