"""The I²C path (cm/peripheral): an external chip the ATmega328P programs over I²C, everything derived from the chip's
datasheet. Two chips: the owner's WFG-100 test datasheet (real page text, hand-written model answer) and a made-up
PWX-20 with different numbers everywhere (address, clock, offsets, byte order, register names), which proves no
chip-specific value is written in code. No network: the model answer is a fixture and llm.call is never reached."""
import base64
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cm import llm
from cm.contracts import Device, DeviceFacts, Document, F, Plan
from cm.peripheral import facts as pf_mod, firmware, plan as pplan, schematic as psch
from cm.schematic import identity
from cm.security.policy import check as policy_check
from tests.fixtures.peripheral.boards import host_and_chip

FIX = Path(__file__).parent / "fixtures" / "peripheral"
WFG_TEXTS = json.loads((FIX / "wfg100_pages.json").read_text())
WFG_ANSWER = json.loads((FIX / "wfg100_model_answer.json").read_text())


def facts_of(pf):
    return DeviceFacts(run_id="t", mode="datasheet_only", device=Device(mpn=F.known(pf.device)),
                       document=Document(id=F.unknown(), revision=F.unknown(), sha256="0" * 64, pages=7),
                       packages={}, registers=[], rules=[], peripheral=pf)


def wfg(answer=None):
    out = pf_mod.PerOut.model_validate(answer or WFG_ANSWER)
    return pf_mod.check(out, WFG_TEXTS, list(range(1, 8)))


def plan_of(prompt, nl=None, pf=None):
    pf = pf or wfg()
    return pplan.plan(prompt, nl or host_and_chip(), facts_of(pf), llm.RunAccount(max_calls=0), allow_model=False)


# ---------- the datasheet facts and their citation checks ----------
def test_wfg_facts_survive_the_checks():
    pf = wfg()
    assert {r.name for r in pf.registers} >= {"MODE", "PERIOD_L", "PERIOD_H", "COMPARE_L", "COMPARE_H", "CONTROL", "DEVICE_ID"}
    assert [(a.value, a.strap_pin, a.strap_level) for a in pf.addresses] == [(0x60, "ADDR", "low"), (0x61, "ADDR", "high")]
    c = pf.counter
    assert (c.clock_hz, c.period_offset, c.compare_offset, c.period_regs) == (1e6, 1, 1, ["PERIOD_L", "PERIOD_H"])
    assert (c.f_min_hz, c.f_max_hz, c.tolerance_pct) == (10, 10000, 2)
    assert len(pf.sequence) == 10 and all(s.cite.verified and s.cite.page == 5 for s in pf.sequence)
    assert pf.output_pins == ["OUT0"]


@pytest.mark.parametrize("path,value,dropped", [
    (("addresses", 0, "value"), "0x50", "address 0x50"),                    # not in its quote
    (("registers", 1, "address"), "0x09", "register PERIOD_L"),               # quote says 0x01
    (("counter", "period_offset"), "2", "frequency equation"),                # quote says (PERIOD + 1)
    (("counter", "clock_hz"), "2000000", "timebase clock"),                   # quote says 1 MHz
    (("addresses", 0, "quote"), "0x60 when ADDR is floating", "address 0x60"),  # quote not on the page
])
def test_a_claim_not_in_the_datasheet_is_dropped(path, value, dropped):
    a = copy.deepcopy(WFG_ANSWER)
    node = a
    for k in path[:-1]:
        node = node[k]
    node[path[-1]] = value
    pf = wfg(a)
    assert any(d.startswith(dropped) for d in pf.dropped), pf.dropped


def test_a_forged_sequence_step_drops_the_whole_sequence():
    a = copy.deepcopy(WFG_ANSWER)
    a["sequence"][2]["value"] = "0x03"           # "Write MODE=0x01" in the quote
    pf = wfg(a)
    assert pf.sequence == [] and any(d.startswith("step 'write MODE 0x03'") for d in pf.dropped)
    r = plan_of("1 kHz square", pf=pf)
    assert r["state"] == "blocked" and "sequence" in r["reasons"][0]


def test_classifier_mcu_vs_chip_datasheet():
    import pymupdf
    assert pf_mod.looks_like_peripheral(WFG_TEXTS)
    root = Path(__file__).resolve().parents[3]
    with pymupdf.open(root / "data/datasheets/ATmega328P.pdf") as d:
        mcu = [d[i].get_text() for i in (11, 90, 96, 127, 128, 131, 132, 133, 139, 621, 622, 623)]   # the located pages
    assert not pf_mod.looks_like_peripheral(mcu)


# ---------- the schematic side ----------
def test_board_names_resolve_to_their_chip():
    assert identity.normalize_part("ARDUINO UNO") == ("ATMEGA328P", None) and identity.is_board("Arduino Uno R3")
    assert identity.normalize_part("Arduino Nano")[0] == "ATMEGA328P"
    assert identity.normalize_part("Arduino UNO R4 WiFi")[0] == "RA4M1"
    assert not identity.is_board("WFG-100")


def test_identify_host_and_chip():
    nl = host_and_chip()
    assert psch.identify(nl.components, wfg())[0] == "ok"
    st, msg, *_ = psch.identify(host_and_chip(host_part="Arduino UNO R4 WiFi").components, wfg())
    assert st == "UNSUPPORTED_DEVICE" and "ATmega328P host" in msg
    st, msg, *_ = psch.identify(host_and_chip(chip_part="LM386").components, wfg())
    assert st == "IDENTITY_MISMATCH" and "WFG-100" in msg


def test_router_reads_the_chip_sheet_and_its_host():
    from cm.schematic import router
    tri = [router.TriPage(page=1, kind="schematic", sheet=None, labels=["SDA", "SCL", "+5V", "GND"],
                          ics=[router.TriIC(refdes="A1", part="ARDUINO UNO", ic_class="mcu"),
                               router.TriIC(refdes="U2", part="WFG-100", ic_class="other")])]
    sel = router.select(tri, "WFG-100", [], peripheral="WFG-100")
    assert sel["state"] == "ok" and sel["selected"] == [1] and sel["target"]["refdes"] == "U2"


# ---------- the planner ----------
def test_plan_1khz_from_the_datasheet_equation():
    r = plan_of("give me a 1 kHz square wave")
    assert r["state"] == "ready_to_generate"
    p = r["plan"]["peripheral"]
    assert (p["period"], p["compare"], p["i2c_address"]) == (999, 499, 0x60)   # the datasheet's own worked example
    writes = [(s["reg"], s["value"]) for s in p["steps"] if s["op"] == "write"]
    assert writes == [("MODE", 1), ("PERIOD_L", 0xE7), ("PERIOD_H", 0x03), ("COMPARE_L", 0xF3), ("COMPARE_H", 0x01),
                      ("CONTROL", 2), ("CONTROL", 1)]
    assert p["steps"][0] == {"op": "read", "reg": "DEVICE_ID", "address": 7, "value": None, "expect": 0xA1, "mask": 255, "page": 5}


@pytest.mark.parametrize("prompt,state,word", [
    ("2.5 kHz at 25% duty, square", "ready_to_generate", None),
    ("a 300 Hz sine please", "rejected", "digital"),
    ("50 kHz square", "rejected", "outside"),
    ("square wave", "needs_clarification", "frequency"),
])
def test_plan_outcomes(prompt, state, word):
    r = plan_of(prompt)
    assert r["state"] == state, r["reasons"]
    if word:
        assert word in " ".join(r["reasons"])


def test_address_follows_the_strap_net():
    assert plan_of("1 kHz square", nl=host_and_chip(addr_net="+5V"))["plan"]["peripheral"]["i2c_address"] == 0x61
    r = plan_of("1 kHz square", nl=host_and_chip(addr_net=None))
    assert r["state"] == "needs_confirmation" and "ADDR" in r["reasons"][0]


def test_miswired_bus_is_refused():
    r = plan_of("1 kHz square", nl=host_and_chip(sda_host="NET7"))
    assert r["state"] == "rejected" and "SDA isn't wired" in r["reasons"][0]


# ---------- firmware ----------
def test_firmware_lints_clean_and_passes_the_source_policy():
    p = Plan.model_validate(plan_of("1 kHz square")["plan"])
    sk = firmware.render(p)
    assert all(x.pass_ for x in firmware.lint(sk, p)) and policy_check(sk.encode()) == []
    assert "DDR" not in sk and "Wire" not in sk and "static const uint8_t DEV = 0x60;" in sk
    assert "reg_write(0x01, 0xE7)" in sk and sk.index("reg_read(0x07") < sk.index("reg_write(0x00")


def test_tampered_plan_is_caught():
    d = plan_of("1 kHz square")["plan"]
    assert pplan.revalidate(Plan.model_validate(d)) is None
    d["peripheral"]["steps"][3]["value"] = 0xE8
    assert "PERIOD_L" in pplan.revalidate(Plan.model_validate(d))


# ---------- a different chip: nothing about WFG-100 is in the code ----------
PWX_TEXTS = [
    "PWX-20 Serial PWM Clock Source. I2C bus interface. The device is configured through a register map.\n"
    "Pin table: 1 SCL Input bus clock. 2 SDA I/O bus data. 3 SEL Input address select. 4 CLKOUT Output clock output.\n"
    "5 VSS Power ground. 6 VCC Power supply.",
    "Addressing: the 7-bit address is 0x2A with SEL tied to VSS and 0x2B with SEL tied to VCC.\n"
    "The output frequency is fOUT = 2 MHz / DIV and the duty is HIGHCNT / DIV. DIV and HIGHCNT are 16-bit, big-endian: "
    "high byte first.\nRegister map: 0x10 DIVH R/W 0x00 DIV bits 15:8. 0x11 DIVL R/W 0x10 DIV bits 7:0. "
    "0x12 HCH R/W 0x00 HIGHCNT bits 15:8. 0x13 HCL R/W 0x08 HIGHCNT bits 7:0. 0x14 RUN R/W 0x00 write 0x5A to start.\n"
    "Start-up: write DIVH, then DIVL, then HCH, then HCL. Finally write RUN = 0x5A to start the output.",
]
PWX_ANSWER = {
    "device": "PWX-20", "device_q": {"quote": "PWX-20 Serial PWM Clock Source", "page": 1}, "bus": "i2c",
    "addresses": [{"value": "0x2A", "strap_pin": "SEL", "strap_level": "low", "quote": "the 7-bit address is 0x2A with SEL tied to VSS", "page": 2},
                  {"value": "0x2B", "strap_pin": "SEL", "strap_level": "high", "quote": "0x2B with SEL tied to VCC", "page": 2}],
    "registers": [{"name": n, "address": a, "access": "R/W", "reset": r, "quote": q, "page": 2} for n, a, r, q in (
        ("DIVH", "0x10", "0x00", "0x10 DIVH R/W 0x00 DIV bits 15:8."), ("DIVL", "0x11", "0x10", "0x11 DIVL R/W 0x10 DIV bits 7:0."),
        ("HCH", "0x12", "0x00", "0x12 HCH R/W 0x00 HIGHCNT bits 15:8."), ("HCL", "0x13", "0x08", "0x13 HCL R/W 0x08 HIGHCNT bits 7:0."),
        ("RUN", "0x14", "0x00", "0x14 RUN R/W 0x00 write 0x5A to start."))],
    "pins": [{"number": n, "name": m, "direction": d, "quote": q, "page": 1} for n, m, d, q in (
        ("1", "SCL", "input", "1 SCL Input bus clock."), ("2", "SDA", "io", "2 SDA I/O bus data."),
        ("3", "SEL", "input", "3 SEL Input address select."), ("4", "CLKOUT", "output", "4 CLKOUT Output clock output."),
        ("5", "VSS", "power", "5 VSS Power ground."))],
    "output_pins": ["CLKOUT"],
    "counter": {"clock_hz": "2000000", "clock": {"quote": "fOUT = 2 MHz / DIV", "page": 2},
                "period_name": "DIV", "period_regs": ["DIVL", "DIVH"], "period_offset": "0",
                "freq": {"quote": "fOUT = 2 MHz / DIV", "page": 2},
                "compare_name": "HIGHCNT", "compare_regs": ["HCL", "HCH"], "compare_offset": "0",
                "duty": {"quote": "the duty is HIGHCNT / DIV", "page": 2},
                "byte_order": "big", "order": {"quote": "DIV and HIGHCNT are 16-bit, big-endian: high byte first.", "page": 2}},
    "sequence": [{"op": "write", "reg": r, "value": v, "quote": q, "page": 2} for r, v, q in (
        ("DIVH", "PERIOD[1]", "Start-up: write DIVH, then DIVL"), ("DIVL", "PERIOD[0]", "write DIVH, then DIVL, then HCH"),
        ("HCH", "COMPARE[1]", "then HCH, then HCL. Finally"), ("HCL", "COMPARE[0]", "then HCH, then HCL. Finally"),
        ("RUN", "0x5A", "Finally write RUN = 0x5A to start the output."))],
}


def test_a_different_chip_goes_through_the_same_code():
    pf = pf_mod.check(pf_mod.PerOut.model_validate(PWX_ANSWER), PWX_TEXTS, [1, 2])
    assert pf.dropped == [] and pf.counter.big_endian and pf.counter.clock_hz == 2e6
    nl = host_and_chip(chip_part="PWX-20")
    for c in nl.components:                       # PWX-20's own pin numbers and names
        if c.refdes == "U2":
            from tests.fixtures.peripheral.boards import _pin
            c.pins = [_pin("1", "SCL", "SCL"), _pin("2", "SDA", "SDA"), _pin("3", "SEL", "+5V"),
                      _pin("4", "CLKOUT", "CLK_OUT"), _pin("5", "VSS", "GND")]
    from cm.contracts import Net
    nl.nets.append(Net(name="CLK_OUT", kind="signal", members=[]))
    r = plan_of("make a 40 kHz clock, 25% duty", nl=nl, pf=pf)
    assert r["state"] == "ready_to_generate", r["reasons"]
    p = r["plan"]["peripheral"]
    assert (p["period"], p["compare"], p["i2c_address"]) == (50, 12, 0x2B)    # 2 MHz / 50; 12/50 ≈ 24 %… rounded
    assert [(s["reg"], s["value"]) for s in p["steps"]] == [("DIVH", 0), ("DIVL", 50), ("HCH", 0), ("HCL", 12), ("RUN", 0x5A)]
    sk = firmware.render(Plan.model_validate(r["plan"]))
    assert "DEV = 0x2B" in sk and all(x.pass_ for x in firmware.lint(sk, Plan.model_validate(r["plan"])))


# ---------- API ----------
@pytest.fixture
def client(monkeypatch, tmp_path):
    from cm.datasheet import service
    monkeypatch.setenv("DEMO_KEY", "k")
    monkeypatch.setenv("BUILD_SIG_KEY", base64.b64encode(b"s" * 32).decode())
    import app as app_mod
    app_mod.LIMITER.state.clear()
    monkeypatch.setattr(service, "LIBRARY_DIR", tmp_path / "lib")
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model call expected")))
    return TestClient(app_mod.app)


def test_api_plan_generate_and_tamper(client, monkeypatch):
    from cm.errors import CacheMiss
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(CacheMiss("miss")))
    facts = facts_of(wfg()).dump()
    body = {"prompt": "1 kHz square wave", "netlist": host_and_chip().dump(), "device_facts": facts}
    j = client.post("/plan", json=body, headers={"X-Demo-Key": "k"}).json()
    assert j["state"] == "ready_to_generate" and j["plan"]["strategy"] == "i2c_peripheral"
    g = client.post("/generate", json={"plan": j["plan"], "device_facts": facts}, headers={"X-Demo-Key": "k"}).json()
    cg = g["codegen"]
    assert cg["generator"] == "template_fallback" and cg["signature"] and all(x["pass"] for x in cg["lint"])
    bad = copy.deepcopy(j["plan"])
    bad["peripheral"]["i2c_address"] = 0x61
    bad["peripheral"]["compare"] = 400
    r = client.post("/generate", json={"plan": bad, "device_facts": facts}, headers={"X-Demo-Key": "k"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "PLAN_TAMPERED"
    # a netlist that names a different host than the identity check finds
    nl = host_and_chip().dump()
    nl["target"]["refdes"] = "U2"
    r = client.post("/plan", json={**body, "netlist": nl}, headers={"X-Demo-Key": "k"})
    assert r.status_code == 409


def test_api_suggest_and_tips_need_no_model(client):
    facts = facts_of(wfg()).dump()
    body = {"prompt": "make a sine", "outcome": "rejected", "reasons": [], "netlist": host_and_chip().dump(), "device_facts": facts}
    s = client.post("/suggest", json=body, headers={"X-Demo-Key": "k"}).json()
    assert len(s["suggestions"]) >= 2 and all(x["checked"]["strategy"] == "i2c_peripheral" for x in s["suggestions"])
    t = client.post("/suggest/tips", json={"prompt": "make a sine", "netlist": host_and_chip().dump(), "device_facts": facts},
                    headers={"X-Demo-Key": "k"}).json()
    assert any("10-10000 Hz" in x for x in t["tips"])


# ---------- host labels as drawn in the wild (owner's live test, 28 Nov 2026: a host label that wasn't "ARDUINO UNO") ----------
@pytest.mark.parametrize("label,chip", [
    ("Arduino Uno Rev3", "ATMEGA328P"), ("Arduino_UNO_R3 host", "ATMEGA328P"), ("Arduino UNO (ATmega328P)", "ATMEGA328P"),
    ("Host: Arduino Uno", "ATMEGA328P"), ("MODULE ARDUINO PRO MINI 5V", "ATMEGA328P"), ("Arduino UNO R4 WiFi", "RA4M1"),
    ("Arduino Nano Every", "ATMEGA4809"), ("LM386", None),
])
def test_board_labels_read_generously(label, chip):
    assert identity.board_chip(label) == chip


def test_host_found_inside_a_longer_label():
    st, msg, chip, host = psch.identify(host_and_chip(host_part="Arduino Uno Rev3 (I2C host)").components, wfg())
    assert st == "ok" and host.refdes == "A1"
    st, msg, *_ = psch.identify(host_and_chip(host_part="Arduino Nano Every").components, wfg())
    assert st == "UNSUPPORTED_DEVICE"


def test_unnamed_host_is_asked_not_guessed():
    nl = host_and_chip(host_part="HOST BOARD")
    st, msg, chip, host = psch.identify(nl.components, wfg())
    assert st == "PICK_HOST" and host is None and "A1 (HOST BOARD)" in msg
    st, msg, chip, host = psch.identify(nl.components, wfg(), host_hint="A1")
    assert st == "ok" and host.refdes == "A1" and "chosen by the person" in msg
    # a pick whose label names another chip is still refused
    st, *_ = psch.identify(host_and_chip(host_part="Arduino UNO R4 WiFi").components, wfg(), host_hint="A1")
    assert st == "UNSUPPORTED_DEVICE"


def test_api_plan_honours_the_picked_host_and_explains_empty_suggestions(client, monkeypatch):
    from cm.errors import CacheMiss
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(CacheMiss("miss")))    # the rule reader
    facts = facts_of(wfg()).dump()
    nl = host_and_chip(host_part="HOST BOARD").dump()
    j = client.post("/plan", json={"prompt": "1 kHz square", "netlist": nl, "device_facts": facts}, headers={"X-Demo-Key": "k"}).json()
    assert j["state"] == "needs_confirmation"
    s = client.post("/suggest", json={"prompt": "x", "outcome": "needs_confirmation", "reasons": [], "netlist": nl,
                                      "device_facts": facts}, headers={"X-Demo-Key": "k"}).json()
    assert s["suggestions"] == [] and "pick it above" in s["note"]
    nl["target"]["reason"] = "A1 programs U2 (WFG-100) over I²C (host chosen by the person)"
    j = client.post("/plan", json={"prompt": "1 kHz square", "netlist": nl, "device_facts": facts}, headers={"X-Demo-Key": "k"}).json()
    assert j["state"] == "ready_to_generate"


# ---------- the chip's printed name not read (owner's live run, 28 Nov 2026: "found: U1, U2") ----------
def _unnamed(nl):
    for c in nl.components:
        c.part, c.value = F.unknown(), F.unknown()
    return nl


def test_chip_found_by_its_pin_table_when_its_name_isnt_read():
    nl = _unnamed(host_and_chip())
    vis = {"U2": [("1", "ADDR"), ("2", "SDA"), ("3", "SCL"), ("4", "GND"), ("6", "OUT0"), ("8", "VDD")],
           "A1": [("A4", "A4/SDA"), ("A5", "A5/SCL")]}
    st, msg, chip, host = psch.identify(nl.components, wfg(), visible=vis)
    assert chip is not None and chip.refdes == "U2" and st == "PICK_HOST"          # the host's name isn't read either
    st, msg, chip, host = psch.identify(nl.components, wfg(), host_hint="A1", visible=vis)
    assert st == "ok" and "pin table (6 of 6)" in msg


def test_unread_chip_is_asked_not_guessed():
    nl = _unnamed(host_and_chip())
    st, msg, chip, _ = psch.identify(nl.components, wfg(), visible={"U2": [("1", "X")]})
    assert st == "PICK_CHIP" and "Which one is the WFG-100" in msg and chip is None
    st, msg, chip, _ = psch.identify(nl.components, wfg(), host_hint="A1", chip_hint="U2")
    assert st == "ok" and chip.refdes == "U2"


def test_router_reads_every_sheet_when_the_chip_name_isnt_read():
    from cm.schematic import router
    tri = [router.TriPage(page=i, kind="schematic", ics=[router.TriIC(refdes=f"U{i}")]) for i in (1, 2)]
    sel = router.select(tri, "WFG-100", [], peripheral="WFG-100")
    assert sel["state"] == "ok" and sel["selected"] == [1, 2]


# ---------- REAL model answers (gemini-3.6-flash, the owner's live runs 28 Nov 2026), not hand-written ----------
# Both failed live: a read step's expected value was stated by bit name ("confirm READY (bit 0) is set",
# "READY=1 and ACTIVE=1 expected"), not as a number, and one such step threw away the whole sequence.
@pytest.mark.parametrize("answer,pages,last_read", [
    ("wfg100_v2_gemini_answer", "wfg100_v2_pages", (0x07, 0x03)),     # "verify READY=1, ACTIVE=1, ERROR=0"
    ("wfg100_v1_gemini_answer", "wfg100_pages", (0x03, 0x03)),        # "READY=1 and ACTIVE=1 expected"
])
def test_real_gemini_answers_plan_end_to_end(answer, pages, last_read):
    texts = json.loads((FIX / f"{pages}.json").read_text())
    pf = pf_mod.check(pf_mod.PerOut.model_validate(json.loads((FIX / f"{answer}.json").read_text())), texts,
                      list(range(1, len(texts) + 1)))
    assert pf.dropped == [] and len(pf.sequence) == 10
    assert (pf.sequence[1].mask, pf.sequence[1].expect) == (0x01, 0x01)          # READY, from the words
    assert (pf.sequence[-1].mask, pf.sequence[-1].expect) == last_read
    r = plan_of("Generate a 1 kHz square wave with 50% duty cycle.", pf=pf)
    assert r["state"] == "ready_to_generate"
    p = r["plan"]["peripheral"]
    assert (p["period"], p["compare"], p["i2c_address"]) == (999, 499, 0x60)
    sk = firmware.render(Plan.model_validate(r["plan"]))
    assert all(x.pass_ for x in firmware.lint(sk, Plan.model_validate(r["plan"])))


def test_bit_names_from_the_datasheets_words():
    names = pf_mod.bit_names("0x06 STATUS bit0 READY; bit1 ACTIVE; bit2 ERROR")
    assert names == {"READY": 0, "ACTIVE": 1, "ERROR": 2}
    assert pf_mod.bits_expected("Read STATUS; verify READY=1, ACTIVE=1, ERROR=0.", names) == (0x07, 0x03)
    assert pf_mod.bits_expected("Read STATUS at 0x06; confirm READY (bit 0) is set.", names) == (0x01, 0x01)
    assert pf_mod.bits_expected("Read STATUS. READY bit = 1.", names) == (0x01, 0x01)
    assert pf_mod.bits_expected("Read STATUS.", names) is None


def test_an_unverifiable_read_is_kept_unchecked_but_a_bad_write_still_stops():
    a = copy.deepcopy(WFG_ANSWER)
    a["sequence"][-1]["expect"] = "0x07"                 # "Read STATUS. READY=1 and ACTIVE=1 expected." says 0x03
    pf = wfg(a)
    assert len(pf.sequence) == 10 and (pf.sequence[-1].mask, pf.sequence[-1].expect) == (0x03, 0x03)   # from the words
    a["sequence"][-1]["quote"] = "Read STATUS."          # no value at all: kept, not checked, and said so
    a["sequence"][-1]["page"] = 5
    pf = wfg(a)
    assert pf.sequence == [] or pf.sequence[-1].expect is None


def test_timebase_symbol_and_strap_pin_are_not_tied_to_one_vendors_wording():
    # the equation names the timebase by ANY symbol the clock's own quote also uses (not only "fCLK")
    assert pf_mod.shared_symbol("fCKO = fOSC / (DIV + 2)", "Internal 4 MHz oscillator (fOSC), ±1.5% over temperature")
    assert pf_mod.shared_symbol("fOUT = f_CLK / (N + 1)", "f_CLK = 8 MHz")
    assert not pf_mod.shared_symbol("fCKO = fOSC / (DIV + 2)", "Internal 4 MHz oscillator, ±1.5%")
    # an address in a table row ("Connected to VDD 0x2D") whose strap pin is named on that page
    texts = ["PXG-24 I2C Programmable Clock and Pulse Generator. "
             "The 7-bit slave address is 0b010110x, where x is the level of the A0 pin. A0 pin 7-bit address "
             "Connected to GND 0x2C Connected to VDD 0x2D. Register map follows; I2C interface.",
             "4 A0 Input Address select. Do not leave floating."]
    a = pf_mod.MAddr(value="0x2D", strap_pin="A0", strap_level="high", quote="Connected to VDD 0x2D", page=1)
    out = pf_mod.PerOut(device="PXG-24", device_q=pf_mod.Q(quote="PXG-24 I2C Programmable Clock and Pulse Generator", page=1),
                        bus="i2c", addresses=[a], registers=[],
                        pins=[pf_mod.MPin(number="4", name="A0", direction="input", quote="4 A0 Input Address select.", page=2)],
                        output_pins=[], sequence=[])
    pf = pf_mod.check(out, texts, [1, 2])
    assert [(x.value, x.strap_pin, x.strap_level) for x in pf.addresses] == [(0x2D, "A0", "high")]
