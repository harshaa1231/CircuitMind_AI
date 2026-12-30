import type {
  BuildT,
  DeviceFactsT,
  NetlistT,
  OriginT,
  PlanT,
  ReportT,
  RunEventT,
  SpecT,
  StageNameT,
  StopStateT,
  TraceStepT,
  UsageT,
} from "@/contracts/v1";

export type StageStatus = "running" | "ok" | "fail";

/** One chip in the run strip. Repeats are kept: a repair run shows code/compile/verify twice. */
export interface StripEntry {
  stage: StageNameT;
  attempt: number;
  status: StageStatus;
  detail?: string;
}

export interface VerifyResult {
  attempt: number;
  report: ReportT;
  /** sha256 of the exact HEX the verifier ran */
  hex_sha256: string;
}

export interface RepairStep {
  attempt: number;
  codes: string[];
  summary: string;
  diff: string;
}

export interface BoardSnapshot {
  netlist: NetlistT;
  plan: PlanT;
  /** demo board id (the UI shows its name from the demo index) */
  board: string;
}

export interface RunState {
  status: "idle" | "running" | "done" | "stopped" | "error";
  mode: "cached" | "live" | null;
  runId: string | null;
  board: string | null;
  strip: StripEntry[];
  netlist: NetlistT | null;
  facts: DeviceFactsT | null;
  spec: SpecT | null;
  plan: PlanT | null;
  origins: Partial<Record<"netlist" | "facts" | "spec" | "plan" | "code" | "build", OriginT>>;
  code: { attempt: number; file: string; text: string; streaming: boolean; generator: "llm" | "template_fallback" | null; model: string | null };
  compile: { attempt: number; build: BuildT } | null;
  reports: VerifyResult[];
  repairs: RepairStep[];
  trace: TraceStepT[];
  usage: UsageT | null;
  verdict: "PASS" | "FAIL" | null;
  stopped: { state: StopStateT; reasons: string[]; stage: StageNameT; options: string[]; choice: "assume_external_rc" | "pick_target" | null } | null;
  /** multi-page documents: the router's page map (read or skipped, and why) */
  pagemap: { pages: { page: number; kind: string; sheet: string | null; read: boolean; why: string | null }[]; target: { page: number | null; refdes: string } | null } | null;
  /** the latest progress of a running server job (cleared when the step finishes) */
  progress: { lines: string[]; elapsed_s: number } | null;
  error: string | null;
  t_ms: number;
  /** the board from the previous run that had a plan, for the board-swap diff */
  previous: BoardSnapshot | null;
}

export const initialRunState: RunState = {
  status: "idle",
  mode: null,
  runId: null,
  board: null,
  strip: [],
  netlist: null,
  facts: null,
  spec: null,
  plan: null,
  origins: {},
  code: { attempt: 0, file: "sketch.ino", text: "", streaming: false, generator: null, model: null },
  compile: null,
  reports: [],
  repairs: [],
  trace: [],
  usage: null,
  verdict: null,
  stopped: null,
  pagemap: null,
  progress: null,
  error: null,
  t_ms: 0,
  previous: null,
};

export type RunAction = { type: "event"; event: RunEventT } | { type: "reset" } | { type: "fail"; message: string };

function upsertStrip(strip: StripEntry[], e: Extract<RunEventT, { type: "stage" }>): StripEntry[] {
  const i = strip.findIndex((s) => s.stage === e.stage && s.attempt === e.attempt);
  const entry: StripEntry = { stage: e.stage, attempt: e.attempt, status: e.status, detail: e.detail };
  if (i === -1) return [...strip, entry];
  const next = strip.slice();
  next[i] = entry;
  return next;
}

/** running stages end when the run does: a stop or an error closes them as failed */
const closeRunning = (strip: StripEntry[]) => strip.map((s) => (s.status === "running" ? { ...s, status: "fail" as const } : s));

export function runReducer(state: RunState, action: RunAction): RunState {
  if (action.type === "reset") {
    const previous =
      state.netlist && state.plan?.status === "ok" && state.board ? { netlist: state.netlist, plan: state.plan, board: state.board } : state.previous;
    return { ...initialRunState, previous };
  }
  if (action.type === "fail") {
    return { ...state, status: "error", error: action.message, strip: closeRunning(state.strip), code: { ...state.code, streaming: false } };
  }
  const e = action.event;
  const s: RunState = { ...state, t_ms: e.t_ms };
  switch (e.type) {
    case "run.started":
      return { ...s, status: "running", mode: e.mode, runId: e.run_id, board: e.board };
    case "stage":
      return { ...s, strip: upsertStrip(s.strip, e), progress: e.status === "running" ? s.progress : null };
    case "pagemap":
      return { ...s, pagemap: { pages: e.pages, target: e.target } };
    case "progress":
      return { ...s, progress: { lines: e.lines, elapsed_s: e.elapsed_s } };
    case "artifact.netlist":
      return { ...s, netlist: e.data, origins: { ...s.origins, netlist: e.origin } };
    case "artifact.facts":
      return { ...s, facts: e.data, origins: { ...s.origins, facts: e.origin } };
    case "artifact.spec":
      return { ...s, spec: e.data, origins: { ...s.origins, spec: e.origin } };
    case "artifact.plan":
      return { ...s, plan: e.data, origins: { ...s.origins, plan: e.origin } };
    case "code.reset":
      return {
        ...s,
        origins: { ...s.origins, code: e.origin },
        code: { attempt: e.attempt, file: e.file, text: "", streaming: true, generator: e.generator, model: e.model ?? null },
      };
    case "code.delta":
      if (e.attempt !== s.code.attempt) return s;
      return { ...s, code: { ...s.code, text: s.code.text + e.text } };
    case "compile":
      return { ...s, code: { ...s.code, streaming: false }, compile: { attempt: e.attempt, build: e.build }, origins: { ...s.origins, build: e.origin } };
    case "verify":
      return { ...s, code: { ...s.code, streaming: false }, reports: [...s.reports, { attempt: e.attempt, report: e.report, hex_sha256: e.hex_sha256 }] };
    case "repair":
      return { ...s, repairs: [...s.repairs, { attempt: e.attempt, codes: e.codes, summary: e.summary, diff: e.diff }] };
    case "trace":
      return { ...s, trace: [...s.trace, e.step] };
    case "usage":
      return { ...s, usage: e.usage };
    case "run.finished":
      return { ...s, status: "done", verdict: e.verdict, code: { ...s.code, streaming: false } };
    case "run.stopped":
      return { ...s, status: "stopped", stopped: { state: e.state, reasons: e.reasons, stage: e.stage, options: e.options ?? [], choice: e.choice ?? null }, strip: closeRunning(s.strip), code: { ...s.code, streaming: false } };
    case "error":
      return {
        ...s,
        status: "error",
        error: e.stage ? `Stopped at ${e.stage}: ${e.message}` : e.message,
        strip: closeRunning(s.strip),
        code: { ...s.code, streaming: false },
      };
  }
}

/** The latest verify result, for the HEX it describes. */
export function latestReport(s: RunState): VerifyResult | null {
  return s.reports.length ? s.reports[s.reports.length - 1] : null;
}

/**
 * The HEX the latest verify report describes. The scope runs exactly this file (matched by sha256), so the
 * live view and the report cannot disagree.
 */
export function reportedHex(s: RunState): string | null {
  const r = latestReport(s);
  const b = s.compile?.build;
  if (!r || !b?.hex || s.compile?.attempt !== r.attempt) return null;
  if (b.hex_sha256 && b.hex_sha256 !== r.hex_sha256) return null;
  return b.hex;
}

/** Lines in the current file changed by the most recent repair (1-based). */
export function repairedLines(diff: string): Set<number> {
  const out = new Set<number>();
  let line = 0;
  for (const l of diff.split("\n")) {
    const h = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(l);
    if (h) {
      line = Number(h[1]);
      continue;
    }
    if (!line) continue;
    if (l.startsWith("+") && !l.startsWith("+++")) {
      out.add(line);
      line++;
    } else if (l.startsWith("-") && !l.startsWith("---")) {
      // removed line: no advance in the new file
    } else {
      line++;
    }
  }
  return out;
}
