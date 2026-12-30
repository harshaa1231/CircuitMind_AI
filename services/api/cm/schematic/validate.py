"""Deterministic netlist validator (BACKEND_SPEC.md §3.5; codes in CONTRACTS.md §2).

Severity (gate: any error → blocked):
  errors   : PIN_NOT_IN_PACKAGE, POWER_SHORT (the target's VCC/AVCC and GND pins resolved onto one net), MISSING_POWER,
             IDENTITY_MISMATCH, NO_PROGRAMMABLE_IC, UNSUPPORTED_DEVICE
  warnings : NET_SINGLE_MEMBER, FLOATING_NET, VALUE_UNKNOWN, PACKAGE_UNKNOWN (→ needs_confirmation, not blocked),
             POWER_SHORT when the model put one pin on a power and a ground net (a contradictory reading → disputed pin)
"""
from __future__ import annotations

from cm.contracts import Issue, Netlist
from cm.schematic import nets as N

CONNECTOR_PREFIX = ("J", "P", "X", "CN", "ICSP", "IOH", "IOL", "AD", "POWER")


def validate(nl: Netlist, package_pins: dict[str, str] | None, *, labels_seen: list[str] = (),
             raw_b2_pins: list[tuple[str, str, str]] = (), output_path_refs: set[str] = frozenset()) -> tuple[list[Issue], list[Issue]]:
    """package_pins: {number: name} of the target's package from device_facts.
    raw_b2_pins: every (net, refdes, pin) B2 reported, before filtering (for PIN_NOT_IN_PACKAGE / POWER_SHORT)."""
    errors: list[Issue] = []
    warnings: list[Issue] = []
    t = nl.target.refdes if nl.target else None
    tcomp = next((c for c in nl.components if c.refdes == t), None)

    if t and package_pins is not None:
        bad = sorted({p for net, r, p in raw_b2_pins if r == t and p not in package_pins}
                     | {p.number for p in (tcomp.pins if tcomp else []) if p.number not in package_pins})
        for p in bad:
            errors.append(Issue(code="PIN_NOT_IN_PACKAGE", message=f"{t} pin {p} is not in the package pinout",
                                refs=[f"pin:{t}.{p}"]))
    # POWER_SHORT: a power net and a ground net share a pin, or the MCU's VCC and GND pins share a net
    seen: dict[tuple[str, str], set[str]] = {}
    for net, r, p in raw_b2_pins:
        seen.setdefault((r, p), set()).add(N.kind(net))
    for (r, p), kinds in seen.items():
        if {"power", "ground"} <= kinds:
            # The model listed one pin under a power AND a ground net: a contradiction in the reading (the pin is
            # disputed by reconcile), not evidence of a short. Measured 24 Nov on the real UNO R3 (U3 pin 28).
            warnings.append(Issue(code="POWER_SHORT", message=f"{r} pin {p} was read on both a power and a ground net "
                                  "(contradictory reading; the pin is disputed)", refs=[f"pin:{r}.{p}"]))
    if tcomp and package_pins:
        by_net: dict[str, set[str]] = {}
        for p in tcomp.pins:
            if p.net.status == "known":
                by_net.setdefault(p.net.value, set()).add((package_pins.get(p.number) or "").upper())
        for net, names in by_net.items():
            if any(n in ("VCC", "AVCC") for n in names) and "GND" in names:
                errors.append(Issue(code="POWER_SHORT", message=f"{t} VCC and GND pins are both on net {net}",
                                    refs=[f"net:{net}"]))
        # MISSING_POWER: every supply pin of the target must be on a power/ground net
        for p in tcomp.pins:
            nm = (package_pins.get(p.number) or "").upper()
            if nm in ("VCC", "AVCC", "GND"):
                want = "ground" if nm == "GND" else "power"
                if p.net.status == "known" and N.kind(p.net.value) != want:
                    errors.append(Issue(code="MISSING_POWER", message=f"{t} pin {p.number} ({nm}) is on {p.net.value}, not a {want} net",
                                        refs=[f"pin:{t}.{p.number}"]))
                elif p.net.status != "known":
                    # ambiguous/unknown is a question for a human (the gate asks: supply pins are critical), not a missing
                    # supply. Measured 24 Nov: ATmega328P-P pin 22 is hidden under pin 8 in KiCad's library, so the VLM
                    # can't see it and reported cannot_tell.
                    warnings.append(Issue(code="MISSING_POWER", message=f"{t} pin {p.number} ({nm}) connection is {p.net.status}: confirm it",
                                          refs=[f"pin:{t}.{p.number}"]))
    for net in nl.nets:
        if net.kind != "signal":
            continue
        if len(net.members) == 1 and not net.members[0][0].upper().startswith(CONNECTOR_PREFIX):
            warnings.append(Issue(code="NET_SINGLE_MEMBER", message=f"net {net.name} has one member",
                                  refs=[f"net:{net.name}"]))
    present = {N.norm(n.name) for n in nl.nets}
    for lab in labels_seen:
        if N.norm(lab) not in present and N.kind(lab) == "signal":
            warnings.append(Issue(code="FLOATING_NET", message=f"label {lab} has no resolved members", refs=[f"net:{lab}"]))
    for c in nl.components:
        if c.refdes in output_path_refs and c.value.status != "known":
            warnings.append(Issue(code="VALUE_UNKNOWN", message=f"{c.refdes} value is {c.value.status}",
                                  refs=[f"comp:{c.refdes}"]))
    return errors, warnings
