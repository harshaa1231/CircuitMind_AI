"""circuitmind-build: signature check + source policy + sandboxed compile, and NOTHING else (SECURITY.md §4.1;
BACKEND_SPEC.md §7; CONTRACTS.md §12 build service).

Order per request: verify HMAC signature (401) → expiry → sketch hash → source policy (200, stage policy) →
sandboxed avr-gcc + core.a → filtered output. Its environment holds ONLY BUILD_SIG_KEY (+ CM_TOOLCHAIN,
WEB_ORIGIN): it refuses to start if GEMINI_API_KEY, GROQ_API_KEY or DEMO_KEY is present. No uploads, no other
endpoints, no outbound requests. cm/security here is a byte-identical copy of services/api/cm/security (tested).
"""
from __future__ import annotations

import logging
import os
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from cm.security import safe_compile, sign
import toolchain

FORBIDDEN_ENV = ("GEMINI_API_KEY", "GROQ_API_KEY", "DEMO_KEY")


def assert_clean_environment(env=os.environ) -> None:
    bad = [k for k in FORBIDDEN_ENV if k in env]
    if bad:
        raise RuntimeError(f"refusing to start: the build service must not hold {', '.join(bad)} (SECURITY.md §4.1)")
    if not env.get("BUILD_SIG_KEY"):
        raise RuntimeError("refusing to start: BUILD_SIG_KEY is not set")


assert_clean_environment()
log = logging.getLogger("circuitmind.build")
logging.basicConfig(level=logging.INFO, format="%(message)s")
app = FastAPI(title="circuitmind-build", docs_url=None, redoc_url=None, openapi_url=None)
ORIGINS = [o for o in [os.environ.get("WEB_ORIGIN"), "http://localhost:3000", "http://127.0.0.1:3000"] if o]
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


class Sig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alg: str
    sketch_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expires: str = Field(max_length=32)
    mac: str = Field(pattern=r"^[0-9a-f]{64}$")


class BuildReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sketch: str = Field(max_length=64 * 1024)
    signature: Sig | None = None
    run_id: str = Field(default="build", pattern=r"^[A-Za-z0-9_\-]{1,64}$")


@app.middleware("http")
async def headers(request: Request, call_next):
    t0 = time.monotonic()
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    log.info("%s %s %s %dms", request.method, request.url.path, resp.status_code, int((time.monotonic() - t0) * 1000))
    return resp


@app.exception_handler(Exception)
async def _any(_, e):                       # never a stack trace or a path to the client
    log.error("unhandled %s", type(e).__name__)
    return JSONResponse({"error": {"code": "INTERNAL", "message": "Internal error.", "stage": None}}, status_code=500)


@app.get("/health")
def health():
    tc = toolchain.ensure_toolchain()
    return {"ok": True, "toolchain": tc["label"]}


@app.post("/build")
def build(req: BuildReq):
    try:
        sign.verify(req.sketch, req.signature.model_dump() if req.signature else None)
    except sign.SignatureError as e:
        return JSONResponse({"schema": "build/v1", "run_id": req.run_id, "ok": False, "stage": "signature",
                             "violations": [], "diagnostics": [{"line": None, "severity": "error", "message": str(e)}]},
                            status_code=401)
    src = req.sketch.encode("utf-8")
    violations = safe_compile.check(src)                       # policy before the toolchain is even touched
    if violations:
        return {"schema": "build/v1", "run_id": req.run_id, "ok": False, "stage": "policy", "violations": violations,
                "diagnostics": []}
    tc = toolchain.ensure_toolchain()
    t0 = time.monotonic()
    r = safe_compile.compile_sketch(src, tc["paths"])
    out = {"schema": "build/v1", "run_id": req.run_id, "ok": r["ok"], "stage": r.get("stage"), "toolchain": tc["label"],
           "flash_bytes": r.get("flash_bytes"), "ram_bytes": r.get("ram_bytes"), "hex": r.get("hex"),
           "hex_sha256": r.get("hex_sha256"), "violations": r.get("violations", []),
           "diagnostics": r.get("diagnostics", []), "ms": int((time.monotonic() - t0) * 1000)}
    return out
