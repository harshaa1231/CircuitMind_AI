"""TEST FIXTURES built from the pin→net tables in DEMO_BOARDS.md (not KiCad exports, not model output).

Used until `kicad-cli` exports the drawn boards (S2). `table_netlist(board)` is the ground truth the table
describes; `fake_model(board)` answers passes A/B1/B2/C exactly as a perfect reader of that board would,
with optional injected disagreements, so the reconcile/validate/identity logic can be tested offline.
`device_facts_fixture()` is a hand-built device_facts for tests: pin names from the ATDF pinout, alternate
functions as printed in DS40002061B Tables 14-3/14-9. Never used as a pipeline artifact.
"""
from __future__ import annotations

from cm.contracts import (AtdfCheck, Bit, Cite, Component, Device, DeviceFacts, Document, F, Net, Netlist, PackageFacts,
                          PinFact, REQUIRED_REGISTERS, REQUIRED_RULES, Register, Rule, Target)
from cm.datasheet import atdf
from cm.schematic import nets as N

ALT = {"PB1": ["OC1A", "PCINT1"], "PB2": ["SS", "OC1B", "PCINT2"], "PB3": ["MOSI", "OC2A", "PCINT3"],
       "PD3": ["INT1", "OC2B", "PCINT19"], "PD5": ["T1", "OC0B", "PCINT21"], "PD6": ["AIN0", "OC0A", "PCINT22"],
       "PD2": ["INT0", "PCINT18"], "PB6": ["XTAL1", "TOSC1", "PCINT6"], "PB7": ["XTAL2", "TOSC2", "PCINT7"],
       "PC6": ["RESET", "PCINT14"]}

MCU_A = {"1": "RESET", "7": "VCC", "8": "GND", "9": "XTAL1", "10": "XTAL2", "15": "PWM_OUT", "17": "MOSI",
         "18": "MISO", "19": "SCK", "20": "VCC", "21": "AREF", "22": "GND", "23": "BTN_MODE"}
PASSIVES_A = {
    "Y1": ("Crystal", "16MHz", {"1": "XTAL1", "2": "XTAL2"}),
    "C2": ("C", "22p", {"1": "XTAL1", "2": "GND"}), "C3": ("C", "22p", {"1": "XTAL2", "2": "GND"}),
    "R2": ("R", "10k", {"1": "VCC", "2": "RESET"}), "C4": ("C", "100n", {"1": "VCC", "2": "GND"}),
    "C5": ("C", "100n", {"1": "VCC", "2": "GND"}), "C6": ("C", "100n", {"1": "AREF", "2": "GND"}),
    "R1": ("R", "1k", {"1": "PWM_OUT", "2": "WAVE_OUT"}), "C1": ("C", "100n", {"1": "WAVE_OUT", "2": "GND"}),
    "J1": ("Conn_02x03_Odd_Even", "ISP", {"1": "MISO", "2": "VCC", "3": "SCK", "4": "MOSI", "5": "RESET", "6": "GND"}),
    "J2": ("Conn_01x02", "OUT", {"1": "WAVE_OUT", "2": "GND"}),
    "SW1": ("SW_Push", "MODE", {"1": "BTN_MODE", "2": "GND"}),
}


def board(name: str) -> dict:
    """{refdes: (part, value, {pin: net})} incl. U1 with every PDIP pin (unused → NC)."""
    mcu = dict(MCU_A)
    part = "ATmega328P-PU"
    if name == "demo_b":
        mcu.pop("15")
        mcu["5"] = "PWM_OUT"
    elif name == "demo_c_mismatch":
        part = "ATmega328-PU"
    elif name == "demo_d_no_oc":
        mcu.pop("15")
        mcu["4"] = "PWM_OUT"
    elif name == "demo_e_no_mcu":
        return {"U1": ("NE555P", None, {"1": "GND", "2": "TRIG", "3": "OUT", "4": "VCC", "5": "CV", "6": "TRIG",
                                         "7": "DIS", "8": "VCC"}),
                "R1": ("R", "1k", {"1": "VCC", "2": "DIS"}), "R2": ("R", "10k", {"1": "DIS", "2": "TRIG"}),
                "C1": ("C", "10n", {"1": "TRIG", "2": "GND"}), "C2": ("C", "10n", {"1": "CV", "2": "GND"})}
    full = {str(i): mcu.get(str(i), "NC") for i in range(1, 29)}
    return {"U1": (part, None, full), **PASSIVES_A}


def table_netlist(name: str) -> Netlist:
    b = board(name)
    comps, groups = [], {}
    for ref, (part, value, pins) in b.items():
        is_ic = value is None
        from cm.contracts import Pin
        comps.append(Component(refdes=ref, part=F.known(part), value=F.na() if is_ic else F.known(value),
                               package=F.known("PDIP-28") if part.endswith("-PU") else F.unknown(),
                               pins=[Pin(number=p, net=F.known(n)) for p, n in pins.items()]))
        for p, n in pins.items():
            if n != "NC":
                groups.setdefault(n, []).append((ref, p))
    nets = [Net(name=n, kind=N.kind(n), members=m) for n, m in sorted(groups.items())]
    tgt = Target(refdes="U1", part=b["U1"][0], reason="fixture") if "ATmega" in b["U1"][0] else None
    return Netlist(run_id=f"fixture_{name}", components=comps, nets=nets, target=tgt)


def device_facts_fixture() -> DeviceFacts:
    fig = Cite(page=12, quote="fixture", verified=True, evidence="figure", figure="Figure 1-1", corroborated_by=["atdf"])
    pins = []
    for n in range(1, 29):
        pad = atdf.pin_pad("PDIP-28", str(n))
        pins.append(PinFact(number=str(n), name=pad, alt=ALT.get(pad, []), cite=fig))
    data = atdf.load()
    regs = []
    for name in REQUIRED_REGISTERS:
        r = data["registers"][name]
        bits = [Bit(name=f, bit=b) for f, m in r["fields"] for b in range(8) if m >> b & 1 and bin(m).count("1") == 1]
        regs.append(Register(name=name, address=f"0x{r['offset']:02x}", bits=bits,
                             cite=Cite(page=622, quote="fixture", verified=True, evidence="table"),
                             atdf=AtdfCheck(address=f"0x{r['offset']:02x}", agree=True)))
    rules = [Rule(id=r, text="fixture", cite=Cite(page=134, quote="fixture", verified=True)) for r in REQUIRED_RULES]
    return DeviceFacts(run_id="fixture", mode="datasheet+atdf", device=Device(mpn=F.known("ATmega328P"), family="megaAVR"),
                       document=Document(id=F.known("DS40002061"), revision=F.known("B"), sha256="fixture", pages=653),
                       packages={"PDIP-28": PackageFacts(pins=pins), "TQFP-32": PackageFacts(pins=[])},
                       registers=regs, rules=rules)


def fake_model(name: str, *, b1_override: dict | None = None, b2_drop: set | None = None, c_answer: str = "agree",
               notes: str | None = None):
    """Returns fake(task, parts, schema, **kw) for monkeypatching cm.llm.call. Records every call."""
    b = board(name)
    calls = []

    def fake(task, parts, schema, **kw):
        calls.append((task, parts))
        if task == "A":
            comps = []
            for ref, (part, value, pins) in b.items():
                ic = value is None
                comps.append({"refdes": ref, "part": {"value": (notes or part) if ref == "U1" and notes else part, "status": "known"},
                              "value": {"value": value, "status": "known"} if value else {"status": "not_applicable"},
                              "package": {"status": "unknown"}, "page": 1,
                              "pins_visible": [{"number": p} for p in pins] if ic or ref.startswith(("J", "Y")) else [],
                              "ic_class": ("mcu" if "ATmega" in part else "analog") if ic else "not_applicable"})
            labels = sorted({n for _, _, pins in b.values() for n in pins.values() if N.kind(n) == "signal"})
            return schema.model_validate({"components": comps, "net_labels_seen": labels, "power_symbols_seen": ["VCC", "GND"]}), {}
        if task.startswith("B1"):
            refs = ["U1"] if task == "B1:mcu" else [r for r in b if r != "U1"]
            out = []
            for r in refs:
                for p, n in b[r][2].items():
                    n2 = (b1_override or {}).get((r, p), n)
                    out.append({"refdes": r, "pin": p, "net": n2, "status": "known", "candidates": []})
            return schema.model_validate({"assignments": out}), {}
        if task == "B2":
            groups = {}
            for r, (_, _, pins) in b.items():
                for p, n in pins.items():
                    if n != "NC" and (r, p) not in (b2_drop or set()):
                        groups.setdefault(n, []).append({"refdes": r, "pin": p})
            return schema.model_validate({"nets": [{"name": n, "members": m} for n, m in groups.items()]}), {}
        if task == "C":
            text = parts[1]
            answers = []
            import re
            for i, (r, p) in enumerate(re.findall(r"Which net is (\S+) pin (\S+)", text), 1):
                truth = b[r][2][p]
                answers.append({"q": i, "answer": truth if c_answer == "agree" else "cannot_tell"})
            return schema.model_validate({"answers": answers}), {}
        raise AssertionError(task)
    fake.calls = calls
    return fake
