"""Reconcile the component view (B1) and the net view (B2) (BACKEND_SPEC.md §3.4).

1. B2 → pin→net map. 2. Per pin: B1 == B2 → known (agree); otherwise disputed.
   A pin that B1 marks NC and no B2 net lists is consistent (B2 only lists labelled/drawn nets) → agree.
3. Pass C re-queries up to `requery_max_pins` disputed pins (target MCU pins first, then power/clock nets).
   An answer equal to one side → known (requery); `cannot_tell` or anything else → ambiguous + dispute.
4. Nets are built from resolved pins. Unlabeled nets keep B2's grouping (UNLABELED_1, UNLABELED_2, …).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from cm.contracts import Dispute, F, Net, Pin, Provenance
from cm.schematic import nets as N


@dataclass
class Views:
    b1: dict[tuple[str, str], dict]                 # (refdes, pin) → {net, status, candidates}
    b2: dict[tuple[str, str], list[str]]            # (refdes, pin) → [net names B2 put it on]
    b2_unlabeled_group: dict[tuple[str, str], str] = field(default_factory=dict)


def build_views(b1_assignments: list, b2_nets: list) -> Views:
    b1 = {}
    for a in b1_assignments:
        b1[(a.refdes, str(a.pin))] = {"net": a.net, "status": a.status, "candidates": list(a.candidates or [])}
    b2: dict[tuple[str, str], list[str]] = {}
    grp: dict[tuple[str, str], str] = {}
    unl = 0
    for net in b2_nets:
        name = net.name
        if N.is_unlabeled(name):
            unl += 1
            label = f"UNLABELED_{unl}"
        else:
            label = None
        for m in net.members:
            k = (m.refdes, str(m.pin))
            b2.setdefault(k, []).append(name)
            if label:
                grp[k] = label
    return Views(b1, b2, grp)


def _same(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and N.norm(a) == N.norm(b)


def first_pass(views: Views, all_pins: list[tuple[str, str]]) -> tuple[dict, list[dict]]:
    """→ (resolved {(r,p): (net, provenance)}, disputes [{refdes, pin, b1, b2, candidates}])."""
    resolved, disputes = {}, []
    for k in all_pins:
        b1 = views.b1.get(k)
        b2 = views.b2.get(k, [])
        b1n = b1["net"] if b1 and b1["status"] == "known" else None
        b2n = b2[0] if len(b2) == 1 else None
        if b1n is not None and b2n is not None and _same(b1n, b2n):
            resolved[k] = (b2n, Provenance(b1=b1n, b2=b2n, resolved_by="agree"))
        elif b1n is not None and N.norm(b1n) == N.NC and not b2:
            resolved[k] = (N.NC, Provenance(b1=b1n, b2=None, resolved_by="agree"))
        else:
            cands = []
            for c in ([b1n] if b1n else []) + (b1["candidates"] if b1 else []) + b2:
                if c and N.norm(c) not in [N.norm(x) for x in cands]:
                    cands.append(c)
            disputes.append({"refdes": k[0], "pin": k[1], "b1": b1n or (b1 or {}).get("status"),
                             "b2": b2n or (",".join(b2) if b2 else None), "candidates": cands})
    return resolved, disputes


def requery_questions(disputes: list[dict], target: str | None, pin_names: dict, power_clock: set[str], limit: int):
    def prio(d):
        on_target = d["refdes"] == target
        crit = any(N.kind(c) in ("power", "ground") or N.norm(c) in power_clock for c in d["candidates"])
        return (not on_target, not crit)
    chosen = sorted(disputes, key=prio)[:limit]
    qs = [{"refdes": d["refdes"], "pin": d["pin"], "pin_name": pin_names.get((d["refdes"], d["pin"])),
           "options": [*(d["candidates"][:2] or []), "NC", "cannot_tell"], "dispute": d} for d in chosen]
    return qs


def apply_answers(resolved: dict, disputes: list[dict], questions: list[dict], answers: dict[int, str]) -> list[Dispute]:
    """Mutates `resolved`; returns the disputes that remain ambiguous."""
    asked = {(q["refdes"], q["pin"]): (i, q) for i, q in enumerate(questions, 1)}
    left: list[Dispute] = []
    for d in disputes:
        k = (d["refdes"], d["pin"])
        ans = None
        if k in asked:
            i, q = asked[k]
            ans = answers.get(i)
            matches_a_side = any(_same(ans, side) for side in d["candidates"])
            if ans and ans != "cannot_tell" and ans in q["options"] and matches_a_side:
                resolved[k] = (ans, Provenance(b1=d["b1"], b2=d["b2"], resolved_by="requery"))
                continue
        reason = "B1/B2 disagree; re-query: " + (ans or "not asked (re-query limit)")
        left.append(Dispute(refdes=d["refdes"], pin=d["pin"], candidates=d["candidates"] or ["unknown"], reason=reason))
    return left


def to_pins_and_nets(all_pins, resolved: dict, left: list[Dispute], pin_names: dict, views: Views):
    amb = {(d.refdes, d.pin): d for d in left}
    pins_by_ref: dict[str, list[Pin]] = {}
    groups: dict[str, list[tuple[str, str]]] = {}
    labelled: dict[str, bool] = {}
    for k in all_pins:
        if k in resolved:
            net, prov = resolved[k]
            name = views.b2_unlabeled_group.get(k, net) if N.is_unlabeled(net) else net
            pins_by_ref.setdefault(k[0], []).append(Pin(number=k[1], name=pin_names.get(k), net=F.known(name), provenance=prov))
            groups.setdefault(name, []).append(k)
            labelled[name] = not N.is_unlabeled(name)
        elif k in amb:
            d = amb[k]
            cands = d.candidates if len(d.candidates) > 1 else d.candidates + ["unknown"]
            pins_by_ref.setdefault(k[0], []).append(Pin(number=k[1], name=pin_names.get(k),
                                                        net=F[str](status="ambiguous", candidates=cands)))
        else:
            pins_by_ref.setdefault(k[0], []).append(Pin(number=k[1], name=pin_names.get(k), net=F.unknown()))
    nets = [Net(name=n, kind=N.kind(n), members=sorted(m, key=lambda x: (x[0], int(x[1]) if x[1].isdigit() else 0, x[1])),
                label_seen=labelled.get(n, True)) for n, m in sorted(groups.items())]
    return pins_by_ref, nets
