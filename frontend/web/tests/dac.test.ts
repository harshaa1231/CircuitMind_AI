// r2r_dds in the UI: the contract accepts the plan and the verifier's report, and the scope draws the verifier's
// network-voltage series (never a live pin). Fixtures: packages/simverify/test/fixtures/dac.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { runDac, verifyDac, type DacPlan } from "@circuitmind/simverify";
import * as C from "../src/contracts/v1";
import { i2cScope, scopeConfig } from "../src/lib/run/view";

const D = resolve(__dirname, "../../../packages/simverify/test/fixtures/dac");

describe("r2r_dds", () => {
  it("plan and report validate; the scope shows the DAC voltage, and the live PWM scope stays off", async () => {
    const raw = JSON.parse(readFileSync(`${D}/sine500.plan.json`, "utf8"));
    const plan = C.Plan.parse(raw);
    expect(plan.strategy).toBe("r2r_dds");
    expect(scopeConfig(plan)).toBeNull();
    const tr = await runDac(readFileSync(`${D}/sine500.hex`, "utf8"), raw as DacPlan);
    const report = C.Report.parse(verifyDac(tr, raw as DacPlan).report);
    expect(report.pass).toBe(true);
    const sc = i2cScope(plan, report)!;
    expect(sc.analog).toBe(true);
    expect(sc.v.length).toBeGreaterThan(100);
    expect(Math.max(...sc.v)).toBeGreaterThan(4);
    expect(sc.label).toMatch(/6-bit resistor DAC on PD, computed from the PORT writes/);
  });
});
