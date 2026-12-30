"""ATDF scorer, not source (BACKEND_SPEC.md §2.5). Microchip ATmega DFP 3.6.299 (data/SOURCES.md).

Compares datasheet register facts by POSITION, not by name:
  * ATDF bitfields are multi-bit (COM1A, mask 0xC0) and can span registers (WGM1 is in TCCR1A and TCCR1B).
  * A datasheet bit (register R, bit b, name N) agrees iff ATDF register R has the same address and a
    field named N, or named N's prefix (N without its trailing digit: COM1A1 → COM1A, WGM13 → WGM1),
    whose mask includes bit b.
    [verified S3: TCCR2B's field is "WGM22" (single-bit), so the full name must also be tried.]
  * 16-bit registers are one ATDF entry (OCR1A, size 2, offset 0x88): OCR1AL = offset, OCR1AH = offset + 1.
  * Registers whose ATDF entry has no bitfields (DDRB, OCR2A) are compared by address only.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from cm import config

ATDF_PATH = config.DATA / "atdf" / "ATmega328P.atdf"
PACKAGE_NAMES = {"PDIP-28": "PDIP28", "TQFP-32": "TQFP32"}


@lru_cache
def load(path: str = str(ATDF_PATH)) -> dict:
    root = ET.parse(path).getroot()
    regs: dict[str, dict] = {}
    for g in root.iter("register-group"):
        if g.get("name-in-module") is not None and g.find("register") is None:
            continue
        for r in g.findall("register"):
            off, size = int(r.get("offset"), 16), int(r.get("size", "1"))
            fields = [(f.get("name"), int(f.get("mask"), 16)) for f in r.findall("bitfield")]
            entry = {"offset": off, "fields": fields}
            regs.setdefault(r.get("name"), entry)
            if size == 2:
                regs.setdefault(r.get("name") + "L", {"offset": off, "fields": []})
                regs.setdefault(r.get("name") + "H", {"offset": off + 1, "fields": []})
    pinouts = {p.get("name"): {pin.get("position"): pin.get("pad") for pin in p.findall("pin")}
               for p in root.iter("pinout")}
    return {"registers": regs, "pinouts": pinouts}


def _prefix(bit_name: str) -> str:
    return bit_name[:-1] if bit_name[-1:].isdigit() else bit_name


def compare_register(name: str, address: str | None, bits: list[tuple[str, int]], data: dict | None = None) -> dict:
    """→ {address: atdf address hex | None, agree: bool, disagreements: [str]}"""
    data = data or load()
    r = data["registers"].get(name)
    if r is None:
        return {"address": None, "agree": False, "disagreements": [f"{name} not in ATDF"]}
    atdf_addr = f"0x{r['offset']:02x}"
    dis = []
    if address is None or int(address, 16) != r["offset"]:
        dis.append(f"address {address} vs ATDF {atdf_addr}")
    if r["fields"]:
        for bname, b in bits:
            if not any(f in (bname, _prefix(bname)) and mask >> b & 1 for f, mask in r["fields"]):
                dis.append(f"{bname} at bit {b} not in ATDF {name}")
    return {"address": atdf_addr, "agree": not dis, "disagreements": dis}


def pin_pad(package: str, number: str, data: dict | None = None) -> str | None:
    data = data or load()
    return data["pinouts"].get(PACKAGE_NAMES.get(package, package), {}).get(str(number))
