/**
 * The run orchestrator: the browser drives the real backend (CONTRACTS.md §12; ARCHITECTURE.md §4) and turns
 * every real response into RunEvents for the reducer. No decision is made here: states, reasons, code, builds
 * and verdicts come from the API, the build service, the committed demo cache, or simverify (the backend's own
 * verifier, run in a Web Worker).
 *
 *   parse     demo board → committed VLM parse (demo cache) · other schematic → POST /parse/schematic (key + consent)
 *   datasheet library facts (sha256 match, 0 calls) · other → /parse/datasheet/locate + /extract (pages subset)
 *   plan      POST /plan (cache-first, no key needed for cached answers) · cached mode → the cached spec/plan/state
 *   code      POST /generate · cached mode → cached codegen/v1
 *   compile   build service POST /build (signed code only) · or the cached build/v1 of the identical sketch
 *   verify    simverify Worker on the exact HEX (fresh simulation every run)
 *   repair    POST /repair (≤ 3, then the labelled template fallback; the API enforces the limit)
 *
 * Security (SECURITY.md §4.4): no key ever reaches the browser (live calls use the server's public daily budget);
 * nothing but the request goes to the build service. Every API response is validated against the contract.
 */
import type { ZodType } from "zod";
import type { BuildT, CodegenT, DeviceFactsT, NetlistT, OriginT, PlanT, ReportT, RunEventT, SpecT, StageNameT, StopStateT } from "@/contracts/v1";
import { unifiedDiff } from "./diff";

export const API_BASE = (process.env.NEXT_PUBLIC_CIRCUITMIND_API ?? "").replace(/\/$/, "");
export const BUILD_BASE = (process.env.NEXT_PUBLIC_CIRCUITMIND_BUILD ?? "").replace(/\/$/, "");
export const liveAvailable = API_BASE.length > 0;
const contracts = () => import("@/contracts/v1");


export interface Confirmation {
  refdes: string;
  pin: string;
  net: string;
}

/* ── demo cache (public/demo, exported from data/demo_cache by scripts/export_ui_demo.py) ── */

export interface DemoEntry {
  board: string;
  name: string;
  pdf: string;
  schematic_sha256: string;
  cached_at: string;
  datasheet: { sha256: string; title: string };
  /** how the UI frames this board: works end to end, asks the person something, or a deliberate safety test */
  kind: "works" | "asks" | "safety";
  /** one plain sentence on what this board is for (DEMO_BOARDS.md) */
  about: string;
  /** expect: the outcome the demo is designed to show (eval/prompts.yaml); state: what the cached run did */
  prompts: { id: string; prompt: string; state: string; expect: string | null; assume_external_rc: boolean }[];
  has_disputes: boolean;
}

interface CachedPrompt {
  prompt: { id: string; prompt: string; expect?: { assume_external_rc?: boolean } };
  /** the outcome before the person's choice, for prompts cached with option (b) (scripts/export_ui_demo.py) */
  unchosen?: { state: string; reasons: string[]; options: string[]; choice: "assume_external_rc" | null };
  spec?: unknown;
  plan?: unknown;
  codegen?: unknown;
  build?: unknown;
  run?: { state: string; cost?: { model_calls: number; cache_hits: number } };
  notes?: string[];
}

/* ── saved runs: save a finished live run, replay it later with no model and no key ──
 * The file holds the run's own artifacts (netlist, device facts, spec, plan, signed codegen, build with the HEX, page
 * map). Replay goes through the demo-cache path: the HEX is simulated and verified again in the browser. */
export interface SavedRun {
  format: "circuitmind-saved-run/v1";
  saved_at: string;
  schematic: { name: string; sha256: string; b64?: string };
  datasheet_sha256: string | null;
  prompt: string;
  verdict: "PASS" | "FAIL";
  netlist: unknown;
  device_facts: unknown;
  pagemap: { pages: PageRow[]; target: Selection["target"] } | null;
  spec: unknown;
  plan: unknown;
  codegen: unknown;
  build: unknown;
}
let LAST_RUN: SavedRun | null = null;
/** the last finished live run in this tab, as a file for "Save this run" (null when none) */
export function lastRunForSaving(): SavedRun | null {
  return LAST_RUN;
}
const SAVED = new Map<string, { bundle: DemoBundle; file: File }>();
/** the schematic file of a registered saved run (for the preview), or null */
export function savedRunFile(board: string): File | null {
  return SAVED.get(board)?.file ?? null;
}
/** register a saved-run file for replay → the demo entry to show (throws on a file that isn't a saved run) */
export function registerSavedRun(raw: unknown): { entry: DemoEntry; file: File } {
  const r = raw as SavedRun;
  if (!r || r.format !== "circuitmind-saved-run/v1" || !r.netlist || !r.plan || !r.codegen || !r.build) {
    throw new Error("This isn't a CircuitMind saved run (.json from 'Save this run').");
  }
  const board = `saved_${r.schematic.sha256.slice(0, 10)}_${Object.keys(Object.fromEntries(SAVED)).length}`;
  const bytes = r.schematic.b64 ? Uint8Array.from(atob(r.schematic.b64), (c) => c.charCodeAt(0)) : new Uint8Array();
  const file = new File([bytes], r.schematic.name, { type: r.schematic.name.endsWith(".pdf") ? "application/pdf" : "image/png" });
  const bundle: DemoBundle = {
    board, name: `Saved run: ${r.schematic.name}`, cached_at: r.saved_at, netlist: r.netlist, device_facts: r.device_facts,
    pagemap: r.pagemap,
    prompts: { p1: { prompt: { id: "p1", prompt: r.prompt }, spec: r.spec, plan: r.plan, codegen: r.codegen, build: r.build, run: { state: r.verdict === "PASS" ? "verified" : "verification_failed" } } },
  };
  SAVED.set(board, { bundle, file });
  const entry: DemoEntry = {
    board, name: `Saved run: ${r.schematic.name}`, pdf: "", schematic_sha256: r.schematic.sha256, cached_at: r.saved_at,
    datasheet: { sha256: r.datasheet_sha256 ?? "", title: "from the saved run" }, kind: "works",
    about: `A live run saved on ${r.saved_at.slice(0, 16).replace("T", " ")}: replayed from the file with no model and no key; the HEX is simulated and verified again in this browser.`,
    prompts: [{ id: "p1", prompt: r.prompt, state: r.verdict === "PASS" ? "verified" : "verification_failed", expect: null, assume_external_rc: false }],
    has_disputes: false,
  };
  return { entry, file };
}

interface DemoBundle {
  board: string;
  pagemap?: { pages: PageRow[]; target: Selection["target"] } | null;
  name: string;
  cached_at: string;
  netlist: unknown;
  device_facts: unknown;
  netlist_unconfirmed?: unknown;
  confirmations?: Confirmation[];
  unconfirmed_gate?: { state: string; reasons: string[] };
  prompts: Record<string, CachedPrompt>;
}

export { sha256Hex } from "./sha256";
import { sha256Hex } from "./sha256";

export async function loadDemoIndex(): Promise<DemoEntry[]> {
  const r = await fetch("/demo/index.json");
  if (!r.ok) throw new Error(`demo index: HTTP ${r.status}`);
  return (await r.json()) as DemoEntry[];
}

/** fetch with one retry on a network error or a 5xx (Vercel's edge occasionally drops a request) */
export async function fetchRetry(url: string): Promise<Response> {
  for (let i = 0; ; i++) {
    try {
      const r = await fetch(url);
      if (r.status < 500 || i >= 1) return r;
    } catch (e) {
      if (i >= 1) throw e;
    }
    await sleep(400);
  }
}

async function loadBundle(board: string): Promise<DemoBundle> {
  const saved = SAVED.get(board);
  if (saved) return saved.bundle;
  if (!/^[a-z0-9_]+$/.test(board)) throw new Error("bad board id");
  const r = await fetchRetry(`/demo/${board}.json`);
  if (!r.ok) throw new Error(`demo ${board}: HTTP ${r.status}`);
  return (await r.json()) as DemoBundle;
}

/* ── network ───────────────────────────────────────────────────────── */

export class RunFailure extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly stage?: StageNameT,
  ) {
    super(message);
  }
}

async function check<T>(schema: ZodType<T>, data: unknown, what: string, stage: StageNameT): Promise<T> {
  const r = schema.safeParse(data);
  if (!r.success) {
    const i = r.error.issues[0];
    throw new RunFailure(`${what} doesn't match the contract at ${i?.path.join(".") || "(root)"}: ${i?.message}. Run stopped so nothing unverified is shown.`, "CONTRACT", stage);
  }
  // validated; return the backend's own object untouched (zod strips keys the UI doesn't read, and artifacts go
  // back to the API, whose models forbid partial artifacts)
  return data as T;
}

async function handle<T>(r: Response, stage: StageNameT): Promise<T> {
  let body: unknown = null;
  try {
    body = await r.json();
  } catch {
    /* non-JSON */
  }
  if (!r.ok) {
    const e = (body as { error?: { code?: string; message?: string } } | null)?.error;
    throw new RunFailure(e?.message ?? `HTTP ${r.status}`, e?.code ?? `HTTP_${r.status}`, stage);
  }
  return body as T;
}

/**
 * Long model work runs as a server job (Modal caps a web request at 150 s): POST …?async=1 → 202 {job_id},
 * then poll GET /jobs/{id} until it is done. A fast answer (e.g. a cached repair) may come back directly (200).
 */
interface CallRow {
  what: string;
  model: string | null;
  source: string;
  seconds: number;
}

/** what the run is waiting on right now (for Stop to cancel it server-side) and who to tell about progress */
interface JobHooks {
  onStart?(jobId: string): void;
  onProgress?(lines: string[], elapsed: number): void;
}

async function pollJob<T>(jobId: string, stage: StageNameT, signal: AbortSignal, hooks: JobHooks = {}): Promise<T> {
  hooks.onStart?.(jobId);
  const deadline = Date.now() + 15 * 60_000;
  while (Date.now() < deadline) {
    await sleep(2500);
    if (signal.aborted) throw new DOMException("aborted", "AbortError");
    let r: Response;
    try {
      r = await fetch(`${API_BASE}/jobs/${encodeURIComponent(jobId)}`, { signal });
    } catch (e) {
      if (signal.aborted) throw e;
      continue; // a dropped poll is retried on the next tick
    }
    const j = await handle<{ status: string; result?: T; http?: number; error?: { code?: string; message?: string }; progress?: string[]; elapsed_s?: number }>(r, stage);
    if (j.progress) hooks.onProgress?.(j.progress, j.elapsed_s ?? 0);
    if (j.status === "done") return j.result as T;
    if (j.status === "error") throw new RunFailure(j.error?.message ?? "the server job failed", j.error?.code ?? `HTTP_${j.http}`, stage);
  }
  throw new RunFailure("The server took more than 15 minutes; try again (finished steps are saved and won't be paid for twice).", "JOB_TIMEOUT", stage);
}

async function maybeJob<T>(r: Response, stage: StageNameT, signal: AbortSignal, hooks: JobHooks = {}): Promise<T> {
  if (r.status === 202) {
    const { job_id } = await handle<{ job_id: string }>(r, stage);
    return pollJob<T>(job_id, stage, signal, hooks);
  }
  return handle<T>(r, stage);
}

/** Stop: tell the server to cancel a running job (best effort; the run is already abandoned locally). */
export function cancelJob(jobId: string): void {
  fetch(`${API_BASE}/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }).catch(() => {});
}

/** the current run's id, sent as X-Run-Id so the server's run log can join one run's steps (metadata only) */
let RUN_TAG = "";

/* ── the owner's reserved budget (SECURITY.md §4.4) ────────────────────
 * Opening the site once as https://…/#owner=<DEMO_KEY> keeps the key in this tab's sessionStorage and sends it as
 * X-Demo-Key, which the API checks (constant-time) and which skips the public daily cap. A URL fragment is never sent
 * to any server or written to any log; the fragment is removed from the address bar at once. The key is not in the
 * bundle and there is no key field. "#owner=off" forgets it. */
const OWNER = "cm.owner";
export function claimOwnerFragment(): boolean {
  if (typeof window === "undefined") return false;
  const m = /^#owner=([A-Za-z0-9_\-.~+/=]{8,256}|off)$/.exec(window.location.hash);
  if (m) {
    try {
      if (m[1] === "off") sessionStorage.removeItem(OWNER);
      else sessionStorage.setItem(OWNER, m[1]);
    } catch {
      /* storage blocked: stay public */
    }
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  return ownerKey() !== null;
}
export function ownerKey(): string | null {
  try {
    return typeof window === "undefined" ? null : sessionStorage.getItem(OWNER);
  } catch {
    return null;
  }
}
/* ── a visitor's own Gemini API key (SECURITY.md §4.4) ────────────────
 * Optional. Kept only in this tab's sessionStorage (gone when the tab closes) and sent only to the CircuitMind API with
 * this visitor's requests; the server uses it for those runs and never stores or logs it. */
const GKEY = "cm.gkey";
export const GEMINI_KEY_RX = /^[A-Za-z0-9_\-.]{20,200}$/; // "AIza…" and the newer "AQ.…" keys; Google decides
const gkeyListeners = new Set<() => void>();
export function userGeminiKey(): string | null {
  try {
    return typeof window === "undefined" ? null : sessionStorage.getItem(GKEY);
  } catch {
    return null;
  }
}
export function setUserGeminiKey(k: string | null): void {
  try {
    if (k) sessionStorage.setItem(GKEY, k);
    else sessionStorage.removeItem(GKEY);
  } catch {
    /* storage blocked: the key can't be kept */
  }
  gkeyListeners.forEach((f) => f());
}
export function subscribeUserGeminiKey(f: () => void): () => void {
  gkeyListeners.add(f);
  return () => gkeyListeners.delete(f);
}
function withAuth(h: Record<string, string>): Record<string, string> {
  const k = ownerKey();
  if (k) h["X-Demo-Key"] = k;
  const g = userGeminiKey();
  if (g) h["X-User-Gemini-Key"] = g;
  if (RUN_TAG) h["X-Run-Id"] = RUN_TAG;
  return h;
}

async function apiPost<T>(path: string, body: unknown, stage: StageNameT, signal: AbortSignal, asJob = false, hooks: JobHooks = {}): Promise<T> {
  const headers = withAuth({ "Content-Type": "application/json" });
  let r: Response;
  try {
    r = await fetch(`${API_BASE}${path}${asJob ? "?async=1" : ""}`, { method: "POST", headers, body: JSON.stringify(body), signal });
  } catch (e) {
    if (signal.aborted) throw e;
    throw new RunFailure(`Can't reach the server at ${API_BASE}. Check the connection and run again.`, "API_UNREACHABLE", stage);
  }
  return maybeJob<T>(r, stage, signal, hooks);
}

async function apiForm<T>(path: string, form: FormData, stage: StageNameT, signal: AbortSignal, asJob = false, hooks: JobHooks = {}): Promise<T> {
  const headers = withAuth({});
  let r: Response;
  try {
    r = await fetch(`${API_BASE}${path}${asJob ? "?async=1" : ""}`, { method: "POST", headers, body: form, signal });
  } catch (e) {
    if (signal.aborted) throw e;
    throw new RunFailure(`Can't reach the server at ${API_BASE}. Check the connection and run again.`, "API_UNREACHABLE", stage);
  }
  return maybeJob<T>(r, stage, signal, hooks);
}

/** {sketch, signature} go unchanged to the build service: no key, no other data. */
async function buildPost(cg: CodegenT, runId: string, signal: AbortSignal): Promise<unknown> {
  const r = await fetch(`${BUILD_BASE}/build`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sketch: cg.sketch, signature: cg.signature, run_id: runId }),
    signal,
  });
  if (r.status === 401) return r.json(); // a failed signature check still returns a build/v1 body
  return handle<unknown>(r, "compile");
}

/* ── suggestions (Groq first; the planner checks each one) ─────────── */

export interface Suggestion {
  prompt: string;
  why: string;
  /** the deterministic planner's own reading of the suggestion: it would generate exactly this */
  checked: { strategy: string; pin: string; net: string; shape: string; freq_hz: number; then?: string[] };
}

/** how to improve the request for THIS board, in plain words (deterministic: no model call, no key) */
export async function improveTips(input: { prompt: string; netlist: NetlistT; facts: DeviceFactsT }, signal: AbortSignal): Promise<string[]> {
  const r = await apiPost<{ tips: string[] }>("/suggest/tips", { prompt: input.prompt, netlist: input.netlist, device_facts: input.facts }, "plan", signal);
  return r.tips;
}

export async function suggestFixes(
  input: { prompt: string; outcome: string; reasons: string[]; netlist: NetlistT; facts: DeviceFactsT; clockConfirmed?: boolean },
  signal: AbortSignal,
): Promise<{ suggestions: Suggestion[]; model: string | null; note?: string }> {
  return apiPost(
    "/suggest",
    { prompt: input.prompt, outcome: input.outcome, reasons: input.reasons.slice(0, 6).map((r) => r.slice(0, 400)), netlist: input.netlist, device_facts: input.facts, clock_confirmed: !!input.clockConfirmed },
    "plan",
    signal,
  );
}

/* ── simulate + verify (simverify Worker) ──────────────────────────── */

/** simverify in a Worker. A worker that fails to LOAD (a dropped chunk fetch: onerror with no message) is retried
 *  once in a fresh worker; a verifier error from inside the worker is never retried. */
async function verifyInWorker(hex: string, plan: PlanT, spec: SpecT | null): Promise<unknown> {
  try {
    return await verifyOnce(hex, plan, spec);
  } catch (e) {
    if (e instanceof RunFailure && e.code === "WORKER_LOAD") return verifyOnce(hex, plan, spec);
    throw e;
  }
}

function verifyOnce(hex: string, plan: PlanT, spec: SpecT | null): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const w = new Worker(new URL("../../workers/verify.worker.ts", import.meta.url), { type: "module" });
    w.onmessage = (ev: MessageEvent<{ type: string; report?: unknown; code?: string; message?: string }>) => {
      const m = ev.data;
      if (m.type === "done") {
        resolve(m.report);
        w.terminate();
      } else if (m.type === "error") {
        reject(new RunFailure(m.message ?? "simulator error", m.code ?? "SIM_ERROR", "verify"));
        w.terminate();
      }
    };
    w.onerror = (e) => {
      reject(new RunFailure(e.message || "the simulator didn't load; check the connection and run again", e.message ? "WORKER_ERROR" : "WORKER_LOAD", "verify"));
      w.terminate();
    };
    w.postMessage({ type: "run", hex, plan, spec });
  });
}

/* ── datasheet upload mode (pages subset, never the whole file) ───── */

async function pageTexts(buf: ArrayBuffer): Promise<{ page: number; text: string }[]> {
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
  const doc = await pdfjs.getDocument({ data: new Uint8Array(buf.slice(0)) }).promise;
  const out: { page: number; text: string }[] = [];
  for (let i = 1; i <= Math.min(doc.numPages, 800); i++) {
    const tc = await (await doc.getPage(i)).getTextContent();
    const text = tc.items.map((it) => ("str" in it ? it.str + (it.hasEOL ? "\n" : " ") : "")).join("");
    out.push({ page: i, text: text.slice(0, 20000) });
  }
  return out;
}

async function datasheetFacts(file: File, sha: string, consent: boolean, signal: AbortSignal, trace: (s: string) => void, hooks: JobHooks = {}): Promise<{ facts: unknown; library: boolean }> {
  const buf = await file.arrayBuffer();
  trace("reading page text in this browser (pdf.js text layer; the datasheet is not the schematic)");
  const pages = await pageTexts(buf);
  const loc = await apiPost<{ library_hit: boolean; device_facts?: unknown; targets?: Record<string, number[]> }>(
    "/parse/datasheet/locate",
    { sha256: sha, pages },
    "datasheet",
    signal,
  );
  if (loc.library_hit && loc.device_facts) return { facts: loc.device_facts, library: true };
  const wanted = Array.from(new Set(Object.values(loc.targets ?? {}).flat()))
    .sort((a, b) => a - b)
    .slice(0, 12);
  if (!wanted.length) throw new RunFailure("No register or pinout sections were found in this datasheet.", "NO_PAGES", "datasheet");
  if (!consent) throw new RunFailure("Tick the consent box to send these datasheet pages to the model.", "CONSENT_REQUIRED", "datasheet");
  const { PDFDocument } = await import("pdf-lib");
  const form = new FormData();
  // the browser copies the located pages into a subset. pdf-lib refuses an encrypted PDF (Microchip datasheets carry a
  // permissions lock that opens without a password), so then the whole file goes and the server cuts the same pages
  const src = await PDFDocument.load(buf).catch((e: unknown) => {
    if (e instanceof Error && /encrypted/i.test(e.message)) return null;
    throw e;
  });
  if (src) {
    const sub = await PDFDocument.create({ updateMetadata: false });
    for (const p of await sub.copyPages(src, wanted.map((p) => p - 1))) sub.addPage(p);
    form.append("subset", new Blob([(await sub.save()) as BlobPart], { type: "application/pdf" }), "subset.pdf");
  } else {
    trace("the datasheet PDF is permissions-locked: sending the whole file; the server cuts the same pages");
    form.append("whole", file, file.name);
  }
  form.append("orig_pages", JSON.stringify(wanted));
  form.append("sha256", sha);
  form.append("consent_third_party_model", "true");
  trace(`extracting facts from pages ${wanted.join(", ")}`);
  const ex = await apiForm<{ device_facts: unknown }>("/parse/datasheet/extract", form, "datasheet", signal, true, hooks);
  return { facts: ex.device_facts, library: false };
}

/* ── multi-page schematics: the page router (POST /parse/triage, /parse/select) ── */

interface PageRow {
  page: number;
  kind: string;
  sheet: string | null;
  read: boolean;
  why: string | null;
}
interface Selection {
  state: string;
  message: string;
  candidates: { page: number; refdes: string; part: string | null }[];
  target: { page: number | null; refdes: string } | null;
  selected: number[];
  pages: PageRow[];
}
/** what this tab has already read: the same schematic + datasheet (+ the same chip choice) with a NEW request reuses
 *  the datasheet facts, the page map and the schematic reading: 0 model calls, straight to planning and code */
const READ = new Map<string, { facts: unknown; netlist: unknown; pagemap: { pages: PageRow[]; target: Selection["target"] } | null }>();
/** triage answers per document (sha256 of the PDF): answering the router's question costs no model call */
const TRIAGE = new Map<string, unknown[]>();
const MAX_DOC_PAGES = 80;

/** Copy pages (1-based) of a PDF into a new PDF. Bytes are copied with pdf-lib; nothing is rendered or read. */
export async function copyPdfPages(src: import("pdf-lib").PDFDocument, pages: number[]): Promise<Blob> {
  const { PDFDocument } = await import("pdf-lib");
  const out = await PDFDocument.create({ updateMetadata: false });
  for (const p of await out.copyPages(src, pages.map((n) => n - 1))) out.addPage(p);
  return new Blob([(await out.save()) as BlobPart], { type: "application/pdf" });
}

async function toSaved(input: RunInput, verdict: "PASS" | "FAIL", r: { netlist: unknown; facts: unknown; pagemap: SavedRun["pagemap"]; spec: unknown; plan: unknown; cg: unknown; b: unknown }): Promise<SavedRun> {
  const buf = await input.schematic.arrayBuffer();
  let b64: string | undefined;
  if (buf.byteLength <= 8 * 1024 * 1024) {           // the schematic itself, so the replay can show it (up to 8 MB)
    const u = new Uint8Array(buf);
    let bin = "";
    for (let i = 0; i < u.length; i += 0x8000) bin += String.fromCharCode(...u.subarray(i, i + 0x8000));
    b64 = btoa(bin);
  }
  return {
    format: "circuitmind-saved-run/v1", saved_at: new Date().toISOString(),
    schematic: { name: input.schematic.name, sha256: await sha256Hex(buf), b64 }, datasheet_sha256: input.datasheetSha,
    prompt: input.prompt, verdict, netlist: r.netlist, device_facts: r.facts, pagemap: r.pagemap,
    spec: r.spec, plan: r.plan, codegen: r.cg, build: r.b,
  };
}

/* ── the run ───────────────────────────────────────────────────────── */

export interface RunInput {
  mode: "cached" | "live";
  demo: DemoEntry | null;
  schematic: File;
  datasheet: File | null;
  datasheetSha: string | null;
  prompt: string;
  confirmations: Confirmation[];
  consent: boolean;
  /** the person chose the planner's option (b): firmware for an assumed external RC (1 kΩ + 100 nF) */
  assumeExternalRc: boolean;
  /** multi-page documents with several candidate MCUs: the person's answer, "<page>:<refdes>" */
  target?: string | null;
  /** the person confirmed a 16 MHz crystal/resonator on XTAL1/XTAL2 (the reader couldn't trace it) */
  clockConfirmed?: boolean;
}

export interface RunHandle {
  cancel(): void;
}

const STOP: Record<string, StopStateT> = {
  rejected: "rejected",
  needs_confirmation: "needs_confirmation",
  needs_clarification: "needs_clarification",
  blocked: "blocked",
};

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}
/** a RunEvent without its timestamp (distributes over the union) */
type EventIn = RunEventT extends infer E ? (E extends { t_ms: number } ? Omit<E, "t_ms"> : never) : never;

export function startRun(input: RunInput, onEvent: (e: RunEventT) => void): RunHandle {
  const ctrl = new AbortController();
  const t0 = performance.now();
  const runId = `ui_${Date.now().toString(36)}`;
  if (input.mode === "live") RUN_TAG = runId;
  // how the run ended, for the server's run log (live runs only; fixed fields, fire and forget)
  let lastFailure: string | null = null;
  const reportVerdict = (verdict: string) => {
    if (input.mode !== "live" || !API_BASE) return;
    fetch(`${API_BASE}/runlog`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        run: runId,
        mode: "live",
        board: input.demo?.board ?? "upload",
        verdict,
        failure_class: lastFailure,
        elapsed_ms: Math.round(performance.now() - t0),
        human_confirmations: input.confirmations.length,
      }),
    }).catch(() => {});
  };
  let calls = 0;
  let hits = 0;
  const now = () => Math.round(performance.now() - t0);
  // every event carries t_ms and passes through here; nothing is emitted after cancel
  let runPagemap: SavedRun["pagemap"] = null;
  if (input.mode === "live") LAST_RUN = null;
  const emit = (e: EventIn) => {
    if (ctrl.signal.aborted) return;
    if (e.type === "pagemap") runPagemap = { pages: e.pages, target: e.target };
    if (e.type === "verify" && !e.report.pass) lastFailure = e.report.failure_class ?? null;
    if (e.type === "run.finished") reportVerdict(e.verdict);
    if (e.type === "run.stopped") reportVerdict(e.state);
    if (e.type === "error") reportVerdict("error");
    onEvent({ ...e, t_ms: now() } as RunEventT);
  };
  const stage = (s: StageNameT, status: "running" | "ok" | "fail", attempt = 1, detail?: string) => emit({ type: "stage", stage: s, status, attempt, detail });
  const trace = (s: StageNameT, kind: "model" | "tool" | "check" | "cache", name: string, summary: string, extra: { attempt?: number; model?: string; duration_ms?: number } = {}) =>
    emit({ type: "trace", step: { t_ms: now(), stage: s, kind, name, summary, ...extra } });
  // the server job being waited on right now: Stop cancels it server-side
  let activeJob: string | null = null;
  const hooks: JobHooks = {
    onStart: (id) => {
      activeJob = id;
    },
    onProgress: (lines, elapsed) => emit({ type: "progress", lines: lines.slice(-6), elapsed_s: elapsed }),
  };
  // every model step the server reports: cached or live, and which model answered
  const callRows = (s: StageNameT, calls: { what: string; model: string | null; source: string; seconds: number }[] | undefined, attempt?: number) => {
    for (const c of calls ?? []) {
      trace(s, c.source === "live model call" ? "model" : "cache", c.what, `${c.source} (${c.model ?? "?"})`, { attempt, model: c.model ?? undefined, duration_ms: c.seconds * 1000 });
    }
  };
  // which models actually ran: the demo cache, the visitor's own Claude or Gemini key, or the shared free Gemini key
  const k = userGeminiKey();
  const profile = input.mode === "cached" ? "demo cache (0 model calls)"
    : k?.startsWith("sk-ant-") ? "your Claude key (Claude Sonnet 5.5 only)"
    : k ? "your Gemini key (Gemini only)" : "shared free tier (Gemini, then Groq/OpenRouter for text)";
  const usage = () => emit({ type: "usage", usage: { profile, calls, cache_hits: hits, cost_usd: k?.startsWith("sk-ant-") && input.mode !== "cached" ? null : 0, elapsed_ms: now() } });
  const stop = (state: StopStateT, reasons: string[], s: StageNameT, options: string[] = [], choice: "assume_external_rc" | "pick_target" | null = null) => {
    usage();
    emit({ type: "run.stopped", state, reasons, stage: s, options, choice });
  };

  (async () => {
    const C = await contracts();
    const cached = input.mode === "cached";
    emit({ type: "run.started", run_id: runId, mode: input.mode, board: input.demo?.board ?? null });
    const bundle = input.demo ? await loadBundle(input.demo.board) : null;

    /* ---- parse ---- */
    stage("parse", "running");
    let netlist: NetlistT;
    let origin: OriginT;
    if (bundle) {
      const pending = bundle.netlist_unconfirmed && bundle.confirmations?.length;
      const chosen = (bundle.confirmations ?? []).every((c) => input.confirmations.some((x) => x.refdes === c.refdes && x.pin === c.pin));
      if (pending && !chosen) {
        // the board's real parse still has disputed pins: show it and stop where the backend gate stopped
        netlist = await check(C.Netlist, bundle.netlist_unconfirmed, "Cached netlist", "parse");
        trace("parse", "cache", "read schematic", `VLM parse from the demo cache (${bundle.cached_at}); models ${Object.values(netlist.stats.models ?? {}).join(", ") || "see run log"}`);
        emit({ type: "artifact.netlist", data: netlist, origin: "cached" });
        stage("parse", "ok", 1, `${netlist.disputes.length} disputed`);
        const g = bundle.unconfirmed_gate ?? { state: "needs_confirmation", reasons: [] };
        return stop(STOP[g.state] ?? "needs_confirmation", g.reasons, "parse");
      }
      // the cache holds the backend confirm() result for exactly the recorded choices (scripts/build_demo_cache.py)
      const same = (bundle.confirmations ?? []).every((c) => input.confirmations.some((x) => x.refdes === c.refdes && x.pin === c.pin && x.net === c.net));
      if (pending && !same) {
        if (!API_BASE) throw new RunFailure("A different pin choice needs the API (/confirm). Start it, or pick the net shown on the schematic.", "API_REQUIRED", "parse");
        // apply the person's choices with the backend's confirm(), starting from the real parse
        let nl: unknown = bundle.netlist_unconfirmed;
        for (const c of input.confirmations) {
          const r = await apiPost<{ netlist: unknown }>("/confirm", { netlist: nl, ...c }, "parse", ctrl.signal);
          nl = r.netlist;
          trace("parse", "tool", "confirm pin", `${c.refdes}.${c.pin} → ${c.net} (resolved_by: human, /confirm)`);
        }
        netlist = await check(C.Netlist, nl, "Confirmed netlist", "parse");
        origin = "live";
      } else {
        netlist = await check(C.Netlist, bundle.netlist, "Cached netlist", "parse");
        origin = "cached";
        if (pending) for (const c of input.confirmations) trace("parse", "cache", "confirm pin", `${c.refdes}.${c.pin} → ${c.net} (resolved_by: human; cached result of confirm())`);
      }
      trace("parse", "cache", "read schematic", `VLM parse from the demo cache (${bundle.cached_at}); models ${Object.values(netlist.stats.models ?? {}).join(", ") || "see run log"}`);
    } else {
      if (cached) throw new RunFailure("This schematic isn't one of the demo boards. Use the Live page to have it read.", "NOT_CACHED", "parse");
      netlist = null as unknown as NetlistT; // parsed below, after the datasheet facts it needs
      origin = "live";
    }

    /* ---- datasheet ---- */
    // which reader did the work matters: switching between a Gemini and a Claude key reads the files again
    const reader = userGeminiKey()?.startsWith("sk-ant-") ? "claude" : "gemini";
    const readKey = bundle ? null : `${await sha256Hex(await input.schematic.arrayBuffer())}|${input.datasheetSha ?? ""}|${input.target ?? ""}|${reader}`;
    const memo = readKey ? READ.get(readKey) : undefined;
    let facts: DeviceFactsT;
    if (bundle && (!input.datasheetSha || input.datasheetSha === input.demo?.datasheet.sha256)) {
      facts = await check(C.DeviceFacts, bundle.device_facts, "Cached device facts", "datasheet");
    } else if (memo) {
      facts = await check(C.DeviceFacts, memo.facts, "Device facts", "datasheet");
      trace("datasheet", "cache", "datasheet facts", "reused this tab's reading of the same datasheet (0 model calls)");
    } else if (!input.datasheet || !input.datasheetSha) {
      // no datasheet uploaded: the built-in ATmega328P facts (from Microchip DS40002061B, every value with a verified
      // page citation; the same facts the demo boards use). A schematic whose chip isn't an ATmega328P is still
      // stopped by the identity check, which then asks for that chip's datasheet.
      facts = await check(C.DeviceFacts, (await loadBundle("demo_a")).device_facts, "Built-in device facts", "datasheet");
      trace("datasheet", "cache", "datasheet facts", "no datasheet uploaded: built-in ATmega328P facts (Microchip DS40002061B, cited), 0 model calls");
    } else {
      stage("datasheet", "running");
      const r = await datasheetFacts(input.datasheet, input.datasheetSha, input.consent, ctrl.signal, (s) => trace("datasheet", "tool", "datasheet", s), hooks);
      facts = await check(C.DeviceFacts, r.facts, "Device facts", "datasheet");
      trace("datasheet", r.library ? "cache" : "model", "datasheet facts", r.library ? "library hit by sha256 (0 model calls)" : "extracted from a page subset");
    }

    if (!bundle && memo) {
      netlist = await check(C.Netlist, memo.netlist, "Netlist", "parse");
      if (memo.pagemap) emit({ type: "pagemap", pages: memo.pagemap.pages, target: memo.pagemap.target });
      trace("parse", "cache", "read schematic", "reused this tab's reading of the same schematic (0 model calls)");
    } else if (!bundle) {
      if (!input.consent) throw new RunFailure("Tick the consent box to send this schematic to the model.", "CONSENT_REQUIRED", "parse");
      // a multi-page PDF: the cheap chain sorts the pages, code picks the MCU's sheets, only those are read in depth
      let upload: Blob = input.schematic;
      let origPages: number[] | null = null;
      let pagemap: { pages: PageRow[]; target: Selection["target"] } | null = null;
      const buf = await input.schematic.arrayBuffer();
      const head = new Uint8Array(buf.slice(0, 5));
      let doc: import("pdf-lib").PDFDocument | null = null;
      if (String.fromCharCode(...head) === "%PDF-") {
        const { PDFDocument } = await import("pdf-lib");
        doc = await PDFDocument.load(buf).catch(() => null); // unreadable here: the server reads it as one file
      }
      const nPages = doc?.getPageCount() ?? 1;
      // the person's answers: "3:U5" (which chip, from the page router) and/or "host:A1" (which part programs the I²C chip)
      const picks = (input.target ?? "").split("|");
      const pageTarget = picks.find((x) => /^\d+:/.test(x)) ?? null;
      const hostPick = picks.find((x) => x.startsWith("host:"))?.slice(5) ?? null;
      const chipPick = picks.find((x) => x.startsWith("chip:"))?.slice(5) ?? null;
      if (doc && nPages > 1) {
        if (nPages > MAX_DOC_PAGES) throw new RunFailure(`This PDF has ${nPages} pages; the page router takes up to ${MAX_DOC_PAGES}.`, "TOO_MANY_PAGES", "parse");
        const sha = `${await sha256Hex(buf)}|${reader}`;
        let tri = TRIAGE.get(sha);
        let sel: Selection | null = null;
        if (!tri) {
          trace("parse", "model", "sort pages", `${nPages} pages: a fast model sorts them, 8 pages per call; code then picks the MCU's sheets`);
          const tf = new FormData();
          for (let i = 1; i <= nPages; i++) tf.append("files", await copyPdfPages(doc, [i]), `page${i}.pdf`);
          tf.append("pages", JSON.stringify(Array.from({ length: nPages }, (_, i) => i + 1)));
          tf.append("datasheet_facts", JSON.stringify(facts));
          tf.append("consent_third_party_model", "true");
          const r = await apiForm<{ triage: unknown[]; selection: Selection; cost?: { model_calls: number }; calls?: CallRow[] }>("/parse/triage", tf, "parse", ctrl.signal, true, hooks);
          callRows("parse", r.calls);
          calls += r.cost?.model_calls ?? 0;
          tri = r.triage;
          TRIAGE.set(sha, tri);
          sel = r.selection;
        }
        if (!sel || pageTarget) {
          sel = await apiPost<Selection>("/parse/select", { triage: tri, mpn: facts.device.mpn.value ?? null, target: pageTarget, peripheral: facts.peripheral?.device ?? null }, "parse", ctrl.signal);
        }
        emit({ type: "pagemap", pages: sel.pages, target: sel.target });
        pagemap = { pages: sel.pages, target: sel.target };
        if (sel.state === "question") {
          stage("parse", "fail", 1, "which MCU?");
          return stop("needs_clarification", [sel.message], "parse", sel.candidates.map((c) => `${c.page}:${c.refdes}`), "pick_target");
        }
        if (sel.state !== "ok") {
          stage("parse", "fail", 1, sel.state);
          return stop("rejected", [sel.message], "parse");
        }
        const skipped = nPages - sel.selected.length;
        trace("parse", "tool", "select pages", `reading pages ${sel.selected.join(", ")} of ${nPages} (${skipped} skipped; the page map says why)`);
        upload = await copyPdfPages(doc, sel.selected);
        origPages = sel.selected;
      }
      const form = new FormData();
      form.append("file", upload, input.schematic.name);
      form.append("datasheet_facts", JSON.stringify(facts));
      form.append("consent_third_party_model", "true");
      if (origPages) form.append("orig_pages", JSON.stringify(origPages));
      if (hostPick) form.append("host", hostPick);
      if (chipPick) form.append("chip", chipPick);
      const t = now();
      trace("parse", "model", "read schematic", "the vision model is reading the drawing (several passes; 1-4 minutes on a busy day)");
      const r = await apiForm<{ state: string; netlist: unknown; cost?: { model_calls: number }; calls?: CallRow[] }>("/parse/schematic", form, "parse", ctrl.signal, true, hooks);
      callRows("parse", r.calls);
      calls += r.cost?.model_calls ?? 0;
      netlist = await check(C.Netlist, r.netlist, "Netlist", "parse");
      trace("parse", "model", "read schematic", `VLM parse, ${r.cost?.model_calls ?? 0} calls; models ${Object.values(netlist.stats.models ?? {}).join(", ")}`, { duration_ms: now() - t });
      if (readKey) READ.set(readKey, { facts, netlist, pagemap });
    }
    emit({ type: "artifact.netlist", data: netlist, origin });
    // an I²C chip or its host whose printed name wasn't read: one question, the parts read as the answers. Earlier
    // answers (page, chip) are kept, so each question is asked once
    const pick = netlist.validation.warnings.find((w) => w.code === "PICK_HOST" || w.code === "PICK_CHIP");
    if (pick) {
      const kind = pick.code === "PICK_HOST" ? "host:" : "chip:";
      stage("parse", "fail", 1, kind === "host:" ? "which part is the host?" : "which part is the chip?");
      const keep = (input.target ?? "").split("|").filter((x) => x && !x.startsWith(kind));
      return stop("needs_confirmation", [pick.message], "parse", pick.refs.map((r) => [...keep, r].join("|")), "pick_target");
    }
    if (bundle?.pagemap) emit({ type: "pagemap", pages: bundle.pagemap.pages, target: bundle.pagemap.target });
    stage("parse", netlist.validation.errors.length ? "fail" : "ok", 1, netlist.validation.errors.map((e) => e.code).join(", ") || undefined);
    stage("datasheet", "running");
    emit({ type: "artifact.facts", data: facts, origin: bundle ? "cached" : "live" });
    stage("datasheet", "ok", 1, facts.peripheral ? `${facts.peripheral.device}: ${facts.peripheral.registers.length} registers, I²C chip` : `${facts.registers.length} registers, ${facts.mode}`);

    /* ---- plan ---- */
    stage("plan", "running");
    let spec: SpecT | null = null;
    let plan: PlanT | null = null;
    let state: string;
    let reasons: string[] = [];
    let cachedPrompt: CachedPrompt | undefined;
    let choice: "assume_external_rc" | null = null;
    if (cached) {
      cachedPrompt = Object.values(bundle!.prompts).find((p) => p.prompt.prompt.trim() === input.prompt.trim());
      if (!cachedPrompt) {
        stage("plan", "fail", 1, "not cached");
        return stop("not_run", ["This prompt isn't in the demo cache for this board. Pick one of the cached prompts, or switch to Live (the API plans any prompt)."], "plan");
      }
      if (cachedPrompt.unchosen && !input.assumeExternalRc) {
        const u = cachedPrompt.unchosen;
        stage("plan", "fail", 1, u.state);
        return stop(STOP[u.state] ?? "needs_clarification", u.reasons, "plan", u.options, u.choice);
      }
      spec = cachedPrompt.spec ? await check(C.Spec, cachedPrompt.spec, "Cached spec", "plan") : null;
      plan = cachedPrompt.plan ? await check(C.Plan, cachedPrompt.plan, "Cached plan", "plan") : null;
      const rs = cachedPrompt.run?.state ?? "not run";
      state = ["generating", "compiling", "simulating", "verified", "verification_failed"].includes(rs) ? "ready_to_generate" : rs;
      reasons = cachedPrompt.notes ?? [];
      trace("plan", "cache", "plan", `${spec?.parsed_by === "rules" ? "spec parsed by rules" : "spec parsed by the model"}; cached ${bundle!.cached_at}`);
    } else {
      const t = now();
      const r = await apiPost<{ state: string; reasons: string[]; spec: unknown; plan: unknown; assume_external_option?: boolean; cost?: { model_calls: number; cache_hits?: number }; calls?: CallRow[] }>(
        "/plan",
        { prompt: input.prompt, netlist, device_facts: facts, assume_external_rc: input.assumeExternalRc ? { r_ohm: 1000, c_f: 1e-7 } : null, clock_confirmed: !!input.clockConfirmed },
        "plan",
        ctrl.signal,
      );
      calls += r.cost?.model_calls ?? 0;
      hits += r.cost?.cache_hits ?? 0;
      spec = r.spec ? await check(C.Spec, r.spec, "Spec", "plan") : null;
      plan = r.plan ? await check(C.Plan, r.plan, "Plan", "plan") : null;
      state = r.state;
      reasons = r.reasons ?? [];
      choice = r.assume_external_option ? "assume_external_rc" : null;
      callRows("plan", r.calls);
      trace("plan", r.cost?.model_calls ? "model" : "tool", "plan", `${spec?.parsed_by === "rules" ? "spec parsed by rules (no model)" : "spec read by the model"}; planner is deterministic`, { duration_ms: now() - t });
    }
    if (spec) emit({ type: "artifact.spec", data: spec, origin: cached ? "cached" : "live" });
    if (plan) emit({ type: "artifact.plan", data: plan, origin: cached ? "cached" : "live" });
    if (state !== "ready_to_generate" || !plan || plan.status !== "ok") {
      stage("plan", "fail", 1, state);
      const why = reasons.length ? reasons : [plan?.reason ?? plan?.explanation ?? state].filter(Boolean) as string[];
      return stop(STOP[state] ?? "blocked", why, "plan", spec?.clarification?.options ?? [], choice);
    }
    stage("plan", "ok", 1, plan.strategy ?? undefined);

    /* ---- code → compile → verify → repair ---- */
    let cg: CodegenT;
    {
      stage("code", "running");
      const t = now();
      if (cached) {
        if (!cachedPrompt?.codegen) throw new RunFailure("The demo cache has no code for this prompt.", "NOT_CACHED", "code");
        cg = await check(C.Codegen, cachedPrompt.codegen, "Cached codegen", "code");
      } else {
        const r = await apiPost<{ codegen: unknown; note?: string; cost?: { model_calls: number; cache_hits?: number }; calls?: CallRow[] }>("/generate", { plan, device_facts: facts }, "code", ctrl.signal, true, hooks);
        callRows("code", r.calls, 1);
        calls += r.cost?.model_calls ?? 0;
        hits += r.cost?.cache_hits ?? 0;
        cg = await check(C.Codegen, r.codegen, "Codegen", "code");
        if (r.note) trace("code", "tool", "note", r.note);
      }
      trace("code", cached ? "cache" : cg.generator === "llm" ? "model" : "tool", cg.generator === "llm" ? "write sketch" : "template fallback", cg.generator === "llm" ? `model ${cg.model ?? "?"}` : "deterministic template (labelled fallback)", { attempt: cg.attempt, model: cg.model ?? undefined, duration_ms: now() - t });
    }
    for (;;) {
      const attempt = cg.attempt;
      await streamCode(cg, cached ? "cached" : "live");
      const lintFail = cg.lint.filter((l) => !l.pass);
      stage("code", lintFail.length || !cg.signature ? "fail" : "ok", attempt, lintFail.map((l) => l.rule).join(", ") || undefined);
      let failure: { build?: BuildT; report?: ReportT } | null = null;
      if (!cg.signature) {
        failure = {};
        trace("code", "check", "lint", `failed: ${lintFail.map((l) => `${l.rule} ${l.detail}`).join("; ")}. Not signed, not compiled.`, { attempt });
      } else {
        stage("compile", "running", attempt);
        let b: BuildT;
        let bOrigin: OriginT;
        const t = now();
        const cb = cachedPrompt?.build ? await check(C.Build, cachedPrompt.build, "Cached build", "compile") : null;
        const cachedSketch = cachedPrompt?.codegen ? (cachedPrompt.codegen as { sketch?: string }).sketch : undefined;
        if (BUILD_BASE && !cached) {
          b = await check(C.Build, await buildPost(cg, plan.run_id, ctrl.signal), "Build", "compile");
          bOrigin = "live";
        } else if (cb && cachedSketch === cg.sketch) {
          b = cb;
          bOrigin = "cached";
        } else {
          stage("compile", "fail", attempt, "no build service");
          return stop("not_run", ["Not compiled: no build service is configured (NEXT_PUBLIC_CIRCUITMIND_BUILD) and the demo cache has no build of this exact sketch."], "compile");
        }
        emit({ type: "compile", attempt, build: b, origin: bOrigin });
        trace("compile", bOrigin === "cached" ? "cache" : "tool", "avr-gcc", b.ok ? `${b.flash_bytes} bytes flash, sha256 ${(b.hex_sha256 ?? "").slice(0, 12)}` : `failed at ${b.stage}: ${b.diagnostics[0]?.message ?? b.violations[0] ?? ""}`, { attempt, duration_ms: bOrigin === "live" ? now() - t : (b.ms ?? undefined) });
        stage("compile", b.ok ? "ok" : "fail", attempt, b.ok ? undefined : (b.stage ?? undefined));
        if (!b.ok || !b.hex) failure = { build: b };
        else {
          stage("verify", "running", attempt);
          const tv = now();
          const report = await check(C.Report, await verifyInWorker(b.hex, plan, spec), "Verify report", "verify");
          const sha = b.hex_sha256 ?? (await sha256Hex(new TextEncoder().encode(b.hex).buffer as ArrayBuffer));
          emit({ type: "verify", attempt, report, hex_sha256: sha });
          trace("verify", "check", "avr8js + verifier", `${report.pass ? "PASS" : `FAIL ${report.failure_class}`} (${report.verifier}, simulated in this browser)`, { attempt, duration_ms: now() - tv });
          stage("verify", report.pass ? "ok" : "fail", attempt, report.failure_class ?? undefined);
          if (report.pass) {
            if (!cached) LAST_RUN = await toSaved(input, "PASS", { netlist, facts, pagemap: runPagemap, spec, plan, cg, b });
            usage();
            emit({ type: "run.finished", verdict: "PASS" });
            return;
          }
          failure = { report };
        }
      }
      if (cached || cg.generator === "template_fallback") {
        usage();
        emit({ type: "run.finished", verdict: "FAIL" });
        return;
      }
      stage("repair", "running", attempt);
      const tr = now();
      const r = await apiPost<{ codegen: unknown; note?: string; cost?: { model_calls: number }; calls?: CallRow[] }>("/repair", { plan, codegen: cg, ...failure }, "repair", ctrl.signal, true, hooks);
      callRows("repair", r.calls, attempt);
      calls += r.cost?.model_calls ?? 0;
      const next = await check(C.Codegen, r.codegen, "Repair codegen", "repair");
      const codes = failure.report?.failure_class ? [failure.report.failure_class] : failure.build ? [`BUILD_${(failure.build.stage ?? "failed").toUpperCase()}`] : ["LINT"];
      const why = failure.report
        ? failure.report.metrics.filter((m) => !m.pass).map((m) => `${m.name} measured ${m.measured ?? "n/a"} (gate ${m.gate})`).join("; ")
        : failure.build
          ? (failure.build.diagnostics[0]?.message ?? failure.build.violations[0] ?? "build failed")
          : cg.lint.filter((l) => !l.pass).map((l) => l.rule).join(", ");
      emit({ type: "repair", attempt, codes, summary: `${why}. ${next.generator === "template_fallback" ? "Repair limit reached: the labelled template fallback." : `Repaired by ${next.model ?? "the model"}.`}${r.note ? ` ${r.note}` : ""}`, diff: unifiedDiff(cg.sketch, next.sketch) });
      trace("repair", next.generator === "llm" ? "model" : "tool", "repair", `${codes.join(", ")} → attempt ${next.attempt}`, { attempt, duration_ms: now() - tr });
      stage("repair", "ok", attempt);
      cg = next;
      stage("code", "running", cg.attempt);
    }

    async function streamCode(c: CodegenT, o: OriginT) {
      emit({ type: "code.reset", attempt: c.attempt, file: "sketch.ino", generator: c.generator, model: c.model ?? null, origin: o });
      // the model answers in one structured response; it is shown line by line (the text is exactly the sketch)
      const lines = c.sketch.split(/(?<=\n)/);
      for (let i = 0; i < lines.length; i += 3) {
        emit({ type: "code.delta", attempt: c.attempt, text: lines.slice(i, i + 3).join("") });
        await sleep(12);
        if (ctrl.signal.aborted) return;
      }
    }
  })().catch((e: unknown) => {
    if (ctrl.signal.aborted) return;
    const f = e instanceof RunFailure ? e : new RunFailure(e instanceof Error ? e.message : String(e), "INTERNAL");
    usage();
    emit({ type: "error", message: f.message, code: f.code, stage: f.stage });
  });

  return {
    cancel() {
      ctrl.abort();
      if (activeJob) cancelJob(activeJob);
    },
  };
}

export type { CodegenT };
