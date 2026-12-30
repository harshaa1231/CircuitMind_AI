"""Golden/oracle tests (TESTING_EVAL.md §3).

Every golden's oracle metrics must match SIMVERIFY_SPEC.md §6 (firmware/golden/goldens.json), and
each negative golden must fail with the listed class. The traces are produced by `make golden-traces
oracle` on a machine with avr-gcc 7.3.0; if they're missing, these tests FAIL (they are not skipped),
because the S1 done-when depends on them.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cm.sim import gates

ROOT = Path(__file__).resolve().parents[3]
GOLD = ROOT / "firmware" / "golden"
OUT = ROOT / "tests" / "golden"
SPEC = {k: v for k, v in json.loads((GOLD / "goldens.json").read_text()).items() if not k.startswith("_")}


def _load(name):
    o, t = OUT / f"{name}.oracle.json", OUT / f"{name}.trace.json"
    assert o.exists() and t.exists(), f"missing {o.name}/{t.name}: run `make golden-traces oracle` (needs avr-gcc 7.3.0)"
    return json.loads(o.read_text()), json.loads(t.read_text())


def classify(name):
    g = SPEC[name]
    m, tr = _load(name)
    if g["domain"] == "digital":
        n_rising = sum(1 for _, s in tr["edges"] if s == 1)
        rows, fails = gates.digital(m, f0=g["f0"], duty=g["duty"], top=g["top"], n_rising=n_rising,
                                    prescaler=g.get("prescaler", 1))
    else:
        rows, fails = gates.analog(m, shape=g["shape"], f0=g["f0"], n_edges=len(tr["edges"]), n_writes=len(tr["writes"]))
    return m, rows, fails


@pytest.mark.parametrize("name", list(SPEC))
def test_golden_metrics_match_table(name):
    m, _ = _load(name)
    for metric, (want, tol, kind) in SPEC[name]["expect"].items():
        got = m.get(metric)
        assert got is not None, f"{name}: oracle has no {metric}"
        err = abs(got - want) / abs(want) if kind == "rel" else abs(got - want)
        assert err <= tol + 1e-12, f"{name}.{metric}: measured {got}, table {want} ({kind} tol {tol})"


@pytest.mark.parametrize("name", list(SPEC))
def test_golden_verdict(name):
    _, rows, fails = classify(name)
    want = SPEC[name]["class"]
    if want is None:
        assert fails == [], f"{name} should pass, failed {fails}: {[r for r in rows if not r['pass']]}"
    else:
        assert fails and fails[0] == want, f"{name} should fail first with {want}, got {fails}"


def test_goldens_are_rendered_templates():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/make_goldens.py"), "--check"], capture_output=True,
                       text=True, env={"PYTHONPATH": str(ROOT / "services/api")})
    assert r.returncode == 0, r.stdout + r.stderr


def test_lut_matches_reference_generator():
    from cm.codegen.lut import table_text
    for shape in ("sine", "square", "triangle", "sawtooth"):
        ref = subprocess.run(["python3", "-I", str(ROOT / "reference/gen_lut.py"), shape], capture_output=True,
                             text=True, check=True).stdout
        assert table_text(shape) == ref
