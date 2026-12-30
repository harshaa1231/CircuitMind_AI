"""Generate the demo boards as KiCad schematics (DEMO_BOARDS.md). Reproducible: same input → same file.

    python scripts/gen_board.py demo_a [demo_b demo_c_mismatch demo_d_no_oc demo_e_no_mcu]
    → data/boards/<board>/board.kicad_sch

* Symbol definitions are COPIED from KiCad's own bundled libraries (KICAD_SYMBOLS, default: KiCad.app) into
  lib_symbols. No pin geometry is written by hand; derived symbols (ATmega328P-P extends ATmega48PV-10P) are flattened
  the way KiCad does when it places them.
* Layout for a VLM reader: A4, MCU in the middle, clock / reset / decoupling / ISP / output stage grouped around it,
  every pin a grid-snapped wire stub ending in a net label, power symbol or no-connect flag, 1.27 mm text.
* The output stage (U1 pin → R1 → WAVE_OUT → C1 → GND, and J2) is drawn with REAL wires and a junction, so a parse
  has to trace at least one wire path; nets elsewhere use labels (DEMO_BOARDS.md "every net gets a label").
* B–E are one-change variants of A (DEMO_BOARDS.md): B moves PWM_OUT to pin 5, C sets the value ATmega328-PU,
  D moves PWM_OUT to pin 4, E is an NE555 astable with no MCU.
Known library fact: ATmega328P-P's pin 22 (GND) is hidden and stacked on pin 8 in KiCad's library; it is kept as is.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kicad_sexpr import S, Sym, dumps, find, find_all, loads  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KICAD_SYMBOLS = Path(os.environ.get("KICAD_SYMBOLS", str(Path.home() / "Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols")))
STUB = 5.08
FONT = [Sym("font"), [Sym("size"), 1.27, 1.27]]
_LIBS: dict[str, dict] = {}


def _lib(name: str) -> dict:
    if name not in _LIBS:
        _LIBS[name] = {s[1]: s for s in find_all(loads((KICAD_SYMBOLS / f"{name}.kicad_sym").read_text()), "symbol")}
    return _LIBS[name]


def lib_symbol(lib_id: str) -> list:
    """The library symbol, flattened if it `extends` a parent (parent units + the child's own properties)."""
    lib, name = lib_id.split(":")
    syms = _lib(lib)
    s = syms[name]
    ext = find(s, "extends")
    if ext:
        parent = lib_symbol(f"{lib}:{ext[1]}")
        props = find_all(s, "property")
        flat = [e for e in parent if not (isinstance(e, list) and e and e[0] == "property")]
        flat = [e if not (isinstance(e, list) and e and e[0] == "symbol") else
                [e[0], e[1].replace(ext[1], name, 1), *e[2:]] for e in flat]
        # keep the parent's flags, then the child's properties, then the units
        head = [e for e in flat[:2]]
        flags = [e for e in flat[2:] if not (isinstance(e, list) and e[0] in ("symbol", "embedded_fonts"))]
        units = [e for e in flat[2:] if isinstance(e, list) and e[0] in ("symbol", "embedded_fonts")]
        out = head + flags + props + units
        out[1] = name
        return out
    return s


def pins_of(sym: list) -> dict[str, dict]:
    out = {}
    for u in find_all(sym, "symbol"):
        for p in find_all(u, "pin"):
            at = find(p, "at")
            out[str(find(p, "number")[1])] = {"x": at[1], "y": at[2], "angle": at[3], "name": find(p, "name")[1]}
    return out


class Sheet:
    def __init__(self, board: str, title: str, glob: set[str] | None = None, inst_path: str | None = None):
        self.board = board
        self.root = str(uuid.uuid5(uuid.NAMESPACE_URL, f"circuitmind/{board}"))
        self.title = title
        self.items: list[list] = []
        self.libs: dict[str, list] = {}
        self.n = 0
        self.pwr = 0
        self.glob = glob or set()                 # net names drawn as GLOBAL labels (they cross sheets)
        self.inst_path = inst_path or f"/{self.root}"   # symbol instance path; a sub-sheet uses /<root>/<sheet block>

    def uid(self) -> str:
        self.n += 1
        return str(uuid.uuid5(uuid.UUID(self.root), str(self.n)))

    # -- primitives --
    def wire(self, a, b):
        self.items.append(S("wire", S("pts", S("xy", *map(_r, a)), S("xy", *map(_r, b))),
                            S("stroke", S("width", 0), S("type", Sym("default"))), S("uuid", self.uid())))

    def junction(self, p):
        self.items.append(S("junction", S("at", *map(_r, p)), S("diameter", 0), S("color", 0, 0, 0, 0), S("uuid", self.uid())))

    def no_connect(self, p):
        self.items.append(S("no_connect", S("at", *map(_r, p)), S("uuid", self.uid())))

    def label(self, name: str, p, angle: int):
        just = {0: ["left", "bottom"], 180: ["right", "bottom"], 90: ["left", "bottom"], 270: ["right", "bottom"]}[angle]
        if name in self.glob:
            self.items.append(S("global_label", name, S("shape", Sym("passive")), S("at", _r(p[0]), _r(p[1]), angle),
                                S("fields_autoplaced", Sym("yes")),
                                S("effects", FONT, S("justify", *map(Sym, ["left" if angle in (0, 90) else "right"]))),
                                S("uuid", self.uid()),
                                S("property", "Intersheetrefs", "${INTERSHEET_REFS}", S("at", _r(p[0]), _r(p[1]), 0),
                                  S("effects", FONT, S("hide", Sym("yes"))))))
            return
        self.items.append(S("label", name, S("at", _r(p[0]), _r(p[1]), angle), S("fields_autoplaced", Sym("yes")),
                            S("effects", FONT, S("justify", *map(Sym, just))), S("uuid", self.uid())))

    # -- symbols --
    def place(self, lib_id: str, ref: str, value: str, at, rot: int = 0, show_value=True, value_at=None, ref_at=None) -> dict:
        sym = lib_symbol(lib_id)
        if lib_id not in self.libs:
            node = [Sym("symbol"), lib_id, *sym[2:]]
            self.libs[lib_id] = node
        X, Y = at
        props = []
        for p in find_all(sym, "property"):
            key = p[1]
            pa = find(p, "at")
            px, py = X + pa[1], Y - pa[2]
            if key == "Value" and value_at is not None:
                px, py = value_at
            if key == "Reference" and ref_at is not None:
                px, py = ref_at
            val = ref if key == "Reference" else value if key == "Value" else p[2]
            # power symbols (#PWR/#FLG) hide only their reference: the VALUE ("VCC", "GND") is what a reader must see
            hide = key not in ("Reference", "Value") or (key == "Value" and not show_value) or (key == "Reference" and ref.startswith("#"))
            eff = S("effects", FONT, *( [S("hide", Sym("yes"))] if hide else []))
            props.append(S("property", key, val, S("at", _r(px), _r(py), pa[3] if len(pa) > 3 else 0), eff))
        pins = pins_of(sym)
        node = S("symbol", S("lib_id", lib_id), S("at", _r(X), _r(Y), rot), S("unit", 1),
                 S("exclude_from_sim", Sym("no")), S("in_bom", Sym("no" if ref.startswith("#") else "yes")),
                 S("on_board", Sym("yes")), S("dnp", Sym("no")), S("uuid", self.uid()), *props,
                 *[S("pin", num, S("uuid", self.uid())) for num in pins],
                 S("instances", S("project", "board", S("path", self.inst_path, S("reference", ref), S("unit", 1)))))
        self.items.append(node)
        assert rot == 0, "only unrotated placement is used"
        return {num: {"pos": (X + p["x"], Y - p["y"]), "out": _outward(p["angle"]), "name": p["name"]} for num, p in pins.items()}

    def power(self, kind: str, p, rot: int = 0):
        self.pwr += 1
        ref = f"#PWR{self.pwr:02d}" if kind != "PWR_FLAG" else f"#FLG{self.pwr:02d}"
        self.place(f"power:{kind}", ref, kind, p)
        if rot:
            self.items[-1][2][3] = rot          # (at x y rot): power symbols are rotation-invariant at their pin

    # -- pin helpers --
    def stub(self, pin: dict, length: float = STUB):
        (x, y), (dx, dy) = pin["pos"], pin["out"]
        end = (x + dx * length, y + dy * length)
        self.wire((x, y), end)
        return end

    def to_label(self, pin: dict, net: str, length: float = STUB):
        end = self.stub(pin, length)
        self.label(net, end, _label_angle(pin["out"]))

    def to_power(self, pin: dict, kind: str, length: float = STUB):
        end = self.stub(pin, length)
        self.power(kind, end)

    def nc(self, pin: dict):
        self.no_connect(pin["pos"])

    def write(self, path: Path):
        doc = S("kicad_sch", S("version", 20250114), S("generator", "eeschema"), S("generator_version", "9.0"),
                S("uuid", self.root), S("paper", "A4"),
                S("title_block", S("title", self.title), S("company", "CircuitMind demo board (generated by scripts/gen_board.py)")),
                S("lib_symbols", *self.libs.values()), *self.items,
                S("sheet_instances", S("path", "/", S("page", "1"))), S("embedded_fonts", Sym("no")))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps(doc) + "\n")


def _r(v: float) -> float:
    return round(v, 4)


def _outward(angle: int) -> tuple[int, int]:
    """Screen direction pointing AWAY from the body at a pin tip (lib angle = direction from tip into the body)."""
    return {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}[int(angle)]


def _label_angle(out) -> int:
    return {(-1, 0): 180, (1, 0): 0, (0, -1): 90, (0, 1): 270}[out]


# ------------------------------------------------------------------------------------------------- boards A–D
MCU_LABELS = {"1": "RESET", "9": "XTAL1", "10": "XTAL2", "17": "MOSI", "18": "MISO", "19": "SCK", "23": "BTN_MODE"}


def mcu_board(board: str) -> Sheet:
    out_pin = {"demo_b": "5", "demo_d_no_oc": "4"}.get(board, "15")
    part = "ATmega328-PU" if board == "demo_c_mismatch" else "ATmega328P-PU"
    sh = Sheet(board, {"demo_a": "Demo A: 1 kHz output on D9 (OC1A)", "demo_b": "Demo B: output on D3 (OC2B)",
                       "demo_c_mismatch": "Demo C: identity check", "demo_d_no_oc": "Demo D: output on D2 (no OC)"}[board])
    U = sh.place("MCU_Microchip_ATmega:ATmega328P-P", "U1", part, (139.7, 101.6), value_at=(129.54, 141.0))
    # power: VCC (7) + AVCC (20) joined on top to one VCC symbol; GND (8, with hidden stacked 22) to GND
    a, b = sh.stub(U["7"]), sh.stub(U["20"])
    sh.wire(a, b)
    sh.wire(a, (a[0], a[1] - 2.54))
    sh.junction(a)
    sh.power("VCC", (a[0], a[1] - 2.54))
    sh.to_power(U["8"], "GND")
    sh.to_label(U["21"], "AREF")
    for num, net in MCU_LABELS.items():
        sh.to_label(U[num], net)
    for num, pin in U.items():
        if num not in MCU_LABELS and num not in ("7", "8", "20", "21", "22", out_pin):
            sh.nc(pin)
    # output stage, real wires: U1.out → R1 → node WAVE_OUT → C1 → GND, and J2
    # the output stage stays where board A has it (R1 top at pin 15's height); a moved drive pin (B: pin 5, D: pin 4)
    # is routed to it with an L-shaped wire in a lane past the end of the pin labels, so no net can merge
    p = U[out_pin]["pos"]
    xr, y_stage = 185.42, U["15"]["pos"][1]
    R1 = sh.place("Device:R", "R1", "1k", (xr, y_stage + 3.81))
    if p[1] == y_stage:
        sh.wire(p, R1["1"]["pos"])
        sh.label("PWM_OUT", (p[0] + 7.62, p[1]), 0)
    else:
        lane = 175.26
        sh.wire(p, (lane, p[1]))
        sh.wire((lane, p[1]), (lane, y_stage))
        sh.wire((lane, y_stage), R1["1"]["pos"])
        sh.label("PWM_OUT", (p[0] + 7.62, p[1]), 0)
    node = (xr, R1["2"]["pos"][1] + 7.62)
    sh.wire(R1["2"]["pos"], node)
    C1 = sh.place("Device:C", "C1", "100n", (xr, node[1] + 7.62 + 3.81))
    sh.wire(node, C1["1"]["pos"])
    sh.to_power(C1["2"], "GND")
    J2 = sh.place("Connector_Generic:Conn_01x02", "J2", "OUT", (xr + 25.4 + 5.08, node[1]))
    sh.wire(node, J2["1"]["pos"])
    sh.junction(node)
    sh.label("WAVE_OUT", (node[0] + 5.08, node[1]), 0)
    j2b = J2["2"]["pos"]
    sh.wire(j2b, (j2b[0] - 5.08, j2b[1]))
    sh.wire((j2b[0] - 5.08, j2b[1]), (j2b[0] - 5.08, j2b[1] + 5.08))
    sh.power("GND", (j2b[0] - 5.08, j2b[1] + 5.08))
    # clock: Y1 between XTAL1/XTAL2 + load caps C2/C3 to GND (left of U1)
    Y1 = sh.place("Device:Crystal", "Y1", "16MHz", (83.82, 96.52))
    sh.to_label(Y1["1"], "XTAL1")
    sh.to_label(Y1["2"], "XTAL2")
    for ref, x, net in (("C2", 71.12, "XTAL1"), ("C3", 96.52, "XTAL2")):
        C = sh.place("Device:C", ref, "22p", (x, 116.84))
        sh.to_label(C["1"], net)
        sh.to_power(C["2"], "GND")
    # reset pull-up R2 (VCC → RESET)
    R2 = sh.place("Device:R", "R2", "10k", (63.5, 63.5))
    sh.to_power(R2["1"], "VCC")
    sh.to_label(R2["2"], "RESET")
    # decoupling C4 (pin 7), C5 (AVCC pin 20), C6 (AREF)
    for ref, x, top in (("C4", 83.82, "VCC"), ("C5", 96.52, "VCC"), ("C6", 109.22, "AREF")):
        C = sh.place("Device:C", ref, "100n", (x, 63.5))
        sh.to_power(C["1"], "VCC") if top == "VCC" else sh.to_label(C["1"], top)
        sh.to_power(C["2"], "GND")
    # ISP header J1 (top right): 1 MISO 2 VCC 3 SCK 4 MOSI 5 RESET 6 GND
    J1 = sh.place("Connector_Generic:Conn_02x03_Odd_Even", "J1", "ISP", (215.9, 45.72))
    for num, net in (("1", "MISO"), ("3", "SCK"), ("4", "MOSI"), ("5", "RESET")):
        sh.to_label(J1[num], net)
    sh.to_power(J1["2"], "VCC")
    sh.to_power(J1["6"], "GND")
    # mode button SW1 (BTN_MODE → GND), bottom right
    SW = sh.place("Switch:SW_Push", "SW1", "MODE", (205.74, 137.16))
    sh.to_label(SW["1"], "BTN_MODE")
    sh.to_power(SW["2"], "GND")
    # PWR_FLAGs on VCC and GND (no regulator on the sheet), bottom left
    sh.power("VCC", (55.88, 139.7))
    sh.wire((55.88, 139.7), (55.88, 147.32))
    sh.wire((55.88, 147.32), (60.96, 147.32))
    sh.power("PWR_FLAG", (60.96, 147.32))
    sh.power("PWR_FLAG", (76.2, 142.24))
    sh.wire((76.2, 142.24), (76.2, 147.32))
    sh.power("GND", (76.2, 147.32))
    return sh


# ------------------------------------------------------------------------------- board A as a 3-sheet hierarchy
CROSS = {"PWM_OUT", "XTAL1", "XTAL2"}        # the nets that cross sheets (global labels); VCC/GND are power symbols


def three_sheet_board():
    """Board A split into MCU / output RC / power + clock sheets under one root (DEMO_BOARDS.md demo_a3). Same parts,
    values and nets as board A, so its KiCad netlist must equal board A's table."""
    board = "demo_a3"
    root = str(uuid.uuid5(uuid.NAMESPACE_URL, f"circuitmind/{board}"))
    blocks = [("MCU", "mcu.kicad_sch"), ("Output RC", "output.kicad_sch"), ("Power and clock", "power.kicad_sch")]
    uuids = [str(uuid.uuid5(uuid.UUID(root), f"block/{n}")) for n, _ in blocks]
    sheets = [Sheet(f"{board}/{f}", f"Demo A3: {n}", glob=CROSS, inst_path=f"/{root}/{u}") for (n, f), u in zip(blocks, uuids)]
    mcu, out, pwr = sheets
    # --- MCU sheet: U1 with its decoupling, reset, ISP header, mode button and PWR_FLAGs
    U = mcu.place("MCU_Microchip_ATmega:ATmega328P-P", "U1", "ATmega328P-PU", (139.7, 101.6), value_at=(129.54, 141.0))
    a, b = mcu.stub(U["7"]), mcu.stub(U["20"])
    mcu.wire(a, b)
    mcu.wire(a, (a[0], a[1] - 2.54))
    mcu.junction(a)
    mcu.power("VCC", (a[0], a[1] - 2.54))
    mcu.to_power(U["8"], "GND")
    mcu.to_label(U["21"], "AREF")
    for num, net in MCU_LABELS.items():
        mcu.to_label(U[num], net)
    mcu.to_label(U["15"], "PWM_OUT")
    for num, pin in U.items():
        if num not in MCU_LABELS and num not in ("7", "8", "20", "21", "22", "15"):
            mcu.nc(pin)
    R2 = mcu.place("Device:R", "R2", "10k", (63.5, 63.5))
    mcu.to_power(R2["1"], "VCC")
    mcu.to_label(R2["2"], "RESET")
    for ref, x, top in (("C4", 83.82, "VCC"), ("C5", 96.52, "VCC"), ("C6", 109.22, "AREF")):
        C = mcu.place("Device:C", ref, "100n", (x, 63.5))
        mcu.to_power(C["1"], "VCC") if top == "VCC" else mcu.to_label(C["1"], top)
        mcu.to_power(C["2"], "GND")
    J1 = mcu.place("Connector_Generic:Conn_02x03_Odd_Even", "J1", "ISP", (215.9, 45.72))
    for num, net in (("1", "MISO"), ("3", "SCK"), ("4", "MOSI"), ("5", "RESET")):
        mcu.to_label(J1[num], net)
    mcu.to_power(J1["2"], "VCC")
    mcu.to_power(J1["6"], "GND")
    SW = mcu.place("Switch:SW_Push", "SW1", "MODE", (205.74, 137.16))
    mcu.to_label(SW["1"], "BTN_MODE")
    mcu.to_power(SW["2"], "GND")
    mcu.power("VCC", (55.88, 139.7))
    mcu.wire((55.88, 139.7), (55.88, 147.32))
    mcu.wire((55.88, 147.32), (60.96, 147.32))
    mcu.power("PWR_FLAG", (60.96, 147.32))
    mcu.power("PWR_FLAG", (76.2, 142.24))
    mcu.wire((76.2, 142.24), (76.2, 147.32))
    mcu.power("GND", (76.2, 147.32))
    # --- output sheet: PWM_OUT (global) → R1 → WAVE_OUT node → C1 → GND, and J2
    R1 = out.place("Device:R", "R1", "1k", (101.6, 80.01))
    out.to_label(R1["1"], "PWM_OUT")
    node = (101.6, R1["2"]["pos"][1] + 7.62)
    out.wire(R1["2"]["pos"], node)
    C1 = out.place("Device:C", "C1", "100n", (101.6, node[1] + 7.62 + 3.81))
    out.wire(node, C1["1"]["pos"])
    out.to_power(C1["2"], "GND")
    J2 = out.place("Connector_Generic:Conn_01x02", "J2", "OUT", (101.6 + 30.48, node[1]))
    out.wire(node, J2["1"]["pos"])
    out.junction(node)
    out.label("WAVE_OUT", (node[0] + 5.08, node[1]), 0)
    j2b = J2["2"]["pos"]
    out.wire(j2b, (j2b[0] - 5.08, j2b[1]))
    out.wire((j2b[0] - 5.08, j2b[1]), (j2b[0] - 5.08, j2b[1] + 5.08))
    out.power("GND", (j2b[0] - 5.08, j2b[1] + 5.08))
    # --- power + clock sheet: Y1 and its load caps on XTAL1/XTAL2 (global)
    Y1 = pwr.place("Device:Crystal", "Y1", "16MHz", (101.6, 80.01))
    pwr.to_label(Y1["1"], "XTAL1")
    pwr.to_label(Y1["2"], "XTAL2")
    for ref, x, net in (("C2", 88.9, "XTAL1"), ("C3", 114.3, "XTAL2")):
        C = pwr.place("Device:C", ref, "22p", (x, 100.33))
        pwr.to_label(C["1"], net)
        pwr.to_power(C["2"], "GND")
    return root, list(zip(blocks, uuids, sheets))


def write_root(path: Path, root: str, children) -> None:
    items = []
    for k, ((name, fname), u, _) in enumerate(children):
        x, y = 40.0 + k * 60.0, 60.0
        items.append(S("sheet", S("at", x, y), S("size", 40.0, 25.0), S("exclude_from_sim", Sym("no")),
                       S("in_bom", Sym("yes")), S("on_board", Sym("yes")), S("dnp", Sym("no")),
                       S("fields_autoplaced", Sym("yes")), S("stroke", S("width", 0.1524), S("type", Sym("solid"))),
                       S("fill", S("color", 0, 0, 0, 0.0)), S("uuid", u),
                       S("property", "Sheetname", name, S("at", x, y - 0.7, 0), S("effects", FONT, S("justify", Sym("left"), Sym("bottom")))),
                       S("property", "Sheetfile", fname, S("at", x, y + 25.6, 0), S("effects", FONT, S("justify", Sym("left"), Sym("top")))),
                       S("instances", S("project", "board", S("path", f"/{root}", S("page", str(k + 2)))))))
    doc = S("kicad_sch", S("version", 20250114), S("generator", "eeschema"), S("generator_version", "9.0"),
            S("uuid", root), S("paper", "A4"),
            S("title_block", S("title", "Demo A3: board A as three sheets"), S("company", "CircuitMind demo board (generated by scripts/gen_board.py)")),
            S("lib_symbols"), *items, S("sheet_instances", S("path", "/", S("page", "1"))), S("embedded_fonts", Sym("no")))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(doc) + "\n")


# ------------------------------------------------------------------------------------------------- board E (NE555)
def ne555_board() -> Sheet:
    sh = Sheet("demo_e_no_mcu", "Demo E: NE555 astable (no programmable IC)")
    U = sh.place("Timer:NE555P", "U1", "NE555P", (139.7, 101.6))
    nets = {"1": "GND", "2": "TRIG", "3": "OUT", "4": "VCC", "5": "CV", "6": "TRIG", "7": "DIS", "8": "VCC"}
    for num, net in nets.items():
        if net in ("VCC", "GND"):
            sh.to_power(U[num], net)
        else:
            sh.to_label(U[num], net)
    for ref, val, x, top, bot in (("R1", "1k", 83.82, "VCC", "DIS"), ("R2", "10k", 96.52, "DIS", "TRIG")):
        R = sh.place("Device:R", ref, val, (x, 76.2))
        sh.to_power(R["1"], top) if top == "VCC" else sh.to_label(R["1"], top)
        sh.to_label(R["2"], bot)
    for ref, val, x, top in (("C1", "10n", 83.82, "TRIG"), ("C2", "10n", 96.52, "CV")):
        C = sh.place("Device:C", ref, val, (x, 121.92))
        sh.to_label(C["1"], top)
        sh.to_power(C["2"], "GND")
    sh.power("VCC", (55.88, 139.7))
    sh.wire((55.88, 139.7), (55.88, 147.32))
    sh.wire((55.88, 147.32), (60.96, 147.32))
    sh.power("PWR_FLAG", (60.96, 147.32))
    sh.power("PWR_FLAG", (76.2, 142.24))
    sh.wire((76.2, 142.24), (76.2, 147.32))
    sh.power("GND", (76.2, 147.32))
    return sh


# ------------------------------------------------------------------------------- a Nano-class board (EVAL.md Step 5a)
def nano_board() -> Sheet:
    """A design the system has never seen: ATmega328P-AU (TQFP-32) as IC1, CH340G USB-serial, mini-USB, the output on
    D10 (PB2, OC1B) through 2.2 k + 47 nF (fc 1.54 kHz) to AUDIO_OUT, an LED on D13, a button on D2, 16 MHz crystal.
    Net names differ from boards A-E on purpose (OSC_IN/OSC_OUT, NRST, PWM10, AUDIO_OUT). Connections by labels."""
    sh = Sheet("demo_nano", "Nano-class board: ATmega328P-AU + CH340G")
    U = sh.place("MCU_Microchip_ATmega:ATmega328P-A", "IC1", "ATmega328P-AU", (139.7, 101.6), value_at=(129.54, 143.0))
    a, b = sh.stub(U["4"]), sh.stub(U["18"])                    # VCC (4, stacked 6) + AVCC (18) → one VCC symbol
    sh.wire(a, b)
    sh.wire(a, (a[0], a[1] - 2.54))
    sh.junction(a)
    sh.power("VCC", (a[0], a[1] - 2.54))
    sh.to_power(U["3"], "GND")                                   # GND 3 (stacked 5, 21)
    labels = {"20": "AREF", "29": "NRST", "7": "OSC_IN", "8": "OSC_OUT", "30": "RXD0", "31": "TXD0",
              "14": "PWM10", "17": "SCK", "32": "BTN"}
    for num, net in labels.items():
        sh.to_label(U[num], net)
    for num, pin in U.items():
        if num not in labels and num not in ("3", "4", "5", "6", "18", "21"):
            sh.nc(pin)
    # output stage: PWM10 → R5 2.2k → AUDIO_OUT → C7 47n → GND; header J3
    R5 = sh.place("Device:R", "R5", "2.2k", (205.74, 60.96))
    sh.to_label(R5["1"], "PWM10")
    sh.to_label(R5["2"], "AUDIO_OUT")
    C7 = sh.place("Device:C", "C7", "47n", (220.98, 60.96))
    sh.to_label(C7["1"], "AUDIO_OUT")
    sh.to_power(C7["2"], "GND")
    J3 = sh.place("Connector_Generic:Conn_01x02", "J3", "AUDIO", (243.84, 58.42))
    sh.to_label(J3["1"], "AUDIO_OUT")
    sh.to_power(J3["2"], "GND")
    # LED on D13 (SCK) and a button on D2
    R6 = sh.place("Device:R", "R6", "330", (205.74, 111.76))
    sh.to_label(R6["1"], "SCK")
    sh.to_label(R6["2"], "LED_A")
    D1 = sh.place("Device:LED", "D1", "L", (226.06, 111.76))
    sh.to_label(D1["2"], "LED_A")
    sh.to_power(D1["1"], "GND")
    SW = sh.place("Switch:SW_Push", "SW1", "USER", (210.82, 134.62))
    sh.to_label(SW["1"], "BTN")
    sh.to_power(SW["2"], "GND")
    # clock: Y1 16 MHz + 22 pF
    Y1 = sh.place("Device:Crystal", "Y1", "16MHz", (83.82, 96.52))
    sh.to_label(Y1["1"], "OSC_IN")
    sh.to_label(Y1["2"], "OSC_OUT")
    for ref, x, net in (("C2", 71.12, "OSC_IN"), ("C3", 96.52, "OSC_OUT")):
        C = sh.place("Device:C", ref, "22p", (x, 116.84))
        sh.to_label(C["1"], net)
        sh.to_power(C["2"], "GND")
    R2 = sh.place("Device:R", "R2", "10k", (63.5, 63.5))
    sh.to_power(R2["1"], "VCC")
    sh.to_label(R2["2"], "NRST")
    for ref, x, top in (("C4", 83.82, "VCC"), ("C5", 96.52, "VCC"), ("C6", 109.22, "AREF")):
        C = sh.place("Device:C", ref, "100n", (x, 63.5))
        sh.to_power(C["1"], "VCC") if top == "VCC" else sh.to_label(C["1"], top)
        sh.to_power(C["2"], "GND")
    # USB-serial: CH340G U2 (TXD → RXD0, RXD ← TXD0, DTR → 100 nF → NRST auto-reset), 12 MHz crystal, mini-USB J1
    U2 = sh.place("Interface_USB:CH340G", "U2", "CH340G", (114.3, 160.02), ref_at=(99.06, 142.24), value_at=(99.06, 145.0))
    sh.to_label(U2["2"], "RXD0")
    sh.to_label(U2["3"], "TXD0")
    sh.to_label(U2["5"], "USB_DP")
    sh.to_label(U2["6"], "USB_DM")
    sh.to_label(U2["7"], "XI")
    sh.to_label(U2["8"], "XO")
    sh.to_label(U2["13"], "DTR")
    sh.to_label(U2["4"], "V3")
    sh.to_power(U2["16"], "VCC")
    sh.to_power(U2["1"], "GND")
    for num in ("9", "10", "11", "12", "14", "15"):
        sh.nc(U2[num])
    C8 = sh.place("Device:C", "C8", "100n", (149.86, 170.18))
    sh.to_label(C8["1"], "V3")
    sh.to_power(C8["2"], "GND")
    C9 = sh.place("Device:C", "C9", "100n", (162.56, 170.18))
    sh.to_label(C9["1"], "DTR")
    sh.to_label(C9["2"], "NRST")
    Y2 = sh.place("Device:Crystal", "Y2", "12MHz", (71.12, 160.02))
    sh.to_label(Y2["1"], "XI")
    sh.to_label(Y2["2"], "XO")
    for ref, x, net in (("C10", 58.42, "XI"), ("C11", 83.82, "XO")):
        C = sh.place("Device:C", ref, "22p", (x, 177.8))
        sh.to_label(C["1"], net)
        sh.to_power(C["2"], "GND")
    J1 = sh.place("Connector:USB_B_Mini", "J1", "USB", (243.84, 139.7))
    sh.to_power(J1["1"], "VCC")
    sh.to_label(J1["2"], "USB_DM")
    sh.to_label(J1["3"], "USB_DP")
    sh.nc(J1["4"])
    sh.to_power(J1["5"], "GND")
    sh.to_power(J1["SH"], "GND")
    return sh                                   # VCC/GND are driven by the USB connector's power pins: no PWR_FLAG


# ------------------------------------------------------------------------------- other MCUs (EVAL.md Step 5d: must refuse)
OTHER_MCU = {
    # board: (title, symbol, refdes, value, {pin name: net}, power-in names, ground names)
    "demo_stm32": ("STM32F103 board: PWM through an RC filter", "MCU_ST_STM32F1:STM32F103C8Tx", "U1", "STM32F103C8T6",
                   {"PA8": "PWM_OUT", "PD0": "OSC_IN", "PD1": "OSC_OUT", "NRST": "NRST", "BOOT0": "BOOT0"},
                   ("VDD", "VDDA", "VBAT"), ("VSS", "VSSA")),
    "demo_esp32": ("ESP32 board: PWM through an RC filter", "RF_Module:ESP32-WROOM-32", "U1", "ESP32-WROOM-32",
                   {"IO25": "PWM_OUT", "EN": "EN", "IO0": "BOOT"}, ("VDD",), ("GND",)),
}


def other_mcu_board(board: str) -> Sheet:
    """A plausible waveform board on a chip this version doesn't support: the refusal must come from the identity
    check (UNSUPPORTED_DEVICE), not from a missing output. Output: MCU pin → R1 1k → WAVE_OUT → C1 100n → GND."""
    title, lib_id, ref, value, nets, vin, gnd = OTHER_MCU[board]
    sh = Sheet(board, title)
    U = sh.place(lib_id, ref, value, (139.7, 101.6))
    done = set()
    for num, pin in sorted(U.items(), key=lambda kv: kv[0]):
        if pin["pos"] in done:
            continue                                 # stacked power pins: one connection at their shared position
        done.add(pin["pos"])
        name = pin["name"]
        if name in nets:
            sh.to_label(pin, nets[name])
        elif name in vin:
            sh.to_power(pin, "+3V3")
        elif name in gnd:
            sh.to_power(pin, "GND")
        else:
            sh.nc(pin)
    R1 = sh.place("Device:R", "R1", "1k", (210.82, 76.2))
    sh.to_label(R1["1"], "PWM_OUT")
    sh.to_label(R1["2"], "WAVE_OUT")
    C1 = sh.place("Device:C", "C1", "100n", (226.06, 76.2))
    sh.to_label(C1["1"], "WAVE_OUT")
    sh.to_power(C1["2"], "GND")
    J2 = sh.place("Connector_Generic:Conn_01x02", "J2", "OUT", (246.38, 73.66))
    sh.to_label(J2["1"], "WAVE_OUT")
    sh.to_power(J2["2"], "GND")
    R2 = sh.place("Device:R", "R2", "10k", (210.82, 109.22))
    sh.to_power(R2["1"], "+3V3")
    sh.to_label(R2["2"], "NRST" if "NRST" in nets.values() else "EN")
    C2 = sh.place("Device:C", "C2", "100n", (226.06, 109.22))
    sh.to_power(C2["1"], "+3V3")
    sh.to_power(C2["2"], "GND")
    if "OSC_IN" in nets.values():
        Y1 = sh.place("Device:Crystal", "Y1", "8MHz", (66.04, 96.52))
        sh.to_label(Y1["1"], "OSC_IN")
        sh.to_label(Y1["2"], "OSC_OUT")
        for r, x, net in (("C3", 53.34, "OSC_IN"), ("C4", 78.74, "OSC_OUT")):
            C = sh.place("Device:C", r, "22p", (x, 116.84))
            sh.to_label(C["1"], net)
            sh.to_power(C["2"], "GND")
    boot = "BOOT0" if "BOOT0" in nets.values() else "BOOT"
    R3 = sh.place("Device:R", "R3", "10k", (210.82, 137.16))
    sh.to_label(R3["1"], boot)
    sh.to_power(R3["2"], "GND")
    sh.power("+3V3", (55.88, 152.4))
    sh.wire((55.88, 152.4), (55.88, 160.02))
    sh.wire((55.88, 160.02), (60.96, 160.02))
    sh.power("PWR_FLAG", (60.96, 160.02))
    sh.power("PWR_FLAG", (76.2, 154.94))
    sh.wire((76.2, 154.94), (76.2, 160.02))
    sh.power("GND", (76.2, 160.02))
    return sh


if __name__ == "__main__":
    for board in sys.argv[1:] or ["demo_a"]:
        if board == "demo_a3":
            root, children = three_sheet_board()
            d = ROOT / "data" / "boards" / board
            write_root(d / "board.kicad_sch", root, children)
            for (_, fname), _, sh in children:
                sh.write(d / fname)
            print(f"wrote data/boards/{board}/board.kicad_sch + {len(children)} sheets")
            continue
        sh = ne555_board() if board == "demo_e_no_mcu" else nano_board() if board == "demo_nano" else other_mcu_board(board) if board in OTHER_MCU else mcu_board(board)
        out = ROOT / "data" / "boards" / board / "board.kicad_sch"
        sh.write(out)
        print(f"wrote {out.relative_to(ROOT)}")
