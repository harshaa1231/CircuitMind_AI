"""Golden pipeline (TESTING_EVAL.md §1, SIMVERIFY_SPEC.md §5).

    PYTHONPATH=services/api python scripts/golden.py traces   # compile (policy + safe_compile + core.a) → run_sim.mjs → tests/golden/<name>.trace.json
    PYTHONPATH=services/api python scripts/golden.py oracle   # reference/verify.py → tests/golden/<name>.oracle.json

Compiles through the SAME guard the build service uses (cm.build.local → cm.security.safe_compile).
"""
import json
import subprocess
import sys
from pathlib import Path

from cm.build.local import compile_source

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "firmware" / "golden"
OUT = ROOT / "tests" / "golden"
SPEC = {k: v for k, v in json.loads((GOLD / "goldens.json").read_text()).items() if not k.startswith("_")}


def traces():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, g in SPEC.items():
        b = compile_source((GOLD / f"{name}.cpp").read_text(), run_id=f"golden_{name}")
        if not b.ok:
            raise SystemExit(f"{name}: build failed at {b.stage}: {b.violations or [d.message for d in b.diagnostics]}")
        hexp = OUT / f"{name}.hex"
        hexp.write_text(b.hex)
        meta = {"flash_bytes": b.flash_bytes, "ram_bytes": b.ram_bytes, "hex_sha256": b.hex_sha256,
                "toolchain": b.toolchain, "compile_ms": b.ms}
        (OUT / f"{name}.build.json").write_text(json.dumps(meta, indent=1) + "\n")
        r = subprocess.run(["node", str(ROOT / "reference/run_sim.mjs"), str(hexp), str(OUT / f"{name}.trace.json"),
                            str(g["sim_ms"]), g["target"]], capture_output=True, text=True, check=True)
        print(f"{name:18s} flash {b.flash_bytes:5d} B  {r.stdout.strip()}")


def oracle():
    for name, g in SPEC.items():
        tr = OUT / f"{name}.trace.json"
        args = [sys.executable, "-I", str(ROOT / "reference/verify.py"), str(tr), "--domain", g["domain"],
                "--f0", str(g["f0"])]
        if g["domain"] == "digital":
            args += ["--duty", str(g["duty"])]
        else:
            args += ["--shape", g["shape"], "--top", str(g["top"]), "--r", "1000", "--c", "1e-7", "--vcc", "5"]
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode == 0:
            res = json.loads(r.stdout)
        else:
            err = (r.stdout + r.stderr).strip().splitlines()
            res = {"error": "TRACE_TOO_SHORT" if any("TRACE_TOO_SHORT" in e for e in err) else "ORACLE_FAILED",
                   "detail": err[-1][:300] if err else ""}
        (OUT / f"{name}.oracle.json").write_text(json.dumps(res, indent=1) + "\n")
        print(f"{name:18s} {json.dumps(res)}")


if __name__ == "__main__":
    {"traces": traces, "oracle": oracle}[sys.argv[1]]()
