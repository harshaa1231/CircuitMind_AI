"""Datasheet extraction from page-subset PDFs (BACKEND_SPEC.md §2.3, §2.6).

Library mode and upload mode share one path: a ≤ 12-page subset PDF + the original page number of
each subset page. Per group (pins / rules / regs) the subset is cut further and sent to the model
WITH the text the server itself extracted from that subset (never client-supplied text). Subset page
k → original page is mapped in code; the model is never asked for an original page number.
No rasterizing, no OCR: pages travel as PDF.
"""
from __future__ import annotations

from typing import Literal, Optional

import pymupdf
from pydantic import BaseModel

from cm import llm, prompts
from cm import pdfsafe
from cm.datasheet.anchors import page_texts
from cm.datasheet.locate import SUMMARY_ROWS


class DSField(BaseModel):
    key: str
    value: Optional[str] = None
    quote: Optional[str] = None
    subset_page: Optional[int] = None
    evidence: Literal["text", "table", "figure", "scan"] = "text"
    figure: Optional[str] = None
    status: Literal["known", "unknown"]


class DSOut(BaseModel):
    fields: list[DSField]


class Extracted(BaseModel):
    """A model-extracted field mapped back to the original document."""
    group: str
    key: str
    value: Optional[str]
    quote: Optional[str]
    page: Optional[int]                 # original page number (mapped in code)
    page_text: Optional[str]            # server-extracted text of that page, for the citation check
    evidence: str
    figure: Optional[str]
    status: str


def subset_pdf(pdf: bytes, pages: list[int]) -> bytes:
    """New PDF holding exactly `pages` (1-based) of `pdf`, in order. Deterministic bytes (cache keys)."""
    with pymupdf.open(stream=pdf, filetype="pdf") as src, pymupdf.open() as out:
        for p in pages:
            out.insert_pdf(src, from_page=p - 1, to_page=p - 1)
        out.set_metadata({})
        return out.tobytes(garbage=3, deflate=True, no_new_id=True)


def extract_groups(subset: bytes, orig_pages: list[int], groups: dict[str, list[int]], *, mpn: str,
                   run: llm.RunAccount, use_cache: bool = True) -> list[Extracted]:
    """`subset`: ≤ 12-page PDF; `orig_pages[i]` = original page of subset page i+1;
    `groups`: {group: [original pages]}. One model call per non-empty group."""
    texts = pdfsafe.texts(subset)                      # server-side text of the subset itself, in a limited child process
    index = {p: i for i, p in enumerate(orig_pages)}   # original page → subset index
    out: list[Extracted] = []
    for group, pages in groups.items():
        pages = [p for p in pages if p in index]
        if not pages:
            continue
        sub = subset_pdf(subset, [index[p] + 1 for p in pages])
        sub_texts = [texts[index[p]] for p in pages]
        user = prompts.ds_user(mpn, group, sub_texts, SUMMARY_ROWS if group == "regs" else None)
        res, _ = llm.call(f"DS:{group}", [(sub, "application/pdf"), user], DSOut, model_key="datasheet",
                          run=run, system=prompts.DS_SYSTEM, use_cache=use_cache)
        for f in res.fields:
            k = f.subset_page
            ok = isinstance(k, int) and 1 <= k <= len(pages)
            out.append(Extracted(group=group, key=f.key, value=f.value, quote=f.quote,
                                 page=pages[k - 1] if ok else None, page_text=sub_texts[k - 1] if ok else None,
                                 evidence=f.evidence, figure=f.figure, status=f.status))
    return out
