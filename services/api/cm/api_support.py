"""API controls (BACKEND_SPEC.md §10; SECURITY.md §4.3 is binding).

auth           model-calling work: the demo key (X-Demo-Key, hmac.compare_digest; never in URLs) OR, when
               PUBLIC_LIVE_PER_DAY > 0, a public daily budget (total + per hashed IP) so visitors need no key and
               strangers can't drain the free model quota (SECURITY.md §4.3, LLM10)
uploads        ≤ 4 MB read from the stream (413), magic bytes (400), datasheet subsets: ≤ 12 pages, no JavaScript,
               no embedded files, no encryption, opened by pymupdf from memory only
re-validation  client artifacts are never trusted: the validator, identity and plan maths are recomputed (409)
rate limit     best-effort in-memory token bucket per IP (per instance; documented residual risk)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
import re
import time
from collections import defaultdict

from fastapi import HTTPException, Request, UploadFile

from cm.contracts import DeviceFacts, Netlist, Plan, Validation
from cm.planner.plan import plan_for_drive
from cm.uploads import MAX_UPLOAD, mime_of

NET_RX = re.compile(r"^[A-Za-z0-9_+\-/$]{1,32}$")
BOARDS = ("demo_a", "demo_b", "demo_c_mismatch", "demo_d_no_oc", "demo_e_no_mcu", "real_uno_r3")
KEY_MESSAGE = "Live model calls need the demo key; cached demo boards work for everyone."


class APIError(HTTPException):
    def __init__(self, status: int, code: str, message: str, stage: str | None = None):
        super().__init__(status_code=status, detail={"error": {"code": code, "message": message, "stage": stage}})


def has_key(request: Request) -> bool:
    want = os.environ.get("DEMO_KEY", "")
    got = request.headers.get("x-demo-key", "")
    return bool(want) and hmac.compare_digest(want.encode(), got.encode())


def require_key(request: Request) -> None:
    if not has_key(request):
        raise APIError(401, "DEMO_KEY_REQUIRED", KEY_MESSAGE, "auth")


class LiveBudget:
    """Public live-call budget per UTC day: `per_day` in total and `per_ip` per visitor (IP stored only as a salted
    hash). Persisted under CM_RESULT_STORE/usage when a store exists (one Modal container), else in memory."""

    def __init__(self):
        self.lock = threading.Lock()
        self.mem: dict = {}

    @staticmethod
    def limits() -> tuple[int, int]:
        return int(os.environ.get("PUBLIC_LIVE_PER_DAY", "0") or 0), int(os.environ.get("PUBLIC_LIVE_PER_IP", "0") or 0)

    def _path(self, day: str) -> Path | None:
        store = os.environ.get("CM_RESULT_STORE")
        return Path(store) / "usage" / f"{day}.json" if store else None

    def take(self, ip: str) -> bool:
        per_day, per_ip = self.limits()
        if per_day <= 0:
            return False
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        who = hashlib.sha256(f"{day}:{ip}".encode()).hexdigest()[:16]
        with self.lock:
            p = self._path(day)
            u = json.loads(p.read_text()) if p and p.exists() else self.mem.get(day, {"total": 0, "ip": {}})
            if u["total"] >= per_day or (per_ip > 0 and u["ip"].get(who, 0) >= per_ip):
                return False
            u["total"] += 1
            u["ip"][who] = u["ip"].get(who, 0) + 1
            if p:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(u))
                from cm import cache
                if cache.ON_PUT is not None:
                    cache.ON_PUT()
            else:
                self.mem = {day: u}
            return True


BUDGET = LiveBudget()
PUBLIC_SPENT = ("Today's free live runs are used up (they reset at 00:00 UTC, 05:30 IST). The demo boards still "
                "run from the cache; try a live run again tomorrow.")


def live_ok(request: Request) -> bool:
    """May this request call a model? The demo key always may; otherwise one unit of the public daily budget."""
    if has_key(request):
        return True
    from cm import llm
    if llm.USER_GEMINI_KEY.get():              # the visitor's own Gemini key: their quota, not the public budget
        return True
    return BUDGET.take(request.client.host if request.client else "?")


def require_live(request: Request) -> None:
    if live_ok(request):
        return
    if LiveBudget.limits()[0] <= 0:
        raise APIError(401, "DEMO_KEY_REQUIRED", KEY_MESSAGE, "auth")
    raise APIError(429, "PUBLIC_LIVE_SPENT", PUBLIC_SPENT, "quota")


async def read_upload(f: UploadFile, *, allowed: tuple[str, ...], limit: int | None = None) -> tuple[bytes, str]:
    cap = limit or MAX_UPLOAD
    data = await f.read(cap + 1)
    if len(data) > cap:
        raise APIError(413, "UPLOAD_TOO_LARGE", f"Uploads are limited to {cap // (1024 * 1024)} MB.", "upload")
    mime = mime_of(data)
    if mime not in allowed:
        raise APIError(400, "BAD_FILE_TYPE", f"Expected {' or '.join(allowed)} (checked by file content, not name).", "upload")
    return data, mime


def check_subset_pdf(data: bytes, max_pages: int = 12) -> int:
    """Reject active or hidden content before anything else reads the document (SECURITY.md §6 item 7). Runs in a
    limited child process (cm/pdfsafe.py): a PDF bomb fails fast with PDF_TOO_COMPLEX."""
    from cm import pdfsafe
    return pdfsafe.check(data, max_pages)


# a whole datasheet the browser couldn't cut (a permissions-locked PDF): the server cuts the subset instead. Datasheet
# path only (README rule 1 covers the schematic). The subset then passes check_subset_pdf like any other.
MAX_DATASHEET = int(float(os.environ.get("CM_MAX_DATASHEET_MB", "60")) * 1024 * 1024)


def subset_locked_pdf(data: bytes, pages: list[int]) -> bytes:
    """Copy `pages` (1-based) of a whole datasheet into a new, unencrypted PDF, in the limited child process. A PDF that
    needs a password to open is refused; a permissions-only lock opens with the empty password."""
    from cm import pdfsafe
    return pdfsafe.subset(data, pages)


def check_net(name: str) -> str:
    if not NET_RX.match(name or ""):
        raise APIError(400, "BAD_NET_NAME", "Net names are 1-32 characters of A-Z, a-z, 0-9, _ + - / $.", "validation")
    return name


def revalidate_netlist(nl: Netlist, facts: DeviceFacts, package: str | None) -> Netlist:
    """Recompute identity and the validator server-side; the client's `validation` is ignored."""
    from cm.schematic import identity, validate
    errs = []
    comps = [{"refdes": c.refdes, "part": c.part.value, "package": c.package.value, "ic_class": c.ic_class} for c in nl.components]
    fam = (identity.device_info((facts.device.mpn.value or "").upper()) or {}).get("family")
    covered = [k for k, v in identity._table()["devices"].items() if fam and v.get("family") == fam]
    ident = identity.select_target(comps, facts.device.mpn.value, covered)
    if ident.status != "ok":
        from cm.contracts import Issue
        errs.append(Issue(code=ident.status, message=ident.message))
    elif nl.target is None or ident.target["refdes"] != nl.target.refdes:
        raise APIError(409, "TARGET_MISMATCH", "The netlist's target does not match the identity check.", "validation")
    pkg_pins = {p.number: p.name for p in facts.packages[package].pins} if package in facts.packages else None
    e2, w2 = validate.validate(nl, pkg_pins) if ident.status == "ok" else ([], [])
    keep_w = [w for w in nl.validation.warnings if w.code in ("PACKAGE_UNKNOWN", "B1_INVALID_PAIR")]
    return nl.model_copy(update={"validation": Validation(errors=errs + e2, warnings=keep_w + w2)})


def revalidate_plan(plan: Plan) -> None:
    """Recompute the plan's maths from its own inputs; any mismatch (e.g. a tampered tuning word) → 409."""
    if plan.status != "ok":
        raise APIError(409, "PLAN_NOT_OK", "Only an ok plan can be generated.", "validation")
    if plan.strategy == "r2r_dds":
        from cm.planner.dac_plan import revalidate as r2r_revalidate
        why = r2r_revalidate(plan)
        if why:
            raise APIError(409, "PLAN_TAMPERED", f"The plan's numbers don't match what the planner computes ({why}).", "validation")
        return
    if plan.strategy == "i2c_peripheral":
        from cm.peripheral.plan import revalidate
        why = revalidate(plan)
        if why:
            raise APIError(409, "PLAN_TAMPERED", f"The plan's numbers don't match what the planner computes ({why}).", "validation")
        return
    domain = "analog" if plan.strategy == "dds_pwm_rc" else "digital"
    rc = plan.rc
    again = plan_for_drive(plan.run_id, plan.waveform, domain, plan.output, rc)
    keys = ("strategy", "timer", "dds", "hwpwm", "carrier_hz")
    if again.status != "ok" or any(getattr(again, k) != getattr(plan, k) for k in keys):
        raise APIError(409, "PLAN_TAMPERED", "The plan's numbers don't match what the planner computes for it.", "validation")


class RateLimiter:
    """Token bucket per client IP, in memory (per serverless instance: best effort, SECURITY.md §6 item 2)."""

    def __init__(self, rate_per_min: float = 30, burst: int = 20):
        self.rate, self.burst = rate_per_min / 60.0, burst
        self.state: dict[str, tuple[float, float]] = defaultdict(lambda: (burst, time.monotonic()))

    def allow(self, ip: str) -> bool:
        tokens, t = self.state[ip]
        now = time.monotonic()
        tokens = min(self.burst, tokens + (now - t) * self.rate)
        if tokens < 1:
            self.state[ip] = (tokens, now)
            return False
        self.state[ip] = (tokens - 1, now)
        return True
