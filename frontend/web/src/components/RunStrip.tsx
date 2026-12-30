"use client";

import { Check, ChevronUp, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { StageNameT } from "@/contracts/v1";
import type { RunState, StripEntry } from "@/lib/run/state";
import styles from "./RunStrip.module.css";

const PLACEHOLDER: StageNameT[] = ["parse", "datasheet", "plan", "code", "compile", "verify"];

const CELLS = 12;

/** Cells for one stage. The running stage lights cells one by one, write head blinking. */
function Cells({ running }: { running: boolean }) {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!running) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const id = setInterval(() => setN((k) => (k + 1) % (CELLS + 2)), 110);
    return () => clearInterval(id);
  }, [running]);
  const lit = running ? Math.min(n, CELLS) : 0;
  return (
    <span className={styles.bar} aria-hidden="true">
      {Array.from({ length: CELLS }, (_, i) => (
        <span
          key={i}
          className={styles.cell}
          data-lit={(running && i < lit) || undefined}
          data-head={(running && i === lit && lit < CELLS) || undefined}
        />
      ))}
    </span>
  );
}

function Step({ e, codes, label }: { e: StripEntry; codes?: string[]; label: string }) {
  return (
    <span
      className={styles.step}
      data-status={e.status}
      data-repair={e.stage === "repair" || undefined}
      title={[e.detail, codes?.join(", ")].filter(Boolean).join(" · ") || undefined}
    >
      <Cells running={e.status === "running"} />
      <span className={styles.name}>
        {e.status === "ok" ? (
          <Check size={11} strokeWidth={2.25} aria-hidden="true" className={styles.icon} />
        ) : e.status === "fail" ? (
          <X size={11} strokeWidth={2.5} aria-hidden="true" />
        ) : e.status === "running" ? (
          <span className={styles.dot} aria-hidden="true" />
        ) : null}
        {label}
        <span className="sr-only">
          {e.status === "ok" ? ", done" : e.status === "fail" ? ", failed" : ", running"}
        </span>
      </span>
    </span>
  );
}

function DiffView({ diff }: { diff: string }) {
  const lines = diff.split("\n").filter((l) => !l.startsWith("---") && !l.startsWith("+++"));
  return (
    <pre className={styles.diff}>
      {lines.map((l, i) => (
        <span key={i} data-kind={l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : l.startsWith("@@") ? "hunk" : undefined}>
          {l || " "}
          {"\n"}
        </span>
      ))}
    </pre>
  );
}

export function RunStrip({ state, onRetry }: { state: RunState; onRetry?: () => void }) {
  const [open, setOpen] = useState(false);
  const failCodes = (attempt: number) => {
    const r = state.reports.find((x) => x.attempt === attempt);
    return r?.report.failure_class ? [r.report.failure_class] : undefined;
  };
  let repairs = 0;
  const entries = state.strip;
  const usage = state.usage;
  const elapsed = (usage?.elapsed_ms ?? state.t_ms) / 1000;
  const cachedRun = state.mode === "cached";

  return (
    <footer className={styles.wrap}>
      <div className={styles.drawer} data-open={open || undefined} id="trace-drawer" aria-hidden={!open}>
        <div className={styles.drawerInner}>
          <div className={styles.drawerCols}>
            <section aria-label="Trace">
              <h2 className="label">
                Trace{" "}
                {state.trace.length ? (
                  <button type="button" className={styles.copyLog} onClick={() => {
                    const rows = state.trace.map((t) => `${(t.t_ms / 1000).toFixed(1)}s\t${t.stage}\t${t.name}\t${t.kind}\t${t.summary}`);
                    const u = state.usage;
                    const head = u ? [`profile: ${u.profile}`, `model calls: ${u.calls} (${u.cache_hits} cache hits)`, `elapsed: ${(u.elapsed_ms / 1000).toFixed(1)} s`] : [];
                    const out = [...head, ...(state.stopped ? [`stopped: ${state.stopped.state}`, ...state.stopped.reasons] : []), "", "t\tstage\tstep\tkind\tdetail", ...rows].join("\n");
                    void navigator.clipboard?.writeText(out);
                  }}>
                    Copy log
                  </button>
                ) : null}
              </h2>
              {state.trace.length ? (
                <table className={styles.trace}>
                  <thead>
                    <tr>
                      <th scope="col">t</th>
                      <th scope="col">stage</th>
                      <th scope="col">step</th>
                      <th scope="col">kind</th>
                      <th scope="col">detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {state.trace.map((s, i) => (
                      <tr key={i}>
                        <td className={styles.num}>{(s.t_ms / 1000).toFixed(1)}s</td>
                        <td>
                          {s.stage}
                          {s.attempt && s.attempt > 1 ? ` · ${s.attempt}` : ""}
                        </td>
                        <td className={styles.strong}>{s.name}</td>
                        <td>{s.kind}</td>
                        <td className={styles.detail}>{s.summary}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p className={styles.empty}>Run to see every step: reading, planning, compiler and simulator.</p>
              )}
            </section>
            <section aria-label="Build and repair">
              {usage ? (
                <>
                  <h2 className="label">Run</h2>
                  <dl className={styles.usage}>
                    <dt>Source</dt>
                    <dd>{cachedRun ? "Demo cache: real VLM parse and code, simulated again in this browser" : "Live API"}</dd>
                    <dt>Profile</dt>
                    <dd>{usage.profile}</dd>
                    <dt>Model calls</dt>
                    <dd>
                      {usage.calls}
                      {usage.cache_hits ? ` (${usage.cache_hits} cache hits)` : ""}
                    </dd>
                    <dt>Cost</dt>
                    <dd>{usage.cost_usd === null ? "billed to your Anthropic account (see its usage page)" : "$" + usage.cost_usd.toFixed(2)}</dd>
                    <dt>Elapsed</dt>
                    <dd>{elapsed.toFixed(1)} s</dd>
                  </dl>
                </>
              ) : null}
              {state.compile ? (
                <>
                  <h2 className="label">Compile, attempt {state.compile.attempt}</h2>
                  <p className={styles.toolchain}>
                    {state.compile.build.toolchain ?? "toolchain not reported"}
                    {state.origins.build === "cached" ? " (cached build of this exact sketch)" : ""}
                  </p>
                  <pre className={styles.log}>
                    {state.compile.build.ok
                      ? `${state.compile.build.flash_bytes} bytes flash, ${state.compile.build.ram_bytes ?? "?"} bytes RAM\nsha256 ${state.compile.build.hex_sha256}`
                      : [state.compile.build.stage, ...state.compile.build.violations, ...state.compile.build.diagnostics.map((d) => d.message)].filter(Boolean).join("\n")}
                  </pre>
                </>
              ) : null}
              {state.repairs.map((r) => (
                <div key={r.attempt} className={styles.repair}>
                  <h2 className="label">Repair {r.attempt}</h2>
                  <p className={styles.repairSum}>{r.summary}</p>
                  <DiffView diff={r.diff} />
                </div>
              ))}
            </section>
          </div>
        </div>
      </div>
      <div className={styles.strip}>
        <ol className={styles.steps} aria-label="Pipeline stages">
          {entries.length
            ? entries.map((e) => {
                if (e.stage === "repair") repairs++;
                const label =
                  e.stage === "repair"
                    ? `Repair ${repairs}`
                    : e.stage[0].toUpperCase() + e.stage.slice(1);
                return (
                  <li key={`${e.stage}-${e.attempt}`}>
                    <Step e={e} label={label} codes={e.stage === "verify" ? failCodes(e.attempt) : undefined} />
                  </li>
                );
              })
            : PLACEHOLDER.map((s) => (
                <li key={s}>
                  <span className={styles.step} data-status="idle">
                    <Cells running={false} />
                    <span className={styles.name}>
                      {s[0].toUpperCase() + s.slice(1)}
                      <span className="sr-only">, not started</span>
                    </span>
                  </span>
                </li>
              ))}
        </ol>
        <div className={styles.summary} aria-live="polite">
          {cachedRun ? (
            <span className={styles.replayNote} title="Netlist, plan and code come from the committed demo cache; the simulation and verification ran just now in this browser.">
              Cached demo, simulated live
            </span>
          ) : null}
          {state.error ? (
            <>
              <span className={`st-fail ${styles.err}`} role="alert" title={state.error}>
                {state.error}
              </span>
              {onRetry ? (
                <button type="button" className={styles.traceBtn} onClick={onRetry}>
                  Try again
                </button>
              ) : null}
            </>
          ) : state.status === "stopped" && state.stopped ? (
            <span className={styles.err} title={state.stopped.reasons.join("\n")}>
              {state.stopped.state === "rejected" || state.stopped.state === "blocked"
                ? `Refused at ${state.stopped.stage}: see the reason on the left`
                : state.stopped.state === "not_run"
                  ? "Not run: see the note on the left"
                  : `Waiting for your answer on the left (${state.stopped.stage})`}
            </span>
          ) : state.status === "done" ? (
            <span>
              {state.verdict === "PASS" ? "Verified" : "Not verified"} in {elapsed.toFixed(1)} s
              {state.repairs.length ? ` after ${state.repairs.length} repair${state.repairs.length > 1 ? "s" : ""}` : ""}
            </span>
          ) : state.status === "running" ? (
            <span className={styles.num}>{elapsed.toFixed(1)} s</span>
          ) : null}
          <button
            type="button"
            className={styles.traceBtn}
            aria-expanded={open}
            aria-controls="trace-drawer"
            onClick={() => setOpen((o) => !o)}
          >
            Trace
            <ChevronUp size={13} strokeWidth={1.75} className={styles.chev} data-open={open || undefined} aria-hidden="true" />
          </button>
        </div>
      </div>
    </footer>
  );
}
