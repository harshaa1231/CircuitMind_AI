"""Hand-built netlists for the I²C path tests (what the two-read parse produces for a host + chip schematic)."""
from cm.contracts import Component, F, Net, Netlist, Pin, Target


def _pin(n, name, net):
    return Pin(number=n, name=name, net=F.known(net) if net else F.unknown())


def host_and_chip(*, sda_host="SDA", addr_net="GND", host_part="ARDUINO UNO", out_net="WAVE_OUT", chip_part="WFG-100"):
    uno = Component(refdes="A1", part=F.known(host_part), value=F.unknown(), package=F.unknown(), ic_class="mcu",
                    pins=[_pin("A4", "A4/SDA", sda_host), _pin("A5", "A5/SCL", "SCL"), _pin("GND", "GND", "GND"),
                          _pin("5V", "5V", "+5V")])
    chip = Component(refdes="U2", part=F.known(chip_part), value=F.unknown(), package=F.unknown(), ic_class="other",
                     pins=[_pin("1", "ADDR", addr_net), _pin("2", "SDA", "SDA"), _pin("3", "SCL", "SCL"),
                           _pin("4", "GND", "GND"), _pin("6", "OUT0", out_net), _pin("8", "VDD", "+5V")])
    nets = [Net(name=n, kind=k, members=[]) for n, k in
            (("SDA", "signal"), ("SCL", "signal"), ("GND", "ground"), ("+5V", "power"), (out_net, "signal"))]
    return Netlist(run_id="t", components=[uno, chip], nets=nets,
                   target=Target(refdes="A1", part=host_part, reason="host"),
                   peripheral=Target(refdes="U2", part=chip_part, reason="matches"))
