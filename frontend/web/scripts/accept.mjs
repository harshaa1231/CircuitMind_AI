// Step 5 upload acceptance on the Live page (EVAL.md): upload a schematic + datasheet, type the request, run, and
// record what a person would see. Uses live model calls (the public budget) unless the run stops before any.
//   node scripts/accept.mjs <baseUrl> <case-id> <schematic> <datasheet> "<request>" [--answer "Use U1 on page 2"] [--out shots/accept]
// Prints one JSON line: outcome, the stop box's text, the page map, measurements, trace rows (cached / live and model),
// seconds; saves a screenshot. Exits 0 whatever the outcome: the outcome is the result.
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";

const [base, id, schematic, datasheet, request, ...rest] = process.argv.slice(2);
const opt = (k) => (rest.includes(k) ? rest[rest.indexOf(k) + 1] : null);
const answer = opt("--answer");
const out = opt("--out") ?? "shots/accept";
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
const DONE = /Verified in|Not verified|Refused|Waiting for your answer|Stopped|failed|Error|error/;
const footer = () => page.evaluate(() => document.querySelector("footer [aria-live=polite]")?.textContent ?? "");
const t0 = Date.now();
// the owner's budget (SECURITY.md §4.4): the key goes only into this tab's sessionStorage via the URL fragment
const owner = process.env.CM_OWNER_KEY;
await page.goto(base.replace(/\/$/, "") + "/" + (owner ? `#owner=${owner}` : ""));
const inputs = page.locator('input[type="file"]');
await inputs.nth(0).setInputFiles(schematic);
await page.waitForTimeout(500);
const early = (await page.getByRole("alert").allInnerTexts()).filter((a) => a.trim());
const record = async (outcome) => {
  const stop = await page.getByRole("status").allInnerTexts().catch(() => []);
  const map = await page.locator("details").filter({ hasText: "Page map" }).innerText().catch(() => "");
  const metrics = await page.getByRole("group", { name: "Signal measurements" }).innerText({ timeout: 1000 }).catch(() => "");
  await page.screenshot({ path: `${out}/${id}.png` });
  const row = { id, outcome, alerts: (await page.getByRole("alert").allInnerTexts()).filter((a) => a.trim()), stop: stop.map((s) => s.replace(/\s+/g, " ")).filter(Boolean),
    page_map: map.replace(/\n+/g, " | "), metrics: metrics.replace(/\s+/g, " "), seconds: Math.round((Date.now() - t0) / 1000), page_errors: errors };
  console.log(JSON.stringify(row));
  await browser.close();
  process.exit(0);
};
if (early.length) await record("refused in the browser before any upload");
if (datasheet && datasheet !== "-") await inputs.last().setInputFiles(datasheet);
await page.locator("textarea").fill(request);
await page.getByRole("checkbox").check();
await page.getByRole("button", { name: /Generate and verify/ }).click();
const wait = () => page.waitForFunction((src) => new RegExp(src).test(document.querySelector("footer [aria-live=polite]")?.textContent ?? ""), DONE.source, { timeout: 900_000 });
await wait().catch(() => {});
if (answer && (await page.getByRole("button", { name: answer }).count())) {
  await page.getByRole("button", { name: answer }).click();
  await page.waitForFunction(() => !/Waiting for your answer/.test(document.querySelector("footer [aria-live=polite]")?.textContent ?? ""), null, { timeout: 30_000 }).catch(() => {});
  await wait().catch(() => {});
}
await page.waitForTimeout(1500);
await record((await footer()).replace(/\s+/g, " ").replace(/ Trace$/, ""));
