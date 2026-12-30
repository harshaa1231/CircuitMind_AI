"use client";

import { Check, ChevronRight, CornerDownLeft, FileText, Square, X } from "lucide-react";
import { useEffect, useId, useRef, useState, useSyncExternalStore, type DragEvent } from "react";
import type { DeviceFactsT, NetlistT, PlanT } from "@/contracts/v1";
import { GEMINI_KEY_RX, improveTips, lastRunForSaving, setUserGeminiKey, subscribeUserGeminiKey, userGeminiKey, type Confirmation, type DemoEntry } from "@/lib/run/backend";
import type { RunState } from "@/lib/run/state";
import { completions, outputsFromNets } from "@/lib/run/complete";
import { boardView, type PinRow } from "@/lib/run/view";
import { PdfPreview } from "./PdfPreview";
import type { Mode, Server, SuggestState } from "./Workbench";
import styles from "./InputPanel.module.css";

export interface FileSlot {
  file: File;
  bytes?: ArrayBuffer;
  sha256?: string;
  /** by magic bytes: application/pdf, image/png or image/jpeg */
  mime?: string;
  error?: string;
}

export interface PromptChoice {
  prompt: string;
  /** the planner's option (b) is pre-chosen: firmware for an assumed external RC filter */
  assumeRc: boolean;
}

function fmtSize(n: number) {
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}

const KIND_TAG: Record<DemoEntry["kind"], string> = { works: "Verifies", asks: "Asks you to confirm", safety: "Safety test" };
const EXPECT_TAG: Record<string, string> = {
  verified: "verifies",
  rejected: "refused on purpose",
  blocked: "refused on purpose",
  needs_confirmation: "asks a question",
  needs_clarification: "asks a question",
};

/** Display-only preview of an image schematic (never processed; the bytes go to the VLM unchanged). */
function ImagePreview({ file }: { file: File }) {
  const [url] = useState(() => URL.createObjectURL(file));
  useEffect(() => () => URL.revokeObjectURL(url), [url]);
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={`Schematic ${file.name}`} className={styles.imgPreview} />;
}

/** A file drop zone (type checked by magic bytes in Workbench). */
function DropPdf(props: { onFile(f: File): void; hint: string; error?: string; images?: boolean }) {
  const [over, setOver] = useState(false);
  const id = useId();
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    const f = e.dataTransfer.files?.[0];
    if (f) props.onFile(f);
  };
  return (
    <div
      className={styles.drop}
      data-over={over || undefined}
      data-error={props.error ? true : undefined}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={onDrop}
    >
      <input
        id={id}
        type="file"
        accept={props.images ? "application/pdf,.pdf,image/png,.png,image/jpeg,.jpg,.jpeg" : "application/pdf,.pdf"}
        className="sr-only"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) props.onFile(f);
          e.target.value = "";
        }}
      />
      <FileText size={16} strokeWidth={1.5} className={styles.dropIcon} aria-hidden="true" />
      <span>
        Drop {props.images ? "a PDF, PNG or JPG" : "a PDF"} or{" "}
        <label htmlFor={id} className={styles.browse}>
          browse
        </label>
      </span>
      {props.error ? (
        <span className={styles.err} role="alert">
          {props.error}
        </span>
      ) : (
        <span className={styles.hint}>{props.hint}</span>
      )}
    </div>
  );
}

function DisputeRow({ p, onConfirm, busy }: { p: PinRow; onConfirm(c: Confirmation): void; busy: boolean }) {
  return (
    <li className={styles.dispute}>
      <span className={styles.disputeHead}>
        <span className={styles.strong}>
          {p.refdes} pin {p.number}
          {p.name ? ` (${p.name})` : ""}
        </span>
        <span className={styles.dim}>which net is it on?</span>
      </span>
      <span className={styles.disputeOpts} role="group" aria-label={`Which net is ${p.refdes} pin ${p.number} on?`}>
        {(p.dispute?.candidates ?? [])
          .filter((c) => c !== "unknown")
          .map((c) => (
            <button key={c} type="button" className={styles.confirmBtn} disabled={busy} onClick={() => onConfirm({ refdes: p.refdes, pin: p.number, net: c })}>
              {c}
            </button>
          ))}
      </span>
    </li>
  );
}

function BoardDetails({ netlist, plan, chosen }: { netlist: NetlistT; plan: PlanT | null; chosen: Confirmation[] }) {
  const v = boardView(netlist, plan);
  const onTarget = v.disputes.filter((p) => p.refdes === v.target);
  const elsewhere = v.disputes.length - onTarget.length;
  const [open, setOpen] = useState(false);
  return (
    <div className={styles.board}>
      <button type="button" className={styles.boardToggle} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <ChevronRight size={12} strokeWidth={1.5} className={styles.chev} data-open={open || undefined} aria-hidden="true" />
        <span className="label">What the schematic reader found</span>
        <span className={styles.boardStats}>
          {v.target ?? "no MCU"}: {v.pins.length} pins, {v.nets} nets
        </span>
      </button>
      <div className={styles.collapse} data-open={open || undefined}>
        <div className={styles.collapseInner}>
          {v.errors.length ? (
            <ul className={styles.issues}>
              {v.errors.map((e, i) => (
                <li key={i} className="st-fail">
                  <span className="mono">{e.code}</span> {e.message}
                </li>
              ))}
            </ul>
          ) : null}
          {v.disputes.length ? (
            <p className={styles.disputeLead}>
              {onTarget.length ? (
                <>
                  <span className="st-warn">Uncertain on {v.target}:</span> {onTarget.map((p) => `pin ${p.number} (${p.dispute?.candidates.join(" / ")})`).join(", ")}.{" "}
                </>
              ) : null}
              {elsewhere ? `${elsewhere} uncertain pin${elsewhere > 1 ? "s" : ""} on other parts (they only block a run when they sit on the MCU's power, clock or output path).` : ""}
              {chosen.length ? ` You chose ${chosen.map((c) => `${c.refdes}.${c.pin} → ${c.net}`).join(", ")}.` : ""}
            </p>
          ) : null}
          {v.pins.length ? (
            <table className={styles.pins}>
              <caption className="sr-only">Pins of {v.target} read from the schematic (netlist/v1)</caption>
              <thead>
                <tr>
                  <th scope="col">Pin</th>
                  <th scope="col">Name</th>
                  <th scope="col">Net</th>
                  <th scope="col">Read</th>
                </tr>
              </thead>
              <tbody>
                {v.pins.map((p) => (
                  <tr key={p.number} data-role={p.role}>
                    <td className={styles.num}>{p.number}</td>
                    <td className={p.role === "output" ? styles.strong : undefined}>{p.name}</td>
                    <td>{p.net ?? <span className={styles.dim}>{p.netStatus}</span>}</td>
                    <td>
                      {p.dispute ? (
                        <span className={styles.chip} data-tone="warn" title={p.dispute.reason}>
                          ▲ uncertain
                        </span>
                      ) : (
                        <span className={p.read === "human" ? "st-warn" : styles.dim}>
                          {p.read === "human" ? "you confirmed" : p.read === "requery" ? "re-read" : p.read === "agree" ? "both reads agree" : "single read"}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          {v.rc ? (
            <div className={styles.filter}>
              <span className="label">Filter</span>
              <span className="mono">
                {v.rc.from} → {v.rc.r} / {v.rc.c} → {v.rc.to}
              </span>
            </div>
          ) : null}
          <ul className={styles.parts}>
            {v.components.map((c) => (
              <li key={c.refdes}>
                <span className={styles.strong}>{c.refdes}</span> {c.text}
              </li>
            ))}
          </ul>
          {v.warnings.length ? (
            <details className={styles.warnings}>
              <summary>{v.warnings.length} consistency notes from the reader</summary>
              <ul className={styles.issues}>
                {v.warnings.map((e, i) => (
                  <li key={i} className="st-warn">
                    <span className="mono">{e.code}</span> {e.message}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          <p className={styles.src}>
            netlist/v1 · VLM parse{Object.keys(v.models).length ? `, models ${Array.from(new Set(Object.values(v.models))).join(", ")}` : ""}
          </p>
        </div>
      </div>
    </div>
  );
}

/** Multi-page documents: which pages were read in depth and why every other page was skipped (the router's own words). */
function PageMap({ map }: { map: NonNullable<RunState["pagemap"]> }) {
  const read = map.pages.filter((p) => p.read).length;
  return (
    <details className={styles.pageMap} open={map.pages.length <= 12}>
      <summary>
        Page map: {read} of {map.pages.length} pages read{map.target ? `, target ${map.target.refdes}${map.target.page ? ` on page ${map.target.page}` : ""}` : ""}
      </summary>
      <ol>
        {map.pages.map((p) => (
          <li key={p.page} data-read={p.read || undefined}>
            <span className={styles.pageNo}>p{p.page}</span>
            <span className={styles.pageSheet}>{p.sheet ?? p.kind}</span>
            <span className={styles.pageWhy}>{p.read ? `read: ${p.why ?? ""}` : (p.why ?? "skipped")}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}


/** Optional: the visitor's own Gemini API key, for when the shared free key is rate-limited. */
function OwnKey() {
  const saved = useSyncExternalStore(subscribeUserGeminiKey, userGeminiKey, () => null);
  const [draft, setDraft] = useState("");
  const bad = draft.length > 0 && !GEMINI_KEY_RX.test(draft.trim());
  return (
    <details className={styles.ownKey}>
      <summary>{saved ? `Using your own ${saved.startsWith("sk-ant-") ? "Claude" : "Gemini"} API key` : "Use your own API key: Gemini or Claude (optional)"}</summary>
      <p className={styles.dim}>
        If the shared free key is busy, paste your own key: a free Gemini key from Google AI Studio, or a Claude key from
        console.anthropic.com (runs on Claude Sonnet 5.5 only; billed to your Anthropic account, roughly 30 to 70 cents for a new
        document). It stays in this browser tab only and is sent only with your runs; the server never stores or logs it.
      </p>
      {saved ? (
        <button type="button" className={styles.confirmBtn} onClick={() => setUserGeminiKey(null)}>
          Remove my key (…{saved.slice(-4)})
        </button>
      ) : (
        <div className={styles.ownKeyRow}>
          <input type="password" autoComplete="off" spellCheck={false} placeholder="AIza… / AQ.… / sk-ant-…" value={draft} aria-label="Your API key"
            onChange={(e) => setDraft(e.target.value)} />
          <button type="button" className={styles.confirmBtn} disabled={!draft || bad}
            onClick={() => { setUserGeminiKey(draft.trim()); setDraft(""); }}>
            Use this key
          </button>
        </div>
      )}
      {bad ? <p className={styles.runErr}>That doesn&apos;t look like an API key (letters, digits, _ - . only, no spaces).</p> : null}
    </details>
  );
}


/** Under a question or a refusal: edit the request in place and run again (reuses this tab's reading). */
function EditAndRun(props: { initial: string; running: boolean; onRun(text: string): void }) {
  const [text, setText] = useState(props.initial);
  return (
    <form className={styles.editRun} onSubmit={(e) => { e.preventDefault(); if (text.trim()) props.onRun(text.trim()); }}>
      <label className={styles.dim} htmlFor="edit-run">Or change the request and run again:</label>
      <div className={styles.ownKeyRow}>
        <input id="edit-run" value={text} onChange={(e) => setText(e.target.value)} maxLength={500} />
        <button type="submit" className={styles.confirmBtn} disabled={props.running || !text.trim()}>Run with this change</button>
      </div>
    </form>
  );
}


/** "How to improve my request": plain-word advice for THIS board, no model call. */
function Tips(props: { prompt: string; netlist: NetlistT; facts: DeviceFactsT }) {
  const [tips, setTips] = useState<string[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (tips) {
    return (
      <ul className={styles.tips} aria-label="How to improve the request">
        {tips.map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
    );
  }
  return (
    <>
      <button type="button" className={styles.confirmBtn} onClick={() => {
        improveTips({ prompt: props.prompt, netlist: props.netlist, facts: props.facts }, new AbortController().signal)
          .then(setTips)
          .catch((e) => setErr(e instanceof Error ? e.message : String(e)));
      }}>
        How to improve my request
      </button>
      {err ? <p className="st-fail">{err}</p> : null}
    </>
  );
}


/** The requirement box with inline ghost-text completion (like Copilot / iOS): the rest of a suggested request appears
 *  greyed after the cursor; Tab (or →) accepts it, Esc hides it. Local only (lib/run/complete.ts): no model call. Once
 *  a board is read, its real output names are offered. */
function SuggestingPrompt(props: { id: string; value: string; netlist: NetlistT | null; onChange(v: string): void }) {
  const [focused, setFocused] = useState(false);
  const [hidden, setHidden] = useState(false);
  const outs = props.netlist ? outputsFromNets(props.netlist.nets) : [];
  const best = focused && !hidden ? completions(props.value, outs).find((c) => c.startsWith(props.value) && c.length > props.value.length) : undefined;
  const suffix = best ? best.slice(props.value.length) : "";
  return (
    <div className={styles.ghostWrap}>
      <div className={`${styles.prompt} ${styles.ghost}`} aria-hidden="true">
        <span className={styles.ghostTyped}>{props.value}</span>
        <span className={styles.ghostSuffix}>{suffix}</span>
      </div>
      <textarea
        id={props.id}
        className={`${styles.prompt} ${styles.ghostInput}`}
        value={props.value}
        onChange={(e) => { props.onChange(e.target.value); setHidden(false); }}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onKeyDown={(e) => {
          const atEnd = e.currentTarget.selectionStart === props.value.length;
          if (suffix && atEnd && (e.key === "Tab" || e.key === "ArrowRight") && !e.shiftKey) { e.preventDefault(); props.onChange(best!); }
          else if (e.key === "Escape") setHidden(true);
        }}
        placeholder={focused ? "" : "What should the firmware do? Start typing; Tab accepts the grey suggestion"}
        rows={3}
        spellCheck={false}
        aria-describedby={suffix ? `${props.id}-ghost` : undefined}
      />
      {suffix ? <span id={`${props.id}-ghost`} className={styles.srOnly}>Suggestion: {best}. Press Tab to accept.</span> : null}
    </div>
  );
}

type Tone = "pass" | "ask" | "fail";

/** The run's outcome in plain words. The reasons are the backend's own; only the framing is chosen here. */
function Outcome(props: {
  st: RunState;
  demo: DemoEntry | null;
  ranPrompt: string;
  running: boolean;
  confirmations: Confirmation[];
  onConfirm(c: Confirmation): void;
  onAssumeRc(): void;
  onOptionA(): void;
  onPickTarget(t: string): void;
  onConfirmClock(): void;
  onPickOutput(net: string): void;
  onRunEdited(text: string): void;
  live: boolean;
  suggest: SuggestState | null;
  onSuggest(): void;
  onPick(prompt: string): void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const { st } = props;
  useEffect(() => {
    if (st.stopped) box.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [st.stopped]);
  if (!st.stopped) return null;
  const s = st.stopped;
  const expected = props.demo?.prompts.find((p) => p.prompt === props.ranPrompt)?.expect ?? null;
  const refused = s.state === "rejected" || s.state === "blocked";
  const disputesBlock = s.state === "needs_confirmation" && s.stage === "parse" && (st.netlist?.disputes.length ?? 0) > 0;
  let tone: Tone = "ask";
  let title = "Stopped";
  if (refused) {
    const asDesigned = expected === "rejected" || expected === "blocked" || props.demo?.kind === "safety";
    tone = asDesigned ? "pass" : "fail";
    title = asDesigned ? "Refused, as designed" : "Refused";
  } else if (disputesBlock) {
    title = "Confirm the uncertain pins";
  } else if (s.state === "needs_confirmation" || s.state === "needs_clarification") {
    title = s.options.length ? "One question before writing code" : "The request needs more detail";
  } else if (s.state === "not_run") {
    title = "Not in the offline demo";
  }
  const disputes = disputesBlock && st.netlist ? boardView(st.netlist).disputes.filter((p) => !props.confirmations.some((c) => c.refdes === p.refdes && c.pin === p.number)) : [];
  return (
    <div ref={box} className={styles.stopped} data-tone={tone} role="status">
      <span className={styles.stoppedTitle}>
        {tone === "pass" ? <Check size={13} strokeWidth={2.25} aria-hidden="true" /> : null}
        {title}
      </span>
      {refused && tone === "pass" ? <p className={styles.dim}>CircuitMind found a reason it can&apos;t make correct firmware, and says so instead of guessing:</p> : null}
      <ul>
        {(disputesBlock ? [] : s.reasons).map((r, i) => (
          <li key={i}>{r}</li>
        ))}
      </ul>
      {s.reasons.some((r) => r.startsWith("No crystal or resonator")) ? (
        <div className={styles.choices}>
          <button type="button" className={styles.confirmBtn} onClick={props.onConfirmClock} disabled={props.running}>
            The drawing shows a 16 MHz crystal or resonator on XTAL1/XTAL2: continue (recorded as confirmed by you)
          </button>
        </div>
      ) : null}
      {props.live && !disputesBlock && s.state !== "not_run" ? (
        <EditAndRun key={props.ranPrompt} initial={props.ranPrompt} running={props.running} onRun={props.onRunEdited} />
      ) : null}
      {s.choice === null && s.options.length && s.stage === "plan" ? (
        <div className={styles.choices}>
          {s.options.map((o) => {
            const net = o.split(" (")[0];
            const pin = /,\s*([^)]+)\)/.exec(o)?.[1];
            return (
              <button key={o} type="button" className={styles.confirmBtn} onClick={() => props.onPickOutput(net)} disabled={props.running}>
                Use {pin ? `${pin} (${net})` : net}
              </button>
            );
          })}
        </div>
      ) : null}
      {s.choice === "pick_target" ? (
        <div className={styles.choices}>
          {s.options.map((o) => {
            // the newest answer is the last part ("3:U5", "chip:U2", "host:A1")
            const last = o.split("|").at(-1) ?? o;
            const [page, refdes] = last.split(":");
            const label = last.startsWith("host:") ? `${last.slice(5)} is the host` : last.startsWith("chip:") ? `${last.slice(5)} is the datasheet's chip` : `Use ${refdes} on page ${page}`;
            return (
              <button key={o} type="button" className={styles.confirmBtn} onClick={() => props.onPickTarget(o)} disabled={props.running}>
                {label}
              </button>
            );
          })}
        </div>
      ) : null}
      {s.choice === "assume_external_rc" && s.options.length >= 2 ? (
        <div className={styles.choices}>
          <button type="button" className={styles.confirmBtn} onClick={props.onOptionA} disabled={props.running}>
            {s.options[0].replace(/^a\)\s*/, "")}
          </button>
          <button type="button" className={styles.confirmBtn} onClick={props.onAssumeRc} disabled={props.running}>
            Sine through an external 1 kΩ + 100 nF filter (labelled assumed)
          </button>
        </div>
      ) : null}
      {props.live && !disputesBlock && (refused || s.options.length || s.state === "needs_clarification" || s.state === "needs_confirmation") && st.netlist && st.facts ? (
        <div className={styles.suggest}>
          {st.netlist && st.facts ? <Tips prompt={props.ranPrompt} netlist={st.netlist} facts={st.facts} /> : null}
          {!props.suggest ? (
            <button type="button" className={styles.confirmBtn} onClick={props.onSuggest} disabled={props.running}>
              Suggest a request that works
            </button>
          ) : props.suggest.loading ? (
            <p className={styles.dim}>Asking for suggestions, then checking each one with the planner…</p>
          ) : props.suggest.error ? (
            <p className="st-fail">{props.suggest.error}</p>
          ) : props.suggest.items.length ? (
            <>
              <p className={styles.dim}>
                Suggested by {props.suggest.model ?? "the board's own outputs"}, each checked by the planner (it would generate exactly this). Click one to run it:
              </p>
              <ul className={styles.suggestList}>
                {props.suggest.items.map((x) => (
                  <li key={x.prompt}>
                    <button type="button" className={styles.promptChip} onClick={() => props.onPick(x.prompt)} title={x.why}>
                      <span className={styles.promptText}>{x.prompt}</span>
                      <span className={styles.expect}>
                        {x.checked.pin}, {x.checked.strategy === "dds_pwm_rc" ? "analog" : "PWM"}
                        {x.checked.then?.length ? `; then ${x.checked.then.join(", ")}` : ""}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className={styles.dim}>{props.suggest.note ?? "No suggestion passed the planner's checks for this board."}</p>
          )}
        </div>
      ) : null}
      {disputesBlock ? (
        <>
          <p className={styles.dim}>The two reads of the schematic disagree on {disputes.length === 1 ? "this pin" : "these pins"}. The model never guesses a connection: pick the net you see on the drawing. The run restarts after the last choice.</p>
          <ul className={styles.disputeList}>
            {disputes.map((p) => (
              <DisputeRow key={`${p.refdes}.${p.number}`} p={p} onConfirm={props.onConfirm} busy={props.running} />
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}

export function InputPanel(props: {
  mode: Mode;
  server: Server;
  index: DemoEntry[];
  demo: DemoEntry | null;
  schematic: FileSlot | null;
  datasheet: FileSlot | null;
  prompt: string;
  assumeRc: boolean;
  ranPrompt: string;
  onSchematic(f: File | null): void;
  onDatasheet(f: File | null): void;
  onPrompt(p: PromptChoice): void;
  onDemo(board: string): void;
  onReplayFile(f: File): void;
  onRun(): void;
  onStop(): void;
  onConfirm(c: Confirmation): void;
  confirmations: Confirmation[];
  onRunEdited(text: string): void;
  onPickOutput(net: string): void;
  onConfirmClock(): void;
  onPickTarget(t: string): void;
  onAssumeRc(): void;
  onOptionA(): void;
  suggest: SuggestState | null;
  onSuggest(): void;
  canRun: boolean;
  running: boolean;
  blockers: string[];
  runError: string | null;
  state: RunState;
  facts: DeviceFactsT | null;
  consent: boolean;
  onConsent(c: boolean): void;
  /** board-swap diff, shown under the schematic where the swap happens */
  diff?: React.ReactNode;
}) {
  const promptId = useId();
  // server and first client render agree ("Ctrl"); a Mac shows "⌘" right after hydration (React error #418 otherwise)
  const isMac = useSyncExternalStore(
    () => () => {},
    () => /Mac|iPhone|iPad/.test(navigator.platform),
    () => false,
  );
  const st = props.state;
  const loaded = props.schematic && !props.schematic.error;

  const live = props.mode === "live";
  return (
    <div className={styles.panel}>
      {live && props.server === "offline" ? (
        <p className={`${styles.offline} ${styles.banner}`} role="status">
          The server can&apos;t be reached right now, so Live can&apos;t run. The Demo boards tab still works (saved runs, simulated in this browser).
        </p>
      ) : null}
      <div className={styles.block}>
        <div className={styles.head}>
          <span className="label">{live ? "1. Schematic" : "Demo board"}</span>
          {loaded ? (
            <button type="button" className={styles.link} onClick={() => props.onSchematic(null)} disabled={props.running}>
              {live ? "Change file" : "Change board"}
            </button>
          ) : null}
        </div>
        {!loaded ? (
          live ? (
            <>
              <DropPdf images onFile={props.onSchematic} hint="Any schematic with a reprogrammable IC (ATmega328P supported), as PDF, PNG or JPG, up to 15 MB" error={props.schematic?.error} />
              <p className={styles.sample}>
                No schematic to hand? Download a sample:{" "}
                {props.index
                  .filter((b) => b.kind !== "safety")
                  .map((b, k) => (
                    <span key={b.board}>
                      {k ? ", " : ""}
                      <a href={b.pdf} download={`${b.board}.pdf`} className={styles.link}>
                        {b.name}
                      </a>
                    </span>
                  ))}
                , and the{" "}
                <a className={styles.link} href="https://ww1.microchip.com/downloads/aemDocuments/documents/MCU08/ProductDocuments/DataSheets/ATmega48A-PA-88A-PA-168A-PA-328-P-DS-DS40002061B.pdf" target="_blank" rel="noopener noreferrer">
                  ATmega328P datasheet
                </a>{" "}
                (Microchip).
              </p>
            </>
          ) : (
            <>
              <p className={styles.lead}>Saved runs of real model output, simulated and verified again in your browser. Pick a board:</p>
              <label className={styles.replay}>
                Replay a saved run (.json from &ldquo;Save this run&rdquo; on the Live page):{" "}
                <input type="file" accept="application/json,.json" onChange={(e) => { const f = e.target.files?.[0]; if (f) props.onReplayFile(f); e.target.value = ""; }} />
              </label>
              <ul className={styles.boards}>
                {props.index.map((b) => (
                  <li key={b.board}>
                    <button type="button" className={styles.boardCard} onClick={() => props.onDemo(b.board)}>
                      <span className={styles.boardCardHead}>
                        <span className={styles.boardName}>{b.name}</span>
                        <span className={styles.kind} data-kind={b.kind}>
                          {KIND_TAG[b.kind]}
                        </span>
                      </span>
                      <span className={styles.boardAbout}>{b.about}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )
        ) : (
          <>
            {props.schematic?.bytes ? (
              props.schematic.mime === "application/pdf" ? (
                <PdfPreview bytes={props.schematic.bytes} name={props.schematic.file.name} />
              ) : (
                <ImagePreview key={props.schematic.sha256} file={props.schematic.file} />
              )
            ) : null}
            <p className={styles.boardLine}>
              {props.demo && !live ? (
                <>
                  <span className={styles.boardName}>{props.demo.name}</span>{" "}
                  <span className={styles.kind} data-kind={props.demo.kind}>
                    {KIND_TAG[props.demo.kind]}
                  </span>
                  <span className={styles.boardAbout}>{props.demo.about}</span>
                </>
              ) : (
                <>
                  <span className={styles.boardName}>{props.schematic?.file.name}</span>
                  <span className={styles.boardAbout}>
                    {props.demo ? `This file is ${props.demo.name}; its earlier VLM read is reused (same bytes).` : "The vision model reads it when you run (no OCR, no image processing)."}
                  </span>
                </>
              )}
            </p>
            {props.diff}
          </>
        )}
      </div>

      {live ? (
        <div className={styles.block}>
          <div className={styles.head}>
            <span className="label">2. Datasheet of the IC</span>
          </div>
          {props.datasheet && !props.datasheet.error ? (
            <p className={styles.recorded}>
              {props.datasheet.file.name} <span className={styles.dim}>{fmtSize(props.datasheet.file.size)}</span>
              <button type="button" className={styles.clear} onClick={() => props.onDatasheet(null)} aria-label="Remove datasheet">
                <X size={12} strokeWidth={1.5} />
              </button>
            </p>
          ) : (
            <DropPdf onFile={props.onDatasheet} hint="The IC's datasheet PDF. A known datasheet is matched instantly; any other has its register and pinout pages read by the model. Optional for an ATmega328P: without one, the built-in ATmega328P facts (Microchip DS40002061B, every value cited) are used and labelled." error={props.datasheet?.error} />
          )}
          {props.facts ? (
            <p className={styles.under}>
              <span className={styles.dim}>
                {props.facts.registers.length} registers, {props.facts.rules.length} rules read, citations checked
              </span>
            </p>
          ) : null}
        </div>
      ) : loaded ? (
        <p className={styles.datasheetLine}>
          <span className="label">Datasheet</span> {props.demo?.datasheet.title ?? "ATmega328P"}, built in
          {props.facts ? <span className={styles.dim}> ({props.facts.registers.length} registers, citations checked)</span> : null}
        </p>
      ) : null}

      <div className={styles.block}>
        <div className={styles.head}>
          <label htmlFor={promptId} className="label">
            {live ? "3. Requirement" : "What should it do?"}
          </label>
        </div>
        {!live && props.demo?.prompts.length ? (
          <ul className={styles.suggestList} aria-label="Ready-made requests for this board">
            {props.demo.prompts.map((p) => {
              const on = props.prompt.trim() === p.prompt && props.assumeRc === p.assume_external_rc;
              return (
                <li key={p.id}>
                  <button type="button" className={styles.promptChip} data-on={on || undefined} onClick={() => props.onPrompt({ prompt: p.prompt, assumeRc: p.assume_external_rc })}>
                    <span className={styles.promptText}>
                      {p.prompt}
                      {p.assume_external_rc ? <span className={styles.dim}> with an external RC filter</span> : null}
                    </span>
                    <span className={styles.expect}>{EXPECT_TAG[p.expect ?? ""] ?? ""}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        ) : null}
        {live ? (
          <SuggestingPrompt id={promptId} value={props.prompt} netlist={st.netlist}
            onChange={(v) => props.onPrompt({ prompt: v, assumeRc: false })} />
        ) : !loaded ? (
          <p className={styles.dim} id={promptId}>
            Pick a board first. To type your own request on your own schematic, use the Live tab.
          </p>
        ) : null}
        {live ? <OwnKey /> : null}
        {live ? (
          <label className={styles.consent}>
            <input type="checkbox" checked={props.consent} onChange={(e) => props.onConsent(e.target.checked)} /> Send my files to the model provider to read them: Gemini on the shared free key (Groq may suggest fixes from the request text), or only the provider of the key you pasted (Claude or Gemini). Only use files you may share.
          </label>
        ) : null}
        {props.running ? (
          <button type="button" className={styles.stop} onClick={props.onStop}>
            <Square size={12} strokeWidth={1.75} aria-hidden="true" /> Stop
          </button>
        ) : (
          <button type="button" className={styles.run} onClick={props.onRun} disabled={!props.canRun} aria-keyshortcuts="Control+Enter Meta+Enter">
            Generate and verify
            <kbd className={styles.kbd}>
              {isMac ? "⌘" : "Ctrl"}
              <CornerDownLeft size={11} strokeWidth={1.75} aria-hidden="true" />
            </kbd>
          </button>
        )}
        {live && !props.running && st.verdict === "PASS" && lastRunForSaving() ? (
          <button type="button" className={styles.confirmBtn} onClick={() => {
            const r = lastRunForSaving();
            if (!r) return;
            const url = URL.createObjectURL(new Blob([JSON.stringify(r)], { type: "application/json" }));
            const a = document.createElement("a");
            a.href = url;
            a.download = `circuitmind-run-${r.schematic.name.replace(/\.[^.]+$/, "")}-${r.saved_at.slice(0, 16).replace(/[:T]/g, "-")}.json`;
            a.click();
            URL.revokeObjectURL(url);
          }}>
            Save this run (replay it later on the Demo page, no model needed)
          </button>
        ) : null}
        {props.running && st.progress ? (
          <div className={styles.progressBox} aria-live="polite">
            <span className={styles.progressHead}>Working on the server, {Math.round(st.progress.elapsed_s)} s</span>
            <ul>
              {st.progress.lines.slice(-4).map((l, i) => (
                <li key={i}>{l.replace(/^\s*\d+ s\s+/, "")}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {!props.running && props.blockers.length ? (
          <p className={styles.status}>
            {props.blockers.includes("schematic")
              ? live
                ? "Add a schematic, its IC's datasheet and a requirement."
                : "Pick a board above to start."
              : props.blockers.filter((b) => b !== "consent").length
                ? `Add ${props.blockers.filter((b) => b !== "consent").map((b) => (b === "prompt" ? (live ? "a requirement" : "a request") : `the ${b}`)).join(" and ")} to start.`
                : "Tick the box above to send your files to the model, then run."}
          </p>
        ) : null}
        {props.runError ? (
          <p className={styles.runErr} role="alert">
            {props.runError}
          </p>
        ) : null}
        <Outcome
          st={st}
          demo={props.demo}
          ranPrompt={props.ranPrompt}
          running={props.running}
          confirmations={props.confirmations}
          onConfirm={props.onConfirm}
          onAssumeRc={props.onAssumeRc}
          onOptionA={props.onOptionA}
          onPickTarget={props.onPickTarget}
          onConfirmClock={props.onConfirmClock}
          onPickOutput={props.onPickOutput}
          onRunEdited={props.onRunEdited}
          live={live}
          suggest={props.suggest}
          onSuggest={props.onSuggest}
          onPick={(prompt) => props.onRunEdited(prompt)}
        />
      </div>

      {st.pagemap ? <PageMap map={st.pagemap} /> : null}
      {st.netlist ? <BoardDetails key={`${st.runId}`} netlist={st.netlist} plan={st.plan} chosen={props.confirmations} /> : null}
    </div>
  );
}
