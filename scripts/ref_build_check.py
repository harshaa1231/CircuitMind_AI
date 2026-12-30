"""`make ref-build-check` (TESTING_EVAL.md §3): compile every golden with pinned arduino-cli too, simulate both HEX
files, and require the same verification metrics (not byte-identical HEX: the flags differ slightly, e.g. LTO)."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = {k: v for k, v in json.loads((ROOT / "firmware/golden/goldens.json").read_text()).items() if not k.startswith("_")}
fails = 0
for name, g in SPEC.items():
    with tempfile.TemporaryDirectory() as d:
        sk = Path(d) / name
        sk.mkdir()
        shutil.copy(ROOT / f"firmware/golden/{name}.cpp", sk / f"{name}.ino.cpp")
        (sk / f"{name}.ino").write_text("// sketch body is in the .cpp (compiled as .cpp, no auto-prototypes)\n")
        subprocess.run(["arduino-cli", "compile", "--fqbn", "arduino:avr:uno", "--output-dir", str(Path(d) / "out"), str(sk)],
                       check=True, capture_output=True)
        hexp = next((Path(d) / "out").glob("*.ino.hex"))
        tr = Path(d) / "trace.json"
        subprocess.run(["node", str(ROOT / "reference/run_sim.mjs"), str(hexp), str(tr), str(g["sim_ms"]), g["target"]], check=True,
                       capture_output=True)
        args = ["--domain", "digital", "--f0", str(g["f0"]), "--duty", str(g["duty"])] if g["domain"] == "digital" else \
               ["--shape", g["shape"], "--f0", str(g["f0"])]
        r = subprocess.run([sys.executable, "-I", str(ROOT / "reference/verify.py"), str(tr), *args], capture_output=True, text=True)
        ref = json.loads(r.stdout) if r.returncode == 0 else {}
        prod = json.loads((ROOT / f"tests/golden/{name}.oracle.json").read_text())
        keys = [k for k in ("frequency_hz", "ncc", "thd_pct_h2_h10", "duty_pct", "carrier_hz") if k in prod and k in ref]
        bad = [k for k in keys if abs(ref[k] - prod[k]) > 1e-3 * max(1, abs(prod[k]))]
        fails += bool(bad) or not keys
        print(f"{name:18s} {'PASS' if keys and not bad else 'FAIL'} " + " ".join(f"{k}={ref.get(k)}/{prod.get(k)}" for k in keys))
sys.exit(1 if fails else 0)
