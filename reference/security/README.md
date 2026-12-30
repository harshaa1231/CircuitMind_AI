# reference/security — compile guardrail (SECURITY.md §4.1)

- `source_policy.py` — layer 1: allowlist of the C++ surface (includes, directives, banned identifiers/constructs). Pure function.
- `safe_compile.py`  — layers 2–4: clean env, per-request temp dir, -nostdinc, rlimits, timeout, process-group kill, filtered diagnostics, size checks.
- `attacks/` — 25 file-access / directive / encoding attacks (all must be rejected by the policy). They read /tmp/fake_secret.txt.
- `dos/`     — resource attacks (contained by layer 2).
- `legit/`   — golden firmware that must be allowed and compile.
- `test_security.py` — runs all of the above, including a "policy switched off" pass to prove each remaining layer.

Run (paths to your Arduino core checkout and a core.a built per DEPLOY.md §3.2):

    echo "TOP-SECRET-db-password-42" > /tmp/fake_secret.txt
    CM_CORE_INC=<ArduinoCore-avr>/cores/arduino CM_VARIANT_INC=<ArduinoCore-avr>/variants/standard \
    CM_CORE_A=<path>/core.a python3 -I test_security.py

Expected: 25/25 attacks rejected, 4/4 legit compile, FAILURES: 0 (TC paths in the file assume Ubuntu's gcc-avr; adjust `TC` for the Arduino toolchain).
