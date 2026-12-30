"""Writes firmware/golden/*.cpp: rendered templates for the demo plans + the negative goldens.

    PYTHONPATH=services/api python scripts/make_goldens.py [--check]

--check exits non-zero if any committed golden differs from what the templates render.
"""
import sys
from pathlib import Path

from cm.codegen import golden_plans as G
from cm.codegen.templates import render
from cm.security.policy import check

OUT = Path(__file__).resolve().parents[1] / "firmware" / "golden"


def build() -> dict[str, str]:
    srcs = {name: render(G.plan(name)) for name in G.POSITIVE}
    for name, (base, old, new) in G.NEGATIVE.items():
        if srcs[base].count(old) != 1:
            raise SystemExit(f"{name}: expected exactly one '{old[:40]}…' in {base}")
        srcs[name] = srcs[base].replace(old, new)
    for name, s in srcs.items():
        v = check(s.encode())
        if v:
            raise SystemExit(f"{name} violates the source policy: {v}")
    return srcs


if __name__ == "__main__":
    srcs = build()
    bad = []
    for name, s in srcs.items():
        p = OUT / f"{name}.cpp"
        if "--check" in sys.argv:
            if not p.exists() or p.read_text() != s:
                bad.append(name)
        else:
            p.write_text(s)
    if bad:
        raise SystemExit(f"goldens differ from rendered templates: {bad}")
    print(f"{len(srcs)} goldens {'match' if '--check' in sys.argv else 'written'}; all pass the source policy")
