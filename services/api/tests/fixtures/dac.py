"""A hand-built 6-bit R-2R ladder on PD2..PD7 of an ATmega328P-PU (PDIP-28), as the two-read parse would give it."""
from cm.contracts import Component, F, Net, Netlist, Pin, Target
from tests.fixtures import boards

PINS = {"PD2": "4", "PD3": "5", "PD4": "6", "PD5": "11", "PD6": "12", "PD7": "13"}   # PDIP-28 package pins


def _pin(n, name, net):
    return Pin(number=n, name=name, net=F.known(net) if net else F.unknown())


def r2r(bits=("PD2", "PD3", "PD4", "PD5", "PD6", "PD7"), r=10_000.0, out="WAVE_OUT", scale=1.0):
    """bits[0] is the LSB end (furthest from the output); `scale` lets a test make the ladder imperfect."""
    n = len(bits)
    node = [f"N{k}" for k in range(n - 1)] + [out]
    comps, nets = [], {}
    mcu_pins = [_pin("7", "VCC", "+5V"), _pin("8", "GND", "GND"), _pin("20", "AVCC", "+5V"), _pin("22", "GND", "GND")]
    for k, b in enumerate(bits):
        mcu_pins.append(_pin(PINS[b], b, f"B{k}"))
    t = Component(refdes="U1", part=F.known("ATmega328P-PU"), value=F.unknown(), package=F.known("PDIP-28"), ic_class="mcu", pins=mcu_pins)

    def R(ref, a, b, ohms):
        comps.append(Component(refdes=ref, part=F.unknown(), value=F.known(f"{ohms:g}"), package=F.unknown(),
                               pins=[_pin("1", None, a), _pin("2", None, b)]))
    i = 1
    for k in range(n):
        R(f"R{i}", f"B{k}", node[k], 2 * r * (scale if k == 2 else 1)); i += 1
    for k in range(n - 1):
        R(f"R{i}", node[k], node[k + 1], r); i += 1
    R(f"R{i}", node[0], "GND", 2 * r)
    allnets = [f"B{k}" for k in range(n)] + node
    ns = [Net(name=x, kind="signal", members=[]) for x in allnets] + [Net(name="GND", kind="ground", members=[]),
                                                                    Net(name="+5V", kind="power", members=[])]
    return Netlist(run_id="t", components=[t] + comps, nets=ns, target=Target(refdes="U1", part="ATmega328P-PU", reason="r"))
