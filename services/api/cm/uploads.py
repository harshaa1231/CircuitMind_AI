"""Upload checks by magic bytes, not by extension (SECURITY.md §4.3; CONTRACTS.md §12). Bytes stay in memory."""
from __future__ import annotations

import os

# 4 MB fits Vercel's request-body limit; on Modal (no such limit) CM_MAX_UPLOAD_MB raises it, staying under the
# ~20 MB Gemini accepts inline for one PDF
MAX_UPLOAD = int(float(os.environ.get("CM_MAX_UPLOAD_MB", "4")) * 1024 * 1024)
MAGIC = ((b"%PDF-", "application/pdf"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


def mime_of(data: bytes) -> str | None:
    """'application/pdf' | 'image/png' | 'image/jpeg' | None."""
    return next((m for sig, m in MAGIC if data.startswith(sig)), None)
