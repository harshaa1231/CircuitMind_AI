"""Content-addressed model-response cache (BACKEND_SPEC.md §1, SECURITY.md §4.2 LLM04).

key = sha256(task, prompt_version, model, schema JSON, every part's bytes). Only the validated
response object is stored, never the prompt or the input file. Two layers are read in order:
the committed demo cache (read-only, public demo inputs only) and the local CLI cache.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Callable

from cm import config

DEMO_DIR = config.DATA / "demo_cache" / "llm"
LOCAL_DIR = config.ROOT / ".cache" / "llm"
WRITE_DIR: Path | None = LOCAL_DIR          # `cm demo-cache` points this at DEMO_DIR while it runs
ON_PUT: Callable[[], None] | None = None    # called after each write (Modal: commit the results volume)


def key(task: str, prompt_version: str, model: str, schema: dict, parts: list) -> str:
    h = hashlib.sha256()
    for chunk in (task, prompt_version, model, json.dumps(schema, sort_keys=True)):
        h.update(chunk.encode())
        h.update(b"\x00")
    for p in parts:
        data = p[0] if isinstance(p, tuple) else p.encode()
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()


class Cache:
    def __init__(self, read_dirs: list[Path] | None = None, write_dir: Path | None | str = "default"):
        self.read_dirs = read_dirs if read_dirs is not None else [DEMO_DIR, LOCAL_DIR]
        self.write_dir = WRITE_DIR if write_dir == "default" else write_dir

    def get(self, k: str) -> dict | None:
        for d in self.read_dirs:
            p = d / f"{k}.json"
            if p.exists():
                return json.loads(p.read_text())
        return None

    def put(self, k: str, entry: dict) -> None:
        if self.write_dir is None:
            return
        self.write_dir.mkdir(parents=True, exist_ok=True)
        (self.write_dir / f"{k}.json").write_text(json.dumps(entry, indent=1, sort_keys=True))
        if ON_PUT is not None:
            ON_PUT()


def purge(k: str, dirs: list[Path] | None = None) -> list[Path]:
    """Delete one saved answer by key from the writable caches (never the committed demo cache). → paths removed."""
    if not (len(k) == 64 and all(c in "0123456789abcdef" for c in k)):
        raise ValueError("a cache key is 64 lower-case hex characters")
    gone = []
    for d in dirs if dirs is not None else [x for x in {LOCAL_DIR, WRITE_DIR} if x is not None and x != DEMO_DIR]:
        f = d / f"{k}.json"
        if f.exists():
            f.unlink()
            gone.append(f)
    return gone
