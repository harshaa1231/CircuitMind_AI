"""Board graph (BACKEND_SPEC.md §4.1; CONTRACTS.md §4): NetworkX, exported as node_link_data.

comp:X —HAS_PIN→ pin:X.n —CONNECTED_TO→ net:N
pin:target.n —SUPPORTS_FUNCTION→ periph:OC1A  (from device_facts alternate functions, cited)
periph:OC1A —USES_REGISTER→ reg:TCCR1A        (registers present in device_facts)
member —PART_OF→ sub:…
"""
from __future__ import annotations

import networkx as nx

from cm.contracts import BoardGraph, DeviceFacts, Netlist, Subsystems

# Registers each OC function programs (datasheet Timer/Counter1/2 register descriptions)
PERIPH_REGS = {"OC1A": ["TCCR1A", "TCCR1B", "OCR1AL", "OCR1AH", "ICR1L", "ICR1H", "TIMSK1", "DDRB"],
               "OC1B": ["TCCR1A", "TCCR1B", "OCR1BL", "OCR1BH", "ICR1L", "ICR1H", "TIMSK1", "DDRB"],
               "OC2A": ["TCCR2A", "TCCR2B", "OCR2A", "TIMSK2", "DDRB"],
               "OC2B": ["TCCR2A", "TCCR2B", "OCR2A", "OCR2B", "TIMSK2", "DDRD"],
               "OC0A": ["TCCR0A", "TCCR0B", "OCR0A"], "OC0B": ["TCCR0A", "TCCR0B", "OCR0B"]}


def build(nl: Netlist, facts: DeviceFacts | None, subs: Subsystems | None, package: str | None) -> nx.Graph:
    g = nx.Graph()
    t = nl.target.refdes if nl.target else None
    pinfacts = {p.number: p for p in facts.packages[package].pins} if facts and package in (facts.packages if facts else {}) else {}
    regs = {r.name for r in facts.registers} if facts else set()
    for c in nl.components:
        cid = f"comp:{c.refdes}"
        g.add_node(cid, type="component", label=c.refdes, attrs={"part": c.part.value, "value": c.value.value})
        for p in c.pins:
            pid = f"pin:{c.refdes}.{p.number}"
            g.add_node(pid, type="pin", label=f"{c.refdes}.{p.number}", attrs={"name": p.name, "status": p.net.status})
            g.add_edge(cid, pid, type="HAS_PIN")
            if p.net.status == "known" and p.net.value != "NC":
                g.add_node(f"net:{p.net.value}", type="net", label=p.net.value, attrs={})
                g.add_edge(pid, f"net:{p.net.value}", type="CONNECTED_TO")
            if c.refdes == t and p.number in pinfacts:
                for fn in pinfacts[p.number].alt:
                    if fn in PERIPH_REGS:
                        per = f"periph:{fn}"
                        g.add_node(per, type="peripheral", label=fn, attrs={"cite_page": (pinfacts[p.number].alt_cite or pinfacts[p.number].cite).page})
                        g.add_edge(pid, per, type="SUPPORTS_FUNCTION")
                        for r in PERIPH_REGS[fn]:
                            if r in regs:
                                g.add_node(f"reg:{r}", type="register", label=r, attrs={})
                                g.add_edge(per, f"reg:{r}", type="USES_REGISTER")
    for s in (subs.subsystems if subs else []):
        g.add_node(s.id, type="subsystem", label=s.kind, attrs={"params": s.params})
        for m in s.members:
            if m in g:
                g.add_edge(m, s.id, type="PART_OF")
    return g


def export(g: nx.Graph, run_id: str) -> BoardGraph:
    d = nx.node_link_data(g, edges="links")
    return BoardGraph(run_id=run_id, directed=d["directed"], multigraph=d["multigraph"], graph=d["graph"],
                      nodes=d["nodes"], links=d["links"])
