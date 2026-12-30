"""Schematic side of the I²C path: which part is the datasheet's chip, which is the microcontroller that programs it,
and the nets of both. README rule 1 holds: the file's bytes go to the model unchanged (through cm.schematic.passes);
this module never opens the file.

After Pass A (the inventory), B1 reads the pins of the chip and its host, B2 reads every net, and the two readings are
compared pin by pin exactly as on the microcontroller path (cm/schematic/reconcile.py); a pin they disagree on is asked
again (Pass C) and, if still unsure, left as a dispute for the planner to ask about.
"""
from __future__ import annotations

import contextvars
import re
import time
from concurrent.futures import ThreadPoolExecutor

from cm import config, llm
from cm.contracts import Component, Issue, Netlist, NetlistStats, PeripheralFacts, Target, Validation
from cm.schematic import identity, passes, reconcile
from cm.schematic import nets as N


def _key(s: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def is_chip(part: str | None, value: str | None, device: str) -> bool:
    """The schematic's part names the datasheet's device ("WFG-100" ~ "WFG100", "WFG-100-S8" ~ "WFG-100")."""
    d = _key(device)
    for s in (part, value):
        k = _key(s)
        if len(k) >= 3 and len(d) >= 3 and (k == d or k.startswith(d) or d.startswith(k) and len(k) >= len(d) - 2):
            return True
    return False


def pin_match(visible: list[tuple[str, str | None]], pf: PeripheralFacts) -> tuple[int, int]:
    """How many of the datasheet's pins (number AND name) the model read on this part → (agreeing, datasheet pins)."""
    want = {(p.number, _key(p.name)) for p in pf.pins}
    got = {(str(n), _key(nm)) for n, nm in visible if nm}
    return len(want & got), len(want)


def by_pins(comps: list[Component], pf: PeripheralFacts, visible: dict[str, list[tuple[str, str | None]]]) -> Component | None:
    """The one part whose drawn pins match the datasheet's pin table (≥ 3 pins and ≥ 60 % of the table, number and
    name both): evidence from the drawing itself, used when the part's name wasn't read. Two such parts → None."""
    hits = []
    for c in comps:
        n, m = pin_match(visible.get(c.refdes, []), pf)
        if m and n >= 3 and n >= 0.6 * m:
            hits.append((n, c))
    return hits[0][1] if len(hits) == 1 else None


PASSIVE = re.compile(r"^(R|C|L|D|LED|TP|FB|F|Y|X|SW|BT|JP|Q|H|MH|NT)\d", re.I)
SUPPORTED_HOST = "ATMEGA328P"


def _named_chip(c: Component) -> str | None:
    """The chip a part's printed name points to (part number, or a board's name in its part or value field)."""
    for s in (c.part.value, c.value.value):
        chip = identity.board_chip(s)
        if chip:
            return chip
        base, _ = identity.normalize_part(s) if s else (None, None)
        if base and identity.device_info(base):
            return base
    return None


def host_candidates(comps: list[Component], chip: Component) -> list[Component]:
    """Parts the person could name as the host when no label says so: not the chip, not a passive or a test point."""
    return [c for c in comps if c is not chip and not PASSIVE.match(c.refdes)][:6]


def identify(comps: list[Component], pf: PeripheralFacts, host_hint: str | None = None, chip_hint: str | None = None,
             visible: dict[str, list[tuple[str, str | None]]] | None = None
             ) -> tuple[str, str, Component | None, Component | None]:
    """→ (status, message, chip, host). status: ok | IDENTITY_MISMATCH | NO_PROGRAMMABLE_IC | UNSUPPORTED_DEVICE |
    PICK_HOST (no label names the host: the person picks it from the parts read; never guessed).
    host_hint: the refdes the person picked. Accepted only if its label names no OTHER chip.
    chip_hint: the refdes the person picked as the datasheet's chip (when its name wasn't read).
    visible: the pins Pass A read per part, for the pin-table evidence."""
    chips = [c for c in comps if is_chip(c.part.value, c.value.value, pf.device)]
    how = "its printed name"
    if not chips and chip_hint:
        pick = next((c for c in comps if c.refdes == chip_hint), None)
        if pick is not None and not (pick.part.value or pick.value.value):
            chips, how = [pick], "the person's answer or its pin table"
    if not chips and visible:
        pin_hit = by_pins(comps, pf, visible)
        if pin_hit is not None:
            n, m = pin_match(visible[pin_hit.refdes], pf)
            chips, how = [pin_hit], f"pin names match the datasheet's pin table ({n} of {m})"
    if not chips:
        named = [c for c in comps if c.part.value or c.value.value]
        unnamed = [c for c in comps if not PASSIVE.match(c.refdes) and not (c.part.value or c.value.value)][:6]
        if unnamed:
            seen = "; ".join(f"{c.refdes} ({c.part.value or c.value.value or 'name not readable'})" for c in unnamed)
            return ("PICK_CHIP", f"No part's printed name was read as {pf.device} (read: {seen}). Which one is the "
                    f"{pf.device}?", None, None)
        found = ", ".join(sorted({c.part.value or c.value.value or c.refdes for c in named})) or "nothing"
        return ("IDENTITY_MISMATCH", f"The datasheet is for {pf.device}, but no part on the schematic is marked "
                f"{pf.device} (found: {found}). Upload the schematic that has it, or its datasheet.", None, None)
    chip = chips[0]
    hosts, unsupported = [], []
    for c in comps:
        if c in chips:
            continue
        named = _named_chip(c)
        info = identity.device_info(named) if named else None
        if named == SUPPORTED_HOST or (info and info.get("programmable") and info.get("supported")):
            hosts.append(c)
        elif named and (info is None or info.get("programmable")) and (info or identity.is_board(c.part.value or c.value.value)):
            unsupported.append((c, named))
        elif c.ic_class == "mcu" and not named:
            pass                                          # an MCU whose name couldn't be read: the person picks
    if host_hint:
        pick = next((c for c in comps if c.refdes == host_hint and c is not chip), None)
        if pick is None:
            return "PICK_HOST", f"{host_hint} isn't one of the parts read from this schematic.", chip, None
        named = _named_chip(pick)
        if named and named != SUPPORTED_HOST and (identity.device_info(named) or identity.is_board(pick.part.value or pick.value.value)):
            return ("UNSUPPORTED_DEVICE", f"{pick.refdes} is labelled {pick.part.value or pick.value.value} ({named}). "
                    "This version writes firmware for an ATmega328P host (Arduino Uno, Nano, Pro Mini or the bare chip).",
                    chip, None)
        return ("ok", f"{pick.refdes} programs {chip.refdes} ({pf.device}, by {how}) over I²C (host chosen by the person)",
                chip, pick)
    if hosts:
        return "ok", f"{hosts[0].refdes} programs {chip.refdes} ({pf.device}, by {how}) over I²C", chip, hosts[0]
    if unsupported:
        u, named = unsupported[0]
        return ("UNSUPPORTED_DEVICE", f"{pf.device} is programmed by {u.refdes} ({u.part.value or u.value.value or named}, "
                f"{named}). This version writes firmware for an ATmega328P host (Arduino Uno, Nano, Pro Mini or the bare "
                "chip); this host isn't one.", chip, None)
    cands = host_candidates(comps, chip)
    if not cands:
        return ("NO_PROGRAMMABLE_IC", f"{chip.refdes} ({pf.device}) is on the schematic, but no other part that could "
                "program it over I²C was read from the drawing.", chip, None)
    seen = "; ".join(f"{c.refdes} ({c.part.value or c.value.value or 'name not readable'})" for c in cands)
    return ("PICK_HOST", f"{chip.refdes} ({pf.device}) is on the schematic, but no part's label names the microcontroller "
            f"that programs it (read: {seen}). Which one is the ATmega328P host (an Arduino Uno, Nano, Pro Mini or the "
            "chip)?", chip, None)


def hints(nl: Netlist) -> tuple[str | None, str | None]:
    """(host, chip) as the parse settled them when no printed name did: the person's picks, or the chip's pin-table
    evidence. Later steps recompute identity with these, so a name the model didn't read doesn't undo the answer."""
    host = nl.target.refdes if nl.target and "chosen by the person" in nl.target.reason else None
    r = nl.peripheral.reason if nl.peripheral else ""
    chip = nl.peripheral.refdes if nl.peripheral and ("chosen by the person" in r or "pin table" in r) else None
    return host, chip


def _chip_reason(chip: Component, pf: PeripheralFacts, chip_hint: str | None, visible: dict) -> str:
    if is_chip(chip.part.value, chip.value.value, pf.device):
        return "matches the datasheet device by its printed name"
    if chip_hint == chip.refdes:
        return "the datasheet's chip, chosen by the person (its name wasn't read)"
    n, m = pin_match(visible.get(chip.refdes, []), pf)
    return f"the datasheet's chip: its pin names match the datasheet's pin table ({n} of {m})"


def _timed(run: llm.RunAccount, stage: str, fn):
    t0 = time.monotonic()
    run.event(stage=stage, phase="start")
    out = fn()
    run.event(stage=stage, phase="done", seconds=round(time.monotonic() - t0, 2))
    return out


def parse_pair(data: bytes, mime: str, inv: passes.Inventory, comps: list[Component], pf: PeripheralFacts,
               run: llm.RunAccount, *, run_id: str, use_cache: bool, sequential: bool = False,
               host_hint: str | None = None, chip_hint: str | None = None) -> tuple[Netlist, str, dict]:
    visible = {c.refdes: [(p.number, p.name) for p in c.pins_visible] for c in inv.components}
    status, msg, chip, host = identify(comps, pf, host_hint, chip_hint, visible)
    stats = lambda done: NetlistStats(calls=run.model_calls, passes=done, models=dict(run.answered_by))  # noqa: E731
    if status == "PICK_CHIP":                  # which part is the datasheet's chip (refs "chip:<refdes>")
        cands = [c for c in comps if not PASSIVE.match(c.refdes) and not (c.part.value or c.value.value)][:6]
        return (Netlist(run_id=run_id, components=comps, nets=[],
                        validation=Validation(warnings=[Issue(code="PICK_CHIP", message=msg,
                                                              refs=[f"chip:{c.refdes}" for c in cands])]),
                        stats=stats(["A"])), "needs_confirmation", {"inventory": inv.model_dump()})
    if status == "PICK_HOST":                  # one question, with the parts read as the answers (refs "host:<refdes>")
        cands = host_candidates(comps, chip)
        return (Netlist(run_id=run_id, components=comps, nets=[],
                        peripheral=Target(refdes=chip.refdes, part=pf.device, reason=_chip_reason(chip, pf, chip_hint, visible)),
                        validation=Validation(warnings=[Issue(code="PICK_HOST", message=msg,
                                                              refs=[f"host:{c.refdes}" for c in cands])]),
                        stats=stats(["A"])), "needs_confirmation", {"inventory": inv.model_dump()})
    if status != "ok":
        state = "rejected" if status == "UNSUPPORTED_DEVICE" else "blocked"
        return (Netlist(run_id=run_id, components=comps, nets=[],
                        peripheral=Target(refdes=chip.refdes, part=pf.device, reason=msg) if chip else None,
                        validation=Validation(errors=[Issue(code=status, message=msg)]), stats=stats(["A"])),
                state, {"inventory": inv.model_dump()})
    inv_by_ref = {c.refdes: c for c in inv.components}
    chip_pins = {p.number: p.name for p in pf.pins} or {p.number: p.name for p in inv_by_ref[chip.refdes].pins_visible}
    host_pins = {p.number: p.name for p in inv_by_ref[host.refdes].pins_visible}
    if not chip_pins or not host_pins:
        who = chip if not chip_pins else host
        msg2 = (f"{who.refdes}'s pins couldn't be read from the drawing, so the I²C wiring between {host.refdes} and "
                f"{chip.refdes} can't be traced. Upload a clearer schematic.")
        return (Netlist(run_id=run_id, components=comps, nets=[],
                        target=Target(refdes=host.refdes, part=host.part.value or "unknown", reason=msg),
                        peripheral=Target(refdes=chip.refdes, part=pf.device, reason=msg),
                        validation=Validation(errors=[], warnings=[Issue(code="PINS_UNREAD", message=msg2)]),
                        stats=stats(["A"])), "needs_confirmation", {"inventory": inv.model_dump()})
    pair = {chip.refdes: sorted(chip_pins, key=lambda x: (len(x), x)), host.refdes: sorted(host_pins, key=lambda x: (len(x), x))}
    nets_known = list(dict.fromkeys(inv.net_labels_seen + inv.power_symbols_seen))
    kw = {"use_cache": use_cache}
    jobs = {"B2": lambda: passes.pass_b2(data, mime, run, nets_known, list(inv_by_ref), **kw),
            "B1:others": lambda: passes.pass_b1_others(data, mime, run, pair, nets_known, **kw)}
    if sequential:
        res = {k: _timed(run, k, f) for k, f in jobs.items()}
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:      # the visitor's key travels with the context (parse.py)
            futs = {k: pool.submit(contextvars.copy_context().run, _timed, run, k, f) for k, f in jobs.items()}
            res = {k: f.result() for k, f in futs.items()}
    done = ["A", "B1", "B2"]
    valid = {r: set(p) for r, p in pair.items()}
    b1 = [a for a in res["B1:others"] if str(a.pin) in valid.get(a.refdes, set())]
    b2 = res["B2"]
    raw_b2 = [(n.name, m.refdes, str(m.pin)) for n in b2.nets for m in n.members]
    for n in b2.nets:
        n.members = [m for m in n.members if str(m.pin) in valid.get(m.refdes, set())]
    views = reconcile.build_views(b1, b2.nets)
    all_pins = [(r, p) for r, ps in pair.items() for p in ps]
    pin_names = {(chip.refdes, n): nm for n, nm in chip_pins.items()} | {(host.refdes, n): nm for n, nm in host_pins.items()}
    resolved, disputes = reconcile.first_pass(views, all_pins)
    left = []
    if disputes:
        limit = config.models_config()["limits"]["requery_max_pins"]
        qs = reconcile.requery_questions(disputes, chip.refdes, pin_names, set(), limit)
        answers = {}
        if qs:
            c_out = _timed(run, "C", lambda: passes.pass_c(data, mime, run, qs, **kw))
            done.append("C")
            answers = {a.q: a.answer for a in c_out.answers}
        left = reconcile.apply_answers(resolved, disputes, qs, answers)
    pins_by_ref, nets = reconcile.to_pins_and_nets(all_pins, resolved, left, pin_names, views)
    for c in comps:
        c.pins = pins_by_ref.get(c.refdes, [])
    warnings = []
    for net, r, p in raw_b2:
        if r in valid and p not in valid[r]:
            warnings.append(Issue(code="B1_INVALID_PAIR", message=f"dropped {r} pin {p} (not one of its pins)"))
    nl = Netlist(run_id=run_id, components=comps, nets=nets,
                 target=Target(refdes=host.refdes, part=host.part.value or host.value.value or "unknown",
                               reason=msg),
                 peripheral=Target(refdes=chip.refdes, part=pf.device, reason=_chip_reason(chip, pf, chip_hint, visible)),
                 disputes=left, validation=Validation(warnings=warnings[:10]), stats=stats(done))
    return nl, "interpreting", {"inventory": inv.model_dump(), "kinds": {n.name: N.kind(n.name) for n in nets}}
