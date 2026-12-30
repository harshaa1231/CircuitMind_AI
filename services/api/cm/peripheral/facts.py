"""An I²C chip's datasheet → PeripheralFacts (contracts.py). One model call (task PER) over the located pages, then
every claim is checked against the server's own text of the page it cites:

  * the quote must be on that page (the same text/table checks as the microcontroller path, citations.py), and
  * the value must be IN the quote: an address 0x60 needs "0x60" in its quote, a 1 MHz clock needs "1 MHz" or
    "1,000,000", a "+1" offset needs "PERIOD + 1", a write of 0x01 to MODE needs "MODE" and "0x01".

A claim that fails is dropped and named in `dropped`; the planner then says what is missing instead of guessing.
No device names, addresses or registers are written in this file.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel

from cm import llm, prompts
from cm.contracts import Cite, PAddress, PCounter, PeripheralFacts, PPin, PRegister, PStep
from cm.datasheet.anchors import normalize
from cm.datasheet.citations import _table_ok, _text_ok

BUS_WORDS = re.compile(r"\b(I2C|I²C|IIC|TWI|two-wire)\b", re.I)
# a microcontroller's own datasheet describes its CPU; a bus chip's datasheet only mentions "a host microcontroller"
MCU_SIGNS = [re.compile(x, re.I) for x in (r"\bCPU\b", r"\binstruction set\b", r"\b(flash|program) memory\b", r"\bALU\b",
                                            r"\bSRAM\b", r"\binterrupt vectors?\b")]


def looks_like_peripheral(texts: list[str]) -> bool:
    """A register-programmed bus chip, not a microcontroller: its datasheet names an I²C interface and a register map,
    and doesn't describe a CPU / program memory. Decided from the datasheet's own text (never the schematic's)."""
    joined = "\n".join(texts)
    mcu = sum(bool(rx.search(joined)) for rx in MCU_SIGNS) >= 2
    from cm.datasheet.locate import SUMMARY_ROWS          # the supported MCU's own timer registers (TCCR1A, OCR1AL…)
    mcu = mcu or sum(bool(re.search(rf"\b{r}\b", joined)) for r in SUMMARY_ROWS) >= 3
    return bool(BUS_WORDS.search(joined)) and bool(re.search(r"\bregister", joined, re.I)) and not mcu


PAGE_WORDS = re.compile(r"\b(register|address|I2C|I²C|pin|equation|sequence|initiali[sz]ation|frequency|duty|"
                        r"timebase|clock)\b", re.I)


def peripheral_pages(texts: list[str], most: int = 12) -> list[int]:
    """The pages worth sending (1-based, in order): every page when the datasheet is short, else the ones that talk
    about registers, the address, pins, equations or the set-up sequence."""
    if len(texts) <= most:
        return list(range(1, len(texts) + 1))
    score = sorted(((len(PAGE_WORDS.findall(t)), i + 1) for i, t in enumerate(texts)), reverse=True)
    return sorted(p for n, p in score[:most] if n > 0)


# ---- what the model returns (strings for numbers; parsed and checked here) ----
class Q(BaseModel):
    quote: str
    page: int                       # subset page, 1-based


class MAddr(Q):
    value: str
    strap_pin: Optional[str] = None
    strap_level: Literal["low", "high", "none"] = "none"


class MReg(Q):
    name: str
    address: str
    access: Literal["R", "W", "R/W"]
    reset: Optional[str] = None


class MPin(Q):
    number: str
    name: str
    direction: Literal["input", "output", "io", "power", "nc"]


class MCounter(BaseModel):
    clock_hz: str
    clock: Q
    period_name: str
    period_regs: list[str]
    period_offset: str
    freq: Q
    compare_name: str
    compare_regs: list[str]
    compare_offset: str
    duty: Q
    byte_order: Literal["little", "big", "unknown"] = "unknown"
    order: Optional[Q] = None
    f_min_hz: Optional[str] = None
    f_max_hz: Optional[str] = None
    range: Optional[Q] = None
    tolerance_pct: Optional[str] = None
    tolerance: Optional[Q] = None


class MStep(Q):
    op: Literal["read", "write"]
    reg: str
    value: Optional[str] = None     # "0x01", or PERIOD[0] / COMPARE[1] for a byte of a computed value
    expect: Optional[str] = None
    mask: Optional[str] = None


class PerOut(BaseModel):
    device: str
    device_q: Q
    bus: Literal["i2c", "spi", "other"]
    addresses: list[MAddr]
    registers: list[MReg]
    pins: list[MPin]
    output_pins: list[str]
    counter: Optional[MCounter] = None
    sequence: list[MStep]


# ---- checks ----
def _int(s: str | None) -> int | None:
    if s is None:
        return None
    s = s.strip().lower().replace("_", "")
    m = re.fullmatch(r"(0x[0-9a-f]+|[0-9a-f]+h|0b[01]+|\d+)", s)
    if not m:
        return None
    return int(s[:-1], 16) if s.endswith("h") and not s.startswith("0x") else int(s, 0)


def _num(s: str | None) -> float | None:
    if s is None:
        return None
    m = re.fullmatch(r"\s*([\d,]*\.?\d+)\s*(g|m|k)?(hz)?\s*", s.strip().lower())
    if not m:
        return None
    return float(m.group(1).replace(",", "")) * {"g": 1e9, "m": 1e6, "k": 1e3, None: 1}[m.group(2)]


def _forms(v: int) -> list[str]:
    return [f"0x{v:02x}", f"0x{v:x}", f"{v:02x}h", str(v)]


def has_int(quote: str, v: int) -> bool:
    q = normalize(quote).lower()
    return any(re.search(rf"(?<![0-9a-z]){re.escape(f)}(?![0-9a-z])", q) for f in _forms(v))


def has_freq(quote: str, hz: float) -> bool:
    """Any number in the quote, with its unit, equal to hz ("1 MHz", "1,000,000", "1.00 MHz")."""
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(GHz|MHz|kHz|Hz)?", normalize(quote), re.I):
        v = float(m.group(1).replace(",", "")) * {"ghz": 1e9, "mhz": 1e6, "khz": 1e3, "hz": 1, None: 1}[
            (m.group(2) or "").lower() or None]
        if abs(v - hz) <= 1e-9 * max(1.0, hz):
            return True
    return False


def has_word(quote: str, word: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word.upper())}(?![A-Za-z0-9_])", normalize(quote).upper()) is not None


def offset_in(quote: str, name: str, off: int) -> bool:
    """`(PERIOD + 1)` for off=1; for off=0 the name must appear with no `+ n` after it."""
    q = normalize(quote).upper()
    m = re.search(rf"\b{re.escape(name.upper())}\b\s*(\+\s*(\d))?", q)
    if not m:
        return False
    return int(m.group(2) or 0) == off


def shared_symbol(eq: str, clock_quote: str) -> bool:
    """The equation names the timebase by a symbol ("fOSC", "f_CLK", "Fosc") that the clock's own quote also names
    ("Internal 4 MHz oscillator (fOSC)"): the equation and the clock value are tied by the datasheet's words."""
    sym = lambda t: {m.upper() for m in re.findall(r"\b[fF]_?[A-Za-z]{2,8}\b", normalize(t))}
    return bool(sym(eq) & sym(clock_quote))


LOW_WORDS = ("GND", "LOW", "VSS", "0V", "0 V", "GROUND")
HIGH_WORDS = ("VDD", "VCC", "HIGH", "VIO", "+5V", "3V3")


class Checker:
    def __init__(self, texts: list[str], orig_pages: list[int]):
        self.texts, self.orig = texts, orig_pages
        self.dropped: list[str] = []

    def cite(self, q: Q | None, section: str) -> Cite | None:
        """Cite with the ORIGINAL page if the quote is on the subset page it names, else None."""
        if q is None or not isinstance(q.page, int) or not 1 <= q.page <= len(self.texts):
            return None
        page = self.texts[q.page - 1]
        if _text_ok(q.quote, page):
            ev = "text"
        elif _table_ok(q.quote, page):
            ev = "table"
        else:
            return None
        return Cite(doc="datasheet", page=self.orig[q.page - 1], section=section, quote=q.quote, verified=True,
                    evidence=ev, page_reported_by_client=True)

    def drop(self, what: str) -> None:
        self.dropped.append(what[:120])


NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")


def check(out: PerOut, texts: list[str], orig_pages: list[int]) -> PeripheralFacts | None:
    """Model answer → facts that survived the checks. None when even the device name isn't cited."""
    ck = Checker(texts, orig_pages)
    dev = re.sub(r"[^A-Za-z0-9 _.\-]", "", out.device).strip()[:40]
    dcite = ck.cite(out.device_q, "Device")
    if not dev or dcite is None or dev.upper().replace(" ", "") not in normalize(out.device_q.quote).upper().replace(" ", ""):
        return None
    if out.bus != "i2c":
        ck.drop(f"bus {out.bus}: only I²C chips are supported")

    regs: dict[str, PRegister] = {}
    for r in out.registers:
        a, rst = _int(r.address), _int(r.reset)
        c = ck.cite(r, "Register map")
        if not NAME.match(r.name) or a is None or a > 255 or c is None or not has_word(r.quote, r.name) or not has_int(r.quote, a):
            ck.drop(f"register {r.name} @ {r.address}")
            continue
        if rst is not None and (rst > 255 or not has_int(r.quote, rst)):
            rst = None                                          # the reset value isn't in the quote: unknown
        regs[r.name.upper()] = PRegister(name=r.name.upper(), address=a, access=r.access, reset=rst, cite=c)

    pins: dict[str, PPin] = {}
    for p in out.pins:
        c = ck.cite(p, "Pin description")
        if not NAME.match(p.name) or not re.fullmatch(r"[0-9A-Za-z]{1,4}", p.number) or c is None \
                or not has_word(p.quote, p.name) or not has_word(p.quote, p.number):
            ck.drop(f"pin {p.number} {p.name}")
            continue
        pins[p.name.upper()] = PPin(number=p.number, name=p.name.upper(), direction=p.direction, cite=c)

    addrs: list[PAddress] = []
    for a in out.addresses:
        v = _int(a.value)
        c = ck.cite(a, "I²C address")
        ok = v is not None and 0x08 <= v <= 0x77 and c is not None and has_int(a.quote, v)
        strap = a.strap_pin.upper() if a.strap_pin and a.strap_level != "none" else None
        if ok and strap:
            words = LOW_WORDS if a.strap_level == "low" else HIGH_WORDS
            # the level word and the address are in the quote; the strap pin is named in it or on the same page
            # (a table row "Connected to VDD | 0x2D" under a heading that names A0)
            page = ck.texts[a.page - 1] if 1 <= a.page <= len(ck.texts) else ""
            ok = strap in pins and (has_word(a.quote, strap) or has_word(page, strap)) \
                and any(w in normalize(a.quote).upper() for w in words)
        if not ok:
            ck.drop(f"address {a.value}" + (f" ({a.strap_pin}={a.strap_level})" if a.strap_pin else ""))
            continue
        addrs.append(PAddress(value=v, strap_pin=strap, strap_level=a.strap_level if strap else None, cite=c))

    outs = [o.upper() for o in out.output_pins if o.upper() in pins and pins[o.upper()].direction in ("output", "io")]
    for o in out.output_pins:
        if o.upper() not in outs:
            ck.drop(f"output pin {o}")

    counter = _counter(out.counter, regs, ck) if out.counter else None
    if out.counter is None:
        ck.drop("frequency/duty equations: none found")

    steps: list[PStep] = []
    for s in out.sequence:
        st = _step(s, regs, counter, ck)
        if st is None:
            # a write that can't be checked leaves a hole in what the chip is told: the sequence isn't usable
            what = " ".join(x for x in (s.op, s.reg, s.value or s.expect) if x)
            ck.drop(f"step '{what}': its line (p{s.page}: \"{s.quote[:80]}\") doesn't check out against the page")
            steps = []
            break
        steps.append(st)
    return PeripheralFacts(device=dev, device_cite=dcite, bus="i2c", addresses=addrs, registers=list(regs.values()),
                           pins=list(pins.values()), output_pins=outs, counter=counter, sequence=steps,
                           dropped=ck.dropped)


def _counter(m: MCounter, regs: dict[str, PRegister], ck: Checker) -> PCounter | None:
    clk = _num(m.clock_hz)
    cc, fc, dc = ck.cite(m.clock, "Timebase"), ck.cite(m.freq, "Waveform equations"), ck.cite(m.duty, "Waveform equations")
    po, co = _int(m.period_offset), _int(m.compare_offset)
    pr = [r.upper() for r in m.period_regs]
    cr = [r.upper() for r in m.compare_regs]
    problems = []
    if clk is None or cc is None or not has_freq(m.clock.quote, clk):
        problems.append("timebase clock")
    if fc is None or po is None or po > 2 or not offset_in(m.freq.quote, m.period_name, po) \
            or (clk is not None and not has_freq(m.freq.quote, clk) and not shared_symbol(m.freq.quote, m.clock.quote)):
        problems.append("frequency equation")
    if dc is None or co is None or co > 2 or not offset_in(m.duty.quote, m.compare_name, co) \
            or not has_word(m.duty.quote, m.period_name):
        problems.append("duty equation")
    if not pr or not cr or len(pr) > 4 or len(cr) > 4 or any(r not in regs for r in pr + cr):
        problems.append("period/compare registers")
    # which register holds which byte: an explicit byte-order statement, or each register's own "bits 7:0" cite
    big = m.byte_order == "big"
    oc = ck.cite(m.order, "Byte order") if m.order else None
    stated = oc is not None and (("big" if big else "little") in normalize(m.order.quote).lower()
                                 or ("high byte" if big else "low byte") in normalize(m.order.quote).lower())

    def bits_ok(names: list[str]) -> bool:            # names are low byte first, whatever the bus order
        for j, n in enumerate(names):
            if n not in regs or f"{8 * j + 7}:{8 * j}" not in normalize(regs[n].cite.quote or "").replace(" ", ""):
                return False
        return True

    if len(pr) > 1 or len(cr) > 1:
        if m.byte_order == "unknown" or not (stated or (bits_ok(pr) and bits_ok(cr))):
            problems.append("byte order of the period/compare registers")
    if problems:
        for p in problems:
            ck.drop(p)
        return None
    fmin, fmax = _num(m.f_min_hz), _num(m.f_max_hz)
    rc = ck.cite(m.range, "Frequency range") if m.range else None
    if rc is None or fmin is None or fmax is None or not (has_freq(m.range.quote, fmin) and has_freq(m.range.quote, fmax)):
        fmin = fmax = None
        rc = None
    tol = _num(m.tolerance_pct)
    tc = ck.cite(m.tolerance, "Timebase tolerance") if m.tolerance else None
    if tc is None or tol is None or not re.search(rf"{re.escape(m.tolerance_pct.strip().rstrip('%'))}\s*%", normalize(m.tolerance.quote)):
        tol = None
    return PCounter(clock_hz=clk, clock_cite=cc, period_regs=pr, period_offset=po, freq_cite=fc, compare_regs=cr,
                    compare_offset=co, duty_cite=dc, big_endian=big, f_min_hz=fmin, f_max_hz=fmax, range_cite=rc,
                    tolerance_pct=tol)


BIT_DEF = [re.compile(r"\bbit\s*(\d)\s*[:=]?\s*([A-Z][A-Z0-9_]*)\b", re.I),        # "bit0 READY", "Bit 1: ACTIVE"
           re.compile(r"\b([A-Z][A-Z0-9_]*)\s*\(\s*bit\s*(\d)\s*\)", re.I)]         # "READY (bit 0)"


def bit_names(*quotes: str) -> dict[str, int]:
    """Bit name → position, as the datasheet's own text states them (the register's row, the step's line)."""
    out: dict[str, int] = {}
    for q in quotes:
        t = normalize(q or "")
        for m in BIT_DEF[0].finditer(t):
            out.setdefault(m.group(2).upper(), int(m.group(1)))
        for m in BIT_DEF[1].finditer(t):
            out.setdefault(m.group(1).upper(), int(m.group(2)))
    out.pop("BIT", None)
    return {k: v for k, v in out.items() if v <= 7}


def bits_expected(step_quote: str, names: dict[str, int]) -> tuple[int, int] | None:
    """(mask, value) a read step's own words state, by bit name: "READY=1, ACTIVE=1, ERROR=0", "READY bit = 1",
    "confirm READY (bit 0) is set", "BUSY is clear". None when the line names no known bit with a level."""
    q = normalize(step_quote).upper()
    mask = val = 0
    for name, pos in names.items():
        m = (re.search(rf"\b{name}\b(?:\s*\(\s*BIT\s*\d\s*\))?(?:\s+BIT)?\s*(?:=|==|IS)\s*([01]|SET|HIGH|CLEAR(?:ED)?|LOW)\b", q)
             or re.search(rf"\b{name}\b(?:\s*\(\s*BIT\s*\d\s*\))?[^.;,]{{0,20}}?\bIS\s+(SET|CLEAR(?:ED)?|HIGH|LOW)\b", q))
        if m:
            mask |= 1 << pos
            if m.group(1) in ("1", "SET", "HIGH"):
                val |= 1 << pos
    return (mask, val) if mask else None


def _step(s: MStep, regs: dict[str, PRegister], counter: PCounter | None, ck: Checker) -> PStep | None:
    """A checked step, or None when a WRITE can't be checked (that breaks the sequence). A read whose expected
    value isn't in its line is kept without the check (and the run says so): it changes nothing on the chip."""
    reg = regs.get(re.split(r"[.\[]", s.reg.strip())[0].upper())        # "CONTROL.APPLY" → CONTROL
    c = ck.cite(s, "Initialization sequence")
    if reg is None or c is None or not (has_word(s.quote, reg.name) or has_int(s.quote, reg.address)):
        return None
    if s.op == "read":
        if reg.access == "W":
            return None
        exp = _int(s.expect) if s.expect else None
        mask = (_int(s.mask) if s.mask else None) or 0xFF
        if exp is not None and exp <= 255 and has_int(s.quote, exp):
            return PStep(op="read", reg=reg.name, expect=exp, mask=mask if 1 <= mask <= 255 else 0xFF, cite=c)
        named = bits_expected(s.quote, bit_names(reg.cite.quote or "", s.quote))
        if named:                                     # the expectation in the datasheet's own words, by bit name
            return PStep(op="read", reg=reg.name, expect=named[1], mask=named[0], cite=c)
        if exp is not None:
            ck.drop(f"expected value of 'read {reg.name}' ({s.expect}) isn't in its line: the read is kept, not checked")
        return PStep(op="read", reg=reg.name, cite=c)
    if reg.access == "R":
        return None
    v = (s.value or "").strip().upper().replace(" ", "")
    m = re.fullmatch(r"(PERIOD|COMPARE)\[([0-3])\]", v)
    if counter is not None and not m:
        # the datasheet's worked example writes a literal byte into a period/compare register ("PERIOD_L=0xE7"): that
        # byte belongs to the example's frequency, so the register gets the byte computed for THIS request instead
        for kind, names in (("PERIOD", counter.period_regs), ("COMPARE", counter.compare_regs)):
            if reg.name in names:
                m = re.fullmatch(r"(PERIOD|COMPARE)\[([0-3])\]", f"{kind}[{names.index(reg.name)}]")
    if m:
        if counter is None:
            return None
        names = counter.period_regs if m.group(1) == "PERIOD" else counter.compare_regs
        i = int(m.group(2))                            # byte i (0 = low) lives in names[i]: lists are low byte first
        if not 0 <= i < len(names) or names[i] != reg.name:
            return None
        return PStep(op="write", reg=reg.name, computed=f"{m.group(1)}[{i}]", cite=c)
    val = _int(v)
    if val is None or val > 255 or not has_int(s.quote, val):
        return None
    return PStep(op="write", reg=reg.name, value=val, cite=c)


def extract(subset: bytes, orig_pages: list[int], texts: list[str], run: llm.RunAccount, *, use_cache: bool = False
            ) -> PeripheralFacts | None:
    """One model call over the located pages (the PDF bytes, plus the server's own text of them)."""
    out, _ = llm.call("PER", [(subset, "application/pdf"), prompts.per_user(texts)], PerOut, model_key="datasheet",
                      run=run, system=prompts.PER_SYSTEM, use_cache=use_cache)
    return check(out, texts, orig_pages)
