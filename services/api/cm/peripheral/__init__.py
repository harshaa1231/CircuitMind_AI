"""An external IC the microcontroller programs over I²C (added 28 Nov 2026).

The brief: "Take any raw schematics as input. Should have active IC on it which is reprogrammable. Take data sheet of
the IC." When the datasheet is not the microcontroller's but a register-programmed chip next to it (a waveform
generator, a PWM driver), the firmware runs on the host (the ATmega328P) and programs that chip over I²C:

  facts.py      the chip's datasheet → peripheral facts (address + strap rule, register map, the frequency and duty
                equations, the initialisation sequence), each kept only if its quote is on the cited page
  schematic.py  the drawing → which part is the chip, which is its host, and the nets of both (the same two-read
                comparison as the microcontroller path; the file goes to the model unchanged)
  plan.py       deterministic: solve the equations, pick the address from the strap net, check the bus wiring
  firmware.py   a bare-metal TWI master sketch rendered from the plan (numbers only; no model text in the code)

Nothing about any particular chip is written in code: a different I²C chip with a counter-compare output and a
datasheet that states its equations goes through the same path.
"""
