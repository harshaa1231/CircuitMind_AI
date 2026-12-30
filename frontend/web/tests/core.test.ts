import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { Build, Codegen, DeviceFacts, Netlist, Plan, Report, Spec, type RunEventT } from "../src/contracts/v1";
import { unifiedDiff } from "../src/lib/run/diff";
import { initialRunState, repairedLines, reportedHex, runReducer } from "../src/lib/run/state";
import { boardView, factIndex, readouts, scopeConfig, timebase } from "../src/lib/run/view";
import { initRc, reconstruct } from "../src/lib/sim/rc";

// the UI's offline demo is exported from the backend's committed demo cache (scripts/export_ui_demo.py)
const json = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const bundle = (b: string) => json(`public/demo/${b}.json`);
const index = json("public/demo/index.json") as { board: string; schematic_sha256: string; prompts: { id: string; state: string }[] }[];
// a real verify/v1 report produced by simverify for board A p1 (the UI never stores reports; it re-simulates)
const realReport = Report.parse(json("../../data/demo_cache/demo_a/prompts/p1/report.json"));

describe("demo bundles (real backend artifacts) match the contract", () => {
  it("every board validates: netlist, facts, and every cached prompt's spec/plan/codegen/build", () => {
    expect(index.map((b) => b.board)).toEqual(["demo_a", "demo_b", "demo_c_mismatch", "demo_d_no_oc", "demo_e_no_mcu", "real_uno_r3"]);
    for (const { board } of index) {
      const b = bundle(board);
      Netlist.parse(b.netlist);
      DeviceFacts.parse(b.device_facts);
      if (b.netlist_unconfirmed) Netlist.parse(b.netlist_unconfirmed);
      for (const p of Object.values(b.prompts) as Record<string, unknown>[]) {
        if (p.spec) Spec.parse(p.spec);
        if (p.plan) Plan.parse(p.plan);
        if (p.codegen) Codegen.parse(p.codegen);
        if (p.build) Build.parse(p.build);
      }
    }
  });

  it("no scripted fixtures remain in the app", () => {
    expect(readdirSync("public")).not.toContain("replay");
  });

  it("board B keeps the model's disputed pins and the backend gate's stop for them", () => {
    const b = bundle("demo_b");
    const v = boardView(Netlist.parse(b.netlist_unconfirmed));
    expect(v.disputes.map((d) => `${d.refdes}.${d.number}`).sort()).toEqual(["R1.1", "U1.22"]);
    expect(b.unconfirmed_gate.state).toBe("needs_confirmation");
    expect(b.confirmations).toEqual([
      { refdes: "R1", pin: "1", net: "PWM_OUT" },
      { refdes: "U1", pin: "22", net: "GND" },
    ]);
    const confirmed = boardView(Netlist.parse(b.netlist));
    expect(confirmed.disputes).toEqual([]);
    expect(confirmed.pins.find((p) => p.number === "22")?.read).toBe("human");
  });
});

describe("view adapters copy, never invent", () => {
  const a = bundle("demo_a");
  const plan = Plan.parse(a.prompts.p1.plan);

  it("scope config comes from plan/v1 (D9 = PB1, Timer1 TOP 255, RC 1k/100n from the schematic)", () => {
    const c = scopeConfig(plan)!;
    expect(c.probe).toEqual({ port: "B", bit: 1 });
    expect(c.pwm).toEqual({ timer: "Timer1", oc: "OC1A", top: 255, prescaler: 1 });
    expect(c.analog).toBe(true);
    expect(c.stages).toEqual([{ r_ohm: 1000, c_farad: plan.rc!.c_f }]);
    expect(timebase(1000)).toBeCloseTo(0.0005, 9);
  });

  it("citations come from device_facts/v1 with their page and verification", () => {
    const m = factIndex(DeviceFacts.parse(a.device_facts));
    const t = m.get("TCCR1B")!;
    expect(t.page).toBeGreaterThan(0);
    expect(t.verified).toBe(true);
    expect(m.get("CS10")?.summary).toMatch(/of TCCR1B/);
  });

  it("readouts are the verify/v1 rows, split into signal and carrier/timing", () => {
    const r = readouts(realReport);
    expect(r.signal.map((m) => m.name)).toContain("frequency_hz");
    expect(r.global.map((m) => m.name)).toEqual(["carrier_hz", "isr_cycles_max", "edge_write_agreement_cycles"]);
    expect(r.signal.find((m) => m.name === "frequency_hz")?.value).toBe(realReport.metrics[0].measured);
  });
});

describe("run reducer", () => {
  const a = bundle("demo_a");
  const p1 = a.prompts.p1;
  const build = Build.parse(p1.build);
  const events: RunEventT[] = [
    { type: "run.started", run_id: "t", mode: "cached", board: "demo_a", t_ms: 0 },
    { type: "artifact.netlist", data: Netlist.parse(a.netlist), origin: "cached", t_ms: 1 },
    { type: "artifact.facts", data: DeviceFacts.parse(a.device_facts), origin: "cached", t_ms: 2 },
    { type: "artifact.spec", data: Spec.parse(p1.spec), origin: "cached", t_ms: 3 },
    { type: "artifact.plan", data: Plan.parse(p1.plan), origin: "cached", t_ms: 4 },
    { type: "code.reset", attempt: 1, file: "sketch.ino", generator: "llm", model: "m", origin: "cached", t_ms: 5 },
    { type: "code.delta", attempt: 1, text: Codegen.parse(p1.codegen).sketch, t_ms: 6 },
    { type: "compile", attempt: 1, build, origin: "cached", t_ms: 7 },
    { type: "verify", attempt: 1, report: realReport, hex_sha256: build.hex_sha256!, t_ms: 8 },
    { type: "run.finished", verdict: "PASS", t_ms: 9 },
  ];

  it("reaches a verified state whose HEX matches the report's", () => {
    let s = initialRunState;
    for (const e of events) s = runReducer(s, { type: "event", event: e });
    expect(s.status).toBe("done");
    expect(s.verdict).toBe("PASS");
    expect(reportedHex(s)).toBe(build.hex);
  });

  it("refuses a HEX whose sha256 differs from the report's", () => {
    let s = initialRunState;
    for (const e of events) s = runReducer(s, { type: "event", event: e.type === "verify" ? { ...e, hex_sha256: "0".repeat(64) } : e });
    expect(reportedHex(s)).toBeNull();
  });

  it("a stop closes running stages and keeps the backend's reasons", () => {
    let s = runReducer(initialRunState, { type: "event", event: events[0] });
    s = runReducer(s, { type: "event", event: { type: "stage", stage: "plan", status: "running", attempt: 1, t_ms: 1 } });
    s = runReducer(s, { type: "event", event: { type: "run.stopped", state: "rejected", reasons: ["why"], stage: "plan", options: [], choice: null, t_ms: 2 } });
    expect(s.status).toBe("stopped");
    expect(s.strip[0].status).toBe("fail");
    expect(s.stopped?.reasons).toEqual(["why"]);
  });

  it("keeps the previous board for the swap diff", () => {
    let s = initialRunState;
    for (const e of events) s = runReducer(s, { type: "event", event: e });
    s = runReducer(s, { type: "reset" });
    expect(s.previous?.board).toBe("demo_a");
    expect(s.previous?.plan.timer?.name).toBe("TIMER1");
  });
});

describe("unified diff → repaired lines", () => {
  it("maps + lines of a hand-written diff to new-file line numbers", () => {
    expect([...repairedLines("--- a\n+++ b\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n")]).toEqual([2]);
  });

  it("round-trips: the lines unifiedDiff marks are exactly the changed ones", () => {
    const before = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join("\n");
    const lines = before.split("\n");
    lines[4] = "TCCR1B = _BV(WGM12) | _BV(CS10);";
    lines[20] = "changed";
    const d = unifiedDiff(before, lines.join("\n"));
    expect([...repairedLines(d)].sort((x, y) => x - y)).toEqual([5, 21]);
  });
});

describe("RC reconstruction", () => {
  it("settles to the PWM duty cycle", () => {
    const stages = [{ r_ohm: 1000, c_farad: 47e-9 }, { r_ohm: 1000, c_farad: 47e-9 }];
    const edges = [];
    for (let k = 0; k < 2000; k++) edges.push({ t: k * 16e-6, v: 1 as const }, { t: k * 16e-6 + 4e-6, v: 0 as const });
    const out = reconstruct(initRc(stages), stages, edges, 0.03, 1e-6, 5);
    const tail = out.v.slice(-1600);
    expect(tail.reduce((x, y) => x + y, 0) / tail.length).toBeCloseTo(5 * 0.25, 2);
  });

  it("with no stages the node is the pin itself (digital plans)", () => {
    const out = reconstruct(initRc([]), [], [{ t: 1e-3, v: 1 }, { t: 2e-3, v: 0 }], 3e-3, 0.5e-3, 5);
    expect(out.v).toEqual([0, 0, 0, 5, 5, 0, 0]); // a sample at an edge time is taken before the edge
  });
});

describe("sha256 (WebCrypto and the non-secure-context fallback agree)", () => {
  it("matches WebCrypto on the empty input, 'abc', and a real board PDF", async () => {
    const { sha256Js } = await import("../src/lib/run/sha256");
    const ref = async (u: Uint8Array) => Buffer.from(await crypto.subtle.digest("SHA-256", new Uint8Array(u))).toString("hex");
    for (const u of [new Uint8Array(0), new TextEncoder().encode("abc"), new Uint8Array(readFileSync("public/demo/demo_a.pdf"))]) expect(sha256Js(u)).toBe(await ref(u));
    expect(sha256Js(new Uint8Array(readFileSync("public/demo/demo_a.pdf")))).toBe(index.find((b) => b.board === "demo_a")!.schematic_sha256);
  });
});
