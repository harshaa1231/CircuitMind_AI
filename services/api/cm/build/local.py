"""CLI-only compile (BACKEND_SPEC.md §7): the SAME policy + safe_compile the build service runs,
with the local toolchain. Returns a build.json artifact (CONTRACTS.md §8)."""
from __future__ import annotations

import time

from cm import config
from cm.contracts import Build, Diagnostic
from cm.security import safe_compile


def compile_source(sketch: str, run_id: str = "local") -> Build:
    t0 = time.monotonic()
    r = safe_compile.compile_sketch(sketch.encode("utf-8"), config.toolchain())
    ms = int((time.monotonic() - t0) * 1000)
    if not r["ok"]:
        return Build(run_id=run_id, ok=False, stage=r["stage"], toolchain=config.toolchain_label(),
                     violations=r.get("violations", []),
                     diagnostics=[Diagnostic(**d) for d in r.get("diagnostics", [])], ms=ms)
    return Build(run_id=run_id, ok=True, toolchain=config.toolchain_label(), flash_bytes=r["flash_bytes"],
                 ram_bytes=r["ram_bytes"], hex=r["hex"], hex_sha256=r["hex_sha256"], ms=ms)
