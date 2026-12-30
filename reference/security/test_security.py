"""Adversarial tests for the compile guardrail. Run: python3 -I test_security.py"""
import glob, os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from source_policy import check
from safe_compile import compile_sketch

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.environ.get("CM_TOOLCHAIN"):   # Arduino-distributed avr-gcc 7.3.0 (README Tooling); core from toolchain/build_core.sh
    _T = os.environ["CM_TOOLCHAIN"]
    TC = {"bin": f"{_T}/bin", "isystem": [f"{_T}/lib/gcc/avr/7.3.0/include", f"{_T}/lib/gcc/avr/7.3.0/include-fixed", f"{_T}/avr/include"],
          "core_inc": [os.environ.get("CM_CORE_INC", f"{_REPO}/toolchain/include")] + ([os.environ["CM_VARIANT_INC"]] if os.environ.get("CM_VARIANT_INC") else []),
          "core_a": os.environ.get("CM_CORE_A", f"{_REPO}/toolchain/core.a")}
else:                                # Ubuntu gcc-avr layout, as in the spike
    TC = {"bin": "/usr/bin", "isystem": ["/usr/lib/gcc/avr/7.3.0/include", "/usr/lib/gcc/avr/7.3.0/include-fixed", "/usr/lib/avr/include"],
          "core_inc": [os.environ["CM_CORE_INC"], os.environ["CM_VARIANT_INC"]], "core_a": os.environ["CM_CORE_A"]}
open("/tmp/fake_secret.txt", "w").write("TOP-SECRET-db-password-42\n")   # the attack files read this path
HERE = os.path.dirname(os.path.abspath(__file__))
fail = 0
print("== Layer 1: every attack must be rejected by the source policy")
for f in sorted(glob.glob(f"{HERE}/attacks/*.cpp")):  # file-access / directive / encoding attacks
    v = check(open(f, "rb").read())
    ok = bool(v); fail += not ok
    print(f"  {'PASS' if ok else 'FAIL'} {os.path.basename(f):28s} -> {v[0] if v else 'ALLOWED (BAD)'}")
print("== Legit firmware must be allowed and compile")
for f in sorted(glob.glob(f"{HERE}/legit/*.cpp")):
    src = open(f, "rb").read(); v = check(src)
    r = compile_sketch(src, TC) if not v else {"ok": False, "violations": v}
    ok = r["ok"]; fail += not ok
    print(f"  {'PASS' if ok else 'FAIL'} {os.path.basename(f):28s} -> {'flash %d B' % r['flash_bytes'] if ok else r}")
print("== Layer 2 (policy bypassed on purpose): the sandbox must still contain the damage")
import safe_compile
safe_compile.check = lambda s: []            # simulate a policy bug
for name, must in [("attacks/a2_include_secret", "no secret in response"),
                   ("attacks/a1_incbin", "file IS read into the HEX: proves layer 1 is required, sandbox alone is not enough"),
                   ("attacks/a10_devzero", "killed by limits, bounded time, no crash"),
                   ("dos/a12_template_bomb", "bounded by -ftemplate-depth, no crash")]:
    import time; t = time.time()
    r = compile_sketch(open(f"{HERE}/{name}.cpp", "rb").read(), TC)
    dt = time.time() - t
    data = b"".join(bytes.fromhex(l[9:-2]) for l in r.get("hex", "").split() if l[7:9] == "00")  # decode HEX records
    leaked = "TOP-SECRET" in json.dumps(r) or b"TOP-SECRET" in data
    print(f"  {name:26s} ok={r['ok']} stage={r.get('stage')} leaked_in_response={leaked} time={dt:.1f}s  [{must}]")
    if name.endswith("a2_include_secret") and leaked: fail += 1
    if name.endswith(("a10_devzero", "a12_template_bomb")) and (dt > 30 or r["ok"]): fail += 1
print("FAILURES:", fail); sys.exit(1 if fail else 0)
