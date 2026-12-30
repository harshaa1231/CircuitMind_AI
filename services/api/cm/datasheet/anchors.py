"""Born-digital page text with page anchors (BACKEND_SPEC.md §2.1). Text extraction, not OCR.

Deviation from §2.1 : pymupdf `page.get_text()` is used for both locating
and citation checks. pymupdf4llm markdown took no part in either and is not needed; the raw page text
is what quotes are checked against.
"""
from __future__ import annotations

import re

import pymupdf

_DASH = re.compile(r"[‐-―−]")
_WS = re.compile(r"\s+")


def page_texts(pdf: bytes) -> list[str]:
    """Index i holds page i+1. Opened from memory; nothing is written to disk."""
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return [p.get_text() for p in doc]


def has_text_layer(text: str) -> bool:
    return len(text.strip()) >= 50


def normalize(s: str) -> str:
    """Collapse whitespace; unify dashes to '-'; drop soft hyphens and private-use glyphs (©, bullets)."""
    s = s.replace("­", "")
    s = "".join(ch for ch in s if not 0xE000 <= ord(ch) <= 0xF8FF)
    s = _DASH.sub("-", s).replace("”", '"').replace("“", '"').replace("’", "'")
    return _WS.sub(" ", s).strip()


def dehyphenate(s: str) -> str:
    """'over- ride' → 'override' (line-break hyphenation)."""
    return re.sub(r"(\w)- (\w)", r"\1\2", s)
