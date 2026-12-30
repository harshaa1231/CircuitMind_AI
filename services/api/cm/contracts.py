"""Pydantic v2 models for every artifact in CONTRACTS.md (§0–§12).

CONTRACTS.md is the source of truth for data shapes: change it first, then this file.
Every model forbids extra fields, because the API re-validates artifacts the browser sends
back (CONTRACTS.md §12, SECURITY.md §4.3).
"""
from __future__ import annotations

from typing import Any, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field as PField, model_validator

T = TypeVar("T")

Status = Literal["known", "unknown", "ambiguous", "not_applicable"]
RunState = Literal["interpreting", "needs_confirmation", "blocked", "rejected", "ready_to_generate",
                   "generating", "compiling", "simulating", "verified", "verification_failed"]
Strategy = Literal["dds_pwm_rc", "hwpwm_t1_mode14", "hwpwm_t2_mode7", "i2c_peripheral", "r2r_dds"]
Shape = Literal["sine", "square", "triangle", "sawtooth"]
Domain = Literal["analog", "digital"]
Evidence = Literal["text", "table", "figure", "scan"]
ValidationCode = Literal["PIN_NOT_IN_PACKAGE", "NET_SINGLE_MEMBER", "POWER_SHORT", "MISSING_POWER",
                         "FLOATING_NET", "IDENTITY_MISMATCH", "PACKAGE_UNKNOWN", "VALUE_UNKNOWN",
                         "NO_PROGRAMMABLE_IC", "UNSUPPORTED_DEVICE"]
FailureClass = Literal["SELF_PROGRAMMING", "UNSAFE_PIN", "PIN_NOT_DRIVEN", "REGISTERS_WRONG", "TRACE_INVALID",
                       "CARRIER_WRONG", "FREQ_WRONG", "DUTY_WRONG", "SHAPE_WRONG", "THD_HIGH", "ISR_OVER_BUDGET",
                       # external IC over I²C (i2c_peripheral): no transaction, wrong address, wrong order/values
                       "BUS_SILENT", "ADDRESS_WRONG", "SEQUENCE_WRONG"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    def dump(self) -> dict:
        """JSON-ready dict using the contract's field names (e.g. `pass`, `schema`). Fields added for the I²C path
        (`peripheral`, 28 Nov 2026) are left out while unset, so every artifact made before stays byte-identical."""
        d = self.model_dump(mode="json", by_alias=True)
        for k in ("peripheral", "dac"):
            if k in d and d[k] is None and isinstance(self, (Netlist, DeviceFacts, Plan)):
                del d[k]
        return d


# ---------- §0 shared types ----------
class F(Model, Generic[T]):
    """Field<T> = {value, status, candidates?}. `value` is never filled when status is unknown."""
    value: Optional[T] = None
    status: Status
    candidates: Optional[list[T]] = None

    @model_validator(mode="after")
    def _status_rules(self):
        if self.status in ("unknown", "not_applicable") and self.value is not None:
            raise ValueError(f"value must be null when status is {self.status}")
        if self.status == "known" and self.value is None:
            raise ValueError("value is required when status is known")
        if self.candidates is not None and self.status != "ambiguous":
            raise ValueError("candidates only when status is ambiguous")
        return self

    @classmethod
    def known(cls, v):
        return cls(value=v, status="known")

    @classmethod
    def unknown(cls):
        return cls(status="unknown")

    @classmethod
    def na(cls):
        return cls(status="not_applicable")


class Cite(Model):
    """An empty cite ({}) is valid and means 'no verified evidence' (verified = false)."""
    doc: Literal["datasheet", "schematic", "atdf"] = "datasheet"
    page: Optional[int] = None
    section: Optional[str] = None
    quote: Optional[str] = None
    verified: bool = False
    evidence: Evidence = "text"
    figure: Optional[str] = None
    corroborated_by: list[Literal["atdf", "text", "second_read", "human"]] = []
    page_reported_by_client: Optional[bool] = None   # upload mode: page numbers come from the browser


class Artifact(Model):
    schema_: str = PField(alias="schema")
    run_id: str


# ---------- §1 source_manifest.json ----------
class InputFile(Model):
    name: str
    sha256: str
    bytes: int
    mime: str


class ManifestInputs(Model):
    schematic: Optional[InputFile] = None
    datasheet: Optional[InputFile] = None
    prompt: Optional[str] = None


class Manifest(Artifact):
    schema_: Literal["manifest/v1"] = PField("manifest/v1", alias="schema")
    inputs: ManifestInputs
    models: dict[str, str]
    prompt_versions: dict[str, str]
    source: Literal["demo_cache", "live"]


# ---------- §2 netlist.json ----------
class Provenance(Model):
    b1: Optional[str] = None
    b2: Optional[str] = None
    resolved_by: Optional[Literal["agree", "requery", "human"]] = None


class Pin(Model):
    number: str
    name: Optional[str] = None
    net: F[str]
    provenance: Optional[Provenance] = None


class Component(Model):
    refdes: str
    part: F[str]
    value: F[str]
    package: F[str]
    page: Optional[int] = None
    pins: list[Pin] = []
    ic_class: Optional[str] = None


class Net(Model):
    name: str
    kind: Literal["signal", "power", "ground", "nc"]
    members: list[tuple[str, str]]
    label_seen: bool = True


class Target(Model):
    refdes: str
    part: str
    reason: str


class OtherProgrammable(Model):
    refdes: str
    part: str
    note: str


class Dispute(Model):
    refdes: str
    pin: str
    candidates: list[str]
    reason: str


class Issue(Model):
    code: str
    message: str
    refs: list[str] = []


class Validation(Model):
    errors: list[Issue] = []
    warnings: list[Issue] = []

    @model_validator(mode="after")
    def _codes(self):
        allowed = set(ValidationCode.__args__)
        for e in self.errors:
            if e.code not in allowed:
                raise ValueError(f"unknown validation error code {e.code}")
        return self


class NetlistStats(Model):
    calls: int = 0
    passes: list[str] = []
    models: dict[str, str] = {}          # pass → model id that produced the answer actually used


class Netlist(Artifact):
    schema_: Literal["netlist/v1"] = PField("netlist/v1", alias="schema")
    components: list[Component]
    nets: list[Net]
    target: Optional[Target] = None
    peripheral: Optional[Target] = None              # the datasheet's IC, programmed over I²C by `target` (the host)
    other_programmable: list[OtherProgrammable] = []
    disputes: list[Dispute] = []
    validation: Validation = Validation()
    stats: NetlistStats = NetlistStats()


# ---------- §3 device_facts.json ----------
class Device(Model):
    mpn: F[str]
    family: Optional[str] = None


class Document(Model):
    id: F[str]
    revision: F[str]
    sha256: str
    pages: int


class PinFact(Model):
    number: str
    name: str
    alt: list[str] = []
    cite: Cite = Cite()                 # the pin number ↔ name (pinout figure)
    alt_cite: Optional[Cite] = None     # the alternate-function list (alternate-functions table)


class PackageFacts(Model):
    pins: list[PinFact] = []


class Bit(Model):
    name: str
    bit: int = PField(ge=0, le=7)


class AtdfCheck(Model):
    address: Optional[str] = None
    agree: bool


class Register(Model):
    name: str
    address: Optional[str] = None
    bits: list[Bit] = []
    cite: Cite = Cite()
    atdf: Optional[AtdfCheck] = None


class Rule(Model):
    id: str
    text: str
    cite: Cite = Cite()


class FactScores(Model):
    fields: int = 0
    citation_valid_pct: Optional[float] = None
    atdf_compared: int = 0
    atdf_agree_pct: Optional[float] = None
    by_evidence: dict[Evidence, int] = {}
    uncorroborated: int = 0


class DeviceFacts(Artifact):
    schema_: Literal["device_facts/v1"] = PField("device_facts/v1", alias="schema")
    mode: Literal["datasheet+atdf", "datasheet_only"]
    device: Device
    document: Document
    packages: dict[str, PackageFacts]
    registers: list[Register]
    rules: list[Rule]
    scores: FactScores = FactScores()
    peripheral: Optional["PeripheralFacts"] = None   # the datasheet is an I²C IC's, not the microcontroller's


# ---------- external programmable IC on I²C (added 28 Nov 2026) ----------
# The datasheet is not the microcontroller's but an IC the microcontroller programs over I²C (a waveform generator,
# a PWM driver). Every field below is read from THAT datasheet by the model and kept only if its quote is found on
# the cited page (cm/peripheral/facts.py); nothing is device-specific in code.
NAME = r"^[A-Za-z][A-Za-z0-9_]{0,31}$"


class PAddress(Model):
    value: int = PField(ge=0x08, le=0x77)                 # 7-bit address
    strap_pin: Optional[str] = PField(default=None, pattern=NAME)
    strap_level: Optional[Literal["low", "high"]] = None  # level on strap_pin that selects this address
    cite: Cite


class PRegister(Model):
    name: str = PField(pattern=NAME)
    address: int = PField(ge=0, le=255)
    access: Literal["R", "W", "R/W"]
    reset: Optional[int] = PField(default=None, ge=0, le=255)
    cite: Cite


class PPin(Model):
    number: str = PField(pattern=r"^[0-9A-Za-z]{1,4}$")
    name: str = PField(pattern=NAME)
    direction: Literal["input", "output", "io", "power", "nc"]
    cite: Cite


class PCounter(Model):
    """f = clock_hz / (PERIOD + period_offset); duty = (COMPARE + compare_offset) / (PERIOD + period_offset)."""
    clock_hz: float = PField(gt=0, le=1e9)
    clock_cite: Cite
    period_regs: list[str] = PField(min_length=1, max_length=4)      # low byte first, always
    period_offset: int = PField(ge=0, le=2)
    freq_cite: Cite
    compare_regs: list[str] = PField(min_length=1, max_length=4)
    compare_offset: int = PField(ge=0, le=2)
    duty_cite: Cite
    big_endian: bool = False
    high_first: bool = False
    f_min_hz: Optional[float] = None
    f_max_hz: Optional[float] = None
    range_cite: Optional[Cite] = None
    tolerance_pct: Optional[float] = PField(default=None, ge=0, le=50)


class PStep(Model):
    """One step of the datasheet's initialisation sequence. write value: a number, or PERIOD[i] / COMPARE[i]
    (byte i of the computed value). read: expect (under mask) or nothing."""
    op: Literal["read", "write"]
    reg: str = PField(pattern=NAME)
    value: Optional[int] = PField(default=None, ge=0, le=255)
    computed: Optional[str] = PField(default=None, pattern=r"^(PERIOD|COMPARE)\[[0-3]\]$")
    expect: Optional[int] = PField(default=None, ge=0, le=255)
    mask: int = PField(default=0xFF, ge=1, le=255)
    cite: Cite


class PeripheralFacts(Model):
    device: str = PField(pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,39}$")
    device_cite: Cite
    bus: Literal["i2c"] = "i2c"
    addresses: list[PAddress] = []
    registers: list[PRegister] = []
    pins: list[PPin] = []
    output_pins: list[str] = []
    counter: Optional[PCounter] = None
    sequence: list[PStep] = []
    dropped: list[str] = []          # what the model claimed but the citation check rejected (never used)


DeviceFacts.model_rebuild()


REQUIRED_REGISTERS = ["TCCR1A", "TCCR1B", "TIMSK1", "OCR1AL", "OCR1AH", "OCR1BL", "OCR1BH", "ICR1L", "ICR1H",
                      "TCCR2A", "TCCR2B", "TIMSK2", "OCR2A", "OCR2B", "DDRB", "DDRD"]
REQUIRED_RULES = ["OCR_DOUBLE_BUFFERED_PWM", "FASTPWM_OCR_BOTTOM_SPIKE", "FASTPWM_OCR_TOP_CONSTANT", "OC_PIN_NEEDS_DDR"]


# ---------- §4 board_graph.json + subsystems.json ----------
class BoardGraph(Model):
    """NetworkX node_link_data, wrapped with the artifact header."""
    schema_: Literal["board_graph/v1"] = PField("board_graph/v1", alias="schema")
    run_id: str
    directed: bool = False
    multigraph: bool = False
    graph: dict[str, Any] = {}
    nodes: list[dict[str, Any]]
    links: list[dict[str, Any]]


class Subsystem(Model):
    id: str
    kind: Literal["power", "clock", "reset", "programming", "rc_lowpass", "user_input", "connector"]
    members: list[str]
    params: dict[str, Any] = {}
    rule: str


class Claim(Model):
    text: str
    node_ids: list[str]


class Overview(Model):
    claims: list[Claim] = []
    dropped_claims: int = 0


class Subsystems(Artifact):
    schema_: Literal["subsystems/v1"] = PField("subsystems/v1", alias="schema")
    subsystems: list[Subsystem]
    overview: Optional[Overview] = None


# ---------- §5 spec.json ----------
class Tolerances(Model):
    freq_pct: float = 0.5
    ncc_min: float = 0.98
    thd_max_pct: float = 5.0
    duty_abs_pct: float = 0.5
    amp_pct: float = 3.0


class Clarification(Model):
    question: str
    options: list[str] = []


class Spec(Artifact):
    schema_: Literal["spec/v1"] = PField("spec/v1", alias="schema")
    raw_prompt: str = PField(max_length=500)
    shape: F[Shape]
    domain: F[Domain]
    freq_hz: F[float]
    duty_pct: F[float]
    output_net: F[str]
    tolerances: Tolerances = Tolerances()
    clarification: Optional[Clarification] = None
    parsed_by: Literal["model", "rules"] = "model"      # "rules" = deterministic fallback when no model is available


# ---------- §6 plan.json ----------
class PlanOutput(Model):
    net: str
    drive_net: str
    arduino: str
    port: str
    package_pin: str
    function: str


class PlanTimer(Model):
    name: Literal["TIMER1", "TIMER2"]
    wgm: int
    prescaler: int
    top: int
    isr: Optional[str] = None
    ocr: str


class PlanDds(Model):
    acc_bits: Literal[32] = 32
    lut_size: Literal[256] = 256
    tuning_word: int
    f_actual_hz: float
    lut_clamp: tuple[int, int] = (1, 254)


class PlanHwpwm(Model):
    prescaler: int
    top_reg: Literal["ICR1", "OCR2A"]
    top: int
    cmp_reg: str
    cmp: int
    f_actual_hz: float
    duty_actual_pct: float


class PlanRc(Model):
    source: Literal["schematic", "assumed_external"]
    r_ohm: Optional[float] = None
    c_f: Optional[float] = None
    fc_hz: Optional[float] = None
    gain_at_f: Optional[float] = None
    phase_deg: Optional[float] = None


class PlanBudget(Model):
    isr_cycles_gate: Optional[int] = None


class RejectedOption(Model):
    option: str
    reason: str


class Waveform(Model):
    """Added to plan/v1 (CONTRACTS.md §6) so /generate can render from the plan alone."""
    shape: Shape
    freq_hz: float
    duty_pct: Optional[float] = None


class PlanWrite(Model):
    reg: str = PField(pattern=NAME)
    address: int = PField(ge=0, le=255)
    value: int = PField(ge=0, le=255)


class PlanCheck(Model):
    reg: str = PField(pattern=NAME)
    address: int = PField(ge=0, le=255)
    expect: Optional[int] = PField(default=None, ge=0, le=255)
    mask: int = PField(default=0xFF, ge=1, le=255)


class PlanStep(Model):
    op: Literal["read", "write"]
    reg: str = PField(pattern=NAME)
    address: int = PField(ge=0, le=255)
    value: Optional[int] = PField(default=None, ge=0, le=255)
    expect: Optional[int] = PField(default=None, ge=0, le=255)
    mask: int = PField(default=0xFF, ge=1, le=255)
    page: Optional[int] = None


class PlanDacBit(Model):
    pin: str                    # package pin
    port_bit: int = PField(ge=0, le=7)
    weight: float               # share of VCC this bit adds at the output node (nodal analysis of the drawn resistors)


class PlanDac(Model):
    """r2r_dds: a resistor DAC on one port, fed samples from a 256-entry table by a Timer1 compare ISR."""
    node: str
    port: Literal["PB", "PC", "PD"]
    mask: int = PField(ge=1, le=255)
    bits: list[PlanDacBit]      # LSB → MSB
    offset: float = 0.0
    fs_hz: float
    ocr1a: int
    tuning_word: int
    f_actual_hz: float
    lut: list[int]              # 256 port bytes (bits already placed on the port)
    vcc: float = 5.0


class PlanPeripheral(Model):
    """i2c_peripheral: the host's firmware writes these bytes to the IC in this order (the datasheet's sequence)."""
    device: str
    refdes: str
    i2c_address: int = PField(ge=0x08, le=0x77)
    address_why: str
    bus_hz: int = 100_000
    period: int
    compare: int
    freq_actual_hz: float
    duty_actual_pct: float
    clock_hz: float
    period_regs: list[str]              # low byte first, always (big_endian only says the datasheet's own byte order)
    compare_regs: list[str]
    period_offset: int
    compare_offset: int
    big_endian: bool = False
    equation: str
    steps: list[PlanStep]
    registers: list[PRegister]          # the map the simulator's model of the IC is built from
    tolerance_pct: Optional[float] = None


class Plan(Artifact):
    schema_: Literal["plan/v1"] = PField("plan/v1", alias="schema")
    status: Literal["ok", "rejected", "needs_clarification"]
    reason: Optional[str] = None
    strategy: Optional[Strategy] = None
    waveform: Optional[Waveform] = None
    output: Optional[PlanOutput] = None
    timer: Optional[PlanTimer] = None
    carrier_hz: Optional[float] = None
    dds: Optional[PlanDds] = None
    hwpwm: Optional[PlanHwpwm] = None
    rc: Optional[PlanRc] = None
    peripheral: Optional["PlanPeripheral"] = None
    dac: Optional["PlanDac"] = None
    budget: PlanBudget = PlanBudget()
    rejected: list[RejectedOption] = []
    evidence: list[str] = []
    explanation: str = ""

    @model_validator(mode="after")
    def _shape(self):
        if self.status == "rejected" and not self.reason:
            raise ValueError("a rejected plan needs a reason")
        if self.status == "ok" and self.strategy == "r2r_dds":
            if self.dac is None or self.output is None or self.waveform is None or self.timer is None:
                raise ValueError("r2r_dds needs dac, output, waveform and timer")
            return self
        if self.status == "ok" and self.strategy == "i2c_peripheral":
            if self.peripheral is None or self.output is None or self.waveform is None:
                raise ValueError("i2c_peripheral needs peripheral, output and waveform")
            return self
        if self.status == "ok":
            if self.strategy is None or self.output is None or self.timer is None:
                raise ValueError("an ok plan needs strategy, output and timer")
            if self.strategy == "dds_pwm_rc" and (self.dds is None or self.hwpwm is not None):
                raise ValueError("dds_pwm_rc needs dds and no hwpwm")
            if self.strategy.startswith("hwpwm") and (self.hwpwm is None or self.dds is not None):
                raise ValueError("hwpwm strategies need hwpwm and no dds")
        return self


# ---------- §7 codegen.json ----------
class LintResult(Model):
    rule: str
    pass_: bool = PField(alias="pass")
    detail: str = ""


class Explanation(Model):
    lines: list[int]
    text: str
    cites: list[str] = []


class Signature(Model):
    alg: Literal["HMAC-SHA256"] = "HMAC-SHA256"
    sketch_sha256: str
    plan_sha256: str
    expires: str
    mac: str


class Codegen(Artifact):
    schema_: Literal["codegen/v1"] = PField("codegen/v1", alias="schema")
    generator: Literal["llm", "template_fallback"]
    model: Optional[str] = None
    attempt: int = 1
    sketch: str = PField(max_length=64 * 1024)
    lint: list[LintResult] = []
    explanations: list[Explanation] = []
    signature: Optional[Signature] = None


# ---------- §8 build.json ----------
class Diagnostic(Model):
    line: Optional[int] = None
    severity: Literal["error", "warning"] = "error"
    message: str = PField(max_length=300)


class Build(Artifact):
    schema_: Literal["build/v1"] = PField("build/v1", alias="schema")
    ok: bool
    stage: Optional[Literal["signature", "policy", "compile", "link", "size"]] = None
    toolchain: Optional[str] = None
    flash_bytes: Optional[int] = None
    ram_bytes: Optional[int] = None
    hex: Optional[str] = None
    hex_sha256: Optional[str] = None
    violations: list[str] = []
    diagnostics: list[Diagnostic] = PField(default=[], max_length=20)
    ms: Optional[int] = None


# ---------- §9 trace.json ----------
class TraceTarget(Model):
    port: Literal["B", "C", "D"]
    bit: int
    ocr_addr: int
    vector_word: int


class IsrStats(Model):
    max: int = 0
    mean: Optional[float] = None
    n: int = 0


class Trace(Artifact):
    schema_: Literal["trace/v1"] = PField("trace/v1", alias="schema")
    f_cpu: int = 16_000_000
    ms: float
    target: TraceTarget
    edges: list[tuple[int, int]]
    writes: list[tuple[int, int]]
    isr: IsrStats
    wall_ms: Optional[float] = None


# ---------- §10 report.json ----------
class SignalContract(Model):
    node: str
    domain: Domain
    circuit_model: str
    window: str
    samples_from: str


class Metric(Model):
    name: str
    expected: Any = None
    measured: Optional[float] = None
    gate: str
    pass_: bool = PField(alias="pass")
    method: str


class Series(Model):
    t_ms: list[float] = []
    analog_v: list[float] = []
    reference_v: list[float] = []
    digital: list[float] = []


class Report(Artifact):
    schema_: Literal["verify/v1"] = PField("verify/v1", alias="schema")
    pass_: bool = PField(alias="pass")
    failure_class: Optional[FailureClass] = None       # first failing class by precedence (SIMVERIFY_SPEC §4)
    signal_contract: SignalContract
    metrics: list[Metric]
    series: Series = Series()
    limitations: list[str] = []
    verifier: str


# ---------- §11 run.json ----------
class HistoryEntry(Model):
    state: RunState
    t: str


class Cost(Model):
    model_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    cache_hits: int = 0


class Run(Artifact):
    schema_: Literal["run/v1"] = PField("run/v1", alias="schema")
    board: Optional[str] = None
    state: RunState
    history: list[HistoryEntry] = []
    artifacts: list[str] = []
    cost: Cost = Cost()
    latency_ms: dict[str, float] = {}
    repairs: int = 0


SCHEMA_MODELS: dict[str, type[Model]] = {
    "manifest/v1": Manifest, "netlist/v1": Netlist, "device_facts/v1": DeviceFacts,
    "board_graph/v1": BoardGraph, "subsystems/v1": Subsystems, "spec/v1": Spec, "plan/v1": Plan,
    "codegen/v1": Codegen, "build/v1": Build, "trace/v1": Trace, "verify/v1": Report, "run/v1": Run,
}


def parse_artifact(obj: dict) -> Model:
    """Validate a JSON object against the model named by its `schema` field."""
    model = SCHEMA_MODELS.get(obj.get("schema"))
    if model is None:
        raise ValueError(f"unknown artifact schema {obj.get('schema')!r}")
    return model.model_validate(obj)
