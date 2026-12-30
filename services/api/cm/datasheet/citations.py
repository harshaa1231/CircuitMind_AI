"""Citation checks by evidence kind (BACKEND_SPEC.md §2.3b–2.4; README rule 3).

verify(cite, page_text, value) → bool
  text   : the normalized quote (≥ 12 chars) is a substring of the normalized page text
           (whitespace and line-break hyphenation differences only).
  table  : the quote's tokens (≥ 2 chars each, at least 3) appear on the page in the same order within a
           400-character window. Extraction can interleave columns, so an exact substring is too strict,
           while ordered tokens still can't be invented.
  figure : the caption (e.g. "Figure 1-1") is on the page AND the value appears in the page's text
           labels (vector figures). Otherwise it needs corroboration (never verified here).
  scan   : never verified by a text check (corroboration only).

register_row(quote, name) parses a Register Summary row from the quote itself, so the bit positions a
model reports can be checked against the quoted cell order, not just its tokens.
"""
from __future__ import annotations

import re

from cm.contracts import Cite
from cm.datasheet.anchors import dehyphenate, has_text_layer, normalize

MIN_QUOTE = 12
TABLE_WINDOW = 400
MIN_TABLE_TOKENS = 3


def _text_ok(quote: str, page: str) -> bool:
    q, p = normalize(quote), normalize(page)
    if len(q) < MIN_QUOTE:
        return False
    return q in p or dehyphenate(q) in dehyphenate(p)


def _tokens(s: str) -> list[str]:
    return [t for t in normalize(s).split(" ") if len(t) >= 2]


def _table_ok(quote: str, page: str) -> bool:
    toks = _tokens(quote)
    if len(toks) < MIN_TABLE_TOKENS or len(normalize(quote)) < MIN_QUOTE:
        return False
    words = normalize(page).split(" ")
    pos, off = [], 0
    for w in words:                       # character offset of every page word
        pos.append(off)
        off += len(w) + 1
    for start, w in enumerate(words):
        if w != toks[0]:
            continue
        j, k = start, 1
        while k < len(toks):
            j += 1
            while j < len(words) and words[j] != toks[k]:
                j += 1
            if j >= len(words) or pos[j] - pos[start] > TABLE_WINDOW:
                break
            k += 1
        if k == len(toks):
            return True
    return False


def _figure_ok(cite: Cite, value: str | None, page: str) -> bool:
    if not cite.figure or normalize(cite.figure) not in normalize(page):
        return False
    if value is None:
        return False
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(normalize(str(value)))}(?![A-Za-z0-9])", normalize(page)) is not None


def verify(cite: Cite, page_text: str | None, value: str | None = None) -> bool:
    if page_text is None or not cite.quote and cite.evidence != "figure":
        return False
    if cite.evidence == "scan" or not has_text_layer(page_text):
        return False
    if cite.evidence == "text":
        return _text_ok(cite.quote, page_text)
    if cite.evidence == "table":
        return _table_ok(cite.quote, page_text)
    return _figure_ok(cite, value, page_text)


ROW = re.compile(r"(?:(0x[0-9A-Fa-f]{2})\s+)?\((0x[0-9A-Fa-f]{2})\)\s+([A-Z][A-Z0-9]+)\s*(.*)")


def register_row(quote: str, name: str) -> tuple[str, list[tuple[str, int]], str | None] | None:
    """Parse a Register Summary row from the quote itself:
    '(0x80) TCCR1A COM1A1 COM1A0 COM1B1 COM1B0 - - WGM11 WGM10 140' → ('0x80', [('COM1A1',7) … ('WGM10',0)], None)
    '0x04 (0x24) DDRB DDB7 … DDB0 100' → ('0x24', [('DDB7',7) … ], '0x04')  (data-space address, bits, I/O address)
    The data-space address (in parentheses) is the one ATDF and the code use. Rows with a description instead of
    8 bit cells (e.g. OCR1AL) give an address and no bits."""
    q = normalize(quote)
    for m in ROW.finditer(q):
        if m.group(3) != name:
            continue
        cells = m.group(4).split(" ")[:8]
        bits = []
        if len(cells) == 8 and all(re.fullmatch(r"[A-Z][A-Z0-9]*|-", c) for c in cells):
            bits = [(c, 7 - k) for k, c in enumerate(cells) if c != "-"]
        io = m.group(1).lower() if m.group(1) else None
        return m.group(2).lower(), bits, io
    return None
