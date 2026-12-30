"""Deterministic subsystem tagger (BACKEND_SPEC.md §4.2; CONTRACTS.md §4). Rules, not a model.

power       nets of kind power/ground + capacitors from a power net to ground (decoupling)
clock       a crystal/resonator (refdes Y*/X*/Q* or a value ending in Hz) across the TARGET's XTAL1/XTAL2 pins
            (by pin name), plus caps from those nets to GND; f_cpu_hz from its value
reset       the net on the target's RESET (PC6) pin + its pull-up R and its cap
programming a 2x3 connector whose nets include MISO, MOSI, SCK and RESET (ISP header)
rc_lowpass  target pin P → net N1 → two-pin R → net N2; N2 has a C whose other pin is ground → fc = 1/(2πRC)
user_input  a switch between a target-pin net and ground (internal pull-up assumed)
connector   every J* not already classified
"""
from __future__ import annotations

import math
import re

from cm.contracts import DeviceFacts, Netlist, Subsystem, Subsystems
from cm.schematic import nets as N
from cm.schematic.score import si_value


def _hz(value: str | None) -> float | None:
    if not value:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*([kKmM]?)(?:HZ|Hz|hz)\b|(\d+(?:\.\d+)?)M\b", value)
    if not m:
        return None
    if m.group(3):
        return float(m.group(3)) * 1e6
    mult = {"k": 1e3, "K": 1e3, "m": 1e6, "M": 1e6}.get(m.group(2), 1.0)
    return float(m.group(1)) * mult


class _Board:
    def __init__(self, nl: Netlist, facts: DeviceFacts | None, package: str | None):
        self.nl = nl
        self.t = nl.target.refdes if nl.target else None
        self.comp = {c.refdes: c for c in nl.components}
        self.pin_net = {(c.refdes, p.number): p.net.value for c in nl.components for p in c.pins if p.net.status == "known"}
        self.net_members: dict[str, list[tuple[str, str]]] = {}
        for k, n in self.pin_net.items():
            if N.norm(n) != N.NC:
                self.net_members.setdefault(n, []).append(k)
        pk = facts.packages.get(package) if facts and package else None
        # every name a target pin answers to: datasheet name, its alternate functions, and the symbol's own label
        self.pin_names: dict[str, set[str]] = {}
        for p in (pk.pins if pk else []):
            self.pin_names.setdefault(p.number, set()).update({p.name.upper(), *(a.upper() for a in p.alt)})
        if self.t:
            for p in self.comp[self.t].pins:
                if p.name:
                    self.pin_names.setdefault(p.number, set()).update(re.findall(r"[A-Z][A-Z0-9]*", p.name.upper()))

    def nets_of(self, ref) -> list[str]:
        return [self.pin_net[(ref, p.number)] for p in self.comp[ref].pins if (ref, p.number) in self.pin_net]

    def target_pin(self, name: str) -> str | None:
        return next((n for n, names in sorted(self.pin_names.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0)
                     if name in names), None)

    def two_pin(self, ref):
        ns = self.nets_of(ref)
        return ns if len(ns) == 2 else None

    def value(self, ref) -> str | None:
        c = self.comp[ref]
        return c.value.value if c.value.status == "known" else None


def _is(ref: str, *prefixes) -> bool:
    return re.match(rf"^({'|'.join(prefixes)})\d", ref.upper()) is not None


def find(nl: Netlist, facts: DeviceFacts | None = None, package: str | None = None) -> Subsystems:
    b = _Board(nl, facts, package)
    subs: list[Subsystem] = []
    used: set[str] = set()

    # power
    pnets = [n for n in b.net_members if N.kind(n) in ("power", "ground")]
    decoup = [r for r in b.comp if _is(r, "C") and b.two_pin(r) and
              {N.kind(x) for x in b.two_pin(r)} == {"power", "ground"}]
    if pnets:
        subs.append(Subsystem(id="sub:power", kind="power", members=[f"net:{n}" for n in sorted(pnets)] + [f"comp:{r}" for r in decoup],
                              params={"decoupling_caps": len(decoup)}, rule="power/ground nets + caps from power to ground"))
        used.update(decoup)

    # clock
    x1, x2 = b.target_pin("XTAL1"), b.target_pin("XTAL2")
    if b.t and x1 and x2 and (b.t, x1) in b.pin_net and (b.t, x2) in b.pin_net:
        n1, n2 = b.pin_net[(b.t, x1)], b.pin_net[(b.t, x2)]
        xtal_first = sorted(b.comp.items(), key=lambda rc: not _is(rc[0], "Y", "X", "Q"))
        for r, c in xtal_first:
            ns = set(b.nets_of(r))
            says_hz = bool(re.search(r"hz", f"{b.value(r) or ''} {c.part.value or ''}", re.I))
            if r != b.t and {n1, n2} <= ns and (_is(r, "Y", "X", "Q") or says_hz):
                caps = [cr for cr in b.comp if _is(cr, "C") and b.two_pin(cr) and set(b.two_pin(cr)) & {n1, n2}
                        and any(N.kind(x) == "ground" for x in b.two_pin(cr))]
                f = _hz(b.value(r)) or _hz(c.part.value)
                subs.append(Subsystem(id="sub:clock", kind="clock",
                                      members=[f"comp:{r}", f"pin:{b.t}.{x1}", f"pin:{b.t}.{x2}"] + [f"comp:{x}" for x in caps],
                                      params={"f_cpu_hz": f, "source": b.value(r) or c.part.value},
                                      rule="crystal/resonator across XTAL1/XTAL2 (+ load caps to GND)"))
                used.update([r, *caps])
                break

    # reset
    rp = b.target_pin("RESET") or b.target_pin("PC6")
    if b.t and rp and (b.t, rp) in b.pin_net:
        rn = b.pin_net[(b.t, rp)]
        pull = [r for r in b.comp if _is(r, "R") and b.two_pin(r) and rn in b.two_pin(r)
                and any(N.kind(x) == "power" for x in b.two_pin(r))]
        caps = [r for r in b.comp if _is(r, "C") and b.two_pin(r) and rn in b.two_pin(r)]
        subs.append(Subsystem(id="sub:reset", kind="reset", members=[f"pin:{b.t}.{rp}", f"net:{rn}"] + [f"comp:{x}" for x in pull + caps],
                              params={"pullup": pull[0] if pull else None}, rule="RESET pin net + pull-up R + cap"))
        used.update(pull + caps)

    # programming (ISP)
    for r in b.comp:
        ns = {N.norm(x) for x in b.nets_of(r)}
        if r != b.t and len(b.comp[r].pins) == 6 and {"MISO", "MOSI", "SCK"} <= ns and any("RESET" in x for x in ns):
            subs.append(Subsystem(id=f"sub:programming_{r}", kind="programming", members=[f"comp:{r}"],
                                  params={"interface": "ISP"}, rule="2x3 header with MISO, MOSI, SCK, RESET"))
            used.add(r)

    # rc_lowpass
    k = 0
    if b.t:
        for (ref, pin), n1 in sorted(b.pin_net.items()):
            if ref != b.t or N.kind(n1) != "signal":
                continue
            for r in b.comp:
                ns = b.two_pin(r) if _is(r, "R") else None
                if not ns or n1 not in ns:
                    continue
                n2 = ns[1] if ns[0] == n1 else ns[0]
                if n2 == n1 or N.kind(n2) != "signal":
                    continue
                for cref in b.comp:
                    cn = b.two_pin(cref) if _is(cref, "C") else None
                    if not cn or n2 not in cn or N.kind(cn[1] if cn[0] == n2 else cn[0]) != "ground":
                        continue
                    rv, cv = si_value(b.value(r)), si_value(b.value(cref))
                    k += 1
                    params = {"drive_pin": f"pin:{ref}.{pin}", "node": n2, "drive_net": n1,
                              "r_ohm": rv, "c_f": cv,
                              "fc_hz": round(1 / (2 * math.pi * rv * cv), 2) if rv and cv else None}
                    subs.append(Subsystem(id="sub:output_stage" if k == 1 else f"sub:output_stage_{k}", kind="rc_lowpass",
                                          members=[f"pin:{ref}.{pin}", f"comp:{r}", f"comp:{cref}", f"net:{n2}"],
                                          params=params, rule="OC pin -> series R -> node with C to GND"))
                    used.update([r, cref])

    # user_input
    for r in b.comp:
        ns = b.two_pin(r) if _is(r, "SW", "S", "BTN") else None
        if ns and any(N.kind(x) == "ground" for x in ns):
            sig = ns[1] if N.kind(ns[0]) == "ground" else ns[0]
            mcu_pin = next((p for (ref, p), n in b.pin_net.items() if ref == b.t and n == sig), None)
            if mcu_pin:
                subs.append(Subsystem(id=f"sub:user_input_{r}", kind="user_input", members=[f"comp:{r}", f"pin:{b.t}.{mcu_pin}"],
                                      params={"pull": "internal pull-up assumed"}, rule="switch between MCU pin and ground"))
                used.add(r)

    # connectors
    for r in sorted(b.comp):
        if _is(r, "J") and r not in used:
            subs.append(Subsystem(id=f"sub:connector_{r}", kind="connector", members=[f"comp:{r}"] + [f"net:{n}" for n in b.nets_of(r)],
                                  params={}, rule="J* not otherwise classified"))
    return Subsystems(run_id=nl.run_id, subsystems=subs)


def rc_nodes(subs: Subsystems) -> list[dict]:
    return [s.params for s in subs.subsystems if s.kind == "rc_lowpass"]


def clock_hz(subs: Subsystems) -> float | None:
    return next((s.params.get("f_cpu_hz") for s in subs.subsystems if s.kind == "clock"), None)
