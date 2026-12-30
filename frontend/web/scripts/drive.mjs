// Drives the workbench end to end against whatever backend the build points at, and screenshots each step.
//   node scripts/drive.mjs [baseUrl] [outDir]
// Steps: board A p1 in Live (API + build service + simverify) → expand code → expand scope → board B (disputed
// pins → confirm both) → board B p2 → board C (blocked) → board A p6 (rejected) → Cached mode board A p1.
// Prints every console error and CSP violation; exits 1 if any appear.
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";

const base = process.argv[2] ?? "http://localhost:3000";
const out = process.argv[3] ?? "shots/drive";
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1600, height: 782 } });
const problems = [];
page.on("console", (m) => {
  if (m.type() === "error") problems.push(`console: ${m.text()}`);
});
page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
await page.addInitScript(() => {
  document.addEventListener("securitypolicyviolation", (e) => console.error(`CSP violation: ${e.violatedDirective} ${e.blockedURI}`));
});
const shot = (n) => page.screenshot({ path: `${out}/${n}.png` });
const status = () => page.locator("footer [aria-live=polite]").innerText();
async function waitEnd(timeout = 240000) {
  await page.waitForFunction(() => !document.querySelector("button[class*=stop]"), null, { timeout });
  await page.waitForTimeout(1500);
}
async function runPrompt(board, prompt) {
  await page.getByRole("button", { name: board, exact: true }).first().click();
  await page.waitForTimeout(400);
  await page.getByRole("button", { name: prompt, exact: true }).click();
  await page.getByRole("button", { name: /Generate and verify/ }).click();
  await waitEnd();
}

await page.goto(base);
await page.waitForTimeout(800);
await shot("00-empty");

await runPrompt("Board A", "1 kHz sine on WAVE_OUT");
console.log("A p1 live:", (await status()).replace(/\s+/g, " "));
await page.waitForTimeout(2500);
await shot("01-a-p1-live");

await page.getByRole("button", { name: "Expand code" }).click();
await page.waitForTimeout(400);
await shot("02-code-expanded");
await page.getByRole("button", { name: "Show scope" }).click();
await page.waitForTimeout(400);
await shot("03-scope-expanded");
await page.getByRole("button", { name: "Restore split view" }).click();

await page.getByRole("button", { name: "Board B", exact: true }).first().click();
await page.waitForTimeout(400);
await page.getByRole("button", { name: /Generate and verify/ }).click();
await waitEnd();
console.log("B unconfirmed:", (await status()).replace(/\s+/g, " "));
await shot("04-b-disputed");
await page.getByRole("button", { name: "PWM_OUT", exact: true }).click();
await page.getByRole("button", { name: "GND", exact: true }).click();
await waitEnd();
console.log("B confirmed:", (await status()).replace(/\s+/g, " "));
await page.waitForTimeout(2500);
await shot("05-b-confirmed-run");

await runPrompt("Board C", "1 kHz sine on WAVE_OUT");
console.log("C:", (await status()).replace(/\s+/g, " "));
await shot("06-c-blocked");

await page.getByRole("radio", { name: "Cached" }).click();
await runPrompt("Board A", "1 kHz sine on WAVE_OUT");
console.log("A p1 cached:", (await status()).replace(/\s+/g, " "));
await page.waitForTimeout(2500);
await shot("07-a-p1-cached");

for (const p of problems) console.log("PROBLEM", p);
await browser.close();
process.exit(problems.length ? 1 : 0);
