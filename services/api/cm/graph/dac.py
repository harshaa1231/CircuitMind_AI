"""A resistor DAC driven by MCU port pins (R-2R ladder, binary-weighted, or any resistor network): gap (b), 28 Nov 2026.

Found by circuit maths, not by recognising a drawing: the resistors read from the schematic form a network; each MCU
port pin is a source (0 or VCC), ground is 0 V, capacitors are open (DC). Nodal analysis (numpy) gives, for every net,
the weight w_k of each pin k (superposition). A net where ≥ 4 pins of ONE port contribute with weights that halve from
bit to bit (within 15 %) is a DAC output: V = VCC · Σ b_k·w_k. R-2R, binary-weighted and imperfect ladders all pass the
same test; a random resistor network doesn't.
"""
from __future__ import annotations

import re

import numpy as np

from cm.contracts import Netlist
from cm.schematic import nets as N
from cm.schematic.score import si_value

MIN_BITS = 4
RATIO_TOL = 0.25


def _resistors(nl: Netlist) -> list[tuple[str, str, float, str]]:
    out = []
    for c in nl.components:
        if not re.match(r"^R\d", c.refdes) or len(c.pins) != 2:
            continue
        ohms = si_value(c.value.value) if c.value.status == "known" else None
        a, b = c.pins
        if ohms and ohms > 0 and a.net.status == "known" and b.net.status == "known" and a.net.value != b.net.value:
            out.append((a.net.value, b.net.value, float(ohms), c.refdes))
    return out


def find(nl: Netlist, port_of_pin: dict[str, str]) -> list[dict]:
    """port_of_pin: target package pin number → port name ("PD3"). → DAC outputs, best first:
    {node, port, bits: [{pin, port_bit, weight}] LSB→MSB, offset, resistors}."""
    t = next((c for c in nl.components if nl.target and c.refdes == nl.target.refdes), None)
    if t is None:
        return []
    src = {}                                                     # net → (package pin, port pin) for MCU port pins
    for p in t.pins:
        port = port_of_pin.get(p.number)
        if port and re.fullmatch(r"P[BCD][0-7]", port) and p.net.status == "known" and N.kind(p.net.value) == "signal":
            src.setdefault(p.net.value, (p.number, port))
    res = _resistors(nl)
    if len(res) < MIN_BITS or len(src) < MIN_BITS:
        return []
    nets = sorted({n for a, b, _, _ in res for n in (a, b)})
    fixed = {n for n in nets if n in src or N.kind(n) in ("ground", "power")}
    free = [n for n in nets if n not in fixed]
    if not free:
        return []
    idx = {n: i for i, n in enumerate(free)}
    G = np.zeros((len(free), len(free)))
    B = {n: np.zeros(len(free)) for n in fixed}                  # current injected into free nodes per 1 V on a fixed net
    for a, b, r, _ in res:
        g = 1.0 / r
        for x, y in ((a, b), (b, a)):
            if x in idx:
                G[idx[x], idx[x]] += g
                if y in idx:
                    G[idx[x], idx[y]] -= g
                else:
                    B[y][idx[x]] += g
    try:
        Ginv = np.linalg.pinv(G)
    except np.linalg.LinAlgError:
        return []
    weights = {s: Ginv @ B[s] for s in src}                      # node voltages for 1 V on source s, others 0
    power = [n for n in fixed if N.kind(n) == "power"]
    out = []
    for node, i in idx.items():
        contrib = sorted(((float(weights[s][i]), s) for s in src if weights[s][i] > 1e-6), key=lambda x: x[0])
        if len(contrib) < MIN_BITS:
            continue
        by_port: dict[str, list] = {}
        for w, s in contrib:
            by_port.setdefault(src[s][1][1], []).append((w, s))
        for port, ws in by_port.items():
            # the longest chain whose weights double from one bit to the next
            chain = [ws[0]]
            for w, s in ws[1:]:
                if abs(w / chain[-1][0] - 2) <= 2 * RATIO_TOL:
                    chain.append((w, s))
                elif len(chain) < MIN_BITS:
                    chain = [(w, s)]
            if len(chain) < MIN_BITS:
                continue
            offset = float(sum(weights_p[i] for weights_p in (Ginv @ B[p] for p in power))) if power else 0.0
            bits = [{"pin": src[s][0], "port_bit": int(src[s][1][2]), "weight": round(w, 6)} for w, s in chain]
            out.append({"node": node, "port": f"P{port}", "bits": bits, "offset": round(offset, 6),
                        "resistors": sorted(r for a, b, _, r in res if node in (a, b) or a in idx or b in idx)})
    out.sort(key=lambda d: (-len(d["bits"]), -sum(b["weight"] for b in d["bits"]), N.kind(d["node"]) != "signal"))
    best: list[dict] = []
    for d in out:     # one output per set of bits; a ladder's inner nodes (a subset of the bits) aren't outputs
        pins = {b["pin"] for b in d["bits"]}
        if not any(pins <= {b["pin"] for b in k["bits"]} and k["port"] == d["port"] for k in best):
            best.append(d)
    return best
