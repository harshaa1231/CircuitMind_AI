import { readFileSync } from "node:fs";
import { PDFDocument } from "pdf-lib";
import { describe, expect, it } from "vitest";
import { initialRunState, runReducer } from "../src/lib/run/state";
import { copyPdfPages } from "../src/lib/run/backend";

// Step 2: the browser splits a multi-page schematic with pdf-lib copyPages (bytes copied, never rendered)
describe("page router: browser side", () => {
  const a3 = readFileSync("../../data/boards/demo_a3/board.pdf");

  it("splits the 4-page hierarchical board A into one-page PDFs and builds the subset in the chosen order", async () => {
    const src = await PDFDocument.load(a3);
    expect(src.getPageCount()).toBe(4);
    for (let i = 1; i <= 4; i++) {
      const one = await PDFDocument.load(await (await copyPdfPages(src, [i])).arrayBuffer());
      expect(one.getPageCount()).toBe(1);
      expect(one.getPage(0).getSize()).toEqual(src.getPage(i - 1).getSize());
    }
    const sub = await PDFDocument.load(await (await copyPdfPages(src, [2, 3, 4])).arrayBuffer());
    expect(sub.getPageCount()).toBe(3);
  });

  it("keeps the router's page map in the run state", () => {
    const pages = [
      { page: 1, kind: "text", sheet: "Cover", read: false, why: "not a schematic sheet (text)" },
      { page: 2, kind: "schematic", sheet: "MCU", read: true, why: "the MCU's sheet" },
    ];
    const s = runReducer(initialRunState, { type: "event", event: { type: "pagemap", pages, target: { page: 2, refdes: "U1" }, t_ms: 1 } });
    expect(s.pagemap?.pages).toEqual(pages);
    expect(s.pagemap?.target).toEqual({ page: 2, refdes: "U1" });
  });
});

// SECURITY.md §4.4: CVE-2024-4367 (pdf.js < 4.2.67) ran JavaScript from a font's FontMatrix through the font
// compiler's eval. The shipped pdf.js must be past the fix and contain no eval path at all (the CSP forbids eval too).
describe("pdf.js has no eval path", () => {
  it("is ≥ 4.2.67 and its builds contain no `new Function` / `isEvalSupported`", () => {
    const v = JSON.parse(readFileSync("node_modules/pdfjs-dist/package.json", "utf8")).version.split(".").map(Number);
    expect(v[0] > 4 || (v[0] === 4 && (v[1] > 2 || (v[1] === 2 && v[2] >= 67)))).toBe(true);
    for (const f of ["node_modules/pdfjs-dist/build/pdf.mjs", "node_modules/pdfjs-dist/build/pdf.worker.mjs", "public/pdf.worker.min.mjs"]) {
      const src = readFileSync(f, "utf8");
      expect(src.includes("new Function("), f).toBe(false);
      expect(src.includes("isEvalSupported"), f).toBe(false);
    }
  });
});

// the server's saved answers are matched by exact bytes: the same pages must always give the same subset PDF
describe("page subsets are byte-identical run to run", () => {
  it("copyPdfPages writes no timestamps", async () => {
    const src = await PDFDocument.load(readFileSync("../../data/boards/demo_a3/board.pdf"));
    const a = new Uint8Array(await (await copyPdfPages(src, [2, 3])).arrayBuffer());
    await new Promise((r) => setTimeout(r, 1100));
    const b = new Uint8Array(await (await copyPdfPages(src, [2, 3])).arrayBuffer());
    expect(Buffer.from(a).equals(Buffer.from(b))).toBe(true);
  });
});

import { completions, outputsFromNets } from "../src/lib/run/complete";
describe("as-you-type suggestions (Tab accepts the first)", () => {
  const outs = outputsFromNets([{ name: "AUDIO_OUT", kind: "signal" }, { name: "PWM10", kind: "signal" }, { name: "GND", kind: "ground" }]);
  it("offers whole requests, units after a number, shapes, and the board's outputs", () => {
    expect(completions("", outs)[0]).toBe("1 kHz sine on AUDIO_OUT");
    expect(completions("2", outs)).toEqual(["2 Hz", "2 kHz"]);
    expect(completions("2 kHz si", outs)).toEqual(["2 kHz sine"]);
    expect(completions("2 kHz sine on AU", outs)).toEqual(["2 kHz sine on AUDIO_OUT"]);
    expect(completions("2 kHz sine ", outs)[0]).toBe("2 kHz sine on AUDIO_OUT");
    expect(completions("square wave ", outs)[0]).toBe("square wave at 1 kHz");
    expect(completions("1 kHz square wave on D9 ", outs)).toEqual(["1 kHz square wave on D9, 50% duty"]);
    expect(outs.map((o) => o.name)).toEqual(["AUDIO_OUT", "PWM10"]);
  });
});
