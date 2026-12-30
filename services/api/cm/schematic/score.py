"""Score a parsed netlist against ground truth (BACKEND_SPEC.md §3.6). EVALUATION ONLY.

Metrics (each reported with its n):
  component_f1     over (refdes, normalized part/value)
  pin_net_accuracy over GT pins: same normalized net name; for an UNLABELED GT net, the same co-member set
  edge_f1          over unordered pin pairs that share a (non-NC) net
  exact_match      the partition of pins into nets is identical (net names ignored); with labelled pins this is
                   SGAnalog's graph-isomorphism criterion
  critical_errors  wrong or ambiguous target pins on power, ground, clock or the given output path
A partial GT (`pins_only=[(refdes, pin), …]`) is scored over those pins only.
    python -m cm.schematic.score --pred netlist.json --gt gt_netlist.json
"""
from __future__ import annotations

import argparse
import itertools
import json
import re

from cm.contracts import Netlist
from cm.schematic import nets as N

SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}


def si_value(s: str | None) -> float | None:
    """'100n' → 1e-7, '1k' → 1000, '16MHz' → 1.6e7, '4k7' → 4700, '22pF' → 2.2e-11."""
    if not s:
        return None
    t = s.strip().replace(" ", "")
    m = re.fullmatch(r"(\d+)([pnuµmkKMG])(\d+)(?:[A-Za-zΩ]*)", t)          # 4k7 style
    if m:
        return float(f"{m.group(1)}.{m.group(3)}") * SI[m.group(2)]
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuµmkKMG]?)(?:Hz|HZ|F|Ω|R|ohm|H)?", t)
    if not m:
        return None
    return float(m.group(1)) * (SI[m.group(2)] if m.group(2) else 1.0)


def _comp_key(c) -> tuple[str, str]:
    v = c.value.value if c.value.status == "known" else None
    num = si_value(v)
    if num is not None:
        return c.refdes, f"{num:.6g}"
    return c.refdes, re.sub(r"[^A-Z0-9]", "", (c.part.value or v or "").upper().split("-")[0])


def _pin_nets(nl: Netlist) -> dict[tuple[str, str], str | None]:
    out = {}
    for c in nl.components:
        for p in c.pins:
            out[(c.refdes, p.number)] = N.norm(p.net.value) if p.net.status == "known" else None
    return out


def _groups(pin_nets: dict, keep) -> dict[str, frozenset]:
    g: dict[str, set] = {}
    for k, n in pin_nets.items():
        if n and n != N.NC and keep(k):
            g.setdefault(n, set()).add(k)
    return {n: frozenset(s) for n, s in g.items()}


def _f1(pred: set, gt: set) -> float:
    if not pred and not gt:
        return 1.0
    tp = len(pred & gt)
    p = tp / len(pred) if pred else 0.0
    r = tp / len(gt) if gt else 0.0
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def score(pred: Netlist, gt: Netlist, *, pins_only: list[tuple[str, str]] | None = None,
          output_pins: list[tuple[str, str]] = ()) -> dict:
    gpn, ppn = _pin_nets(gt), _pin_nets(pred)
    scope = set(pins_only) if pins_only else set(gpn)
    keep = lambda k: k in scope                                          # noqa: E731
    gg, pg = _groups(gpn, lambda k: True), _groups(ppn, lambda k: True)
    g_of = {k: s for s in gg.values() for k in s}
    p_of = {k: s for s in pg.values() for k in s}
    correct, wrong = 0, []
    for k in sorted(scope):
        g, p = gpn.get(k), ppn.get(k)
        ok = g is not None and p is not None and (g == p or (N.is_unlabeled(g) and g_of.get(k) == p_of.get(k)))
        if g == N.NC and p == N.NC:
            ok = True
        correct += ok
        if not ok:
            wrong.append({"pin": f"{k[0]}.{k[1]}", "gt": g, "pred": p})
    edges = lambda groups: {frozenset(e) for s in groups.values() for e in itertools.combinations(sorted(s), 2)  # noqa: E731
                            if keep(e[0]) and keep(e[1])}
    comp = None
    if not pins_only:
        comp = _f1({_comp_key(c) for c in pred.components}, {_comp_key(c) for c in gt.components})
    part = lambda groups: {frozenset(x for x in s if keep(x)) for s in groups.values()} - {frozenset()}  # noqa: E731
    t = gt.target.refdes if gt.target else None
    crit = []
    for w in wrong:
        ref, pin = w["pin"].split(".", 1)
        g = w["gt"] or ""
        if ref == t and (N.kind(g) in ("power", "ground") or "XT" in g or (ref, pin) in set(output_pins)):
            crit.append(w)
    return {"n_pins": len(scope), "pin_net_accuracy": round(correct / len(scope), 4) if scope else None,
            "edge_f1": round(_f1(edges(pg), edges(gg)), 4), "exact_match": part(pg) == part(gg),
            "component_f1": None if comp is None else round(comp, 4), "n_components_gt": len(gt.components),
            "critical_errors": crit, "wrong_pins": wrong, "partial": bool(pins_only)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True)
    ap.add_argument("--gt", required=True)
    a = ap.parse_args()
    print(json.dumps(score(Netlist.model_validate_json(open(a.pred).read()),
                           Netlist.model_validate_json(open(a.gt).read())), indent=1))
