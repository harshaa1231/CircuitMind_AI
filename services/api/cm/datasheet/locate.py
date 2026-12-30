"""Locate datasheet pages by section heading (BACKEND_SPEC.md §2.2). No model call, no guessing.

A heading is a line that starts with a section number ("16.11.1 TCCR1A – …") or follows a line that is
only a section number ("16." / "16-bit Timer/Counter1 with PWM"). Table-of-contents pages (dotted
leaders) are skipped, so a target resolves to its real section, not to the TOC entry.
If a target isn't found it stays empty and its facts become `unknown`.

Measured on DS40002061B (653 pages): pinout 12; alt B 91, alt D 97; TC1 Output Compare Units 128;
TC1 Fast PWM 132; TCCR1A 140; TCCR2A 162; Register Summary 621 (rows used: 622-624).
"""
from __future__ import annotations

import re

SECNUM = re.compile(r"^\d+(\.\d+)*\.?$")
SECNUM_PREFIX = re.compile(r"^\d+(\.\d+)*\.?\s+")
MAX_PAGES = 12                     # upload-mode cap for the page-subset PDF (CONTRACTS.md §12)

# target → (heading regex, pages to take from the heading page on, chapter scope)
TARGETS = {
    "pinout": (r"Pin Configurations?\b", 1, None),
    "pin_alt_b": (r"Alternate Functions of Port B\b", 1, None),
    "pin_alt_d": (r"Alternate Functions of Port D\b", 1, None),
    "tc1": (r"16-bit Timer/Counter1\b", 1, None),
    "tc2": (r"8-bit Timer/Counter2\b", 1, None),
    "tc1_oc": (r"Output Compare Units?\b", 2, "tc1"),
    "fastpwm": (r"Fast PWM Mode\b", 3, "tc1"),
    "tc1_regs": (r"TCCR1A\s*-\s*Timer/Counter1 Control Register A", 1, None),
    "tc2_regs": (r"TCCR2A\s*-\s*Timer/Counter Control Register A", 1, None),
    "reg_summary": (r"Register Summary\b", 1, None),
}
# Rows the codegen needs from the Register Summary table (CONTRACTS.md §3)
SUMMARY_ROWS = ["TCCR1A", "TCCR1B", "TIMSK1", "OCR1AL", "OCR1AH", "OCR1BL", "OCR1BH", "ICR1L", "ICR1H",
                "TCCR2A", "TCCR2B", "TIMSK2", "OCR2A", "OCR2B", "DDRB", "DDRD"]
# One model call per group (BACKEND_SPEC.md §2.3: at most 3 calls)
GROUPS = {"pins": ["pinout", "pin_alt_b", "pin_alt_d"], "rules": ["tc1_oc", "fastpwm", "tc1_regs"],
          "regs": ["reg_summary_rows"]}


def _norm(line: str) -> str:
    return re.sub(r"[‐-―−]", "-", line).strip()


def _is_toc(lines: list[str]) -> bool:
    return sum("....." in l for l in lines) > 3


def _heading_pages(pages: list[str], pattern: str) -> list[int]:
    rx = re.compile(pattern, re.I)
    out = []
    for no, text in enumerate(pages, 1):
        lines = [_norm(l) for l in text.splitlines()]
        if _is_toc(lines):
            continue
        for i, l in enumerate(lines):
            prev = lines[i - 1] if i else ""
            body = SECNUM_PREFIX.sub("", l)
            if rx.match(body) and (SECNUM_PREFIX.match(l) or SECNUM.match(prev)):
                out.append(no)
                break
    return out


def locate(pages: list[str]) -> dict[str, list[int]]:
    """{target: [1-based page numbers]}; at most 3 pages per target."""
    n = len(pages)
    found: dict[str, list[int]] = {}
    heads = {t: _heading_pages(pages, p) for t, (p, _, _) in TARGETS.items()}
    for t, (_, span, scope) in TARGETS.items():
        hits = heads[t]
        if scope:
            lo = (heads.get(scope) or [0])[0]
            nxt = [p for p in heads.get("tc2", []) if p > lo] if scope == "tc1" else []
            hi = nxt[0] if nxt else n + 1
            hits = [p for p in hits if lo <= p < hi]
        found[t] = [p for p in range(hits[0], min(hits[0] + span, n + 1))][:3] if hits else []
    # Register Summary: the pages after the heading that hold the rows codegen needs
    # Without the heading page (upload mode: the server sees only the pages the browser sent), every page is searched:
    # the "(0x80) TCCR1A " row form only appears in that table (measured 25 Nov 2026: 0 registers on a live upload)
    rows: list[int] = []
    start, end = (found["reg_summary"][0], found["reg_summary"][0] + 8) if found["reg_summary"] else (1, n + 1)
    if True:
        for name in SUMMARY_ROWS:
            rx = re.compile(rf"\(0x[0-9A-Fa-f]{{2}}\)\s+{name}\s")
            for p in range(start, min(end, n + 1)):
                if rx.search(re.sub(r"\s+", " ", pages[p - 1])):
                    rows.append(p)
                    break
    found["reg_summary_rows"] = sorted(set(rows))[:3]
    return found


def group_pages(found: dict[str, list[int]]) -> dict[str, list[int]]:
    """Pages per extraction call. Each group keeps its pages in document order, and the total stays
    within MAX_PAGES (rules pages trimmed to the ones after each heading if needed)."""
    out = {}
    for g, targets in GROUPS.items():
        out[g] = sorted({p for t in targets for p in found.get(t, [])})
    total = sum(len(v) for v in out.values())
    while total > MAX_PAGES and out["rules"]:
        out["rules"] = out["rules"][:-1]
        total -= 1
    return out
