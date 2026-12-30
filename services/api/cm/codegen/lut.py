"""256-entry DDS lookup tables, clamped to 1..254 (ARCHITECTURE.md §0 #8, README rule 4).

Same algorithm as reference/gen_lut.py (a test checks they are byte-identical). Python's round()
is round-half-to-even; that is part of the measured goldens, so it is kept.
"""
import math

SHAPES = ("sine", "square", "triangle", "sawtooth")


def values(shape: str) -> list[int]:
    if shape not in SHAPES:
        raise ValueError(f"bad shape {shape!r}")

    def f(i):
        p = i / 256
        if shape == "sine":
            v = 127.5 + 127.5 * math.sin(2 * math.pi * p)
        elif shape == "square":
            v = 255 if p < 0.5 else 0
        elif shape == "triangle":
            v = 255 * (2 * p if p < 0.5 else 2 - 2 * p)
        else:
            v = 255 * p
        return min(254, max(1, round(v)))
    return [f(i) for i in range(256)]


def table_text(shape: str) -> str:
    """The text between // LUT-BEGIN and // LUT-END, exactly as reference/gen_lut.py writes it."""
    vals = values(shape)
    rows = [",".join(str(v) for v in vals[k:k + 16]) for k in range(0, 256, 16)]
    return f"// {shape} table, 256 entries, clamped to 1..254 (see ARCHITECTURE.md)\n" + ",\n".join(rows) + "\n"
