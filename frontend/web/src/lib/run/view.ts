/**
 * View adapters: backend artifacts (CONTRACTS.md shapes) → what each panel shows.
 *
 * Rule: nothing here invents a hardware value. Every pin, register, address, page and number is copied from
 * netlist/v1, device_facts/v1, plan/v1 or verify/v1. The only things decided here are presentation: labels,
 * units and decimal places for metric names, and which rows a table lists.
 */
import type { DeviceFactsT, FactT, MetricT, NetlistT, PlanT, ReportT } from "@/contracts/v1";

/* ── board details ─────────────────────────────────────────────────── */

export interface PinRow {
  refdes: string;
  number: string;
  name: string;
  net: string | null;
  netStatus: string;
  /** how the reading was settled: both reads agreed, a re-read decided, or a person confirmed it */
  read: "agree" | "requery" | "human" | null;
  role: "output" | "power" | "ground" | "nc" | "signal";
  dispute: { candidates: string[]; reason: string } | null;
}

export interface BoardView {
  target: string | null;
  part: string | null;
  pins: PinRow[];
  /** disputed pins on any component (an off-MCU pin can be disputed too, e.g. R1.1) */
  disputes: PinRow[];
  nets: number;
  components: { refdes: string; text: string }[];
  rc: { r: string; c: string; from: string; to: string } | null;
  models: Record<string, string>;
  errors: { code: string; message: string }[];
  warnings: { code: string; message: string }[];
}

const pinSort = (a: { number: string }, b: { number: string }) => Number(a.number) - Number(b.number) || a.number.localeCompare(b.number);

export function boardView(nl: NetlistT, plan?: PlanT | null): BoardView {
  const kind = new Map(nl.nets.map((n) => [n.name, n.kind]));
  const disputes = new Map(nl.disputes.map((d) => [`${d.refdes}.${d.pin}`, d]));
  const row = (refdes: string, p: NetlistT["components"][number]["pins"][number]): PinRow => {
    const net = p.net.value ?? null;
    const d = disputes.get(`${refdes}.${p.number}`);
    const k = net ? kind.get(net) : undefined;
    // the output pin is on the I²C chip when the firmware programs one (i2c_peripheral), else on the MCU
    const outRef = plan?.strategy === "i2c_peripheral" ? plan.peripheral?.refdes : nl.target?.refdes;
    const isOut = plan?.output && refdes === outRef && plan.output.package_pin === p.number;
    return {
      refdes,
      number: p.number,
      name: p.name ?? "",
      net,
      netStatus: p.net.status,
      read: p.provenance?.resolved_by ?? null,
      role: isOut ? "output" : k === "power" ? "power" : k === "ground" ? "ground" : k === "nc" || net === "NC" ? "nc" : "signal",
      dispute: d ? { candidates: d.candidates, reason: d.reason } : null,
    };
  };
  const t = nl.components.find((c) => c.refdes === nl.target?.refdes) ?? null;
  const chip = nl.peripheral ? nl.components.find((c) => c.refdes === nl.peripheral?.refdes) ?? null : null;
  const pins = [
    ...(t ? [...t.pins].sort(pinSort).map((p) => row(t.refdes, p)) : []),
    ...(chip ? [...chip.pins].sort(pinSort).map((p) => row(chip.refdes, p)) : []),
  ];
  const disputed: PinRow[] = [];
  for (const d of nl.disputes) {
    const c = nl.components.find((x) => x.refdes === d.refdes);
    const p = c?.pins.find((x) => x.number === d.pin);
    disputed.push(p ? row(d.refdes, p) : { refdes: d.refdes, number: d.pin, name: "", net: null, netStatus: "ambiguous", read: null, role: "signal", dispute: { candidates: d.candidates, reason: d.reason } });
  }
  const rc = plan?.rc && plan.rc.r_ohm && plan.rc.c_f && plan.output
    ? { r: `${plan.rc.r_ohm} Ω`, c: `${plan.rc.c_f} F`, from: plan.output.drive_net, to: plan.output.net }
    : null;
  return {
    target: nl.peripheral && nl.target ? `${nl.target.refdes} + ${nl.peripheral.refdes}` : nl.target?.refdes ?? null,
    part: nl.peripheral && nl.target ? `${nl.target.part} programs ${nl.peripheral.part} over I²C` : nl.target?.part ?? null,
    pins,
    disputes: disputed,
    nets: nl.nets.length,
    components: nl.components.map((c) => ({ refdes: c.refdes, text: [c.part.value, c.value.value].filter(Boolean).join(" ") })),
    rc,
    models: nl.stats.models ?? {},
    errors: nl.validation.errors,
    warnings: nl.validation.warnings,
  };
}

/* ── citations: symbol → fact ──────────────────────────────────────── */

/**
 * Every register, bit and pin name device_facts/v1 cites, keyed by the identifier as code writes it.
 * Bits carry their register's citation (the register table row lists the bit names). Only verified
 * citations are offered as quotes; an unverified one is shown as such.
 */
export function factIndex(df: DeviceFactsT, pkg?: string | null): Map<string, FactT> {
  const m = new Map<string, FactT>();
  const fromCite = (id: string, symbol: string, kind: FactT["kind"], summary: string, c: DeviceFactsT["registers"][number]["cite"], address?: string | null, extra: string[] = []): FactT => ({
    id,
    symbol,
    kind,
    summary,
    address: address ?? undefined,
    page: c.page ?? undefined,
    section: c.section ?? c.figure ?? undefined,
    quote: c.quote ?? "",
    evidence: c.evidence,
    verified: c.verified,
    corroborated: [...extra, ...c.corroborated_by],
  });
  for (const r of df.registers) {
    const atdf = r.atdf?.agree ? ["atdf"] : [];
    if (!m.has(r.name)) m.set(r.name, fromCite(`reg:${r.name}`, r.name, "register", `${r.name} register`, r.cite, r.address, atdf));
    for (const b of r.bits) {
      if (!m.has(b.name)) m.set(b.name, fromCite(`reg:${r.name}.${b.name}`, b.name, "bit", `bit ${b.bit} of ${r.name}`, r.cite, r.address, atdf));
    }
  }
  const p = (pkg && df.packages[pkg]) || Object.values(df.packages)[0];
  for (const pin of p?.pins ?? []) {
    if (m.has(pin.name)) continue;
    const c = pin.alt_cite ?? pin.cite;
    m.set(pin.name, fromCite(`pin:${pin.number}`, pin.name, "pin", `pin ${pin.number}${pin.alt.length ? `: ${pin.alt.join(", ")}` : ""}`, c));
  }
  return m;
}

/* ── readouts ──────────────────────────────────────────────────────── */

const METRIC: Record<string, { label: string; unit: string; precision: number; global?: boolean }> = {
  frequency_hz: { label: "Freq", unit: "Hz", precision: 2 },
  duty_pct: { label: "Duty", unit: "%", precision: 2 },
  ncc: { label: "NCC", unit: "", precision: 4 },
  thd_pct_h2_h10: { label: "THD", unit: "%", precision: 2 },
  thdn_pct: { label: "THD+N", unit: "%", precision: 2 },
  amp_peak_v: { label: "Amplitude", unit: "V", precision: 3 },
  carrier_hz: { label: "Carrier", unit: "Hz", precision: 0, global: true },
  isr_cycles_max: { label: "ISR", unit: "cyc", precision: 0, global: true },
  edge_write_agreement_cycles: { label: "Edge agreement", unit: "cyc", precision: 0, global: true },
  // i2c_peripheral (an external chip programmed over I²C)
  sequence_steps: { label: "Datasheet steps", unit: "", precision: 0 },
  i2c_address: { label: "I²C address", unit: "", precision: 0, global: true },
  i2c_transactions: { label: "I²C transactions", unit: "", precision: 0, global: true },
  other_outputs: { label: "Pins driven", unit: "", precision: 0, global: true },
  spm_instructions: { label: "SPM", unit: "", precision: 0, global: true },
};

/** verify/v1 metric rows → chips, split into the signal's own measurements and the carrier/timing ones. */
export function readouts(r: ReportT): { signal: MetricT[]; global: MetricT[] } {
  const signal: MetricT[] = [];
  const global: MetricT[] = [];
  for (const row of r.metrics) {
    const meta = METRIC[row.name] ?? { label: row.name.replace(/_/g, " "), unit: "", precision: 3 };
    const m: MetricT = { name: row.name, label: meta.label, value: row.measured, unit: meta.unit, precision: meta.precision, gate: row.gate, pass: row.pass, method: row.method };
    (meta.global ? global : signal).push(m);
  }
  return { signal, global };
}

/** i2c_peripheral and r2r_dds: what the scope draws. The verifier's own series, never a live pin: for an external I²C
 *  chip, its output computed from the datasheet's equations on the bytes the simulated ATmega328P sent it (a 0/1
 *  trace); for a resistor DAC, the network voltage computed from the PORT writes the firmware made (volts). */
export function i2cScope(plan: PlanT | null, report: ReportT | null): { freqHz: number; label: string; shape: string; analog: boolean; t: number[]; v: number[]; note: string } | null {
  if (!plan || !plan.waveform || !plan.output) return null;
  const s = report?.series;
  if (plan.strategy === "i2c_peripheral" && plan.peripheral) {
    return {
      freqHz: plan.waveform.freq_hz,
      label: `${plan.peripheral.refdes} ${plan.output.function} (${plan.output.net}), modelled from the ${plan.peripheral.device} datasheet`,
      shape: "square",
      analog: false,
      t: s?.t_ms ?? [],
      v: (s?.digital ?? []).map((x) => 5 * x),
      note: `The ATmega328P and its I²C bus were simulated; ${plan.peripheral.device} is a model built from its datasheet, and this trace is its datasheet equation applied to the bytes the firmware actually sent it.`,
    };
  }
  if (plan.strategy === "r2r_dds" && plan.dac) {
    return {
      freqHz: plan.waveform.freq_hz,
      label: `${plan.dac.node}: ${plan.dac.bits.length}-bit resistor DAC on ${plan.dac.port}, computed from the PORT writes`,
      shape: plan.waveform.shape,
      analog: true,
      t: s?.t_ms ?? [],
      v: s?.analog_v ?? [],
      note: "The ATmega328P was simulated; the resistor network (weights solved from the drawn resistors, ideal and unloaded) is computed from the PORT writes the firmware made, not simulated.",
    };
  }
  return null;
}

/* ── scope configuration ───────────────────────────────────────────── */

export interface ScopeConfig {
  probe: { port: "B" | "C" | "D"; bit: number };
  pwm: { timer: "Timer1" | "Timer2"; oc: string; top: number; prescaler: number };
  /** analog: rebuild the RC node from the OCR write log; digital: show the pin itself */
  analog: boolean;
  stages: { r_ohm: number; c_farad: number }[];
  freqHz: number;
  shape: string;
  label: { main: string; lane: string };
  assumedFilter: boolean;
}

/** plan/v1 → what the live scope needs. null when the plan has no runnable output. */
export function scopeConfig(plan: PlanT | null): ScopeConfig | null {
  if (!plan || plan.status !== "ok" || !plan.output || !plan.timer || !plan.waveform) return null;
  if (plan.strategy === "i2c_peripheral" || plan.strategy === "r2r_dds") return null; // no PWM pin to probe: see staticScope
  const pm = /^P([BCD])([0-7])$/.exec(plan.output.port);
  if (!pm) return null;
  const analog = plan.strategy === "dds_pwm_rc" && !!plan.rc?.r_ohm && !!plan.rc?.c_f;
  const o = plan.output;
  return {
    probe: { port: pm[1] as "B" | "C" | "D", bit: Number(pm[2]) },
    pwm: { timer: plan.timer.name === "TIMER1" ? "Timer1" : "Timer2", oc: o.function, top: plan.timer.top, prescaler: plan.timer.prescaler },
    analog,
    stages: analog ? [{ r_ohm: plan.rc!.r_ohm!, c_farad: plan.rc!.c_f! }] : [],
    freqHz: plan.waveform.freq_hz,
    shape: plan.waveform.shape,
    label: {
      main: analog ? `${o.net}  (RC from ${o.arduino})` : `${o.drive_net}  (${o.arduino} pin)`,
      lane: `${o.arduino}  ${o.port} · ${o.function}`,
    },
    assumedFilter: plan.rc?.source === "assumed_external",
  };
}

/** 1-2-5 scope time base showing about three periods of `f` Hz: seconds per division (10 divisions). */
export function timebase(freqHz: number): number {
  const want = 3 / freqHz / 10;
  const exp = Math.floor(Math.log10(want));
  for (const m of [1, 2, 5, 10]) {
    const v = m * 10 ** exp;
    if (v >= want * 0.999) return v;
  }
  return 10 ** (exp + 1);
}
