"""Waveform strategies: exact timer maths (BACKEND_SPEC.md §5.3). Pure functions, no I/O.

Datasheet relations used (ATmega328P, DS40002061):
  * Fast PWM frequency  f = f_clk / (N * (1 + TOP))      (Timer/Counter1 and 2, "Fast PWM Mode")
  * 8-bit fast PWM (Timer1 WGM 5, Timer2 WGM 3): TOP = 0xFF → carrier 16 MHz / 256 = 62 500 Hz at N = 1
  * DDS: f_out = M * f_update / 2^32 with a 32-bit phase accumulator
"""
from __future__ import annotations

import math

F_CPU = 16_000_000
CARRIER_HZ = F_CPU / 256                       # 62 500 Hz, WGM 5 / WGM 3 at N = 1
ANALOG_F_MIN, ANALOG_F_MAX = 1.0, 2000.0       # ≥ 31.25 samples/cycle; first-order RC fc ≈ 1.6 kHz
FREQ_TOL = 0.005                               # 0.5 %
TOP_MIN = 99                                   # 1 % duty resolution
T1_PRESCALERS = {1: ["CS10"], 8: ["CS11"], 64: ["CS11", "CS10"], 256: ["CS12"], 1024: ["CS12", "CS10"]}
T2_PRESCALERS = {1: ["CS20"], 8: ["CS21"], 32: ["CS21", "CS20"], 64: ["CS22"], 128: ["CS22", "CS20"],
                 256: ["CS22", "CS21"], 1024: ["CS22", "CS21", "CS20"]}


class Infeasible(ValueError):
    """The requested waveform cannot be produced with this strategy; the message says why."""


def dds(freq_hz: float, fc_hz: float | None = None) -> dict:
    if not (ANALOG_F_MIN <= freq_hz <= ANALOG_F_MAX):
        fc = f" and RC cutoff {fc_hz:.0f} Hz" if fc_hz else ""
        raise Infeasible(f"{freq_hz:g} Hz is outside the {ANALOG_F_MIN:g} Hz-{ANALOG_F_MAX / 1000:g} kHz analog "
                         f"range of this board: 62.5 kHz update rate{fc}.")
    m = round(freq_hz * 2**32 / CARRIER_HZ)
    return {"tuning_word": m, "f_actual_hz": m * CARRIER_HZ / 2**32, "carrier_hz": CARRIER_HZ}


def rc_response(freq_hz: float, r_ohm: float, c_f: float) -> dict:
    fc = 1 / (2 * math.pi * r_ohm * c_f)
    return {"fc_hz": fc, "gain_at_f": 1 / math.sqrt(1 + (freq_hz / fc) ** 2),
            "phase_deg": -math.degrees(math.atan(freq_hz / fc))}


def _hwpwm(freq_hz: float, duty_pct: float, prescalers: dict, top_max: int) -> dict:
    if not (0 < duty_pct < 100):
        raise Infeasible(f"duty {duty_pct:g}% must be strictly between 0 and 100%")
    for n, cs in prescalers.items():
        top = round(F_CPU / (n * freq_hz)) - 1
        if top > top_max or top < TOP_MIN:
            continue
        f_actual = F_CPU / (n * (top + 1))
        if abs(f_actual - freq_hz) / freq_hz > FREQ_TOL:
            continue
        cmp = min(max(round(duty_pct / 100 * (top + 1)) - 1, 0), top)
        return {"prescaler": n, "cs_bits": cs, "top": top, "cmp": cmp, "f_actual_hz": f_actual,
                "duty_actual_pct": 100 * (cmp + 1) / (top + 1)}
    f_min = F_CPU / (max(prescalers) * (top_max + 1))
    f_max = F_CPU / (min(prescalers) * (TOP_MIN + 1))
    timer = "Timer1 (16-bit)" if top_max > 255 else "Timer2 (8-bit)"
    hint = " Use D9 or D10 (Timer1) for lower frequencies." if top_max <= 255 and freq_hz < f_min else ""
    raise Infeasible(f"{freq_hz:g} Hz is outside what {timer} can make with 1% duty resolution "
                     f"({f_min:.2f} Hz to {f_max / 1000:g} kHz).{hint}")


def hwpwm_t1_mode14(freq_hz: float, duty_pct: float) -> dict:
    """Timer1 WGM 14 (fast PWM, TOP = ICR1), OC1A/OC1B. Feasible ≈ 1 Hz … 100 kHz."""
    return _hwpwm(freq_hz, duty_pct, T1_PRESCALERS, 65535)


def hwpwm_t2_mode7(freq_hz: float, duty_pct: float) -> dict:
    """Timer2 WGM 7 (fast PWM, TOP = OCR2A), output on OC2B only."""
    return _hwpwm(freq_hz, duty_pct, T2_PRESCALERS, 255)
