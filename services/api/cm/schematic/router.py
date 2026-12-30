"""Multi-page page router (EVAL.md step 2). README rule 1 still holds: no OCR, no rendering, no reading the
PDF's text layer. The browser splits the document into single-page PDFs with pdf-lib copyPages (bytes copied, nothing
rendered); the model reads those pages; everything after that is deterministic code here.

1. triage   one cheap-model call per batch of ≤ 8 pages (config `triage`): per page its kind (schematic sheet,
            datasheet, BOM, layout, text, other), the ICs with part numbers, the sheet name, and every global /
            hierarchical / off-page label and named net. Cached PER PAGE: sha256(page bytes + prompt version + model),
            so a re-upload or a reordered document only sends pages not seen before.
2. select   find the target reprogrammable MCU with the same identity rules a single-page read uses
            (identity.select_target). Several candidate chips → ONE question listing them with page numbers.
            Then follow labels outward from the MCU's sheet(s) (power and clock first, then the rest), up to
            MAX_DEEP pages, and say why every other page was skipped.
3. The selected pages are copied into one subset PDF (browser) and read by the existing passes; every component's
   page number is mapped back to the original document (jobwork, `orig_pages`).
"""
from __future__ import annotations

import hashlib
from typing import Literal, Optional

from pydantic import BaseModel, Field

from cm import cache as cache_mod, config, llm, prompts
from cm.schematic.identity import select_target

BATCH = 8
MAX_DEEP = 6
POWER = {"VCC", "+5V", "5V", "+3V3", "3V3", "VDD", "AVCC", "GND", "GNDA", "AGND", "VIN", "+12V"}
POWER_CLOCK = POWER | {"XTAL1", "XTAL2", "XTAL", "OSC1", "OSC2", "RESET"}
Kind = Literal["schematic", "datasheet", "bom", "layout", "text", "other"]


class TriIC(BaseModel):
    refdes: str = Field(max_length=16)
    part: Optional[str] = Field(default=None, max_length=48)
    ic_class: Literal["mcu", "fpga_cpld", "other"] = "other"


class TriPage(BaseModel):
    page: int
    kind: Kind
    sheet: Optional[str] = Field(default=None, max_length=80)
    ics: list[TriIC] = Field(default_factory=list, max_length=40)
    labels: list[str] = Field(default_factory=list, max_length=200)


# What the model fills: the same fields WITHOUT length limits. Gemini refuses a structured-output schema with
# maxLength/maxItems on nested lists ("too many states for serving", measured 25 Nov 2026), so the limits are applied
# in code right after (_bounded), and the API's own validation (TriPage) keeps them.
class _MIC(BaseModel):
    refdes: str
    part: Optional[str] = None
    ic_class: Literal["mcu", "fpga_cpld", "other"] = "other"


class _MPage(BaseModel):
    page: int
    kind: Kind
    sheet: Optional[str] = None
    ics: list[_MIC] = []
    labels: list[str] = []


class TriOut(BaseModel):
    pages: list[_MPage]


def _bounded(p: _MPage) -> TriPage:
    return TriPage(page=p.page, kind=p.kind, sheet=(p.sheet or None) and p.sheet[:80],
                   ics=[TriIC(refdes=i.refdes[:16], part=(i.part or None) and i.part[:48], ic_class=i.ic_class) for i in p.ics[:40]],
                   labels=[lb[:64] for lb in p.labels[:200]])


def _page_key(data: bytes, model: str) -> str:
    pv = config.models_config()["prompt_versions"].get("TRI", "t1")
    return hashlib.sha256(b"TRIPAGE\0" + pv.encode() + b"\0" + model.encode() + b"\0" + hashlib.sha256(data).digest()).hexdigest()


def triage(pages: list[tuple[int, bytes]], run: llm.RunAccount, *, use_cache: bool = True) -> list[TriPage]:
    """pages: (original page number, single-page PDF bytes). → one TriPage per page, in order."""
    cache = cache_mod.Cache()
    models = [m["model_id"] for m in llm._models_for("triage")]
    done: dict[int, TriPage] = {}
    todo: list[tuple[int, bytes]] = []
    for no, data in pages:
        hit = next((h for m in models if use_cache for h in [cache.get(_page_key(data, m))] if h is not None), None)
        if hit is not None:
            done[no] = TriPage.model_validate({**hit["response"], "page": no})
            run.event(task="TRI", model=hit.get("model"), cached=True, ms=0)
        else:
            todo.append((no, data))
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        parts: list = [prompts.tri_user([no for no, _ in batch])]
        for no, data in batch:
            parts += [f"[page {no}]", (data, "application/pdf")]
        out, meta = llm.call("TRI", parts, TriOut, model_key="triage", run=run, system=prompts.TRI_SYSTEM, use_cache=use_cache)
        got = {p.page: _bounded(p) for p in out.pages}
        for no, data in batch:
            p = got.get(no) or TriPage(page=no, kind="other")          # a page the model skipped: kind other, no data
            done[no] = p
            if use_cache and no in got:
                cache.put(_page_key(data, meta["model"]), {"task": "TRIPAGE", "model": meta["model"],
                                                           "response": p.model_dump(mode="json")})
    return [done[no] for no, _ in pages]


def select(tri: list[TriPage], datasheet_mpn: str | None, covered: list[str] | None = None,
           target: str | None = None, peripheral: str | None = None) -> dict:
    """Deterministic page selection. → {state, question?, candidates, target, selected: [page], pages: [map rows]}.
    state: "ok" | "question" (several candidate MCUs; `target` = "<page>:<refdes>" answers it) | an identity code."""
    sch = [p for p in tri if p.kind == "schematic"]
    rows = {p.page: {"page": p.page, "kind": p.kind, "sheet": p.sheet, "read": False, "why": None} for p in tri}
    for p in tri:
        if p.kind != "schematic":
            rows[p.page]["why"] = f"not a schematic sheet ({p.kind})"
    comps = [{"refdes": ic.refdes, "part": ic.part, "ic_class": ic.ic_class, "page": p.page} for p in sch for ic in p.ics]
    if peripheral:
        # the datasheet is an I²C chip's (cm/peripheral): its sheet is the target sheet, and a microcontroller on a
        # linked sheet is its host, not "another board"
        ident = _peripheral_ident(comps, peripheral)
        cands = [c for c in comps if _is_chip(c, peripheral)] if ident.status == "ok" else []
    else:
        ident = select_target(comps, datasheet_mpn, covered)
        cands = [c for c in comps if ident.target and _same_part(c, ident.target)] if ident.status == "ok" else []
    out = {"state": ident.status, "message": ident.message, "candidates": [], "target": None, "selected": [],
           "pages": [rows[p.page] for p in tri]}
    if peripheral and ident.status != "ok" and 0 < len(sch) <= MAX_DEEP:
        # the chip's name wasn't read on any sheet (the sorter reads names quickly): read every schematic sheet and
        # let the deep reading find it (by name or by its pin table) or ask which part it is
        for p in sch:
            rows[p.page].update(read=True, why=f"{peripheral}'s name wasn't read on any sheet: every schematic sheet is read")
        out.update(state="ok", message=f"{peripheral} not named on any sheet; reading all {len(sch)} schematic sheets",
                   selected=sorted(p.page for p in sch), pages=[rows[p.page] for p in tri])
        return out
    if ident.status != "ok":
        for r in rows.values():
            if r["why"] is None:
                r["why"] = "not read: the identity check stopped the run"
        return out
    distinct = sorted({(c["page"], c["refdes"]) for c in cands})
    boards = sorted({c["page"] for c in cands})
    # the target device on more than one page → one question. Two boards in one PDF often both call it U1, so the same
    # reference on two pages is NOT assumed to be one chip (measured 25 Nov 2026 on board A + board B in one PDF)
    if target is None and len(distinct) > 1:
        out.update(state="question", candidates=[{"page": pg, "refdes": r, "part": next(c["part"] for c in cands if c["page"] == pg and c["refdes"] == r)}
                                                for pg, r in distinct],
                   message=f"This document has {len(distinct)} {datasheet_mpn or 'matching'} chips. Which one should the "
                           "firmware run on? " + "; ".join(f"{r} on page {pg}" for pg, r in distinct))
        for r in rows.values():
            if r["why"] is None:
                r["why"] = "waiting for the answer: which chip"
        return out
    if target:
        pg, _, ref = target.partition(":")
        pick = next((c for c in cands if str(c["page"]) == pg and c["refdes"] == ref), None)
        if pick is None:
            out.update(state="question", message="That answer isn't one of the chips found: " +
                       "; ".join(f"{r} on page {p}" for p, r in distinct))
            return out
        boards = [pick["page"]]
        out["target"] = {"page": pick["page"], "refdes": pick["refdes"]}
        out["message"] = f"{pick['refdes']} ({pick['part']}) on page {pick['page']}, chosen by the person running it"
    else:
        out["target"] = {"page": boards[0], "refdes": ident.target["refdes"]}
    # follow labels outward from the MCU's sheet(s): power and clock first, then any other shared label. With
    # several boards in one document, a power or ground name alone links everything, so it doesn't count, and a
    # page holding another candidate chip belongs to another board.
    several = len(distinct) > 1
    other_boards = {c["page"] for c in cands} - set(boards)
    chosen = list(dict.fromkeys(boards))
    labels = {lb for p in sch if p.page in chosen for lb in p.labels}
    # two boards in one document each number their parts from U1; a sheet reusing a chip reference already on the
    # target's sheets is a different board (measured 25 Nov 2026: Arduino's kit Uno + its LM386 board, both "U1")
    chosen_refs = {ic.refdes for p in sch if p.page in chosen for ic in p.ics}
    others = [p for p in sch if p.page not in chosen]

    def link(p: TriPage) -> set[str]:
        # power and ground names are global in every design, so on their own they don't join two sheets (a mixed
        # document's other boards all have GND); clock and signal labels do
        return (labels & set(p.labels)) - POWER

    def score(p: TriPage) -> tuple[int, int]:
        shared = link(p)
        return (len(shared & POWER_CLOCK), len(shared))
    for p in sorted(others, key=score, reverse=True):
        shared = link(p)
        if not peripheral and _other_programmable(p, ident.target):
            rows[p.page]["why"] = "holds another programmable chip (a different board or a helper chip, not the target)"
            continue
        clash = {ic.refdes for ic in p.ics} & chosen_refs
        if clash:
            rows[p.page]["why"] = f"reuses {', '.join(sorted(clash))} from the target's sheet (a separate board)"
            continue
        if p.page in other_boards:
            rows[p.page]["why"] = "holds another candidate chip (a different board)"
            continue
        if not shared:
            rows[p.page]["why"] = "no label shared with the MCU's sheets other than power and ground"
            continue
        if len(chosen) >= MAX_DEEP:
            rows[p.page]["why"] = f"over the {MAX_DEEP}-page cap (shares {', '.join(sorted(shared)[:4])})"
            continue
        chosen.append(p.page)
        labels |= set(p.labels)
        chosen_refs |= {ic.refdes for ic in p.ics}
    own = f"{peripheral}'s sheet" if peripheral else "the MCU's sheet"
    for pg in chosen:
        rows[pg].update(read=True, why=own if pg in boards[:1] else f"connected to {own} by labels")
    out.update(state="ok", selected=sorted(chosen), pages=[rows[p.page] for p in tri])
    return out


def _other_programmable(p: TriPage, target: dict) -> bool:
    from cm.schematic.identity import device_info, normalize_part
    for ic in p.ics:
        base = normalize_part(ic.part)[0]
        if base == target.get("base"):
            continue
        if ic.ic_class in ("mcu", "fpga_cpld") or (device_info(base) or {}).get("programmable"):
            return True
    return False


def _same_part(c: dict, t: dict) -> bool:
    from cm.schematic.identity import normalize_part
    return normalize_part(c.get("part"))[0] == t.get("base")


def _is_chip(c: dict, device: str) -> bool:
    from cm.peripheral.schematic import is_chip
    return is_chip(c.get("part"), None, device)


def _peripheral_ident(comps: list[dict], device: str):
    from cm.schematic.identity import IdentityResult
    hit = next((c for c in comps if _is_chip(c, device)), None)
    if hit is None:
        found = ", ".join(sorted({c.get("part") or c["refdes"] for c in comps})) or "nothing"
        return IdentityResult("IDENTITY_MISMATCH", f"The datasheet is for {device}, but no sheet shows a {device} "
                              f"(found: {found}).", None, [], [])
    return IdentityResult("ok", f"{hit['refdes']} ({device})", {"refdes": hit["refdes"], "part": hit.get("part"),
                                                                "base": device}, [], [])
