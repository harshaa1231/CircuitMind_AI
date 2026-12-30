/**
 * The CodeMirror editor, loaded lazily (dynamic import from CodePanel) so the
 * first paint does not pay for it. Everything that touches CodeMirror lives here.
 */
import { Compartment, EditorState } from "@codemirror/state";
import { EditorView, lineNumbers, highlightSpecialChars, drawSelection, keymap, Decoration, WidgetType } from "@codemirror/view";
import { StreamLanguage, syntaxHighlighting, HighlightStyle } from "@codemirror/language";
import { cpp } from "@codemirror/legacy-modes/mode/clike";
import { tags as t } from "@lezer/highlight";
import { defaultKeymap } from "@codemirror/commands";
import type { FactT } from "@/contracts/v1";
import { citations, setFacts, setRepaired } from "./citations";
import { setTableFold, tableFold } from "./fold-table";

const highlight = HighlightStyle.define([
  { tag: t.comment, color: "var(--code-comment)", fontStyle: "normal" },
  { tag: [t.number, t.bool], color: "var(--code-number)" },
  { tag: [t.keyword, t.modifier, t.controlKeyword, t.typeName], color: "var(--code-keyword)", fontWeight: "500" },
  { tag: t.string, color: "var(--code-string)" },
  { tag: [t.meta, t.processingInstruction], color: "var(--code-meta)" },
  { tag: t.operator, color: "var(--code-ink-dim)" },
]);

class CaretWidget extends WidgetType {
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-stream-caret";
    s.setAttribute("aria-hidden", "true");
    return s;
  }
  eq() {
    return true;
  }
}

const streamingCaret = (streaming: boolean) =>
  EditorView.decorations.compute(["doc"], (state) =>
    streaming
      ? Decoration.set([Decoration.widget({ widget: new CaretWidget(), side: 1 }).range(state.doc.length)])
      : Decoration.none,
  );

export interface EditorApi {
  setText(text: string, streaming: boolean): void;
  setStreaming(streaming: boolean): void;
  setFacts(m: Map<string, FactT>): void;
  setRepaired(lines: Set<number>): void;
  destroy(): void;
}

export function createEditor(parent: HTMLElement, nonce = ""): EditorApi {
  const caretSlot = new Compartment();
  let follow = true;
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc: "",
      extensions: [
        lineNumbers(),
        highlightSpecialChars(),
        drawSelection(),
        keymap.of(defaultKeymap),
        StreamLanguage.define(cpp),
        syntaxHighlighting(highlight),
        citations(),
        caretSlot.of([]),
        tableFold(),
        EditorState.readOnly.of(true),
        // CodeMirror injects its theme as <style>; the page's CSP nonce lets it through (src/proxy.ts)
        ...(nonce ? [EditorView.cspNonce.of(nonce)] : []),
        EditorView.editable.of(false),
        EditorView.contentAttributes.of({
          tabindex: "0",
          "aria-label": "Generated firmware, read-only. Move the caret onto a register to read its datasheet citation.",
        }),
        EditorView.domEventHandlers({
          scroll(_e, v) {
            const sd = v.scrollDOM;
            follow = sd.scrollHeight - sd.scrollTop - sd.clientHeight < 24;
          },
        }),
      ],
    }),
  });

  return {
    // append when possible, replace otherwise; follow the tail while streaming
    setText(text, streaming) {
      const cur = view.state.doc.toString();
      if (cur === text) return;
      if (text.startsWith(cur)) {
        view.dispatch({ changes: { from: cur.length, insert: text.slice(cur.length) } });
      } else {
        follow = true;
        view.dispatch({ changes: { from: 0, to: cur.length, insert: text } });
      }
      if (follow && streaming) {
        view.dispatch({ effects: EditorView.scrollIntoView(view.state.doc.length, { y: "end", yMargin: 24 }) });
      }
    },
    // caret while writing; when done, fold lookup tables and land on setup()
    setStreaming(streaming) {
      view.dispatch({ effects: [caretSlot.reconfigure(streamingCaret(streaming)), setTableFold.of(!streaming)] });
      if (!streaming && view.state.doc.length) {
        const at = view.state.doc.toString().indexOf("void setup");
        if (at >= 0) view.dispatch({ effects: EditorView.scrollIntoView(at, { y: "start", yMargin: 48 }) });
      }
    },
    setFacts(m) {
      view.dispatch({ effects: setFacts.of(m) });
    },
    setRepaired(lines) {
      view.dispatch({ effects: setRepaired.of(lines) });
    },
    destroy() {
      view.destroy();
    },
  };
}
