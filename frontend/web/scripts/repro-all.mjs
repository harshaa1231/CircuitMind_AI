// Every cached prompt, each from a FRESH page, in Live and Cached mode; flags any error, alert or console error.
//   node scripts/repro-all.mjs [baseUrl ...]   (add a non-localhost URL to check the non-secure-context path)
import { chromium } from "@playwright/test";
import { readFileSync } from "node:fs";
const index = JSON.parse(readFileSync("public/demo/index.json", "utf8"));
const b = await chromium.launch();
async function one(base, mode, board, prompt) {
  const page = await b.newPage({ viewport: { width: 1600, height: 782 } });
  const errs = [];
  page.on("pageerror", (e) => errs.push("pageerror " + e.message));
  page.on("console", (m) => m.type() === "error" && errs.push("console " + m.text().slice(0, 160)));
  await page.goto(base);
  await page.getByRole("radio", { name: mode === "live" ? "Live" : "Cached" }).click();
  await page.getByRole("button", { name: board.name, exact: true }).first().click();
  await page.getByText(new RegExp(`${board.name} \\(demo`)).waitFor({ timeout: 10000 });
  await page.getByRole("button", { name: prompt, exact: true }).click();
  await page.getByRole("button", { name: /Generate and verify/ }).click();
  await page.waitForTimeout(400);
  await page.waitForFunction(() => !/^\s*[\d.]+ s\s*Trace/.test(document.querySelector("footer [aria-live=polite]")?.textContent ?? ""), null, { timeout: 60000 }).catch(() => errs.push("TIMEOUT"));
  await page.waitForTimeout(1500);
  const s = (await page.locator("footer [aria-live=polite]").innerText()).replace(/\s+/g, " ");
  const alerts = await page.getByRole("alert").allInnerTexts();
  await page.close();
  return { s, errs, alerts: alerts.filter((a) => a.trim()) };
}
const bases = process.argv.slice(2).length ? process.argv.slice(2) : ["http://localhost:3000"];
for (const base of bases) for (const mode of ["live", "cached"]) for (const bd of index) for (const p of bd.prompts) {
  const r = await one(base, mode, bd, p.prompt);
  const bad = /error|Stopped at|Can't|contract|Lost/i.test(r.s) || r.errs.length || r.alerts.length;
  console.log(`${bad ? "XX" : "ok"} ${base.replace(/^https?:\/\//, "").padEnd(16)} ${mode.padEnd(6)} ${bd.board.padEnd(15)} ${p.id.padEnd(4)} ${r.s.slice(0, 120)}${r.errs.length ? " | " + r.errs.join(" ; ") : ""}${r.alerts.length ? " | ALERT " + r.alerts.join(" ; ").slice(0, 200) : ""}`);
}
await b.close();
