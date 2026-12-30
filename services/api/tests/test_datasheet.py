"""Datasheet module tests (TESTING_EVAL.md §2: citations, atdf, locate, facts). No network.

Model responses are hand-written FIXTURES (test data, not artifacts). Quotes in the fixtures are copied
from the real DS40002061B page text so the citation check is exercised on real pages.
"""
from pathlib import Path

import pytest

from cm.contracts import Cite
from cm.datasheet import atdf, citations, facts, locate
from cm.datasheet.anchors import page_texts
from cm.datasheet.extract import Extracted, subset_pdf

ROOT = Path(__file__).resolve().parents[3]
PDF = ROOT / "data/datasheets/ATmega328P.pdf"


@pytest.fixture(scope="module")
def pages():
    return page_texts(PDF.read_bytes())


# ---------- citations ----------
PAGE = "However, note that the Data Direction Register (DDR) bit corresponding to the OC1A or OC1B pin\nmust be set in order to enable the output driver."


def c(quote, ev="text", fig=None):
    return Cite(quote=quote, evidence=ev, figure=fig)


def test_exact_quote_passes():
    assert citations.verify(c("must be set in order to enable the output driver"), PAGE)


def test_whitespace_variant_passes():
    assert citations.verify(c("OC1A or OC1B   pin must be set"), PAGE)


def test_paraphrase_fails():
    assert not citations.verify(c("the DDR bit has to be set to enable the driver"), PAGE)


def test_short_quote_fails():
    assert not citations.verify(c("OC1A or OC1"), PAGE)          # 11 characters


ROWS = "(0x81)\nTCCR1B\nICNC1\nICES1\n–\nWGM13\nWGM12\nCS12\nCS11\nCS10\n142\n(0x80)\nTCCR1A\nCOM1A1\nCOM1A0\nCOM1B1\nCOM1B0\n–\n–\nWGM11\nWGM10\n140\n"


def test_table_interleaved_row_passes():
    assert citations.verify(c("(0x80) TCCR1A COM1A1 COM1A0 COM1B1 COM1B0 – – WGM11 WGM10", "table"), ROWS)


def test_table_tokens_out_of_order_fail():
    assert not citations.verify(c("(0x80) TCCR1A COM1A0 COM1A1 WGM10 WGM11", "table"), ROWS)


def test_table_invented_bit_fails():
    assert not citations.verify(c("(0x80) TCCR1A COM1A1 COM1A0 FOC1Z WGM11", "table"), ROWS)


def test_register_row_positions_from_quote():
    addr, bits, io = citations.register_row("(0x80) TCCR1A COM1A1 COM1A0 COM1B1 COM1B0 – – WGM11 WGM10 140", "TCCR1A")
    assert addr == "0x80" and io is None and ("COM1A1", 7) in bits and ("WGM10", 0) in bits and len(bits) == 6
    addr, bits, io = citations.register_row("0x04 (0x24) DDRB DDB7 DDB6 DDB5 DDB4 DDB3 DDB2 DDB1 DDB0 100", "DDRB")
    assert (addr, io) == ("0x24", "0x04") and ("DDB1", 1) in bits


def test_figure_needs_caption_on_page():
    page = "Figure 1-1.\nPinout ATmega48A/PA/88A/PA/168A/PA/328/P\n(PCINT1/OC1A) PB1\n(PCINT2/SS/OC1B) PB2\n"
    assert citations.verify(c("(PCINT1/OC1A) PB1", "figure", "Figure 1-1"), page, "PB1")
    assert not citations.verify(c("(PCINT1/OC1A) PB1", "figure", "Figure 9-9"), page, "PB1")
    assert not citations.verify(c("x", "figure", "Figure 1-1"), page, "PB9")     # value only in the drawing


def test_scan_never_verified_by_text():
    assert not citations.verify(c("must be set in order to enable the output driver", "scan"), PAGE)
    assert not citations.verify(c("must be set in order to enable"), "   ")      # no text layer


# ---------- ATDF ----------
def test_atdf_correct_bits_agree():
    r = atdf.compare_register("TCCR1A", "0x80", [("COM1A1", 7), ("COM1A0", 6), ("WGM11", 1), ("WGM10", 0)])
    assert r["agree"], r


def test_atdf_single_bit_field_name():
    assert atdf.compare_register("TCCR2B", "0xb1", [("WGM22", 3), ("CS22", 2)])["agree"]


def test_atdf_fabricated_bit_disagrees():
    assert not atdf.compare_register("TCCR1A", "0x80", [("WGM10", 7)])["agree"]


def test_atdf_address_mismatch_disagrees():
    assert not atdf.compare_register("TCCR1A", "0x81", [("COM1A1", 7)])["agree"]


def test_atdf_16bit_halves():
    assert atdf.compare_register("OCR1AL", "0x88", [])["agree"] and atdf.compare_register("OCR1AH", "0x89", [])["agree"]


def test_atdf_pinout():
    assert atdf.pin_pad("PDIP-28", "15") == "PB1" and atdf.pin_pad("PDIP-28", "5") == "PD3"
    assert atdf.pin_pad("TQFP-32", "13") == "PB1"


# ---------- locate (golden page list from the first run on DS40002061B) ----------
def test_locate_real_datasheet(pages):
    f = locate.locate(pages)
    assert f["pinout"] == [12] and f["pin_alt_b"] == [91] and f["pin_alt_d"] == [97]
    assert f["tc1_oc"] == [128, 129] and f["fastpwm"] == [132, 133, 134] and f["tc1_regs"] == [140]
    assert f["reg_summary"] == [621] and f["reg_summary_rows"] == [622, 623, 624]
    g = locate.group_pages(f)
    assert sum(len(v) for v in g.values()) <= locate.MAX_PAGES


def test_locate_missing_target_stays_empty():
    assert locate.locate(["nothing here"] * 3)["pinout"] == []


def test_subset_pdf_is_deterministic():
    pdf = PDF.read_bytes()
    a, b = subset_pdf(pdf, [12, 140]), subset_pdf(pdf, [12, 140])
    assert a == b and page_texts(a)[1] == page_texts(pdf)[139]


# ---------- facts ----------
def X(key, value, quote, page, pages, ev="text", fig=None):
    return Extracted(group="g", key=key, value=value, quote=quote, page=page, page_text=pages[page - 1],
                     evidence=ev, figure=fig, status="known")


def test_facts_known_only_with_verified_cite(pages):
    good = X("rule:OC_PIN_NEEDS_DDR", "DDR bit must be set", "must be set in order to enable the output driver", 140, pages)
    bad = X("rule:FASTPWM_OCR_TOP_CONSTANT", "constant", "the output becomes a sine wave at TOP", 134, pages)
    reg = X("reg:TCCR1A", "0x80|COM1A1,COM1A0,COM1B1,COM1B0,-,-,WGM11,WGM10",
            "(0x80) TCCR1A COM1A1 COM1A0 COM1B1 COM1B0 – – WGM11 WGM10", 622, pages, "table")
    lie = X("reg:TCCR1B", "0x81|WGM13,ICES1,-,ICNC1,WGM12,CS12,CS11,CS10",           # bits shuffled vs the quote
            "(0x81) TCCR1B ICNC1 ICES1 – WGM13 WGM12 CS12 CS11 CS10", 622, pages, "table")
    pin = X("pinout:PDIP-28", "1=PC6,15=PB1,16=PB9", "Figure 1-1.", 12, pages, "figure", "Figure 1-1")   # PB9 is invented
    ddr = X("reg:DDRB", "0x04|DDB7,DDB6,DDB5,DDB4,DDB3,DDB2,DDB1,DDB0", "0x04 (0x24) DDRB DDB7 DDB6 DDB5 DDB4 DDB3 DDB2 DDB1 DDB0", 624, pages, "table")
    alt = X("alt:PB1", "OC1A/PCINT1", "OC1A (Timer/Counter1 Output Compare Match A Output)", 91, pages, "table")
    df = facts.assemble([good, bad, reg, lie, pin, ddr, alt], run_id="t", sha256="x", pages=653, first_page_text=pages[0])
    assert [r.id for r in df.rules] == ["OC_PIN_NEEDS_DDR"]
    assert [r.name for r in df.registers] == ["DDRB", "TCCR1A"] and all(r.atdf.agree for r in df.registers)
    assert next(r for r in df.registers if r.name == "DDRB").address == "0x24"           # data-space address stored
    pins = {p.number: p for p in df.packages["PDIP-28"].pins}
    assert set(pins) == {"1", "15"}                                                    # invented PB9 dropped
    assert pins["15"].name == "PB1" and pins["15"].alt == ["OC1A", "PCINT1"] and pins["15"].cite.corroborated_by == ["atdf"]
    # fields: 3 pins + good + bad + reg + lie + ddr + alt = 9; valid: pins 1,15 + good + reg + ddr + alt = 6
    assert df.scores.fields == 9 and df.scores.citation_valid_pct == round(100 * 6 / 9, 1)
    assert df.document.id.value == "DS40002061" and df.document.revision.value == "B"
    assert df.device.mpn.value == "ATmega328P"


def test_facts_datasheet_only_has_no_atdf(pages):
    pin = X("pinout:PDIP-28", "15=PB1", "Figure 1-1.", 12, pages, "figure", "Figure 1-1")
    df = facts.assemble([pin], run_id="t", sha256="x", pages=653, first_page_text=pages[0], mode="datasheet_only")
    assert df.scores.atdf_compared == 0 and df.scores.uncorroborated == 1
    assert df.packages["PDIP-28"].pins[0].cite.corroborated_by == []


def test_register_rows_are_found_without_the_summary_heading_page():
    """Upload mode: the server sees only the located pages; the heading page isn't one of them (25 Nov 2026)."""
    import pymupdf
    from cm.datasheet import locate as L
    with pymupdf.open(ROOT / "data/datasheets/ATmega328P.pdf") as d:
        texts = [p.get_text() for p in d]
    rows = L.locate(texts)["reg_summary_rows"]
    only = ["" if i + 1 not in rows else t for i, t in enumerate(texts)]       # just the row pages, nothing else
    assert rows and L.locate(only)["reg_summary_rows"] == rows
