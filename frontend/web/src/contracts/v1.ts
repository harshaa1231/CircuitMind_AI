/**
 * Contracts, frontend side.
 *
 * The backend's CONTRACTS.md (pydantic models in services/api/cm/contracts.py) is the master copy of every
 * artifact shape. This file mirrors the fields the UI reads, validated at runtime with zod at the network
 * boundary (lib/run/backend.ts). zod objects strip unknown keys, so backend additions never break the UI; a
 * missing or mistyped field stops the run with a visible "doesn't match the contract" error (never patched).
 *
 * RunEvent is the UI's own internal event stream: the browser orchestrates the backend (CONTRACTS.md §12:
 * /plan → /generate → build service → simverify Worker → /repair) and turns each real response into events
 * for the reducer. It is not a wire format.
 */
import { z } from "zod";

// no runtime code generation: the page CSP has no 'unsafe-eval' (src/proxy.ts)
z.config({ jitless: true });

/* ── §0 shared ─────────────────────────────────────────────────────── */

const Status = z.enum(["known", "unknown", "ambiguous", "not_applicable"]);
/** Field<T> = {value, status, candidates?}: value is null unless the backend knows it */
const F = <T extends z.ZodTypeAny>(t: T) =>
  z.object({ value: t.nullable().optional(), status: Status, candidates: z.array(t).nullable().optional() });

export const Cite = z.object({
  doc: z.enum(["datasheet", "schematic", "atdf"]).default("datasheet"),
  page: z.number().int().nullable().optional(),
  section: z.string().nullable().optional(),
  quote: z.string().nullable().optional(),
  verified: z.boolean().default(false),
  evidence: z.enum(["text", "table", "figure", "scan"]).default("text"),
  figure: z.string().nullable().optional(),
  corroborated_by: z.array(z.string()).default([]),
});

/* ── §2 netlist/v1 ─────────────────────────────────────────────────── */

export const Netlist = z.object({
  schema: z.literal("netlist/v1"),
  run_id: z.string(),
  components: z.array(
    z.object({
      refdes: z.string(),
      part: F(z.string()),
      value: F(z.string()),
      package: F(z.string()),
      page: z.number().int().nullable().optional(),
      pins: z
        .array(
          z.object({
            number: z.string(),
            name: z.string().nullable().optional(),
            net: F(z.string()),
            provenance: z
              .object({
                b1: z.string().nullable().optional(),
                b2: z.string().nullable().optional(),
                resolved_by: z.enum(["agree", "requery", "human"]).nullable().optional(),
              })
              .nullable()
              .optional(),
          }),
        )
        .default([]),
    }),
  ),
  nets: z.array(z.object({ name: z.string(), kind: z.enum(["signal", "power", "ground", "nc"]), members: z.array(z.tuple([z.string(), z.string()])) })),
  target: z.object({ refdes: z.string(), part: z.string(), reason: z.string() }).nullable().optional(),
  /** the datasheet's chip when it is an I²C chip the target (its host) programs */
  peripheral: z.object({ refdes: z.string(), part: z.string(), reason: z.string() }).nullable().optional(),
  disputes: z.array(z.object({ refdes: z.string(), pin: z.string(), candidates: z.array(z.string()), reason: z.string() })).default([]),
  validation: z
    .object({
      errors: z.array(z.object({ code: z.string(), message: z.string() })).default([]),
      warnings: z.array(z.object({ code: z.string(), message: z.string(), refs: z.array(z.string()).default([]) })).default([]),
    })
    .default({ errors: [], warnings: [] }),
  stats: z.object({ calls: z.number().int().default(0), models: z.record(z.string(), z.string()).default({}) }).partial().default({}),
});

/* ── §3 device_facts/v1 ────────────────────────────────────────────── */

export const DeviceFacts = z.object({
  schema: z.literal("device_facts/v1"),
  mode: z.enum(["datasheet+atdf", "datasheet_only"]),
  device: z.object({ mpn: F(z.string()) }),
  document: z.object({ id: F(z.string()), revision: F(z.string()), sha256: z.string(), pages: z.number().int() }),
  packages: z.record(
    z.string(),
    z.object({
      pins: z.array(z.object({ number: z.string(), name: z.string(), alt: z.array(z.string()).default([]), cite: Cite, alt_cite: Cite.nullable().optional() })).default([]),
    }),
  ),
  registers: z.array(
    z.object({
      name: z.string(),
      address: z.string().nullable().optional(),
      bits: z.array(z.object({ name: z.string(), bit: z.number().int() })).default([]),
      cite: Cite,
      atdf: z.object({ address: z.string().nullable().optional(), agree: z.boolean() }).nullable().optional(),
    }),
  ),
  rules: z.array(z.object({ id: z.string(), text: z.string(), cite: Cite })),
  /** set when the datasheet is an I²C chip's (cm/peripheral): only the fields the UI reads */
  peripheral: z
    .object({
      device: z.string(),
      device_cite: Cite,
      registers: z.array(z.object({ name: z.string(), address: z.number().int(), access: z.string(), reset: z.number().int().nullable().optional(), cite: Cite })).default([]),
      pins: z.array(z.object({ number: z.string(), name: z.string(), direction: z.string(), cite: Cite })).default([]),
      output_pins: z.array(z.string()).default([]),
      dropped: z.array(z.string()).default([]),
    })
    .nullable()
    .optional(),
});

/* ── §5 spec/v1, §6 plan/v1 ────────────────────────────────────────── */

export const Shape = z.enum(["sine", "square", "triangle", "sawtooth"]);

export const Spec = z.object({
  schema: z.literal("spec/v1"),
  run_id: z.string(),
  raw_prompt: z.string(),
  shape: F(Shape),
  domain: F(z.enum(["analog", "digital"])),
  freq_hz: F(z.number()),
  duty_pct: F(z.number()),
  output_net: F(z.string()),
  tolerances: z.record(z.string(), z.number()).optional(),
  clarification: z.object({ question: z.string(), options: z.array(z.string()).default([]) }).nullable().optional(),
  parsed_by: z.enum(["model", "rules"]).default("model"),
});

export const Plan = z.object({
  schema: z.literal("plan/v1"),
  run_id: z.string(),
  status: z.enum(["ok", "rejected", "needs_clarification"]),
  reason: z.string().nullable().optional(),
  strategy: z.enum(["dds_pwm_rc", "hwpwm_t1_mode14", "hwpwm_t2_mode7", "i2c_peripheral", "r2r_dds"]).nullable().optional(),
  waveform: z.object({ shape: Shape, freq_hz: z.number(), duty_pct: z.number().nullable().optional() }).nullable().optional(),
  output: z
    .object({ net: z.string(), drive_net: z.string(), arduino: z.string(), port: z.string(), package_pin: z.string(), function: z.string() })
    .nullable()
    .optional(),
  timer: z
    .object({ name: z.enum(["TIMER1", "TIMER2"]), wgm: z.number().int(), prescaler: z.number().int(), top: z.number().int(), isr: z.string().nullable().optional(), ocr: z.string() })
    .nullable()
    .optional(),
  carrier_hz: z.number().nullable().optional(),
  dds: z.object({ tuning_word: z.number(), f_actual_hz: z.number() }).nullable().optional(),
  hwpwm: z
    .object({ prescaler: z.number().int(), top_reg: z.string(), top: z.number().int(), cmp_reg: z.string(), cmp: z.number().int(), f_actual_hz: z.number(), duty_actual_pct: z.number() })
    .nullable()
    .optional(),
  rc: z
    .object({
      source: z.enum(["schematic", "assumed_external"]),
      r_ohm: z.number().nullable().optional(),
      c_f: z.number().nullable().optional(),
      fc_hz: z.number().nullable().optional(),
      gain_at_f: z.number().nullable().optional(),
    })
    .nullable()
    .optional(),
  /** i2c_peripheral (added 28 Nov 2026): the ATmega328P programs an external chip over I²C; everything from its datasheet */
  peripheral: z
    .object({
      device: z.string(),
      refdes: z.string(),
      i2c_address: z.number().int(),
      address_why: z.string(),
      period: z.number().int(),
      compare: z.number().int(),
      freq_actual_hz: z.number(),
      duty_actual_pct: z.number(),
      clock_hz: z.number(),
      equation: z.string(),
      steps: z.array(z.object({ op: z.enum(["read", "write"]), reg: z.string(), address: z.number().int(), value: z.number().int().nullable().optional(), expect: z.number().int().nullable().optional(), page: z.number().int().nullable().optional() })),
      tolerance_pct: z.number().nullable().optional(),
    })
    .nullable()
    .optional(),
  /** r2r_dds: a resistor DAC on port pins, driven by a Timer1 compare ISR */
  dac: z
    .object({
      node: z.string(),
      port: z.string(),
      mask: z.number().int(),
      bits: z.array(z.object({ pin: z.string(), port_bit: z.number().int(), weight: z.number() })),
      fs_hz: z.number(),
      tuning_word: z.number(),
      f_actual_hz: z.number(),
    })
    .nullable()
    .optional(),
  budget: z.object({ isr_cycles_gate: z.number().nullable().optional() }).default({}),
  rejected: z.array(z.object({ option: z.string(), reason: z.string() })).default([]),
  evidence: z.array(z.string()).default([]),
  explanation: z.string().default(""),
});

/* ── §7 codegen/v1, §8 build/v1 ────────────────────────────────────── */

export const Codegen = z.object({
  schema: z.literal("codegen/v1"),
  run_id: z.string(),
  generator: z.enum(["llm", "template_fallback"]),
  model: z.string().nullable().optional(),
  attempt: z.number().int().default(1),
  sketch: z.string(),
  lint: z.array(z.object({ rule: z.string(), pass: z.boolean(), detail: z.string().default("") })).default([]),
  explanations: z.array(z.object({ lines: z.array(z.number().int()), text: z.string(), cites: z.array(z.string()).default([]) })).default([]),
  signature: z.record(z.string(), z.unknown()).nullable().optional(),
});

export const Build = z.object({
  schema: z.literal("build/v1"),
  run_id: z.string(),
  ok: z.boolean(),
  stage: z.string().nullable().optional(),
  toolchain: z.string().nullable().optional(),
  flash_bytes: z.number().int().nullable().optional(),
  ram_bytes: z.number().int().nullable().optional(),
  hex: z.string().nullable().optional(),
  hex_sha256: z.string().nullable().optional(),
  violations: z.array(z.string()).default([]),
  diagnostics: z.array(z.object({ line: z.number().int().nullable().optional(), severity: z.string().default("error"), message: z.string() })).default([]),
  ms: z.number().nullable().optional(),
});

/* ── §10 verify/v1 (produced by @circuitmind/simverify, the backend's verifier) ── */

export const FailureClass = z.enum(["SELF_PROGRAMMING", "UNSAFE_PIN", "PIN_NOT_DRIVEN", "REGISTERS_WRONG", "TRACE_INVALID", "CARRIER_WRONG", "FREQ_WRONG", "DUTY_WRONG", "SHAPE_WRONG", "THD_HIGH", "ISR_OVER_BUDGET", "BUS_SILENT", "ADDRESS_WRONG", "SEQUENCE_WRONG"]);

export const Report = z.object({
  schema: z.literal("verify/v1"),
  run_id: z.string(),
  pass: z.boolean(),
  failure_class: FailureClass.nullable().optional(),
  signal_contract: z.object({ node: z.string(), domain: z.enum(["analog", "digital"]), circuit_model: z.string(), window: z.string(), samples_from: z.string() }),
  metrics: z.array(z.object({ name: z.string(), expected: z.unknown().optional(), measured: z.number().nullable(), gate: z.string(), pass: z.boolean(), method: z.string() })),
  /** i2c_peripheral draws the verifier's own series (the chip's output modelled from its datasheet) */
  series: z.object({ t_ms: z.array(z.number()).default([]), digital: z.array(z.number()).default([]), analog_v: z.array(z.number()).default([]) }).partial().optional(),
  limitations: z.array(z.string()).default([]),
  verifier: z.string(),
});

/* ── UI-internal run events ────────────────────────────────────────── */

export const StageName = z.enum(["parse", "datasheet", "plan", "code", "compile", "verify", "repair"]);
/** where an artifact came from: the committed demo cache, or this session's live backend */
export const Origin = z.enum(["cached", "live", "browser"]);
/** run states that end a run without code (CONTRACTS.md §11 RunState) */
export const StopState = z.enum(["rejected", "needs_clarification", "needs_confirmation", "blocked", "not_run"]);

export const TraceStep = z.object({
  t_ms: z.number(),
  stage: StageName,
  kind: z.enum(["model", "tool", "check", "cache"]),
  name: z.string(),
  summary: z.string(),
  attempt: z.number().int().min(1).optional(),
  model: z.string().optional(),
  duration_ms: z.number().optional(),
});

export const Usage = z.object({ profile: z.string(), calls: z.number().int(), cache_hits: z.number().int().default(0), cost_usd: z.number().nullable(), elapsed_ms: z.number() });

export const RunEvent = z.discriminatedUnion("type", [
  z.object({ type: z.literal("run.started"), run_id: z.string(), mode: z.enum(["cached", "live"]), board: z.string().nullable(), t_ms: z.number() }),
  z.object({ type: z.literal("stage"), stage: StageName, status: z.enum(["running", "ok", "fail"]), attempt: z.number().int().min(1), detail: z.string().optional(), t_ms: z.number() }),
  z.object({ type: z.literal("artifact.netlist"), data: Netlist, origin: Origin, t_ms: z.number() }),
  z.object({ type: z.literal("artifact.facts"), data: DeviceFacts, origin: Origin, t_ms: z.number() }),
  z.object({ type: z.literal("artifact.spec"), data: Spec, origin: Origin, t_ms: z.number() }),
  z.object({ type: z.literal("artifact.plan"), data: Plan, origin: Origin, t_ms: z.number() }),
  z.object({
    type: z.literal("code.reset"),
    attempt: z.number().int().min(1),
    file: z.string(),
    generator: z.enum(["llm", "template_fallback"]),
    model: z.string().nullable().optional(),
    origin: Origin,
    t_ms: z.number(),
  }),
  z.object({ type: z.literal("code.delta"), attempt: z.number().int().min(1), text: z.string(), t_ms: z.number() }),
  z.object({ type: z.literal("compile"), attempt: z.number().int().min(1), build: Build, origin: Origin, t_ms: z.number() }),
  z.object({ type: z.literal("verify"), attempt: z.number().int().min(1), report: Report, hex_sha256: z.string(), t_ms: z.number() }),
  z.object({ type: z.literal("repair"), attempt: z.number().int().min(1), codes: z.array(z.string()), summary: z.string(), diff: z.string(), t_ms: z.number() }),
  z.object({ type: z.literal("trace"), step: TraceStep, t_ms: z.number() }),
  /** multi-page documents: which pages the router read and why every other page was skipped (POST /parse/triage) */
  z.object({
    type: z.literal("pagemap"),
    pages: z.array(z.object({ page: z.number().int(), kind: z.string(), sheet: z.string().nullable(), read: z.boolean(), why: z.string().nullable() })),
    target: z.object({ page: z.number().int().nullable(), refdes: z.string() }).nullable(),
    t_ms: z.number(),
  }),
  /** a running server job's plain-word progress (which model is being tried and why) */
  z.object({ type: z.literal("progress"), lines: z.array(z.string()), elapsed_s: z.number(), t_ms: z.number() }),
  z.object({ type: z.literal("usage"), usage: Usage, t_ms: z.number() }),
  z.object({ type: z.literal("run.finished"), verdict: z.enum(["PASS", "FAIL"]), t_ms: z.number() }),
  z.object({
    type: z.literal("run.stopped"),
    state: StopState,
    reasons: z.array(z.string()),
    stage: StageName,
    /** the planner's clarification options (spec/v1), and whether option (b) "assumed external RC" can be chosen */
    options: z.array(z.string()).default([]),
    choice: z.enum(["assume_external_rc", "pick_target"]).nullable().default(null),
    t_ms: z.number(),
  }),
  z.object({ type: z.literal("error"), message: z.string(), code: z.string().optional(), stage: StageName.optional(), t_ms: z.number() }),
]);

/* ── view types (derived from the artifacts above in lib/run/view.ts; never invented) ── */

/** A citation as the code panel shows it. Every field is copied from device_facts/v1. */
export interface FactT {
  id: string;
  symbol: string;
  kind: "register" | "bit" | "pin";
  summary: string;
  address?: string;
  page?: number;
  section?: string;
  quote: string;
  evidence: string;
  verified: boolean;
  /** corroborations: "atdf" (address agreed with the ATDF file), "second_read", "human" */
  corroborated: string[];
}

/** One readout chip, copied from a verify/v1 metric row. */
export interface MetricT {
  name: string;
  label: string;
  value: number | null;
  unit: string;
  precision: number;
  gate: string;
  pass: boolean;
  method: string;
}

export type NetlistT = z.infer<typeof Netlist>;
export type DeviceFactsT = z.infer<typeof DeviceFacts>;
export type SpecT = z.infer<typeof Spec>;
export type PlanT = z.infer<typeof Plan>;
export type CodegenT = z.infer<typeof Codegen>;
export type BuildT = z.infer<typeof Build>;
export type ReportT = z.infer<typeof Report>;
export type ShapeT = z.infer<typeof Shape>;
export type StageNameT = z.infer<typeof StageName>;
export type StopStateT = z.infer<typeof StopState>;
export type OriginT = z.infer<typeof Origin>;
export type TraceStepT = z.infer<typeof TraceStep>;
export type UsageT = z.infer<typeof Usage>;
export type RunEventT = z.infer<typeof RunEvent>;
