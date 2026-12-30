"""Server-side PDF work on uploaded datasheets, in a child process with limits (SECURITY.md §4.3).

The schematic path never opens a PDF on the server (magic bytes, size and sha256 only). The datasheet path does:
checking a page subset, cutting a permissions-locked datasheet, and reading the subset's text for citation checks.
A crafted PDF (a decompression bomb, millions of objects, a pathological content stream) must fail fast with a clear
error instead of tying up the API container. So each operation runs in a separate Python process with:

    wall clock  LIMIT_S (20 s)          CPU  20 s          address space  MEM_BYTES (768 MiB, where the OS enforces it)
    objects     ≤ MAX_OBJECTS            text  ≤ MAX_TEXT characters in all
    environment PATH, LANG and the import path only: no keys reach the child

    check(data, max_pages) → page count            (active content, encryption, embedded files, too many pages/objects)
    subset(data, pages)    → bytes of the pages    (refuses a PDF that needs a password; result is unencrypted)
    texts(data)            → [page text]           (the text layer pymupdf reads; never OCR)
Errors come back as cm.api_support.APIError with codes PDF_ACTIVE_CONTENT, PDF_ENCRYPTED, TOO_MANY_PAGES,
PDF_UNREADABLE, BAD_PAGES or PDF_TOO_COMPLEX.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

LIMIT_S = 20
MEM_BYTES = 768 * 1024 * 1024
MAX_OBJECTS = 300_000
MAX_TEXT = 20_000_000
API_DIR = str(Path(__file__).resolve().parents[1])
ACTIVE = {"JS", "JavaScript", "EmbeddedFiles", "Launch", "RichMedia", "XFA", "AA", "OpenAction"}


def _limits() -> None:                                   # runs in the child, before Python starts
    import resource
    for res, val in ((resource.RLIMIT_CPU, LIMIT_S), (resource.RLIMIT_AS, MEM_BYTES)):
        try:
            resource.setrlimit(res, (val, val))
        except (ValueError, OSError):                    # macOS doesn't enforce RLIMIT_AS; the wall clock still holds
            pass


def _run(op: str, data: bytes, **args) -> dict:
    from cm.api_support import APIError
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONPATH": API_DIR}
    try:
        args = {**args, "max_objects": MAX_OBJECTS, "max_text": MAX_TEXT}      # the child uses the parent's limits
        r = subprocess.run([sys.executable, "-m", "cm.pdfsafe", op, json.dumps(args)], input=data, capture_output=True,
                           timeout=LIMIT_S, env=env, preexec_fn=_limits)
    except subprocess.TimeoutExpired:
        raise APIError(400, "PDF_TOO_COMPLEX", f"The PDF took longer than {LIMIT_S} s to check, so it was rejected.", "upload") from None
    out = None
    if r.returncode == 0:
        try:
            out = json.loads(r.stdout)
        except ValueError:
            out = None
    if out is None:                                      # killed by a limit, out of memory, or crashed
        raise APIError(400, "PDF_TOO_COMPLEX", "The PDF needed more time or memory than allowed to check, so it was rejected.", "upload")
    if "error" in out:
        raise APIError(out.get("status", 400), out["error"], out["message"], out.get("stage", "upload"))
    return out


def check(data: bytes, max_pages: int = 12) -> int:
    return _run("check", data, max_pages=max_pages)["pages"]


def subset(data: bytes, pages: list[int]) -> bytes:
    return base64.b64decode(_run("subset", data, pages=pages)["pdf"])


def texts(data: bytes) -> list[str]:
    return _run("texts", data)["texts"]


# ------------------------------------------------------------------------------------------ the child process
def _err(code: str, message: str, stage: str = "upload") -> dict:
    return {"error": code, "message": message, "stage": stage}


def _child(op: str, args: dict, data: bytes) -> dict:
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)
    if op == "check" and re.search(rb"/(JavaScript|JS|EmbeddedFile|Launch|RichMedia|XFA)\b", data):
        return _err("PDF_ACTIVE_CONTENT", "PDFs with JavaScript, embedded files or launch actions are rejected.")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return _err("PDF_UNREADABLE", "The PDF could not be opened.")
    with doc:
        if doc.xref_length() > args["max_objects"]:
            return _err("PDF_TOO_COMPLEX", f"The PDF has more than {args['max_objects']:,} objects, so it was rejected.")
        if op == "check":
            if doc.needs_pass or doc.is_encrypted:
                return _err("PDF_ENCRYPTED", "Encrypted PDFs are rejected.")
            if doc.embfile_count():
                return _err("PDF_ACTIVE_CONTENT", "PDFs with embedded files are rejected.")
            if doc.page_count > args["max_pages"]:
                return _err("TOO_MANY_PAGES", f"The page subset may hold at most {args['max_pages']} pages.")
            for x in range(1, doc.xref_length()):        # catches keys inside compressed object streams too
                if set(doc.xref_get_keys(x)) & ACTIVE:
                    return _err("PDF_ACTIVE_CONTENT", "PDFs with JavaScript, actions or embedded files are rejected.")
            return {"pages": doc.page_count}
        if op == "subset":
            if doc.needs_pass:
                return _err("PDF_ENCRYPTED", "This PDF needs a password to open.")
            if any(not 1 <= p <= doc.page_count for p in args["pages"]):
                return _err("BAD_PAGES", f"The datasheet has {doc.page_count} pages.", "validation")
            with pymupdf.open() as out:                  # same steps as cm.datasheet.extract.subset_pdf (same bytes)
                for p in args["pages"]:
                    out.insert_pdf(doc, from_page=p - 1, to_page=p - 1)
                out.set_metadata({})
                return {"pdf": base64.b64encode(out.tobytes(garbage=3, deflate=True, no_new_id=True)).decode()}
        if op == "texts":
            out, n = [], 0
            for page in doc:
                t = page.get_text()
                n += len(t)
                if n > args["max_text"]:
                    return _err("PDF_TOO_COMPLEX", "The PDF's text is larger than allowed, so it was rejected.")
                out.append(t)
            return {"texts": out}
    return _err("PDF_UNREADABLE", f"unknown operation {op}")


if __name__ == "__main__":
    res = _child(sys.argv[1], json.loads(sys.argv[2]), sys.stdin.buffer.read())
    sys.stdout.write(json.dumps(res))
