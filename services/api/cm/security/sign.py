"""HMAC provenance for compile requests (BACKEND_SPEC.md §7b, SECURITY.md §4.1 layer 2, CONTRACTS.md §7).

mac = HMAC-SHA256(BUILD_SIG_KEY, sketch_sha256 ‖ plan_sha256 ‖ expires), 15-minute expiry.
The API signs only after lint and source_policy.check() pass; the build service verifies with
constant-time comparison before anything else. The key comes from the environment only and is
never logged or returned.

CLI (DEPLOY.md §3.4 smoke test):  python -m cm.security.sign <sketch.cpp> [plan.json]  → signature JSON
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone

EXPIRY = timedelta(minutes=15)
_FMT = "%Y-%m-%dT%H:%M:%SZ"


class SignatureError(Exception):
    """Any signature failure. The message is safe to return (never contains the key)."""


def _key(key: bytes | None) -> bytes:
    if key is not None:
        return key
    raw = os.environ.get("BUILD_SIG_KEY")
    if not raw:
        raise SignatureError("BUILD_SIG_KEY is not configured")
    try:
        k = base64.b64decode(raw, validate=True)
    except Exception as e:  # noqa: BLE001
        raise SignatureError("BUILD_SIG_KEY is not valid base64") from e
    if len(k) < 32:
        raise SignatureError("BUILD_SIG_KEY must be at least 32 bytes")
    return k


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def plan_hash(plan: dict) -> str:
    """Canonical JSON (sorted keys, no spaces) so the hash does not depend on key order."""
    return sha256_hex(json.dumps(plan, sort_keys=True, separators=(",", ":")))


def _mac(key: bytes, sketch_sha: str, plan_sha: str, expires: str) -> str:
    return hmac.new(key, f"{sketch_sha}|{plan_sha}|{expires}".encode(), hashlib.sha256).hexdigest()


def sign(sketch: str, plan: dict, *, key: bytes | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    s, p = sha256_hex(sketch), plan_hash(plan)
    expires = (now + EXPIRY).strftime(_FMT)
    return {"alg": "HMAC-SHA256", "sketch_sha256": s, "plan_sha256": p, "expires": expires,
            "mac": _mac(_key(key), s, p, expires)}


def verify(sketch: str, signature: dict | None, *, key: bytes | None = None, now: datetime | None = None) -> None:
    """Raise SignatureError unless the signature is valid, unexpired and covers exactly these sketch bytes."""
    if not isinstance(signature, dict):
        raise SignatureError("missing signature")
    try:
        alg, s, p, exp, mac = (signature[k] for k in ("alg", "sketch_sha256", "plan_sha256", "expires", "mac"))
    except KeyError as e:
        raise SignatureError("malformed signature") from e
    if alg != "HMAC-SHA256" or not all(isinstance(x, str) for x in (s, p, exp, mac)):
        raise SignatureError("malformed signature")
    expected = _mac(_key(key), s, p, exp)
    if not hmac.compare_digest(expected, mac):
        raise SignatureError("bad signature")
    try:
        exp_t = datetime.strptime(exp, _FMT).replace(tzinfo=timezone.utc)
    except ValueError as e:
        raise SignatureError("malformed expiry") from e
    if (now or datetime.now(timezone.utc)) > exp_t:
        raise SignatureError("signature expired")
    if not hmac.compare_digest(sha256_hex(sketch), s):
        raise SignatureError("sketch does not match the signature")


if __name__ == "__main__":
    import sys
    src = open(sys.argv[1], encoding="utf-8").read()
    plan = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else {}
    print(json.dumps({"sketch": src, "signature": sign(src, plan)}))
