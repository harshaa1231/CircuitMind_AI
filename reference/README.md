# reference/ — spike code (Session 0b). Oracle + known-good sketches.

- `run_sim.mjs` — avr8js 0.21.1 runner. `node run_sim.mjs <hex> <trace.json> <ms> <d9|d3>`
- `verify.py` — **the oracle** (SIMVERIFY_SPEC.md). `python3 -I verify.py <trace.json> --shape sine --f0 1000` or `--domain digital --f0 1000 --duty 50`
- `gen_lut.py` — writes a shape's lookup table **inline** into a sketch: `python3 gen_lut.py <sine|square|triangle|sawtooth> --into sketches/dds_t1_d9.cpp --out build/tri.cpp`
- `build.sh` — compiles ArduinoCore-avr from source + a sketch with avr-gcc 7.3.0 (spike stand-in; production uses toolchain/core.a)
- `sketches/` — dds_t1_d9, dds_t2_d3, square_mode14_d9, square_mode7_d3, bug_or_tccr (negative). **Every sketch is self-contained and passes `security/source_policy.py`** (tables inline between `// LUT-BEGIN` and `// LUT-END`; no quote-form includes), so the negative example reaches the verifier and fails as CARRIER_WRONG
- `security/` — compile guardrail: source policy, sandboxed compile, 25 attacks + DoS + legit corpus, tests (SECURITY.md §4.1)

Reproduce (needs avr-gcc 7.3.0, Node 22, numpy, a checkout of ArduinoCore-avr):
    npm i
    ./build.sh <ArduinoCore-avr> sketches/dds_t1_d9.cpp build/sine_d9            # sine is the default table
    # other shapes: python3 gen_lut.py triangle --into sketches/dds_t1_d9.cpp --out build/tri.cpp
    node run_sim.mjs build/sine_d9.hex trace.json 120 d9
    python3 -I verify.py trace.json --shape sine --f0 1000
Expected: SIMVERIFY_SPEC.md §6.

Platform: `security/safe_compile.py` uses POSIX process controls (`resource`, `setsid`, `killpg`). It runs on Linux (the build service) and macOS. On Windows, use WSL2.
Use the folder layout as shipped (`security/attacks`, `security/legit`, `security/dos`); the tests expect it.
