// Every ready-made request on every demo board, through the /demo page: fresh simulations of the committed cache.
//   node scripts/sweep.mjs [baseUrl] [board id]      (a board id runs only that board)
// No API and no model calls: the demo page replays the cached artifacts and simulates every HEX again in this
// browser. Prints one row per request (outcome, the verifier's metrics, seconds from Generate to the outcome) and a
// timing summary for the timing notes. Exits 1 on any page error.
import { chromium } from "@playwright/test";
import { readFileSync } from "node:fs";

const base = (process.argv[2] ?? "http://localhost:3000").replace(/\/$/, "");
const index = JSON.parse(readFileSync("public/demo/index.json", "utf8"));
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.goto(`${base}/demo`);
const footer = () => document.querySelector("footer [aria-live=polite]")?.textContent ?? "";
// an outcome is on screen: verified / not verified / refused / waiting for an answer / stopped
const DONE = /Verified in|Not verified|Refused|Waiting for your answer|Stopped|failed/;
const settle = () => page.waitForFunction((src) => new RegExp(src).test(document.querySelector("footer [aria-live=polite]")?.textContent ?? ""), DONE.source, { timeout: 180000 });
const rows = [];
const only = process.argv[3];
for (const b of index) {
  if (only && b.board !== only) continue;
  for (const p of b.prompts) {
    const change = page.getByRole("button", { name: "Change board" });
    if (await change.isVisible()) await change.click();
    await page.getByRole("button", { name: new RegExp(`^${esc(b.name)}\\b`) }).click();
    await change.waitFor();
    await page.getByRole("button", { name: new RegExp(`^${esc(p.prompt)}`) }).first().click();
    const t0 = Date.now();
    await page.keyboard.press("Control+Enter");
    await page.waitForFunction((src) => !new RegExp(src).test(document.querySelector("footer [aria-live=polite]")?.textContent ?? ""), DONE.source, { timeout: 10000 }).catch(() => {});
    await settle();
    // board B: confirm the disputed pins the way a person reading the schematic would (the recorded choices)
    const stop = page.getByRole("status").filter({ hasText: "Confirm the uncertain pins" });
    if (await stop.count()) {
      for (const net of ["PWM_OUT", "GND"]) if (await stop.getByRole("button", { name: net, exact: true }).count()) await stop.getByRole("button", { name: net, exact: true }).click();
      await page.waitForFunction(() => !/Waiting for your answer/.test(document.querySelector("footer [aria-live=polite]")?.textContent ?? ""), null, { timeout: 30000 });
      await settle();
    }
    const s = ((Date.now() - t0) / 1000).toFixed(1);
    await page.waitForTimeout(600);
    const summary = (await page.evaluate(footer)).replace(/\s+/g, " ").replace(/ Trace$/, "");
    const metrics = (await page.getByRole("group", { name: "Signal measurements" }).innerText({ timeout: 2000 }).catch(() => "")).replace(/passes|\n/g, " ").replace(/\s+/g, " ");
    rows.push({ board: b.board, id: p.id, prompt: p.prompt, summary, metrics, s: Number(s) });
    console.log(`${b.board.padEnd(16)} ${p.id.padEnd(4)} ${s.padStart(5)} s  ${summary}${metrics ? `\n${"".padEnd(29)}${metrics}` : ""}`);
  }
}
const ts = rows.map((r) => r.s).sort((a, b) => a - b);
console.log(`\n${rows.length} requests; Generate → outcome: median ${ts[Math.floor(ts.length / 2)]} s, slowest ${ts[ts.length - 1]} s`);
for (const e of errors) console.log("PAGEERROR", e);
await browser.close();
process.exit(errors.length ? 1 : 0);
