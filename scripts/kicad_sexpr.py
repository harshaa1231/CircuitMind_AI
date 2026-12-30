"""Minimal KiCad S-expression reader/writer (enough for .kicad_sym and .kicad_sch). Used by scripts/gen_board.py.

Atoms: Sym (bare word) vs str (quoted string) vs int/float. Lists are Python lists.
"""
from __future__ import annotations

import re


class Sym(str):
    """A bare (unquoted) atom such as `symbol`, `yes`, `left`."""


_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def loads(text: str):
    stack: list[list] = [[]]
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"bad s-expression at {pos}")
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(bytes(m.group(3), "utf-8").decode("unicode_escape") if "\\" in m.group(3) else m.group(3))
        else:
            a = m.group(4)
            if re.fullmatch(r"-?\d+", a):
                stack[-1].append(int(a))
            elif re.fullmatch(r"-?\d*\.\d+(e-?\d+)?|-?\d+e-?\d+", a):
                stack[-1].append(float(a))
            else:
                stack[-1].append(Sym(a))
    return stack[0][0] if len(stack[0]) == 1 else stack[0]


def _atom(a) -> str:
    if isinstance(a, Sym):
        return str(a)
    if isinstance(a, bool):
        return "yes" if a else "no"
    if isinstance(a, int):
        return str(a)
    if isinstance(a, float):
        s = f"{a:.4f}".rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    return '"' + str(a).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def dumps(x, indent: int = 0) -> str:
    if not isinstance(x, list):
        return _atom(x)
    if not x:
        return "()"
    simple = all(not isinstance(e, list) for e in x)
    if simple:
        return "(" + " ".join(_atom(e) for e in x) + ")"
    pad = "\t" * (indent + 1)
    head = [e for e in x if not isinstance(e, list)]
    body = [e for e in x if isinstance(e, list)]
    return ("(" + " ".join(_atom(e) for e in head) + "\n" + "\n".join(pad + dumps(e, indent + 1) for e in body)
            + "\n" + "\t" * indent + ")")


def find(x: list, key: str) -> list | None:
    return next((e for e in x if isinstance(e, list) and e and e[0] == key), None)


def find_all(x: list, key: str) -> list[list]:
    return [e for e in x if isinstance(e, list) and e and e[0] == key]


def S(*items):
    """Build a list node; the first item becomes a bare symbol."""
    return [Sym(items[0]), *items[1:]]
