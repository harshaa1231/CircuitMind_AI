"""Human confirmation of a disputed pin (CONTRACTS.md §12 /confirm; ARCHITECTURE.md §4.6 human oversight).
The ONLY way an ambiguous pin becomes known without the model: provenance resolved_by = "human"."""
from __future__ import annotations

from cm.contracts import F, Net, Netlist, Provenance
from cm.schematic import nets as N


class ConfirmError(ValueError):
    pass


def confirm(nl: Netlist, refdes: str, pin: str, net: str) -> Netlist:
    nl = nl.model_copy(deep=True)
    comp = next((c for c in nl.components if c.refdes == refdes), None)
    p = next((x for x in comp.pins if x.number == pin), None) if comp else None
    if p is None:
        raise ConfirmError("No such component pin in this netlist.")
    if p.net.status == "ambiguous" and net not in (p.net.candidates or []) + ["NC"]:
        raise ConfirmError("Choose one of the candidate nets.")
    p.net = F.known(net)
    p.provenance = Provenance(b1=p.provenance.b1 if p.provenance else None, b2=p.provenance.b2 if p.provenance else None,
                              resolved_by="human")
    nl.disputes = [d for d in nl.disputes if not (d.refdes == refdes and d.pin == pin)]
    members: dict[str, list] = {}
    for c in nl.components:
        for x in c.pins:
            if x.net.status == "known" and x.net.value != "NC":
                members.setdefault(x.net.value, []).append((c.refdes, x.number))
    nl.nets = [Net(name=n, kind=N.kind(n), members=m, label_seen=not N.is_unlabeled(n)) for n, m in sorted(members.items())]
    nl.validation.warnings = [w for w in nl.validation.warnings if f"pin:{refdes}.{pin}" not in w.refs]
    return nl
