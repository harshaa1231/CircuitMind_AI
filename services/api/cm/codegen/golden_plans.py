"""The demo plans whose rendered templates ARE firmware/golden/*.cpp (BACKEND_SPEC.md §6.1).

Each positive golden = render(plan). Each negative golden = sine_d9 with exactly one bug
introduced by a literal string replacement (SIMVERIFY_SPEC.md §6, negative goldens).
"""
from __future__ import annotations

from cm.contracts import PlanOutput, PlanRc, Waveform
from cm.planner.plan import plan_for_drive

D9 = PlanOutput(net="WAVE_OUT", drive_net="PWM_OUT", arduino="D9", port="PB1", package_pin="15", function="OC1A")
D3 = PlanOutput(net="WAVE_OUT", drive_net="PWM_OUT", arduino="D3", port="PD3", package_pin="5", function="OC2B")
D9_RAW = D9.model_copy(update={"net": "PWM_OUT"})
D3_RAW = D3.model_copy(update={"net": "PWM_OUT"})
RC = PlanRc(source="schematic", r_ohm=1000, c_f=1e-7)

POSITIVE = {
    "sine_d9": ("analog", Waveform(shape="sine", freq_hz=1000), D9),
    "sine_d3": ("analog", Waveform(shape="sine", freq_hz=1000), D3),
    "triangle_d9": ("analog", Waveform(shape="triangle", freq_hz=1000), D9),
    "sawtooth_d9": ("analog", Waveform(shape="sawtooth", freq_hz=1000), D9),
    "square_dds_d9": ("analog", Waveform(shape="square", freq_hz=1000), D9),
    "square_mode14_d9": ("digital", Waveform(shape="square", freq_hz=1000, duty_pct=50), D9_RAW),
    "square_mode7_d3": ("digital", Waveform(shape="square", freq_hz=1000, duty_pct=50), D3_RAW),
}

# (base golden, exact text to replace, replacement)
NEGATIVE = {
    "bug_no_ddr": ("sine_d9", "  DDRB |= _BV(DDB1);", "  // BUG (negative golden): DDR line removed, OC1A never reaches the pin"),
    "bug_or_tccr": ("sine_d9", "  TCCR1A = _BV(COM1A1) | _BV(WGM10);       // assign (not OR): init() left WGM10 + prescaler 64\n"
                               "  TCCR1B = _BV(WGM12) | _BV(CS10);",
                    "  TCCR1A |= _BV(COM1A1) | _BV(WGM10);      // BUG (negative golden): OR keeps init()'s prescaler /64\n"
                    "  TCCR1B |= _BV(WGM12) | _BV(CS10);"),
    "bug_tuning_x2": ("sine_d9", "volatile uint32_t tuning = 68719477UL;  // f = tuning * 62500 / 2^32 = 1000.0000038 Hz",
                      "volatile uint32_t tuning = 137438954UL;  // BUG (negative golden): tuning word doubled -> 2 kHz"),
}


def plan(name: str):
    domain, wf, out = POSITIVE[name]
    return plan_for_drive(f"golden_{name}", wf, domain, out, RC if domain == "analog" else None)
