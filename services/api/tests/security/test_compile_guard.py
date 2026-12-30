"""Compile guard tests against the package code (SECURITY.md §5, TESTING_EVAL.md §6).

Layer 1 (policy) runs everywhere. Tests that need the compiler are marked `needs_avr` and FAIL with a
clear message if avr-gcc 7.3.0 / core.a are missing (they are never silently skipped in `make test`).
"""
import glob
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from cm import config
from cm.security import safe_compile, sign
from cm.security.policy import check

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[4]
ATTACKS = sorted(glob.glob(str(HERE / "attacks" / "*.cpp")))
LEGIT = sorted(glob.glob(str(HERE / "legit" / "*.cpp")))
GOLDENS = sorted(glob.glob(str(ROOT / "firmware" / "golden" / "*.cpp")))
SECRET = "TOP-SECRET-db-password-42"


def _toolchain():
    tc = config.toolchain()
    missing = [p for p in [tc["bin"] + "/avr-g++", tc["core_a"]] if not os.path.exists(p)]
    assert not missing, f"compiler tests need avr-gcc 7.3.0 and toolchain/core.a (missing: {missing})"
    return tc


@pytest.fixture(scope="module")
def secret_file():
    p = Path("/tmp/fake_secret.txt")
    p.write_text(SECRET + "\n")
    yield p


def test_corpus_size():
    assert len(ATTACKS) == 25 and len(LEGIT) == 4


@pytest.mark.parametrize("path", ATTACKS, ids=[os.path.basename(a) for a in ATTACKS])
def test_layer1_rejects_every_attack(path):
    assert check(open(path, "rb").read()), f"{os.path.basename(path)} was ALLOWED by the policy"


@pytest.mark.parametrize("path", LEGIT + GOLDENS, ids=[os.path.basename(p) for p in LEGIT + GOLDENS])
def test_legit_and_goldens_pass_policy(path):
    assert check(open(path, "rb").read()) == []


@pytest.mark.needs_avr
@pytest.mark.parametrize("path", LEGIT + GOLDENS, ids=[os.path.basename(p) for p in LEGIT + GOLDENS])
def test_legit_and_goldens_compile(path):
    r = safe_compile.compile_sketch(open(path, "rb").read(), _toolchain())
    assert r["ok"], r
    assert 0 < r["flash_bytes"] <= safe_compile.FLASH_MAX


@pytest.mark.needs_avr
def test_hex_is_stable_across_runs():
    src = open(ROOT / "firmware/golden/sine_d9.cpp", "rb").read()
    a, b = (safe_compile.compile_sketch(src, _toolchain()) for _ in range(2))
    assert a["hex_sha256"] == b["hex_sha256"]


@pytest.mark.needs_avr
def test_syntax_error_reports_sketch_line():
    src = b"#include <Arduino.h>\nvoid setup() {\n  int x = 1\n}\nvoid loop() {}\n"
    r = safe_compile.compile_sketch(src, _toolchain())
    assert not r["ok"] and r["stage"] == "compile"
    assert any(d["line"] in (3, 4) for d in r["diagnostics"]), r


@pytest.mark.needs_avr
def test_layer2_contains_damage_with_policy_off(monkeypatch, secret_file):
    """The policy is switched off on purpose to prove the remaining layers (SECURITY.md §4.1)."""
    tc = _toolchain()
    monkeypatch.setattr(safe_compile, "check", lambda s: [])

    def run(rel):
        t = time.time()
        r = safe_compile.compile_sketch(open(HERE / rel, "rb").read(), tc)
        data = b"".join(bytes.fromhex(l[9:-2]) for l in r.get("hex", "").split() if l[7:9] == "00")
        return r, time.time() - t, SECRET in json.dumps(r) or SECRET.encode() in data

    r, _, leaked = run("attacks/a2_include_secret.cpp")
    assert not leaked, "the #include diagnostic leak must be filtered out"
    r, _, leaked = run("attacks/a1_incbin.cpp")
    assert leaked, ".incbin still leaks via the HEX with the policy off: this documents why layer 1 is mandatory"
    for rel in ("attacks/a10_devzero.cpp", "dos/a12_template_bomb.cpp"):
        r, dt, _ = run(rel)
        assert not r["ok"] and dt < 30, f"{rel}: ok={r['ok']} in {dt:.1f}s"


# ---- signature (BACKEND_SPEC §7b, SECURITY §5) ----
KEY = b"k" * 32


def test_signature_round_trip():
    s = sign.sign("void setup(){}", {"a": 1}, key=KEY)
    sign.verify("void setup(){}", s, key=KEY)


@pytest.mark.parametrize("case", ["unsigned", "wrong_key", "expired", "modified", "tampered_mac"])
def test_signature_rejections(case):
    sketch = "void setup(){}"
    s = sign.sign(sketch, {"a": 1}, key=KEY)
    kw = {"key": KEY}
    if case == "unsigned":
        s = None
    elif case == "wrong_key":
        kw["key"] = b"x" * 32
    elif case == "expired":
        kw["now"] = datetime.now(timezone.utc) + timedelta(minutes=16)
    elif case == "modified":
        sketch += " "
    else:
        s = {**s, "mac": "0" * 64}
    with pytest.raises(sign.SignatureError):
        sign.verify(sketch, s, **kw)


def test_plan_hash_is_key_order_independent():
    assert sign.plan_hash({"a": 1, "b": 2}) == sign.plan_hash({"b": 2, "a": 1})


BROKEN = [
    "void setup() { pinMode(9); }\nvoid loop() {}\n",                                   # wrong arity: notes point into core headers
    "void setup() { undefined_thing(); }\nvoid loop() {}\n",
    "#include <avr/io.h>\nvoid setup() { TCCR1A = ; }\nvoid loop() {}\n",
    "void setup() { int *p = 3.5; }\nvoid loop() {}\n",
    "struct S { S(int); };\nS s;\nvoid setup() {}\nvoid loop() {}\n",                  # candidate notes with paths
    "void setup() { static_assert(false, \"x\"); }\nvoid loop() {}\n",
]


def test_compiler_messages_never_carry_a_server_path():
    """SECURITY.md §4.1: only the sketch's own diagnostic lines go back, and their text is scrubbed of absolute paths
    (toolchain dir, temp build dir, home). Checked on real avr-gcc output."""
    tc = _toolchain()
    roots = {str(Path(tc["bin"]).parent), str(Path.home()), "/tmp", "/private", "/opt", "/usr", "/var"}
    seen = 0
    for src in BROKEN:
        r = safe_compile.compile_sketch(src.encode(), tc)
        assert not r["ok"] and r["stage"] == "compile", r
        blob = json.dumps(r)
        assert not any(root in blob for root in roots), blob
        seen += len(r["diagnostics"])
    assert seen >= len(BROKEN)                         # every case still tells the person which line is wrong


def test_scrub_removes_paths_but_keeps_the_message():
    s = safe_compile.scrub
    assert s("unable to open /etc/passwd: No such file") == "unable to open <path>: No such file"
    assert s("conflict with '/Users/x/.arduino15/packages/arduino/Arduino.h'") == "conflict with '<path>'"
    assert s("in /tmp/cm-build-1a2b/sketch.cpp") == "in <path>"
    assert s("expected ';' before '}' token") == "expected ';' before '}' token"
    assert s("operand 1/2 and a = b/c;") == "operand 1/2 and a = b/c;"
    assert len(s("x" * 1000)) == 300
