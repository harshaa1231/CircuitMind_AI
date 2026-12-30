"""Step 2: the multi-page page router (cm/schematic/router.py). Zero model calls: the provider is a fake that reads
each fake one-page PDF's planted triage answer, so batching, the per-page cache and selection are tested exactly.

Selection is deterministic code: one question when several candidate MCUs exist, label following from the MCU's
sheet (power and clock first), a 6-page cap, and a stated reason for every page not read.
"""
import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from cm import llm
from cm.schematic import router
from cm.schematic.router import TriIC, TriPage
from tests.fixtures import boards

KEY = "test-demo-key"
H = {"X-Demo-Key": KEY}
FACTS = boards.device_facts_fixture()
MCU = TriIC(refdes="U1", part="ATmega328P-PU", ic_class="mcu")


def sch(n, labels, ics=(), sheet=None):
    return TriPage(page=n, kind="schematic", sheet=sheet, ics=list(ics), labels=labels)


def board_a3():
    """The shape of data/boards/demo_a3: MCU sheet, output RC sheet, power/clock sheet, plus a cover page."""
    return [TriPage(page=1, kind="text", sheet="Cover"),
            sch(2, ["PWM_OUT", "XTAL1", "XTAL2", "+5V", "GND"], [MCU], "MCU"),
            sch(3, ["PWM_OUT", "WAVE_OUT", "GND"], sheet="Output"),
            sch(4, ["XTAL1", "XTAL2", "+5V", "GND"], [TriIC(refdes="U2", part="AMS1117-5.0")], "Power")]


# ---------------------------------------------------------------- select (pure)
def test_a3_selects_the_three_connected_sheets_and_says_why_the_cover_is_skipped():
    s = router.select(board_a3(), "ATmega328P")
    assert s["state"] == "ok" and s["selected"] == [2, 3, 4] and s["target"] == {"page": 2, "refdes": "U1"}
    why = {r["page"]: (r["read"], r["why"]) for r in s["pages"]}
    assert why[1] == (False, "not a schematic sheet (text)")
    assert why[2] == (True, "the MCU's sheet") and why[3][0] and why[4][0]


def test_moving_the_rc_to_another_sheet_changes_nothing_but_page_numbers():
    pages = board_a3()
    moved = [pages[0], pages[1], sch(3, ["XTAL1", "XTAL2", "+5V", "GND"], sheet="Power"),
             sch(4, ["PWM_OUT", "WAVE_OUT", "GND"], sheet="Output")]
    assert router.select(moved, "ATmega328P")["selected"] == router.select(pages, "ATmega328P")["selected"]


def test_buried_in_a_long_document_only_connected_sheets_are_read():
    filler = [TriPage(page=n, kind="datasheet") for n in range(5, 61)]
    unrelated = [sch(61, ["SPI_CLK", "LED1"], [TriIC(refdes="U9", part="74HC595")], "Shift register")]
    s = router.select(board_a3() + filler + unrelated, "ATmega328P")
    assert s["selected"] == [2, 3, 4]
    why = {r["page"]: r["why"] for r in s["pages"]}
    assert why[61] == "no label shared with the MCU's sheets other than power and ground" and why[30] == "not a schematic sheet (datasheet)"
    assert all(r["why"] for r in s["pages"] if not r["read"])                 # every skipped page says why


def test_two_mcus_give_exactly_one_question_then_the_answer_selects_that_board():
    two = [sch(1, ["PWM_OUT", "+5V", "GND"], [MCU], "Board 1"), sch(2, ["PWM_OUT", "+5V"], sheet="Out 1"),
           sch(3, ["DAC", "+5V", "GND"], [TriIC(refdes="U5", part="ATmega328P-AU", ic_class="mcu")], "Board 2")]
    q = router.select(two, "ATmega328P")
    assert q["state"] == "question" and q["selected"] == []
    assert [(c["page"], c["refdes"]) for c in q["candidates"]] == [(1, "U1"), (3, "U5")]
    assert "U1 on page 1" in q["message"] and "U5 on page 3" in q["message"] and q["message"].count("?") == 1
    assert q["message"].startswith("This document has 2 ATmega328P chips")
    assert all(r["why"] for r in q["pages"])                                  # every page says why it isn't read yet
    assert router.select(two, "ATmega328P", target="2:U5")["state"] == "question"   # not a candidate: asked again
    a = router.select(two, "ATmega328P", target="3:U5")
    assert a["state"] == "ok" and a["target"] == {"page": 3, "refdes": "U5"} and a["selected"] == [3]
    why = {r["page"]: r["why"] for r in a["pages"]}
    assert a["message"].startswith("U5 (ATmega328P-AU) on page 3, chosen")
    assert why[1] == "holds another candidate chip (a different board)"
    assert why[2] == "no label shared with the MCU's sheets other than power and ground"   # +5V alone joins nothing


def test_the_same_reference_on_two_pages_is_asked_about_two_boards_reuse_u1():
    """Measured on the public site's two-board PDF (board A + board B): both chips are U1."""
    two = [sch(1, ["PB1", "+5V"], [MCU]), sch(2, ["PB1", "XTAL1"], [MCU])]
    s = router.select(two, "ATmega328P")
    assert s["state"] == "question" and [(c["page"], c["refdes"]) for c in s["candidates"]] == [(1, "U1"), (2, "U1")]
    assert router.select(two, "ATmega328P", target="2:U1")["selected"] == [2]


def test_the_cap_keeps_power_and_clock_sheets_first_and_names_what_it_skipped():
    pages = [sch(1, ["NET%d" % i for i in range(10)] + ["+5V", "XTAL1"], [MCU])]
    pages += [sch(n, ["NET%d" % n]) for n in range(2, 10)]
    pages += [sch(10, ["+5V", "XTAL1"], sheet="Power")]
    s = router.select(pages, "ATmega328P")
    assert len(s["selected"]) == router.MAX_DEEP and 10 in s["selected"]          # power/clock first
    over = [r for r in s["pages"] if r["why"] and r["why"].startswith("over the 6-page cap")]
    assert len(over) == 10 - router.MAX_DEEP


@pytest.mark.parametrize("ics,state", [
    ([TriIC(refdes="U1", part="NE555")], "NO_PROGRAMMABLE_IC"),
    ([TriIC(refdes="U1", part="STM32F103C8T6", ic_class="mcu")], "UNSUPPORTED_DEVICE"),
    ([TriIC(refdes="U1", part="ATmega328PB", ic_class="mcu")], "IDENTITY_MISMATCH")])
def test_identity_problems_stop_before_any_deep_read(ics, state):
    s = router.select([sch(1, ["+5V"], ics)], "ATmega328P", ["ATMEGA328P", "ATMEGA328PB"])
    assert s["state"] == state and s["selected"] == [] and s["pages"][0]["why"].startswith("not read")


# ---------------------------------------------------------------- triage (fake provider)
def page_pdf(t: TriPage) -> bytes:
    return b"%PDF-1.7 fake-page " + t.model_dump_json(exclude={"page"}).encode()


@pytest.fixture
def fake(monkeypatch, tmp_path):
    from cm import cache as cache_mod
    monkeypatch.setattr(cache_mod, "DEMO_DIR", tmp_path / "demo")
    monkeypatch.setattr(cache_mod, "LOCAL_DIR", tmp_path / "c")
    monkeypatch.setattr(cache_mod, "WRITE_DIR", tmp_path / "c")
    monkeypatch.setattr(llm, "_models_for", lambda key: [{"provider": "fake", "model_id": "lite"}])
    sent = []

    def backend(spec, system, parts, js, mt):
        nums = [int(p[6:-1]) for p in parts if isinstance(p, str) and p.startswith("[page ")]
        pdfs = [p[0] for p in parts if isinstance(p, tuple)]
        assert all(p[1] == "application/pdf" for p in parts if isinstance(p, tuple))
        sent.append(nums)
        out = [{**json.loads(b.split(b"fake-page ", 1)[1]), "page": n} for n, b in zip(nums, pdfs)]
        return json.dumps({"pages": out}), {}
    monkeypatch.setitem(llm.BACKENDS, "fake", backend)
    return sent


def test_triage_batches_eight_pages_per_call_and_caches_each_page(fake):
    doc = board_a3() + [TriPage(page=n, kind="datasheet") for n in range(5, 21)]
    pages = [(t.page, page_pdf(t)) for t in doc]
    run = llm.RunAccount(max_calls=10)
    out = router.triage(pages, run)
    assert [len(b) for b in fake] == [8, 8, 4] and [t.model_dump() for t in out] == [t.model_dump() for t in doc]
    fake.clear()
    extra = TriPage(page=21, kind="bom")
    again = router.triage(pages + [(21, page_pdf(extra))], llm.RunAccount(max_calls=10))
    assert fake == [[21]] and again[-1].kind == "bom"                           # only the unseen page is sent
    fake.clear()
    renumbered = router.triage([(40 + i, b) for i, (_, b) in enumerate(pages[:3])], llm.RunAccount(max_calls=10))
    assert fake == [] and [t.page for t in renumbered] == [40, 41, 42]          # cache is by page bytes, not number


# ---------------------------------------------------------------- endpoints
@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_KEY", KEY)
    monkeypatch.setenv("BUILD_SIG_KEY", base64.b64encode(b"s" * 32).decode())
    import app as app_mod
    from cm import jobs
    app_mod.LIMITER.state.clear()
    monkeypatch.setattr(jobs, "BACKEND", jobs.ThreadBackend())
    return TestClient(app_mod.app)


def form(n):
    return {"pages": json.dumps(list(range(1, n + 1))), "datasheet_facts": FACTS.model_dump_json(by_alias=True),
            "consent_third_party_model": "true"}


def test_triage_endpoint_needs_auth_consent_and_one_number_per_page(client, fake):
    files = [("files", (f"p{t.page}.pdf", page_pdf(t), "application/pdf")) for t in board_a3()]
    assert client.post("/parse/triage", files=files, data=form(4)).status_code == 401
    assert client.post("/parse/triage", files=files, data={**form(4), "consent_third_party_model": "false"},
                       headers=H).json()["error"]["code"] == "CONSENT_REQUIRED"
    for bad in (json.dumps([1, 2, 3]), json.dumps([1, 1, 2, 3]), json.dumps([0, 1, 2, 3]), "[1,2,", json.dumps(["1", 2, 3, 4])):
        r = client.post("/parse/triage", files=files, data={**form(4), "pages": bad}, headers=H)
        assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_PAGES", bad
    png = [("files", ("x.png", b"\x89PNG\r\n\x1a\n....", "image/png"))]
    assert client.post("/parse/triage", files=png, data=form(1), headers=H).json()["error"]["code"] == "BAD_FILE_TYPE"
    assert fake == []                                                         # nothing reached a model


def test_triage_job_returns_the_page_map_and_select_answers_the_question(client, fake):
    files = [("files", (f"p{t.page}.pdf", page_pdf(t), "application/pdf")) for t in board_a3()]
    r = client.post("/parse/triage?async=1", files=files, data=form(4), headers=H)
    assert r.status_code == 202
    for _ in range(200):
        j = client.get(f"/jobs/{r.json()['job_id']}").json()
        if j["status"] != "running":
            break
        time.sleep(0.02)
    assert j["status"] == "done", j
    res = j["result"]
    assert res["selection"]["selected"] == [2, 3, 4] and len(res["triage"]) == 4
    assert res["calls"] and res["calls"][0]["what"] == "sorting the pages"
    s = client.post("/parse/select", json={"triage": res["triage"], "mpn": "ATmega328P", "target": "2:U1"}).json()
    assert s["selected"] == [2, 3, 4]
    bad = client.post("/parse/select", json={"triage": res["triage"], "target": "2:U1; rm -rf"})
    assert bad.status_code == 422                                             # schema validation (pattern)


def test_orig_pages_is_validated_and_maps_subset_pages_back(client):
    from cm import jobwork
    nl = boards.table_netlist("demo_a")
    d = nl.dump()
    for c in d["components"]:
        c["page"] = 2 if c["refdes"] == "U1" else 1
    out = jobwork.remap_pages(type(nl).model_validate(d), [3, 7]).dump()
    assert {c["page"] for c in out["components"] if c["refdes"] == "U1"} == {7}
    assert {c["page"] for c in out["components"] if c["refdes"] != "U1"} == {3}
    r = client.post("/parse/schematic", headers=H, files={"file": ("a.pdf", b"%PDF-1.7 x", "application/pdf")},
                    data={"datasheet_facts": FACTS.model_dump_json(by_alias=True), "consent_third_party_model": "true",
                          "orig_pages": json.dumps(list(range(1, 9)))})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_PAGES"


def test_a_page_with_another_programmable_chip_is_never_pulled_in():
    """Measured on the owner's 20-page test (25 Nov 2026): an STM32 board sharing OSC_IN/OSC_OUT/NRST was read with the target."""
    pages = [sch(1, ["OSC_IN", "OSC_OUT", "NRST", "PWM10"], [MCU]),
             sch(2, ["OSC_IN", "OSC_OUT", "NRST"], [TriIC(refdes="U1", part="STM32F103C8T6", ic_class="mcu")]),
             sch(3, ["USB_DP", "NRST"], [TriIC(refdes="U3", part="ATMEGA16U2-MU", ic_class="mcu")]),
             sch(4, ["PWM10", "AUDIO_OUT"], sheet="Output")]
    s = router.select(pages, "ATmega328P")
    assert s["state"] == "ok" and s["selected"] == [1, 4]
    why = {r["page"]: r["why"] for r in s["pages"]}
    assert why[2].startswith("holds another programmable chip") and why[3].startswith("holds another programmable chip")


def test_a_sheet_reusing_the_targets_chip_reference_is_a_separate_board():
    """Arduino's kit document: the Uno's U1 and the LM386 board's U1 share labels like IO9."""
    pages = [sch(1, ["IO9", "XTAL1"], [MCU]), sch(2, ["IO9", "AUX_IN"], [TriIC(refdes="U1", part="LM386")])]
    s = router.select(pages, "ATmega328P")
    assert s["selected"] == [1] and s["pages"][1]["why"].startswith("reuses U1")
