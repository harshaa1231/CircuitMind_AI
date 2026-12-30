"""Part identity and target selection (BACKEND_SPEC.md §3.1; the brief's "active IC which is reprogrammable").

Runs right after Pass A, before any B1/B2/C call, so a source problem costs one model call.
Never assumes the MCU is U1: the Uno R3 calls it ZU4. Downstream code uses netlist.target.refdes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from cm import config


@lru_cache
def _table() -> dict:
    return yaml.safe_load((config.CONFIG_DIR / "devices.yaml").read_text())


def board_chip(text: str | None) -> str | None:
    """The chip a drawn label names, read generously: a listed board inside a longer label ("Arduino Uno Rev3",
    "ARDUINO_UNO_HOST") or a listed device ("Arduino Uno (ATmega328P)"). The longest listed name contained in the
    label wins ("ARDUINO UNO R4 WIFI" → RA4M1, "Arduino Nano Every" → ATMEGA4809, not the Uno R3's / Nano's chip)."""
    if not text:
        return None
    k = re.sub(r"[^A-Z0-9]", "", text.upper())
    hits = [(len(name), chip) for name, chip in _table().get("boards", {}).items() if name in k]
    hits += [(len(name), name) for name in _table()["devices"] if len(name) >= 6 and name in k]
    return max(hits)[1] if hits else None


def normalize_part(part: str | None) -> tuple[str | None, str | None]:
    """'ATmega328P-PU' → ('ATMEGA328P', 'PDIP-28'); 'ATMEGA16U2-MU(R)' → ('ATMEGA16U2', 'MLF-32');
    'ATmega328P' → ('ATMEGA328P', None). Unknown suffixes leave the package unknown."""
    if not part:
        return None, None
    s = re.sub(r"\(.*?\)", "", part).upper().replace(" ", "")
    if is_board(part):                          # "Arduino Uno Rev3" → the ATmega328P on it (package: the board's, unknown)
        return board_chip(part), None
    base, _, suffix = s.partition("-")
    pkg = _table()["package_suffix"].get(suffix) if suffix else None
    return base, pkg


def is_board(part: str | None) -> bool:
    """A development board drawn as one block (its pins are header names, not the chip's)."""
    k = re.sub(r"[^A-Z0-9]", "", (part or "").upper())
    return bool(part) and any(name in k for name in _table().get("boards", {}))


def device_info(base: str | None) -> dict | None:
    return _table()["devices"].get(base or "")


def covered_for(mpn: str | None) -> list[str]:
    """Every device in the same datasheet family as `mpn` (a near miss inside it is IDENTITY_MISMATCH)."""
    family = (device_info((mpn or "").upper()) or {}).get("family")
    return [k for k, v in _table()["devices"].items() if family and v.get("family") == family]


@dataclass
class IdentityResult:
    status: str                       # ok | NO_PROGRAMMABLE_IC | IDENTITY_MISMATCH | UNSUPPORTED_DEVICE
    message: str = ""
    target: dict | None = None        # {refdes, part, base, package}
    others: list[dict] = field(default_factory=list)
    programmable: list[dict] = field(default_factory=list)


def select_target(components: list[dict], datasheet_mpn: str | None, covered: list[str] | None = None) -> IdentityResult:
    """components: Pass A items {refdes, part, package, ic_class}. datasheet_mpn: device the facts are for.
    covered: every device the datasheet documents (a near miss inside it is IDENTITY_MISMATCH)."""
    want = (datasheet_mpn or "").upper()
    covered = [c.upper() for c in (covered or [])]
    progs = []
    for c in components:
        base, pkg = normalize_part(c.get("part"))
        info = device_info(base)
        if (info and info.get("programmable")) or c.get("ic_class") in ("mcu", "fpga_cpld"):
            progs.append({"refdes": c["refdes"], "part": c.get("part") or "unknown", "base": base,
                          "package": c.get("package") or pkg, "supported": bool(info and info.get("supported"))})
    if not progs:
        found = ", ".join(sorted({c.get("part") or c["refdes"] for c in components if c.get("ic_class") not in (None, "not_applicable")}
                                 or {c.get("part") or c["refdes"] for c in components})) or "nothing"
        return IdentityResult("NO_PROGRAMMABLE_IC",
                              f"No reprogrammable IC found on this schematic (found: {found}). "
                              "This tool generates firmware for a microcontroller it can program.")
    match = [p for p in progs if p["base"] == want]
    if match:
        t = match[0]
        others = [{"refdes": p["refdes"], "part": p["part"], "note": "not targeted: no datasheet supplied"}
                  for p in progs if p is not t]
        if not t["supported"]:
            return IdentityResult("UNSUPPORTED_DEVICE", _unsupported(t), t, others, progs)
        return IdentityResult("ok", f"{t['refdes']} ({t['part']}) matches the datasheet device", t, others, progs)
    near = [p for p in progs if p["base"] in covered]
    if near:
        p = near[0]
        return IdentityResult("IDENTITY_MISMATCH",
                              f"Schematic shows {p['part']} ({p['base']}); the datasheet facts are for {datasheet_mpn}. "
                              "Confirm the part or supply the matching datasheet.", None, [], progs)
    unread = [p for p in progs if not p["base"]]
    if unread and len(unread) == len(progs):
        p = unread[0]
        return IdentityResult("IDENTITY_MISMATCH",
                              f"{p['refdes']} looks like a microcontroller, but its part number couldn't be read from the "
                              f"drawing, so it can't be matched to the {datasheet_mpn} datasheet. Upload a clearer schematic "
                              "or one where the part number is printed.", None, [], progs)
    unsupported = [p for p in progs if not p["supported"] and p["base"]]
    if unsupported:
        return IdentityResult("UNSUPPORTED_DEVICE", _unsupported(unsupported[0]), None, [], progs)
    return IdentityResult("IDENTITY_MISMATCH",
                          f"No programmable IC on the schematic matches the datasheet device {datasheet_mpn} "
                          f"(found: {', '.join(p['part'] for p in progs)}).", None, [], progs)


def _unsupported(p: dict) -> str:
    return (f"Found {p['part']}. This version writes firmware for the ATmega328P (Arduino Uno, Nano, Pro Mini or the bare "
            "chip); if that chip programs another IC on this schematic over I²C, upload that IC's datasheet instead.")
