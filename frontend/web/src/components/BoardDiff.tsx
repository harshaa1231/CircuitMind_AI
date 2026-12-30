"use client";

import type { BoardSnapshot } from "@/lib/run/state";
import styles from "./BoardDiff.module.css";

interface Row {
  label: string;
  a: string;
  b: string;
}

const pin = (s: BoardSnapshot) => `${s.plan.output?.arduino ?? "?"} ${s.plan.output?.port ?? ""}`.trim();
const tm = (s: BoardSnapshot) => (s.plan.timer ? `${s.plan.timer.name} WGM ${s.plan.timer.wgm}` : "?");

/** Board swap: what changed between the last board and this one, straight from plan/v1. */
export function BoardDiff({ before, after, names }: { before: BoardSnapshot; after: BoardSnapshot; names: Record<string, string> }) {
  const rows: Row[] = [
    { label: "pin", a: pin(before), b: pin(after) },
    { label: "timer", a: tm(before), b: tm(after) },
    { label: "output", a: before.plan.output?.function ?? "?", b: after.plan.output?.function ?? "?" },
    { label: "duty reg", a: before.plan.timer?.ocr ?? "?", b: after.plan.timer?.ocr ?? "?" },
    { label: "isr", a: (before.plan.timer?.isr ?? "none").replace("_vect", ""), b: (after.plan.timer?.isr ?? "none").replace("_vect", "") },
    { label: "carrier", a: `${(before.plan.carrier_hz ?? 0) / 1000} kHz`, b: `${(after.plan.carrier_hz ?? 0) / 1000} kHz` },
  ];
  const changed = rows.filter((r) => r.a !== r.b);
  const same = rows.filter((r) => r.a === r.b);
  return (
    <section className={styles.diff} aria-label="Board swap">
      <span className={styles.boards}>
        {names[before.board] ?? before.board} → <span className={styles.ink}>{names[after.board] ?? after.board}</span>
      </span>
      <ul className={styles.rows}>
        {changed.map((r) => (
          <li key={r.label} title={`${r.label}, from plan/v1`}>
            <span className={styles.lbl}>{r.label}</span>
            <span className={styles.a}>{r.a}</span>
            <span className={styles.arrow} aria-label="changed to">
              →
            </span>
            <span className={styles.b}>{r.b}</span>
          </li>
        ))}
      </ul>
      {same.length ? <span className={styles.same}>unchanged: {same.map((r) => r.label).join(", ")}</span> : null}
    </section>
  );
}
