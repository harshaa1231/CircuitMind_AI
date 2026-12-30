"""An Arduino drawn as one board block (A1 "Arduino Uno R3" with header pins D0-D13, A0-A5, 5V, GND…).

The firmware still runs on the ATmega328P on that board, so after the drawing is read (the board's own header pins,
by the same two readings and comparison as every other part) each header pin is mapped to the chip pin it is wired
to on the board: D9 → PB1 (ArduinoCore-avr pins_arduino.h, cm/planner/uno_pins.py) → package pin 15 (the datasheet's
pinout, device_facts). The planner, gate, firmware and simulator then work exactly as for a drawn chip.

What is NOT on the drawing is said, never invented: the chip's supply pins take the nets of the board's 5V/GND header
pins, and the clock is the board's documented crystal (config/devices.yaml board_clock_hz), labelled as such.
"""
from __future__ import annotations

import re

from cm.contracts import F, Pin
from cm.planner.uno_pins import PORT_BY_ARDUINO
from cm.schematic import identity

BOARD_PACKAGE = "PDIP-28"                       # pin numbering used for the mapped chip (any package works; this is one)
HEADER = [re.compile(r"(?<![A-Z0-9])D(1[0-3]|[0-9])(?![0-9])"),          # D9, D10 (SS / FSYNC)
          re.compile(r"(?<![A-Z0-9])A([0-5])(?![0-9])"),                   # A4/SDA
          re.compile(r"~\s*(1[0-3]|[0-9])(?![0-9])")]                      # ~9 (PWM mark)
POWER = {"5V": "VCC", "+5V": "VCC", "VCC": "VCC", "GND": "GND"}


def header_of(name: str | None, number: str | None) -> str | None:
    """'D10 (SS / FSYNC)' → 'D10'; 'A4/SDA' → 'A4'; '~9' → 'D9'. Labels first, then a header-style pin number."""
    for text in (name, number):
        t = (text or "").upper()
        m = HEADER[0].search(t)
        if m:
            return f"D{m.group(1)}"
        m = HEADER[1].search(t)
        if m:
            return f"A{m.group(1)}"
        m = HEADER[2].search(t)
        if m:
            return f"D{m.group(1)}"
    return None


def clock_hz(label: str | None) -> float | None:
    """The board's documented clock: 16 MHz for the Uno/Nano/Pro Mini 5 V, 8 MHz when the label says 3.3 V / 8 MHz."""
    k = re.sub(r"[^A-Z0-9]", "", (label or "").upper())
    if re.search(r"3V3|33V|8MHZ", k):
        return 8e6
    table = identity._table().get("board_clock_hz", {})
    hits = [(len(n), hz) for n, hz in table.items() if n in k]
    return float(max(hits)[1]) if hits else None


def to_chip_pins(board_pins: list[Pin], pkg_pins: list) -> tuple[list[Pin], dict[str, str]]:
    """Board header pins (read from the drawing) → the chip's package pins. Returns (pins, header number → package
    number). Supply pins take the nets of the 5V and GND header pins when those were read."""
    by_port = {p.name.upper(): p.number for p in pkg_pins}
    out: dict[str, Pin] = {}
    mapping: dict[str, str] = {}
    supply: dict[str, Pin] = {}
    for bp in board_pins:
        h = header_of(bp.name, bp.number)
        if h:
            port = PORT_BY_ARDUINO.get(h)
            num = by_port.get(port) if port else None
            if num:
                mapping[bp.number] = num
                out[num] = Pin(number=num, name=port, net=bp.net, provenance=bp.provenance)
            continue
        key = re.sub(r"\s", "", (bp.name or "").upper())
        if key in POWER and bp.net.status == "known":
            supply.setdefault(POWER[key], bp)
    for p in pkg_pins:
        role = "VCC" if p.name.upper() in ("VCC", "AVCC") else "GND" if p.name.upper() == "GND" else None
        if role and role in supply and p.number not in out:
            out[p.number] = Pin(number=p.number, name=p.name, net=supply[role].net, provenance=supply[role].provenance)
    return sorted(out.values(), key=lambda x: int(x.number)), mapping


def is_board_target(reason: str | None) -> bool:
    return bool(reason) and reason.startswith("board block")


def reason(part: str) -> str:
    return (f"board block: {part}; its header pins are mapped to the ATmega328P's pins as wired on that board "
            "(ArduinoCore-avr pins_arduino.h)")


def known_net(name: str) -> F:
    return F.known(name)
