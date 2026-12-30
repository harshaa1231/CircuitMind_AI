"""Datasheet entry points (BACKEND_SPEC.md §2.6).

library(pdf)                    : known sha256 → cached facts (0 calls); else locate → subset → extract → facts.
locate_from_text(sha, pages)    : upload mode step 2 (0 calls): library hit, or page targets from client text.
upload(subset, orig_pages, sha) : upload mode step 4: re-extract the subset's text server-side, extract, facts
                                  (datasheet_only: no ATDF for an unknown file).
"""
from __future__ import annotations

import hashlib
import json

from cm import config, llm
from cm.contracts import DeviceFacts
from cm.datasheet import extract, facts as facts_mod, locate as locate_mod
from cm import pdfsafe
from cm.datasheet.anchors import page_texts

LIBRARY_DIR = config.DATA / "demo_cache" / "datasheets"


def library_facts(sha256: str) -> DeviceFacts | None:
    p = LIBRARY_DIR / f"{sha256}.json"
    return DeviceFacts.model_validate_json(p.read_text()) if p.exists() else None


def run_full(pdf: bytes, *, run: llm.RunAccount, mode: str = "datasheet+atdf", mpn: str = "ATmega328P",
             run_id: str = "datasheet", use_cache: bool = True) -> tuple[DeviceFacts, dict]:
    """CLI / library build: the server has the whole file."""
    sha = hashlib.sha256(pdf).hexdigest()
    texts = page_texts(pdf)
    found = locate_mod.locate(texts)
    groups = locate_mod.group_pages(found)
    orig = sorted({p for ps in groups.values() for p in ps})
    subset = extract.subset_pdf(pdf, orig)
    fields = extract.extract_groups(subset, orig, groups, mpn=mpn, run=run, use_cache=use_cache)
    df = facts_mod.assemble(fields, run_id=run_id, sha256=sha, pages=len(texts), first_page_text=texts[0],
                            mpn=mpn, mode=mode)
    return df, {"located": found, "groups": groups, "fields": [f.model_dump(exclude={"page_text"}) for f in fields]}


def locate_from_text(sha256: str, pages: list[dict]) -> dict:
    hit = library_facts(sha256)
    if hit is not None:
        return {"library_hit": True, "device_facts": hit.dump()}
    texts = [""] * max(p["page"] for p in pages)
    for p in pages:
        texts[p["page"] - 1] = p["text"]
    found = locate_mod.locate(texts)
    targets = locate_mod.group_pages(found)
    from cm.peripheral.facts import looks_like_peripheral, peripheral_pages
    if looks_like_peripheral(texts):          # an I²C chip's datasheet, not a microcontroller's (cm/peripheral)
        return {"library_hit": False, "kind": "peripheral", "targets": {"peripheral": peripheral_pages(texts)}}
    return {"library_hit": False, "targets": targets}


def upload(subset: bytes, orig_pages: list[int], sha256: str, first_page_text: str, *, run: llm.RunAccount,
           mpn: str = "ATmega328P", use_cache: bool = False) -> DeviceFacts:
    """`orig_pages` are client-reported (labelled so in every cite). Groups are recomputed server-side from
    the subset's own text, so the client can't steer which page a fact is checked against."""
    texts = pdfsafe.texts(subset)                      # limited child process (cm/pdfsafe.py)
    from cm.peripheral.facts import looks_like_peripheral
    if looks_like_peripheral(texts):          # decided again from the server's own text, never the client's word
        return upload_peripheral(subset, orig_pages, sha256, texts, run=run, use_cache=use_cache)
    full = [""] * (max(orig_pages) if orig_pages else 0)
    for p, t in zip(orig_pages, texts):
        full[p - 1] = t
    groups = locate_mod.group_pages(locate_mod.locate(full))
    fields = extract.extract_groups(subset, orig_pages, groups, mpn=mpn, run=run, use_cache=use_cache)
    return facts_mod.assemble(fields, run_id="upload", sha256=sha256, pages=max(orig_pages),
                              first_page_text=first_page_text or (texts[0] if texts else ""), mpn=mpn,
                              # an uploaded ATmega328P datasheet is cross-checked against Microchip's own machine-readable
                              # device file (data/atdf): pin numbers from a figure get an independent second source
                              mode="datasheet+atdf" if mpn.upper() == "ATMEGA328P" else "datasheet_only",
                              pages_from_client=True)


def upload_peripheral(subset: bytes, orig_pages: list[int], sha256: str, texts: list[str], *, run: llm.RunAccount,
                      use_cache: bool = False) -> DeviceFacts:
    """An I²C chip's datasheet → device_facts/v1 with `peripheral` set (cm/peripheral/facts.py). One model call."""
    from cm.contracts import Device, Document, F, FactScores
    from cm.peripheral import facts as pfacts
    pf = pfacts.extract(subset, orig_pages, texts, run, use_cache=use_cache)
    doc_id, rev, _ = facts_mod.document_identity(texts[0] if texts else "")
    if pf is None:
        mpn = F.unknown()
    else:
        mpn = F.known(pf.device)
    kept = 0 if pf is None else (len(pf.registers) + len(pf.pins) + len(pf.addresses) + len(pf.sequence)
                                 + (3 if pf.counter else 0))
    total = kept + (0 if pf is None else len(pf.dropped))
    return DeviceFacts(run_id="upload", mode="datasheet_only", device=Device(mpn=mpn, family=None),
                       document=Document(id=doc_id, revision=rev, sha256=sha256, pages=max(orig_pages) if orig_pages else 0),
                       packages={}, registers=[], rules=[],
                       scores=FactScores(fields=total, citation_valid_pct=round(100 * kept / total, 1) if total else None),
                       peripheral=pf)


def save_library(df: DeviceFacts) -> None:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    (LIBRARY_DIR / f"{df.document.sha256}.json").write_text(json.dumps(df.dump(), indent=1) + "\n")
