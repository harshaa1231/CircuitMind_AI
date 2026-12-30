"""Eagle .sch (XML) → gt_netlist.json for real_uno_r3 (DEMO_BOARDS.md Board R). EVALUATION ONLY.

The PDF (UNO-TH_Rev3e, 06/03/19) and UNO-TH_Rev3e.zip are the same revision (data/SOURCES.md), so the
whole board gets a ground truth parsed in code. Pin names on net segments are mapped to package pads with the
device's <connect gate pin pad> table embedded in the .sch. Parts without a package (supply symbols, frames)
are not components. Unlabeled Eagle nets (N$…) keep their names and label_seen = false.
    python -m cm.schematic.eagle_gt data/boards/real_uno_r3/eagle/UNO-TH_Rev3e.zip > data/boards/real_uno_r3/gt_netlist.json
"""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
import zipfile

from cm.contracts import Component, F, Net, Netlist, Pin, Target
from cm.schematic import nets as N
from cm.schematic.identity import device_info, normalize_part


def _sch_text(path: str) -> str:
    if path.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith(".sch"))
            return z.read(name).decode("utf-8")
    return open(path, encoding="utf-8").read()


def parse_eagle(xml_text: str, run_id: str = "gt") -> Netlist:
    root = ET.fromstring(xml_text)
    libs = {l.get("name"): l for l in root.iter("library")}
    comps: dict[str, Component] = {}
    pinmap: dict[tuple[str, str, str], list[str]] = {}          # (part, gate, pin name) → pads
    pin_label: dict[tuple[str, str], str] = {}
    for p in root.find(".//parts").findall("part"):
        lib = libs.get(p.get("library"))
        ds = next((d for d in lib.iter("deviceset") if d.get("name") == p.get("deviceset")), None) if lib is not None else None
        dev = next((d for d in ds.iter("device") if d.get("name") == p.get("device", "")), None) if ds is not None else None
        if dev is None or not dev.get("package"):
            continue                                            # supply symbol, frame, logo
        name = p.get("name")
        value = p.get("value") or (p.get("deviceset") + p.get("device", ""))
        base, pkg = normalize_part(value)
        is_ic = bool(device_info(base)) or name.upper().startswith(("U", "ZU", "IC"))
        comps[name] = Component(refdes=name, part=F.known(value if is_ic else p.get("deviceset").rstrip("-_")),
                                value=F.na() if is_ic else F.known(value), package=F.known(dev.get("package")),
                                page=1, pins=[])
        for c in dev.iter("connect"):
            pads = c.get("pad").split()
            pinmap[(name, c.get("gate"), c.get("pin"))] = pads
            for pad in pads:
                pin_label[(name, pad)] = c.get("pin")
    nets: list[Net] = []
    for n in root.iter("net"):
        if n.find("./segment") is None:
            continue
        name = N.norm(n.get("name"))
        labelled = any(seg.find("label") is not None for seg in n.findall("segment")) or not N.is_unlabeled(name)
        members = []
        for pr in n.iter("pinref"):
            for pad in pinmap.get((pr.get("part"), pr.get("gate"), pr.get("pin")), []):
                members.append((pr.get("part"), pad))
        members = sorted(set(members))
        if not members:
            continue
        for ref, pad in members:
            comps[ref].pins.append(Pin(number=pad, name=pin_label.get((ref, pad)), net=F.known(name)))
        nets.append(Net(name=name, kind=N.kind(name), members=members, label_seen=labelled))
    for c in comps.values():                                     # unconnected pads → NC
        have = {p.number for p in c.pins}
        for (ref, pad), label in pin_label.items():
            if ref == c.refdes and pad not in have:
                c.pins.append(Pin(number=pad, name=label, net=F.known(N.NC)))
                have.add(pad)
        c.pins.sort(key=lambda p: (len(p.number), p.number))
    progs = [c for c in comps.values() if (device_info(normalize_part(c.part.value)[0]) or {}).get("supported")]
    target = Target(refdes=progs[0].refdes, part=progs[0].part.value, reason="ground truth") if progs else None
    return Netlist(run_id=run_id, components=sorted(comps.values(), key=lambda c: c.refdes), nets=nets, target=target)


if __name__ == "__main__":
    print(json.dumps(parse_eagle(_sch_text(sys.argv[1])).dump(), indent=1))
