"use client";

import { Check, Copy, Download, Maximize2, Minimize2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { EditorApi } from "@/lib/code/editor";
import { repairedLines, type RunState } from "@/lib/run/state";
import { factIndex } from "@/lib/run/view";
import styles from "./CodePanel.module.css";

/** Expand a panel to the whole right column, or restore the 50/50 split. Shared by code and scope. */
export function ExpandButton({
  panel,
  expanded,
  onExpand,
  className,
}: {
  panel: "code" | "scope";
  expanded: "code" | "scope" | null;
  onExpand(p: "code" | "scope" | null): void;
  className?: string;
}) {
  const name = panel === "code" ? "code" : "scope";
  const mine = expanded === panel;
  const label = mine ? "Restore split view" : expanded ? `Show ${name}` : `Expand ${name}`;
  return (
    <button
      type="button"
      className={className}
      onClick={() => onExpand(mine ? null : panel)}
      aria-pressed={mine}
      aria-label={label}
      title={label}
    >
      {mine ? <Minimize2 size={15} strokeWidth={1.75} /> : <Maximize2 size={15} strokeWidth={1.75} />}
    </button>
  );
}

export function CodePanel({
  state,
  expanded,
  onExpand,
  nonce = "",
}: {
  state: RunState;
  expanded: "code" | "scope" | null;
  onExpand(p: "code" | "scope" | null): void;
  nonce?: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const editor = useRef<EditorApi | null>(null);
  const [ready, setReady] = useState(false);
  const [copied, setCopied] = useState(false);
  const { text, streaming, attempt, file } = state.code;

  // every register, bit and pin name device_facts/v1 cites, keyed as code writes it
  const factMap = useMemo(() => (state.facts ? factIndex(state.facts) : new Map()), [state.facts]);

  const lastRepair = state.repairs.length ? state.repairs[state.repairs.length - 1] : null;
  const repaired = useMemo(
    () => (lastRepair && attempt > lastRepair.attempt ? repairedLines(lastRepair.diff) : new Set<number>()),
    [lastRepair, attempt],
  );

  // the editor is code-split: load it after first paint
  useEffect(() => {
    let cancelled = false;
    let api: EditorApi | null = null;
    import("@/lib/code/editor").then(({ createEditor }) => {
      if (cancelled || !host.current) return;
      api = createEditor(host.current, nonce);
      editor.current = api;
      setReady(true);
    });
    return () => {
      cancelled = true;
      api?.destroy();
      editor.current = null;
    };
    // the nonce is fixed for the page's lifetime
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (ready) editor.current?.setStreaming(streaming);
  }, [streaming, ready]);

  useEffect(() => {
    if (ready) editor.current?.setText(text, streaming);
  }, [text, streaming, ready]);

  useEffect(() => {
    if (ready) editor.current?.setFacts(factMap);
  }, [factMap, ready]);

  useEffect(() => {
    if (ready) editor.current?.setRepaired(repaired);
  }, [repaired, ready]);

  const cited = useMemo(() => {
    if (!factMap.size || !text) return 0;
    const seen = new Set<string>();
    for (const m of text.replace(/\/\/.*$/gm, "").matchAll(/[A-Za-z_][A-Za-z0-9_]*/g)) if (factMap.has(m[0])) seen.add(m[0]);
    return seen.size;
  }, [text, factMap]);

  const done = !!text && !streaming;
  const b = state.compile?.build;
  const compileFailed = b && !b.ok ? [b.stage ? `failed at ${b.stage}` : "failed", ...b.violations, ...b.diagnostics.map((d) => `${d.line ? `line ${d.line}: ` : ""}${d.message}`)].join("\n") : null;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      setCopied(false);
    }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = file;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className={styles.panel}>
      <header className={styles.head}>
        <span className={styles.file}>{file}</span>
        {compileFailed ? <span className={styles.failed}>Compile failed</span> : null}
        {attempt > 1 ? (
          <span className={styles.attempt} title={lastRepair?.summary}>
            Repaired
          </span>
        ) : null}
        {state.code.generator === "template_fallback" ? (
          <span className={styles.attempt} title="The model was unavailable or failed; this is the deterministic, labelled template (codegen/v1 generator = template_fallback).">
            Template fallback
          </span>
        ) : state.code.model && text ? (
          <span className={styles.origin} title="codegen/v1 model">
            {state.code.model}
            {state.origins.code === "cached" ? ", cached" : ""}
          </span>
        ) : null}
        <span className={styles.meta} aria-live="polite">
          {streaming ? <span className={styles.live}>Writing</span> : done ? <>{cited} registers cited</> : null}
        </span>
        <div className={styles.tools}>
          <button type="button" className={styles.tool} onClick={copy} disabled={!done} aria-label={copied ? "Copied" : "Copy code"} title="Copy">
            {copied ? <Check size={15} strokeWidth={1.75} /> : <Copy size={15} strokeWidth={1.75} />}
          </button>
          <button type="button" className={styles.tool} onClick={download} disabled={!done} aria-label={`Download ${file}`} title={`Download ${file}`}>
            <Download size={15} strokeWidth={1.75} />
          </button>
          <ExpandButton panel="code" expanded={expanded} onExpand={onExpand} className={styles.tool} />
        </div>
      </header>
      <div className={styles.body}>
        <div ref={host} className={styles.editor} data-empty={!text || undefined} />
        {compileFailed ? (
          <pre className={styles.compileLog} role="alert" aria-label="Compiler output">
            {compileFailed}
          </pre>
        ) : null}
        {!text ? (
          <div className={styles.empty}>
            <ol className={styles.steps}>
              <li>
                <span>read</span> the schematic for pins, nets and the RC filter
              </li>
              <li>
                <span>cite</span> every register from the datasheet, page by page
              </li>
              <li>
                <span>write</span> sketch.ino here, line by line
              </li>
              <li>
                <span>prove</span> it: compile, then run the HEX on avr8js
              </li>
            </ol>
            <p className={styles.emptyDim}>Hover any register in the result to see its datasheet quote.</p>
          </div>
        ) : null}
      </div>
    </div>
  );
}
