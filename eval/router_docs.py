"""Builds the page-router test documents from public demo data only (EVAL.md Step 2 / Step 5). Pages are copied
(pymupdf insert_pdf), never rendered, OCR'd or text-read. The Microchip datasheet is encrypted with a permissions
password, which pdf-lib refuses, so these are built here; the browser then splits them with pdf-lib as for any upload.

    buried60.pdf  datasheet pages 1-28, board A3's 4 sheets (pages 29-32), datasheet pages 29-56: 60 pages
    two_mcu.pdf   board A (page 1) + board B (page 2): two ATmega328P boards in one document
    a3_moved.pdf  board A3 with the output RC sheet moved to the end (cover, MCU, power, output)

Step 5 upload inputs (made OFFLINE by the test author to stand in for what people upload: a scan, a phone photo, a
screenshot. The product never rasterizes, rotates or filters a schematic; it receives these files as they are):
    a_raster.pdf      board A rendered at 150 dpi and placed in a PDF as one image (a scanned schematic: no text layer)
    a_noisy_rot.png   board A at 150 dpi, rotated 2.5°, Gaussian noise σ = 18 (a phone photo)
    a.png             board A at 200 dpi (a screenshot)
    not_schematic.pdf the ATmega328P datasheet's pages 1-3 (a PDF that isn't a schematic)
    oversize.pdf      board A's PDF padded past the 15 MB upload limit (must be refused before any model call)
"""
from pathlib import Path

import numpy as np
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "eval/docs"


def build(name: str, parts: list[tuple[str, list[int]]]) -> None:
    doc = pymupdf.open()
    for src, pages in parts:
        with pymupdf.open(ROOT / src) as s:
            for p in pages:
                doc.insert_pdf(s, from_page=p, to_page=p)
    OUT.mkdir(parents=True, exist_ok=True)
    doc.save(OUT / name, garbage=3, deflate=True)
    per = 0
    for i in range(doc.page_count):
        one = pymupdf.open()
        one.insert_pdf(doc, from_page=i, to_page=i)
        per += len(one.tobytes(garbage=3, deflate=True))
    print(f"{name}: {doc.page_count} pages, {(OUT / name).stat().st_size / 1e6:.2f} MB; as one-page PDFs ≈ {per / 1e6:.2f} MB")


def raster_inputs() -> None:
    a = ROOT / "data/boards/demo_a/board.pdf"
    with pymupdf.open(a) as d:
        page = d[0]
        pix = page.get_pixmap(dpi=150)
        out = pymupdf.open()
        pg = out.new_page(width=page.rect.width, height=page.rect.height)
        pg.insert_image(pg.rect, stream=pix.tobytes("png"))
        out.save(OUT / "a_raster.pdf", deflate=True)
        page.get_pixmap(dpi=200).save(OUT / "a.png")
        rot = page.get_pixmap(matrix=pymupdf.Matrix(150 / 72, 150 / 72).prerotate(2.5), alpha=False)
        arr = np.frombuffer(rot.samples, dtype=np.uint8).reshape(rot.height, rot.width, rot.n).astype(np.int16)
        arr = arr + np.random.default_rng(7).normal(0, 18, arr.shape).round().astype(np.int16)
        noisy = pymupdf.Pixmap(pymupdf.csRGB, rot.width, rot.height, np.clip(arr, 0, 255).astype(np.uint8).tobytes(), False)
        noisy.save(OUT / "a_noisy_rot.png")
    with pymupdf.open(ROOT / "data/datasheets/ATmega328P.pdf") as ds:
        out = pymupdf.open()
        out.insert_pdf(ds, from_page=0, to_page=2)
        out.save(OUT / "not_schematic.pdf", garbage=3, deflate=True)
    data = a.read_bytes()
    (OUT / "oversize.pdf").write_bytes(data + b"\n%" + b"0" * (16 * 1024 * 1024) + b"\n")
    for n in ("a_raster.pdf", "a_noisy_rot.png", "a.png", "not_schematic.pdf", "oversize.pdf"):
        print(f"{n}: {(OUT / n).stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    ds, a3 = "data/datasheets/ATmega328P.pdf", "data/boards/demo_a3/board.pdf"
    build("buried60.pdf", [(ds, list(range(0, 28))), (a3, [0, 1, 2, 3]), (ds, list(range(28, 56)))])
    build("two_mcu.pdf", [("data/boards/demo_a/board.pdf", [0]), ("data/boards/demo_b/board.pdf", [0])])
    build("a3_moved.pdf", [(a3, [0, 1, 3, 2])])
    raster_inputs()
    # small manual test kit: 5 pages, one Arduino (the real Uno R3 sheet, page 3) among an NE555, an STM32 and an ESP32
    # board plus the Uno's second page; and a 10-page cut of revision A holding the pinout, timer rules and register rows
    build("arduino5.pdf", [("data/boards/demo_e_no_mcu/board.pdf", [0]), ("data/boards/demo_stm32/board.pdf", [0]),
                           ("data/boards/real_uno_r3/board.pdf", [0]), ("data/boards/demo_esp32/board.pdf", [0]),
                           ("data/boards/real_uno_r3/board.pdf", [1])])
    if (OUT / "datasheet_revA.pdf").exists():
        build("datasheet_10p.pdf", [("eval/docs/datasheet_revA.pdf", [k - 1 for k in (1, 12, 91, 97, 128, 132, 140, 622, 623, 624)])])
    # a 40-page unseen datasheet for manual tests: revision A's cover, feature page and every chapter the extractor
    # locates (pinout, Timer1/Timer2 rules, register summary) ±2 pages; unencrypted, so the browser cuts it itself
    if (OUT / "datasheet_revA.pdf").exists():
        keep = [1, 2, 10, 11, 12, 13, 14, 89, 90, 91, 92, 93, 95, 96, 97, 98, 99, 126, 127, 128, 129, 130, 131, 132, 133,
                134, 135, 136, 138, 139, 140, 141, 142, 620, 621, 622, 623, 624, 625, 626]
        build("datasheet_revA_short.pdf", [("eval/docs/datasheet_revA.pdf", [k - 1 for k in keep])])
        # 20 pages: cover, feature page and exactly the located pages (+ a few neighbours)
        k20 = [1, 2, 12, 13, 91, 92, 97, 128, 129, 132, 133, 134, 140, 620, 621, 622, 623, 624, 625, 626]
        build("datasheet_20p.pdf", [("eval/docs/datasheet_revA.pdf", [k - 1 for k in k20])])
    # 10 Arduino-style pages and NO planted target: six hold an ATmega328P (boards A, B, D, the Nano-class board,
    # Arduino's Uno R3 and Arduino's kit Uno), plus an ATmega328 (non-P) board, the LM386 and 16U2 sheets and the Uno
    # R3's second page. CircuitMind must find every candidate itself and ask which one to program.
    A, B = "eval/docs/public_akx00037.pdf", "data/boards"
    build("arduino10.pdf", [(f"{B}/demo_a/board.pdf", [0]), (A, [1]), (f"{B}/demo_nano/board.pdf", [0]),
                            (f"{B}/real_uno_r3/board.pdf", [0, 1]), (f"{B}/demo_b/board.pdf", [0]), (A, [2]),
                            (f"{B}/demo_c_mismatch/board.pdf", [0]), (A, [0]), (f"{B}/demo_d_no_oc/board.pdf", [0])])
    # a 20-page mixed document for the owner's manual test: ONE ATmega328P target (the Nano-class board, page 9) among
    # other boards (STM32, ESP32, NE555), Arduino's LM386 audio and 16U2 sheets and its no-IC page, and 13 datasheet pages
    ds_pages = list(range(0, 13))
    build("manual20.pdf", [(ds, ds_pages[:4]), ("data/boards/demo_stm32/board.pdf", [0]), ("eval/docs/public_akx00037.pdf", [1]),
                           ("data/boards/demo_e_no_mcu/board.pdf", [0]), (ds, ds_pages[4:5]), ("data/boards/demo_nano/board.pdf", [0]),
                           ("eval/docs/public_akx00037.pdf", [2]), ("data/boards/demo_esp32/board.pdf", [0]), (ds, ds_pages[5:12]),
                           ("eval/docs/public_akx00037.pdf", [3]), (ds, ds_pages[12:13])])
