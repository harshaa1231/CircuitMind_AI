"""Net-name helpers shared by reconcile, validate, the ground-truth parsers and the scorer (BACKEND_SPEC.md §3.4)."""
from __future__ import annotations

import re

POWER = {"VCC", "+5V", "5V", "AVCC", "3V3", "+3V3", "VDD", "+3.3V", "VIN", "USBVCC"}
GROUND = {"GND", "AGND", "DGND", "VSS", "UGND"}
NC = "NC"


def norm(name: str | None) -> str:
    """Strip a leading '/' (KiCad local labels on the root sheet) and surrounding space; uppercase."""
    return (name or "").strip().lstrip("/").upper()


def kind(name: str) -> str:
    n = norm(name)
    if n == NC or n.startswith("UNCONNECTED-"):
        return "nc"
    if n in POWER:
        return "power"
    if n in GROUND:
        return "ground"
    return "signal"


def is_unlabeled(name: str) -> bool:
    n = norm(name)
    return n.startswith("UNLABELED") or n.startswith("N$") or bool(re.match(r"^NET-\(", n))
