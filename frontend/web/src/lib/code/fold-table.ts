import { StateEffect, StateField, type Extension } from "@codemirror/state";
import { Decoration, EditorView, WidgetType, type DecorationSet } from "@codemirror/view";

/**
 * Folds long numeric lookup tables (e.g. the 256-sample sine) into one line
 * once streaming ends, so the view lands on the code that matters. Clicking
 * the chip unfolds it. During streaming nothing is folded: you watch it write.
 */
export const setTableFold = StateEffect.define<boolean>();

class TableChip extends WidgetType {
  constructor(
    readonly rows: number,
    readonly values: number,
  ) {
    super();
  }
  eq(o: TableChip) {
    return o.rows === this.rows && o.values === this.values;
  }
  toDOM(view: EditorView) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cm-fold-table";
    b.textContent = `${this.values} values · ${this.rows} lines · show`;
    b.onclick = () => view.dispatch({ effects: setTableFold.of(false) });
    return b;
  }
  ignoreEvent() {
    return false;
  }
}

function tableRanges(doc: EditorView["state"]["doc"]) {
  const out: { from: number; to: number; rows: number; values: number }[] = [];
  let start = -1;
  for (let n = 1; n <= doc.lines; n++) {
    const text = doc.line(n).text;
    const numeric = /^\s*(\d+\s*,\s*)+\d*\s*,?\s*$/.test(text);
    if (numeric && start < 0) start = n;
    if (!numeric && start > 0) {
      const rows = n - start;
      if (rows >= 6) {
        let values = 0;
        for (let k = start; k < n; k++) values += (doc.line(k).text.match(/\d+/g) ?? []).length;
        out.push({ from: doc.line(start).from, to: doc.line(n - 1).to, rows, values });
      }
      start = -1;
    }
  }
  return out;
}

const foldField = StateField.define<{ on: boolean; deco: DecorationSet }>({
  create: () => ({ on: false, deco: Decoration.none }),
  update(v, tr) {
    let on = v.on;
    for (const e of tr.effects) if (e.is(setTableFold)) on = e.value;
    if (on === v.on && !tr.docChanged) return v;
    if (!on) return { on, deco: Decoration.none };
    const deco = Decoration.set(
      tableRanges(tr.state.doc).map((r) =>
        Decoration.replace({ widget: new TableChip(r.rows, r.values), block: true }).range(r.from, r.to),
      ),
    );
    return { on, deco };
  },
  provide: (f) => EditorView.decorations.from(f, (v) => v.deco),
});

export function tableFold(): Extension {
  return foldField;
}
