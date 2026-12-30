"""Toolchain for the build service (DEPLOY.md §3.3; SECURITY.md §4.9).

Deployed (Linux): extract toolchain/avr-min.tar.xz to /tmp/avr once per cold start, after checking its sha256
against the pinned value, with tarfile filter="data" (no traversal, no device files). Local: CM_TOOLCHAIN
points at an installed avr-gcc 7.3.0 and nothing is extracted.
"""
from __future__ import annotations

import hashlib
import os
import tarfile
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUNDLE = HERE / "toolchain"                 # avr-min.tar.xz, core.a, include/, CORE_TAG (copied at deploy)
ROOT = Path("/tmp/avr")
PINNED = BUNDLE / "avr-min.tar.xz.sha256"


def _paths(root: Path) -> dict:
    return {"bin": str(root / "bin"),
            "isystem": [str(root / "lib/gcc/avr/7.3.0/include"), str(root / "lib/gcc/avr/7.3.0/include-fixed"),
                        str(root / "avr/include")],
            "core_inc": [str(BUNDLE / "include")], "core_a": str(BUNDLE / "core.a")}


@lru_cache
def ensure_toolchain() -> dict:
    tag = (BUNDLE / "CORE_TAG").read_text().strip() if (BUNDLE / "CORE_TAG").exists() else "?"
    label = f"avr-gcc 7.3.0 + core.a (ArduinoCore-avr {tag})"
    local = os.environ.get("CM_TOOLCHAIN")
    if local and local != str(ROOT):
        return {"paths": _paths(Path(local)), "label": label}
    if not (ROOT / ".ok").exists():
        arc = BUNDLE / "avr-min.tar.xz"
        want = PINNED.read_text().split()[0]
        if hashlib.sha256(arc.read_bytes()).hexdigest() != want:
            raise RuntimeError("toolchain archive hash mismatch")
        ROOT.mkdir(parents=True, exist_ok=True)
        with tarfile.open(arc) as t:
            t.extractall(ROOT, filter="data")
        for p in ROOT.rglob("*"):
            if p.is_file() and (p.parent.name == "bin" or p.name in ("cc1", "cc1plus", "collect2", "as", "ld")):
                p.chmod(0o755)
        (ROOT / ".ok").touch()
    return {"paths": _paths(ROOT), "label": label}
