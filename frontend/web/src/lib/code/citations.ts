import { RangeSetBuilder, StateEffect, StateField, type EditorState, type Extension } from "@codemirror/state";
import {
  Decoration,
  EditorView,
  GutterMarker,
  ViewPlugin,
  gutter,
  hoverTooltip,
  showTooltip,
  type DecorationSet,
  type Tooltip,
  type ViewUpdate,
} from "@codemirror/view";
import type { FactT } from "@/contracts/v1";

/* ── state: symbol → fact, repaired lines ─────────────────────── */

export const setFacts = StateEffect.define<Map<string, FactT>>();
export const setRepaired = StateEffect.define<Set<number>>();

export const factsField = StateField.define<Map<string, FactT>>({
  create: () => new Map(),
  update(v, tr) {
    for (const e of tr.effects) if (e.is(setFacts)) return e.value;
    return v;
  },
});

export const repairedField = StateField.define<Set<number>>({
  create: () => new Set(),
  update(v, tr) {
    for (const e of tr.effects) if (e.is(setRepaired)) return e.value;
    return v;
  },
});

const WORD = /[A-Za-z_][A-Za-z0-9_]*/g;

function wordAt(state: EditorState, pos: number): { from: number; to: number; text: string } | null {
  const line = state.doc.lineAt(pos);
  WORD.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = WORD.exec(line.text))) {
    const from = line.from + m.index;
    const to = from + m[0].length;
    if (pos >= from && pos <= to) return { from, to, text: m[0] };
  }
  return null;
}

/* ── decorations: cited tokens + repaired lines ───────────────── */

const citeMark = (f: FactT) =>
  Decoration.mark({ class: "cm-cite", attributes: { "data-fact": f.id, "data-kind": f.kind } });
const repairedLine = Decoration.line({ class: "cm-repaired" });

function build(view: EditorView): DecorationSet {
  const facts = view.state.field(factsField);
  const repaired = view.state.field(repairedField);
  const b = new RangeSetBuilder<Decoration>();
  for (const { from, to } of view.visibleRanges) {
    let pos = from;
    while (pos <= to) {
      const line = view.state.doc.lineAt(pos);
      if (repaired.has(line.number)) b.add(line.from, line.from, repairedLine);
      if (facts.size) {
        const code = line.text.replace(/\/\/.*$/, (c) => " ".repeat(c.length));
        WORD.lastIndex = 0;
        let m: RegExpExecArray | null;
        while ((m = WORD.exec(code))) {
          const f = facts.get(m[0]);
          if (f) b.add(line.from + m.index, line.from + m.index + m[0].length, citeMark(f));
        }
      }
      pos = line.to + 1;
    }
  }
  return b.finish();
}

const decorations = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet;
    constructor(view: EditorView) {
      this.decorations = build(view);
    }
    update(u: ViewUpdate) {
      if (
        u.docChanged ||
        u.viewportChanged ||
        u.transactions.some((t) => t.effects.some((e) => e.is(setFacts) || e.is(setRepaired)))
      ) {
        this.decorations = build(u.view);
      }
    }
  },
  { decorations: (v) => v.decorations },
);

/* ── gutter: a tick on lines that carry a citation ─────────────── */

class CiteTick extends GutterMarker {
  constructor(readonly n: number) {
    super();
  }
  eq(o: CiteTick) {
    return o.n === this.n;
  }
  toDOM() {
    const el = document.createElement("span");
    el.className = "cm-cite-tick";
    el.title = `${this.n} datasheet citation${this.n > 1 ? "s" : ""} on this line`;
    return el;
  }
}

const citeGutter = gutter({
  class: "cm-cite-gutter",
  lineMarker(view, line) {
    const facts = view.state.field(factsField);
    if (!facts.size) return null;
    const text = view.state.doc.sliceString(line.from, line.to).replace(/\/\/.*$/, "");
    WORD.lastIndex = 0;
    let n = 0;
    let m: RegExpExecArray | null;
    while ((m = WORD.exec(text))) if (facts.has(m[0])) n++;
    return n ? new CiteTick(n) : null;
  },
  lineMarkerChange: (u) => u.docChanged || u.transactions.some((t) => t.effects.some((e) => e.is(setFacts))),
});

/* ── the popover ────────────────────────────────────────────────── */

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

export function renderFact(f: FactT): HTMLElement {
  const root = el("div", "cm-fact");
  root.setAttribute("role", "tooltip");
  const head = el("div", "cm-fact-head");
  const sym = el("span", "cm-fact-sym", f.symbol);
  head.append(sym);
  if (f.address) head.append(el("span", "cm-fact-addr", f.address));
  const src = el("span", "cm-fact-src", `datasheet p.${f.page ?? "?"}${f.section ? ` · ${f.section}` : ""}`);
  head.append(src);
  root.append(head);
  root.append(el("p", "cm-fact-sum", f.summary));
  const q = el("blockquote", "cm-fact-quote");
  // the quote exactly as device_facts/v1 holds it; the backend checked it against the cited page
  q.append(el("mark", undefined, f.quote || "(no quote)"));
  root.append(q);
  const how = [
    f.verified ? `${f.evidence} evidence, quote verified on the page` : `${f.evidence} evidence, NOT verified`,
    f.corroborated.includes("atdf") ? "address agrees with the ATDF" : "",
    f.corroborated.includes("human") ? "confirmed by a person" : "",
  ].filter(Boolean);
  root.append(el("p", f.verified ? "cm-fact-how" : "cm-fact-how cm-fact-unverified", how.join("; ")));
  root.append(q);
  return root;
}

function tooltipFor(state: EditorState, pos: number, side: -1 | 1 = 1): Tooltip | null {
  const facts = state.field(factsField);
  const w = wordAt(state, pos);
  if (!w) return null;
  if (side < 0 && pos === w.from) return null;
  const f = facts.get(w.text);
  if (!f) return null;
  return {
    pos: w.from,
    end: w.to,
    above: true,
    create: () => ({ dom: renderFact(f) }),
  };
}

const hover = hoverTooltip((view, pos, side) => tooltipFor(view.state, pos, side), { hoverTime: 220 });

/** Keyboard path: when the caret sits on a cited token, show the same popover. */
const caretTooltip = StateField.define<Tooltip | null>({
  create: () => null,
  update(_v, tr) {
    const sel = tr.state.selection.main;
    if (!sel.empty) return null;
    return tooltipFor(tr.state, sel.head);
  },
  provide: (f) => showTooltip.from(f),
});

export function citations(): Extension {
  return [factsField, repairedField, decorations, citeGutter, hover, caretTooltip];
}
