// i2c_peripheral in the UI: the contract accepts the plan and its report, the scope draws the verifier's modelled
// series (never a live pin), and the board view lists both chips. Fixtures: packages/simverify/test/fixtures/i2c.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { runI2c, verifyI2c, type I2cPlan } from "@circuitmind/simverify";
import * as C from "../src/contracts/v1";
import { boardView, i2cScope, readouts } from "../src/lib/run/view";

const D = resolve(__dirname, "../../../packages/simverify/test/fixtures/i2c");
const planRaw = JSON.parse(readFileSync(`${D}/plan.json`, "utf8"));

describe("i2c_peripheral", () => {
  it("validates the plan and the verifier's report against the UI contract", async () => {
    const plan = C.Plan.parse(planRaw);
    expect(plan.strategy).toBe("i2c_peripheral");
    expect(plan.peripheral?.i2c_address).toBe(0x60);
    const tr = await runI2c(readFileSync(`${D}/good.hex`, "utf8"), planRaw as I2cPlan);
    const report = C.Report.parse(verifyI2c(tr, planRaw as I2cPlan).report);
    expect(report.pass).toBe(true);
    const scope = i2cScope(plan, report)!;
    expect(scope.t.length).toBeGreaterThan(100);
    expect(scope.label).toMatch(/modelled from the WFG-100 datasheet/);
    const chips = readouts(report);
    expect(chips.signal.map((m) => m.name)).toEqual(expect.arrayContaining(["sequence_steps", "frequency_hz", "duty_pct"]));
  });

  it("a failing run names the class (wrong address)", async () => {
    const tr = await runI2c(readFileSync(`${D}/addr61.hex`, "utf8"), planRaw as I2cPlan);
    const report = C.Report.parse(verifyI2c(tr, planRaw as I2cPlan).report);
    expect(report.pass).toBe(false);
    expect(report.failure_class).toBe("ADDRESS_WRONG");
  });

  it("no scope trace without a plan of this kind", () => {
    expect(i2cScope(null, null)).toBeNull();
  });

  it("board view shows the host's and the chip's pins, the output on the chip", () => {
    const pin = (number: string, name: string, net: string) => ({ number, name, net: { value: net, status: "known" as const } });
    const nl = C.Netlist.parse({
      schema: "netlist/v1", run_id: "t",
      components: [
        { refdes: "A1", part: { value: "ARDUINO UNO", status: "known" }, value: { status: "unknown" }, package: { status: "unknown" }, pins: [pin("A4", "A4/SDA", "SDA")] },
        { refdes: "U2", part: { value: "WFG-100", status: "known" }, value: { status: "unknown" }, package: { status: "unknown" }, pins: [pin("2", "SDA", "SDA"), pin("6", "OUT0", "WAVE_OUT")] },
      ],
      nets: [{ name: "SDA", kind: "signal", members: [] }, { name: "WAVE_OUT", kind: "signal", members: [] }],
      target: { refdes: "A1", part: "ARDUINO UNO", reason: "host" },
      peripheral: { refdes: "U2", part: "WFG-100", reason: "matches" },
    });
    const v = boardView(nl, C.Plan.parse(planRaw));
    expect(v.target).toBe("A1 + U2");
    expect(v.pins.map((p) => `${p.refdes}.${p.number}`)).toEqual(["A1.A4", "U2.2", "U2.6"]);
    expect(v.pins.find((p) => p.refdes === "U2" && p.number === "6")?.role).toBe("output");
  });
});
