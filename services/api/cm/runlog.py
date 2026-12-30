"""JSON-line run logs (EVAL.md's numbers come from these and the eval scripts). Metadata only: never keys, prompts,
file contents or model output. One line per step:

    {"ts", "event": "plan"|"job"|"confirm"|"suggest"|"verdict", "run": short id, ...step fields...}

Lines go to stdout (Modal / uvicorn logs) and, when CM_RUNLOG_DIR is set, are appended to <dir>/<UTC date>.jsonl.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
ON_WRITE = None   # called after each line is appended (Modal: commit the results volume)
SAFE_KEYS = {"event", "run", "kind", "state", "codes", "calls_live", "calls_cached", "models", "fallbacks", "ms",
             "status", "error", "kept", "refdes", "pin", "verdict", "failure_class", "mode", "board", "stages",
             "elapsed_ms", "strategy", "human_confirmations", "parsed_by", "generator"}


def model_summary(run) -> dict:
    """From an llm.RunAccount: live vs cached calls, the model that answered each step, and fallback events."""
    live = sum(1 for e in run.log if e.get("status") == 200)
    cached = sum(1 for e in run.log if e.get("cached"))
    fallbacks = sum(1 for e in run.log if e.get("status") in (429, 500, 502, 503, 504, 599, "rejected") or e.get("invalid"))
    return {"calls_live": live, "calls_cached": cached, "models": dict(run.answered_by), "fallbacks": fallbacks}


def emit(event: str, **fields) -> None:
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event}
    rec.update({k: v for k, v in fields.items() if k in SAFE_KEYS})
    line = json.dumps(rec, separators=(",", ":"), default=str)
    print(f"cm.run {line}", flush=True)
    d = os.environ.get("CM_RUNLOG_DIR")
    if d:
        p = Path(d) / f"{rec['ts'][:10]}.jsonl"
        with _lock:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a") as f:
                f.write(line + "\n")
        if ON_WRITE is not None:
            ON_WRITE()


def timer() -> float:
    return time.monotonic()


def since(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)
