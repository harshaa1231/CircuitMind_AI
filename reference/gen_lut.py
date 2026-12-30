"""Generate a 256-entry DDS lookup table, clamped to 1..254, and write it INLINE into a sketch.

The source policy bans quote-form includes, so every sketch carries its table inline between
the markers `// LUT-BEGIN` and `// LUT-END`.

  python3 gen_lut.py <sine|square|triangle|sawtooth>                       # print the table values
  python3 gen_lut.py <shape> --into sketches/dds_t1_d9.cpp --out build/x.cpp  # copy the sketch with that shape's table
"""
import argparse, math, re, sys

def table(shape):
    def f(i):
        p = i / 256
        if shape == "sine": v = 127.5 + 127.5 * math.sin(2 * math.pi * p)
        elif shape == "square": v = 255 if p < 0.5 else 0
        elif shape == "triangle": v = 255 * (2 * p if p < 0.5 else 2 - 2 * p)
        elif shape == "sawtooth": v = 255 * p
        else: raise SystemExit("bad shape")
        return min(254, max(1, round(v)))
    vals = [f(i) for i in range(256)]
    rows = [",".join(str(v) for v in vals[k:k + 16]) for k in range(0, 256, 16)]
    return f"// {shape} table, 256 entries, clamped to 1..254 (see ARCHITECTURE.md)\n" + ",\n".join(rows) + "\n"

ap = argparse.ArgumentParser()
ap.add_argument("shape")
ap.add_argument("--into")
ap.add_argument("--out")
a = ap.parse_args()
t = table(a.shape)
if not a.into:
    sys.stdout.write(t); sys.exit(0)
src = open(a.into).read()
new, n = re.subn(r"(// LUT-BEGIN\n).*?(// LUT-END)", lambda m: m.group(1) + t + m.group(2), src, flags=re.S)
if n != 1: raise SystemExit("sketch must contain exactly one // LUT-BEGIN ... // LUT-END block")
open(a.out or a.into, "w").write(new)
