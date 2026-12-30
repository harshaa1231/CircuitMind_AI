"""Background jobs for long model work (DEPLOY.md §0; SECURITY.md §4.3).

Modal caps every web request at 150 s, and a live schematic read on an overloaded day takes longer, so the slow
endpoints accept `?async=1`: they validate the request, start a job (cm/jobwork.py) and return `{"job_id"}` (202);
the browser polls `GET /jobs/{id}` and can stop it with `POST /jobs/{id}/cancel`.

Two backends, one interface:
  ThreadBackend  this process (local runs, tests). Stop sets a flag the model loop checks before each call.
  ModalBackend   production: each job is a SPAWNED Modal function (`run_job` in infra/modal/api.py), so a restart or
                 redeploy of the web container doesn't lose it; `FunctionCall.from_id(...).get(timeout=0)` polls it,
                 `.cancel()` stops it server-side. Progress and the id mapping live in a persistent modal.Dict.

Ids are 128-bit random tokens (the only way to read a job), results/progress are kept JOB_TTL_S, and errors keep
the API's `{"error": …}` shape and HTTP status.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from cm import jobwork

JOB_TTL_S = 1800
ID_RX = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
MAX_PROGRESS = 40


class ThreadBackend:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cm-job")
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    def start(self, kind: str, payload: dict) -> str:
        token = secrets.token_urlsafe(16)
        stop = threading.Event()
        with self.lock:
            now = time.time()
            for k in [k for k, v in self.jobs.items() if now - v["t"] > JOB_TTL_S]:
                del self.jobs[k]
            self.jobs[token] = {"status": "running", "t": now, "progress": [], "stop": stop}

        def progress(line: str) -> None:
            with self.lock:
                pr = self.jobs[token]["progress"]
                pr.append(line)
                del pr[:-MAX_PROGRESS]

        def run() -> None:
            out = jobwork.execute(kind, payload, progress=progress, cancelled=stop)
            with self.lock:
                if self.jobs[token]["status"] == "running":
                    self.jobs[token].update(out)
        self.pool.submit(run)
        return token

    def status(self, token: str) -> dict | None:
        with self.lock:
            j = self.jobs.get(token)
            if not j:
                return None
            out = {k: v for k, v in j.items() if k not in ("t", "stop")}
            out["elapsed_s"] = round(time.time() - j["t"], 1)
            return out

    def cancel(self, token: str) -> bool:
        with self.lock:
            j = self.jobs.get(token)
            if not j:
                return False
            j["stop"].set()
            if j["status"] == "running":
                j.update({"status": "error", "http": 409, "error": {"code": "CANCELLED", "message": "Stopped.", "stage": None}})
            return True


class ModalBackend:
    """`fn` is the spawnable Modal function run_job(kind, payload, token); `store` a modal.Dict.
    Separate keys per writer, so the API and the running job never overwrite each other's data:
      fc:<token>  call id + start time (API)   p:<token>  progress lines (job)   x:<token>  cancelled (API)"""

    def __init__(self, fn, store):
        self.fn, self.store = fn, store

    def start(self, kind: str, payload: dict) -> str:
        token = secrets.token_urlsafe(16)
        call = self.fn.spawn(kind, payload, token)
        self.store[f"fc:{token}"] = {"fc": call.object_id, "t": time.time()}
        return token

    def status(self, token: str) -> dict | None:
        import modal
        rec = self.store.get(f"fc:{token}")
        if not rec:
            return None
        base = {"progress": (self.store.get(f"p:{token}") or [])[-MAX_PROGRESS:], "elapsed_s": round(time.time() - rec["t"], 1)}
        if self.store.get(f"x:{token}"):
            return {**base, "status": "error", "http": 409, "error": {"code": "CANCELLED", "message": "Stopped.", "stage": None}}
        try:
            out = modal.FunctionCall.from_id(rec["fc"]).get(timeout=0)
        except TimeoutError:
            return {**base, "status": "running"}
        except Exception as e:                                  # noqa: BLE001 — expired, crashed, cancelled
            name = type(e).__name__
            msg = "The job's result expired; run again." if "Expired" in name else "The job stopped unexpectedly; run again."
            return {**base, "status": "error", "http": 500, "error": {"code": "JOB_FAILED", "message": msg, "stage": None}}
        return {**base, **out}

    def cancel(self, token: str) -> bool:
        import modal
        rec = self.store.get(f"fc:{token}")
        if not rec:
            return False
        modal.FunctionCall.from_id(rec["fc"]).cancel()
        self.store[f"x:{token}"] = True
        return True


def modal_progress(store, token: str):
    """Progress writer used INSIDE the spawned Modal function (its own key, p:<token>)."""
    lines: list[str] = []

    def write(line: str) -> None:
        lines.append(line)
        store[f"p:{token}"] = lines[-MAX_PROGRESS:]
    return write


BACKEND: ThreadBackend | ModalBackend = ThreadBackend()


def start(kind: str, payload: dict) -> str:
    return BACKEND.start(kind, payload)


def get(token: str) -> dict | None:
    return BACKEND.status(token) if ID_RX.match(token) else None


def cancel(token: str) -> bool:
    return BACKEND.cancel(token) if ID_RX.match(token) else False
