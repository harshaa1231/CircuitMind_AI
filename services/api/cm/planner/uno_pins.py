"""Arduino Uno board knowledge (BACKEND_SPEC.md §5.2).

Port/bit → Arduino pin name comes from ArduinoCore-avr `variants/standard/pins_arduino.h`
(digital_pin_to_port_PGM / digital_pin_to_bit_mask_PGM). Which OC function a port pin has is
NOT here: it comes from device_facts (the datasheet), so a pin's capability is cited.
"""
from __future__ import annotations

# pins_arduino.h (standard variant): D0-D7 = PD0-PD7, D8-D13 = PB0-PB5, A0-A5 = PC0-PC5
ARDUINO_BY_PORT: dict[str, str] = {
    **{f"PD{i}": f"D{i}" for i in range(8)},
    **{f"PB{i}": f"D{8 + i}" for i in range(6)},
    **{f"PC{i}": f"A{i}" for i in range(6)},
}
PORT_BY_ARDUINO = {v: k for k, v in ARDUINO_BY_PORT.items()}

# Arduino core conflicts (wiring.c: Timer0 overflow drives millis(); HardwareSerial on PD0/PD1).
REJECT_TIMER = {"TIMER0": "Timer0 drives millis()/delay() in the Arduino core"}
WARN_TIMER = {"TIMER1": "Timer1 is also used by the Servo library", "TIMER2": "Timer2 is also used by tone()"}
REJECT_PORT = {"PD0": "PD0/D0 is the UART RX pin", "PD1": "PD1/D1 is the UART TX pin"}

# OC function → timer + channel (datasheet: Timer/Counter0/1/2 chapters).
OC_TIMER = {"OC0A": "TIMER0", "OC0B": "TIMER0", "OC1A": "TIMER1", "OC1B": "TIMER1",
            "OC2A": "TIMER2", "OC2B": "TIMER2"}

# Simulator targets, keyed by OC function. Checked against avr8js 0.21.1 timer/port configs:
# timer1Config.OCRA = 0x88, OCRB = 0x8a; timer2Config.OCRA = 0xb3, OCRB = 0xb4;
# TIMER1_OVF vector word 0x1a, TIMER2_OVF 0x12.
TARGETS = {
    "OC1A": {"port": "B", "bit": 1, "ocr_addr": 0x88, "ovf_vector_word": 0x1A},
    "OC1B": {"port": "B", "bit": 2, "ocr_addr": 0x8A, "ovf_vector_word": 0x1A},
    "OC2A": {"port": "B", "bit": 3, "ocr_addr": 0xB3, "ovf_vector_word": 0x12},
    "OC2B": {"port": "D", "bit": 3, "ocr_addr": 0xB4, "ovf_vector_word": 0x12},
}


def arduino_name(port_pin: str) -> str | None:
    """'PB1' -> 'D9'."""
    return ARDUINO_BY_PORT.get(port_pin.upper())


def port_of(pin_name: str) -> str | None:
    """Extract 'PB1' from datasheet/symbol pin names such as 'PB1', '(OC1)PB1', 'PB6/XTAL1', 'PC6/RESET'."""
    import re
    m = re.search(r"\bP([BCD])([0-7])\b", pin_name.upper().replace("(", " ").replace(")", " "))
    return f"P{m.group(1)}{m.group(2)}" if m else None
