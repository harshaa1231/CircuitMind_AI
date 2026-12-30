"""Plan for a resistor DAC on an MCU port (strategy r2r_dds): a 32-bit phase accumulator advanced by a Timer1 compare
interrupt, each sample written as one PORT byte. Pure maths, no model.

  update rate   fs = 16 MHz / (OCR1A + 1), OCR1A = 319 → 50 kHz (≥ 25 samples per cycle up to 2 kHz)
  tuning word   M = round(f · 2^32 / fs);  f_actual = M · fs / 2^32
  code table    256 PORT bytes. For each sample the DAC code whose network voltage (the nodal weights of the drawn
                resistors, cm/graph/dac.py) is closest to the shape's target is chosen, so an imperfect or reversed
                ladder still makes the right waveform; the bits are then placed on the port.
"""
from __future__ import annotations

import math

from cm.contracts import Plan, PlanBudget, PlanDac, PlanDacBit, PlanOutput, PlanTimer, Waveform

F_CPU = 16_000_000
OCR1A = 319
FS_HZ = F_CPU / (OCR1A + 1)
F_MIN, F_MAX = 1.0, 2000.0
ISR = "TIMER1_COMPA_vect"
VCC = 5.0
SERIAL = {"PD0": "PD0/D0 (UART RX)", "PD1": "PD1/D1 (UART TX)"}


def shape_unit(shape: str, p: float) -> float:
    """0..1 target for a phase p in [0, 1)."""
    if shape == "sine":
        return 0.5 + 0.5 * math.sin(2 * math.pi * p)
    if shape == "square":
        return 1.0 if p < 0.5 else 0.0
    if shape == "triangle":
        return 2 * p if p < 0.5 else 2 - 2 * p
    return p                                                  # sawtooth


def code_voltage(bits: list[dict], offset: float, code: int) -> float:
    return offset + sum(b["weight"] for j, b in enumerate(bits) if code >> j & 1)


def table(shape: str, bits: list[dict], offset: float) -> list[int]:
    """256 PORT bytes (only the DAC's bits set)."""
    n = len(bits)
    volts = [code_voltage(bits, offset, c) for c in range(2 ** n)]
    vmin, vmax = min(volts), max(volts)
    out = []
    for i in range(256):
        target = vmin + shape_unit(shape, i / 256) * (vmax - vmin)
        code = min(range(2 ** n), key=lambda c: (abs(volts[c] - target), c))
        out.append(sum(1 << bits[j]["port_bit"] for j in range(n) if code >> j & 1))
    return out


def tuning(freq_hz: float) -> tuple[int, float]:
    m = round(freq_hz * 2 ** 32 / FS_HZ)
    return m, m * FS_HZ / 2 ** 32


def build(run_id: str, waveform: Waveform, dac: dict, net: str, evidence: list[str] | None = None) -> Plan | str:
    """→ a Plan, or the reason it can't be made (a string)."""
    if not F_MIN <= waveform.freq_hz <= F_MAX:
        return (f"{waveform.freq_hz:g} Hz is outside the {F_MIN:g} Hz-{F_MAX / 1000:g} kHz range of a resistor DAC "
                f"updated at {FS_HZ / 1000:g} kHz (at least 25 samples per cycle).")
    port, bits = dac["port"], dac["bits"]
    serial = [SERIAL[f"{port}{b['port_bit']}"] for b in bits if f"{port}{b['port_bit']}" in SERIAL]
    mask = sum(1 << b["port_bit"] for b in bits)
    m, f_act = tuning(waveform.freq_hz)
    lut = table(waveform.shape, bits, dac["offset"])
    msb = max(bits, key=lambda b: b["weight"])
    ardu = f"{port}[{','.join(str(b['port_bit']) for b in sorted(bits, key=lambda b: b['port_bit']))}]"
    dacp = PlanDac(node=net, port=port, mask=mask, bits=[PlanDacBit(**b) for b in bits], offset=dac["offset"],
                   fs_hz=FS_HZ, ocr1a=OCR1A, tuning_word=m, f_actual_hz=f_act, lut=lut, vcc=VCC)
    expl = (f"{waveform.shape} {waveform.freq_hz:g} Hz on {net}: {len(bits)} pins of {port} ({mask:#04x}) feed a resistor "
            f"network whose weights were solved from the drawn resistors. Timer1 compare (CTC, OCR1A = {OCR1A}) "
            f"updates at {FS_HZ / 1000:g} kHz; tuning word M = round(f*2^32/fs) = {m} gives {f_act:.7f} Hz. The DAC is "
            "taken as ideal (no load, no filter): the voltage is computed from the PORT writes the firmware makes.")
    if serial:
        expl += (f" Note: the DAC uses {' and '.join(serial)}, the serial pins: upload the sketch with the DAC "
                 "disconnected, and Serial can't be used.")
    return Plan(run_id=run_id, status="ok", strategy="r2r_dds", waveform=waveform,
                output=PlanOutput(net=net, drive_net=net, arduino=ardu, port=f"{port}{msb['port_bit']}",
                                  package_pin=msb["pin"], function="PORT"),
                timer=PlanTimer(name="TIMER1", wgm=4, prescaler=1, top=OCR1A, isr=ISR, ocr="OCR1A"),
                carrier_hz=FS_HZ, dac=dacp, budget=PlanBudget(isr_cycles_gate=int(F_CPU / FS_HZ)),
                evidence=list(evidence or []), explanation=expl)


def revalidate(p: Plan) -> str | None:
    """Recompute everything from the plan's own inputs (a tampered byte → the reason, else None)."""
    d = p.dac
    if p.waveform.shape not in ("sine", "square", "triangle", "sawtooth") or not F_MIN <= p.waveform.freq_hz <= F_MAX:
        return "waveform out of range"
    bits = [b.model_dump() for b in d.bits]
    again = build(p.run_id, p.waveform, {"port": d.port, "bits": bits, "offset": d.offset}, d.node)
    if isinstance(again, str):
        return again
    for k in ("tuning_word", "lut", "mask", "ocr1a"):
        if getattr(again.dac, k) != getattr(d, k):
            return f"{k} doesn't match what the planner computes"
    return None
