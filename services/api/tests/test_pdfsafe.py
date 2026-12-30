"""SECURITY.md §4.3: every server-side PDF operation on an uploaded datasheet runs in a limited child process
(cm/pdfsafe.py). A PDF bomb fails fast with PDF_TOO_COMPLEX; normal work gives the same answers as before."""
import time
import zlib
from pathlib import Path

import pymupdf
import pytest

from cm import pdfsafe
from cm.api_support import APIError
from cm.datasheet.anchors import page_texts
from cm.datasheet.extract import subset_pdf

ROOT = Path(__file__).resolve().parents[3]
DS = ROOT / "data/datasheets/ATmega328P.pdf"


def code(fn, *a):
    with pytest.raises(APIError) as e:
        fn(*a)
    return e.value.detail["error"]["code"] if isinstance(e.value.detail, dict) else e.value.code


def test_normal_work_is_unchanged_and_secret_free():
    full = DS.read_bytes()
    sub = pdfsafe.subset(full, [140, 141])
    assert sub == subset_pdf(full, [140, 141])                       # identical bytes to the in-process cut
    assert pdfsafe.check(sub) == 2
    assert pdfsafe.texts(sub) == page_texts(sub)


def _bomb(stream: bytes, extra: str = "") -> bytes:
    body = zlib.compress(stream, 9)
    return (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 10 10]/Contents 4 0 R"
            b"/Resources<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>endobj\n"
            + f"4 0 obj<</Length {len(body)}/Filter/FlateDecode>>stream\n".encode() + body
            + b"\nendstream endobj\n" + extra.encode() + b"trailer<</Root 1 0 R>>\n%%EOF")


def test_a_decompression_bomb_fails_fast(monkeypatch):
    monkeypatch.setattr(pdfsafe, "LIMIT_S", 3)
    monkeypatch.setattr(pdfsafe, "MAX_TEXT", 1_000_000)
    bomb = _bomb((b"BT /F1 1 Tf (" + b"A" * 50 + b") Tj ET\n") * 4_000_000)     # ≈ 260 MB of operators, ≈ 1 MB deflated
    assert len(bomb) < 3_000_000
    t0 = time.monotonic()
    assert code(pdfsafe.texts, bomb) in ("PDF_TOO_COMPLEX", "PDF_UNREADABLE")
    assert time.monotonic() - t0 < 6


def test_too_many_objects_is_rejected(monkeypatch):
    monkeypatch.setattr(pdfsafe, "MAX_OBJECTS", 1000)
    many = "".join(f"{i} 0 obj null endobj\n" for i in range(5, 2000))
    assert code(pdfsafe.check, _bomb(b"q Q", many)) == "PDF_TOO_COMPLEX"


def test_known_rejections_still_hold():
    doc = pymupdf.open()
    doc.new_page()
    pw = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="o")
    assert code(pdfsafe.subset, pw, [1]) == "PDF_ENCRYPTED"
    assert code(pdfsafe.check, b"%PDF-1.7 garbage") == "PDF_UNREADABLE"
    assert code(pdfsafe.subset, DS.read_bytes(), [9999]) == "BAD_PAGES"
