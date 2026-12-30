"""Assemble device_facts.json (BACKEND_SPEC.md §2.6; CONTRACTS.md §3; README rule 3).

* A field is `known` only with a verified citation (or, for figure/scan evidence, a corroboration).
  A failed citation drops the field; it is counted in citation_valid_pct BEFORE dropping.
* Register rows are checked twice: the quote must match the page (table check), and the bit positions
  the model reports must equal the positions parsed from the quoted row itself.
* ATDF scores every register (position-based) and corroborates package pin numbers (datasheet+atdf mode).
* Document id / revision / covered devices are read from the page header text by code, not by the model.
"""
from __future__ import annotations

import re

from cm.contracts import (AtdfCheck, Bit, Cite, Device, DeviceFacts, Document, F, FactScores, PackageFacts,
                          PinFact, REQUIRED_REGISTERS, REQUIRED_RULES, Register, Rule)
from cm.datasheet import atdf as atdf_mod
from cm.datasheet.anchors import normalize
from cm.datasheet.citations import register_row, verify
from cm.datasheet.extract import Extracted

PACKAGES = {"PDIP-28": 28, "TQFP-32": 32}
DOC_ID = re.compile(r"\b(DS\d{8})([A-Z])?-page\s+(\d+)")
TITLE = re.compile(r"ATmega48A/PA/88A/PA/168A/PA/328/P")


def document_identity(first_page_text: str, page_no: int = 1) -> tuple[F, F, Cite | None]:
    m = DOC_ID.search(normalize(first_page_text))
    if not m:
        return F.unknown(), F.unknown(), None
    cite = Cite(doc="datasheet", page=page_no, section="page header", quote=m.group(0), verified=True, evidence="text")
    rev = F.known(m.group(2)) if m.group(2) else F.unknown()
    return F.known(m.group(1)), rev, cite


def covered_devices(first_page_text: str) -> list[str]:
    """'ATmega48A/PA/88A/PA/168A/PA/328/P' → the devices this datasheet documents."""
    if not TITLE.search(first_page_text):
        return []
    return ["ATMEGA48A", "ATMEGA48PA", "ATMEGA88A", "ATMEGA88PA", "ATMEGA168A", "ATMEGA168PA", "ATMEGA328", "ATMEGA328P"]


def _cite(x: Extracted, verified: bool, section: str | None = None) -> Cite:
    return Cite(doc="datasheet", page=x.page, section=section, quote=x.quote, verified=verified,
                evidence=x.evidence, figure=x.figure)


def assemble(fields: list[Extracted], *, run_id: str, sha256: str, pages: int, first_page_text: str,
             mpn: str = "ATmega328P", mode: str = "datasheet+atdf", pages_from_client: bool = False) -> DeviceFacts:
    use_atdf = mode == "datasheet+atdf"
    data = atdf_mod.load() if use_atdf else None
    known = [f for f in fields if f.status == "known" and f.value]
    n_fields, n_valid = len(known), 0
    by_ev = {"text": 0, "table": 0, "figure": 0, "scan": 0}
    uncorroborated = 0

    def ok(f: Extracted) -> bool:
        return verify(_cite(f, False), f.page_text, f.value)

    # ---- pins: alternate functions first (table/text), then package pin names (figure) ----
    alts: dict[str, tuple[list[str], Cite]] = {}
    for f in known:
        if f.key.startswith("alt:"):
            v = ok(f)
            n_valid += v
            if v:
                alts[f.key[4:].upper()] = ([a for a in f.value.split("/") if a], _cite(f, True, "Alternate Functions"))
                by_ev[f.evidence] += 1
    packages = {p: PackageFacts(pins=[]) for p in PACKAGES}
    for f in known:
        m = re.fullmatch(r"pinout:(PDIP-28|TQFP-32)", f.key)
        if not m:
            continue
        pkg = m.group(1)
        pairs = re.findall(r"(\d+)\s*=\s*([A-Za-z0-9+]+)", f.value)
        caption_ok = ok(f) or (f.evidence == "figure" and f.figure and f.page_text and normalize(f.figure) in normalize(f.page_text))
        for num, name in pairs:
            name = name.upper()
            if int(num) > PACKAGES[pkg]:
                continue
            # figure evidence: caption on the page AND the pin's name among the figure's text labels
            v = bool(caption_ok) and verify(Cite(quote=f.quote, evidence="figure", figure=f.figure), f.page_text, name)
            n_fields += 1
            n_valid += v
            corr = []
            if use_atdf and atdf_mod.pin_pad(pkg, num, data) == name:
                corr.append("atdf")
            if not v and not corr:
                continue
            if f.evidence in ("figure", "scan") and not corr:
                uncorroborated += 1
            by_ev[f.evidence] += 1
            cite = Cite(doc="datasheet", page=f.page, section="Pin Configurations", quote=f.quote, verified=v,
                        evidence=f.evidence, figure=f.figure, corroborated_by=corr,
                        page_reported_by_client=pages_from_client or None)
            alt, alt_cite = alts.get(name, ([], None))
            packages[pkg].pins.append(PinFact(number=num, name=name, alt=alt, cite=cite, alt_cite=alt_cite))
        n_fields -= 1                                   # the package field itself was counted once in `known`
    for p in packages.values():
        p.pins.sort(key=lambda x: int(x.number))

    # ---- registers ----
    regs: list[Register] = []
    compared = agreed = 0
    for f in known:
        if not f.key.startswith("reg:"):
            continue
        name = f.key[4:].upper()
        addr, _, bits_s = f.value.partition("|")
        claimed = [(b.strip().upper(), 7 - i) for i, b in enumerate(bits_s.split(",")) if bits_s and b.strip() not in ("-", "")]
        parsed = register_row(f.quote or "", name)
        claimed_addr = addr.strip().lower()
        v = (ok(f) and parsed is not None and claimed_addr in (parsed[0], parsed[2])
             and sorted(parsed[1]) == sorted(claimed))
        n_valid += v
        if not v:
            continue
        by_ev[f.evidence] += 1
        chk = None
        if use_atdf:
            c = atdf_mod.compare_register(name, parsed[0], parsed[1], data)
            compared += 1
            agreed += c["agree"]
            chk = AtdfCheck(address=c["address"], agree=c["agree"])
        regs.append(Register(name=name, address=parsed[0], bits=[Bit(name=n, bit=b) for n, b in parsed[1]],
                             cite=_cite(f, True, "Register Summary"), atdf=chk))

    # ---- rules ----
    rules: list[Rule] = []
    for f in known:
        if not f.key.startswith("rule:"):
            continue
        v = ok(f)
        n_valid += v
        if v and f.key[5:] in REQUIRED_RULES:
            by_ev[f.evidence] += 1
            rules.append(Rule(id=f.key[5:], text=f.value, cite=_cite(f, True)))

    doc_id, rev, _ = document_identity(first_page_text)
    covers = covered_devices(first_page_text)
    mpn_f = F.known(mpn) if mpn.upper() in covers else F.unknown()
    return DeviceFacts(
        run_id=run_id, mode=mode, device=Device(mpn=mpn_f, family="megaAVR" if covers else None),
        document=Document(id=doc_id, revision=rev, sha256=sha256, pages=pages),
        packages=packages, registers=sorted(regs, key=lambda r: r.name), rules=sorted(rules, key=lambda r: r.id),
        scores=FactScores(fields=n_fields, citation_valid_pct=round(100 * n_valid / n_fields, 1) if n_fields else None,
                          atdf_compared=compared, atdf_agree_pct=round(100 * agreed / compared, 1) if compared else None,
                          by_evidence=by_ev, uncorroborated=uncorroborated))


def missing(facts: DeviceFacts) -> dict[str, list[str]]:
    """What codegen needs that is not known with a verified cite."""
    have_r = {r.name for r in facts.registers}
    have_rules = {r.id for r in facts.rules}
    return {"registers": [r for r in REQUIRED_REGISTERS if r not in have_r],
            "rules": [r for r in REQUIRED_RULES if r not in have_rules]}
