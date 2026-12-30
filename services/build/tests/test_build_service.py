"""Build service (SECURITY.md §5: signature, build env; TESTING_EVAL.md §6). Compiles need avr-gcc 7.3.0."""
import base64
import importlib
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
KEY = b"k" * 32


@pytest.fixture
def client(monkeypatch):
    for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "DEMO_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BUILD_SIG_KEY", base64.b64encode(KEY).decode())
    monkeypatch.syspath_prepend(str(HERE))
    for m in [m for m in sys.modules if m == "app" or m == "toolchain" or m == "cm" or m.startswith("cm.")]:
        del sys.modules[m]
    mod = importlib.import_module("app")
    from fastapi.testclient import TestClient
    yield TestClient(mod.app), mod
    for m in [m for m in sys.modules if m == "app" or m == "toolchain" or m == "cm" or m.startswith("cm.")]:
        del sys.modules[m]


def test_vendored_security_is_byte_identical():
    for f in ("policy.py", "safe_compile.py", "sign.py"):
        assert (HERE / "cm/security" / f).read_bytes() == (ROOT / "services/api/cm/security" / f).read_bytes(), f


@pytest.mark.parametrize("var", ["GEMINI_API_KEY", "GROQ_API_KEY", "DEMO_KEY"])
def test_refuses_to_start_with_a_forbidden_secret(client, var):
    _, mod = client
    with pytest.raises(RuntimeError, match="refusing to start"):
        mod.assert_clean_environment({"BUILD_SIG_KEY": "x", var: "y"})
    with pytest.raises(RuntimeError, match="BUILD_SIG_KEY"):
        mod.assert_clean_environment({})


def _signed(mod, sketch, key=KEY, **kw):
    from cm.security import sign
    return {"sketch": sketch, "signature": sign.sign(sketch, {"p": 1}, key=key, **kw)}


SKETCH = (ROOT / "firmware/golden/square_mode14_d9.cpp").read_text()


def test_unsigned_wrong_key_expired_modified_are_401(client):
    c, mod = client
    from datetime import datetime, timedelta, timezone
    assert c.post("/build", json={"sketch": SKETCH}).status_code == 401
    assert c.post("/build", json=_signed(mod, SKETCH, key=b"x" * 32)).status_code == 401
    old = datetime.now(timezone.utc) - timedelta(minutes=30)
    assert c.post("/build", json=_signed(mod, SKETCH, now=old)).status_code == 401
    req = _signed(mod, SKETCH)
    req["sketch"] += "\n// changed after signing"
    r = c.post("/build", json=req)
    assert r.status_code == 401 and r.json()["stage"] == "signature"


def test_signed_attack_still_stops_at_policy(client):
    """Even a correctly signed sketch is checked by the policy at the engine (defence in depth)."""
    c, mod = client
    attack = (ROOT / "services/api/tests/security/attacks/a1_incbin.cpp").read_text()
    r = c.post("/build", json=_signed(mod, attack))
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["stage"] == "policy" and r.json()["violations"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_no_other_endpoints(client):
    c, _ = client
    assert {r.path for r in c.app.routes if hasattr(r, "methods")} == {"/health", "/build"}


@pytest.mark.needs_avr
def test_signed_golden_compiles(client, monkeypatch):
    c, mod = client
    tc = os.environ.get("CM_TOOLCHAIN") or str(Path.home() / "Library/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7")
    assert Path(tc, "bin/avr-g++").exists(), "needs avr-gcc 7.3.0"
    monkeypatch.setenv("CM_TOOLCHAIN", tc)
    import toolchain
    toolchain.ensure_toolchain.cache_clear()
    monkeypatch.setattr(toolchain, "BUNDLE", ROOT / "toolchain")      # local core.a + include (deploy stages a copy)
    r = c.post("/build", json=_signed(mod, SKETCH))
    assert r.status_code == 200 and r.json()["ok"], r.json()
