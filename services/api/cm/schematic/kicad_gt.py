"""KiCad XML netlist → gt_netlist.json (BACKEND_SPEC.md §3.6). EVALUATION ONLY, never in the parse path.

Input: `kicad-cli sch export netlist --format kicadxml`. Net names: a leading '/' (root-sheet local labels)
is stripped; `unconnected-(…)` nets become NC.
    python -m cm.schematic.kicad_gt data/boards/demo_a/gt.xml > data/boards/demo_a/gt_netlist.json
"""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET

from cm.contracts import Component, F, Net, Netlist, Pin, Target
from cm.schematic import nets as N
from cm.schematic.identity import device_info, normalize_part


def parse_kicad_xml(xml_text: str, run_id: str = "gt") -> Netlist:
    root = ET.fromstring(xml_text)
    comps: dict[str, Component] = {}
    for c in root.iter("comp"):
        ref = c.get("ref")
        value = (c.findtext("value") or "").strip()
        lib = c.find("libsource")
        part = lib.get("part") if lib is not None else None
        is_ic = ref.upper().startswith("U")
        comps[ref] = Component(refdes=ref, part=F.known(value if is_ic else (part or value)),
                               value=F.na() if is_ic else (F.known(value) if value else F.unknown()),
                               package=F.known(normalize_part(value)[1]) if is_ic and normalize_part(value)[1] else F.unknown(),
                               page=1, pins=[])
    nets: list[Net] = []
    # hierarchical designs: KiCad names a sheet-local label "<sheet path>/<label>"; the drawing (and so a reader)
    # shows only the label. Drop the path, unless two different nets would then share a name.
    raw = [n.get("name") for n in root.iter("net")]
    short = {r: r.rsplit("/", 1)[-1] if "/" in r.strip("/") else r for r in raw}
    clash = {v for v in short.values() if list(short.values()).count(v) > 1}
    for n in root.iter("net"):
        r = n.get("name")
        name = N.norm(short[r] if short[r] not in clash else r)
        if name.startswith("UNCONNECTED-"):
            name = N.NC
        members = []
        for node in n.findall("node"):
            ref, pin = node.get("ref"), node.get("pin")
            if ref in comps:
                comps[ref].pins.append(Pin(number=pin, name=node.get("pinfunction"), net=F.known(name)))
                members.append((ref, pin))
        if name != N.NC:
            nets.append(Net(name=name, kind=N.kind(name), members=members, label_seen=not N.is_unlabeled(name)))
    for c in comps.values():
        c.pins.sort(key=lambda p: (len(p.number), p.number))
    target = next((Target(refdes=c.refdes, part=c.part.value, reason="ground truth")
                   for c in comps.values() if (device_info(normalize_part(c.part.value)[0]) or {}).get("programmable")), None)
    return Netlist(run_id=run_id, components=list(comps.values()), nets=nets, target=target)


if __name__ == "__main__":
    print(json.dumps(parse_kicad_xml(open(sys.argv[1]).read()).dump(), indent=1))
