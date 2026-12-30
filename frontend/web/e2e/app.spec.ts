// End-to-end. The Demo boards tab runs the committed demo cache (real VLM parses, real model code, real builds)
// with every HEX simulated and verified again in the browser: no backend needed (?offline=1 forces it). The Live
// tab's full path runs against the real API + build service in scripts/drive.mjs and scripts/sweep.mjs.
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { readFileSync } from "node:fs";

const SINE = "1 kHz sine on WAVE_OUT";
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

async function open(page: Page) {
  await page.goto("/demo"); // the separate demo boards page: saved runs, no server needed
  await expect(page.getByRole("link", { name: "Demo boards" })).toHaveAttribute("aria-current", "page");
}

/** Pick a demo board from the cards (via "Change board" when another one is loaded). */
async function board(page: Page, name: string) {
  const change = page.getByRole("button", { name: "Change board" });
  if (await change.isVisible()) await change.click();
  await page.getByRole("button", { name: new RegExp(`^${esc(name)}\\b`) }).click();
  await expect(change).toBeVisible();
}

async function run(page: Page, prompt: string) {
  await page.getByRole("button", { name: new RegExp(`^${esc(prompt)}`) }).click();
  await page.keyboard.press("Control+Enter");
}

const verified = (page: Page) => expect(page.getByRole("status").filter({ hasText: "Verified" })).toBeVisible({ timeout: 60_000 });

test("two separate pages: / is only the brief (schematic, datasheet, requirement); /demo has the demo boards", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Live: your schematic" })).toHaveAttribute("aria-current", "page");
  for (const t of ["1. Schematic", "2. Datasheet of the IC", "3. Requirement"]) await expect(page.getByText(t, { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Board C\b/ })).toHaveCount(0); // no demo cards in Live
  await expect(page.getByText(/demo key/i)).toHaveCount(0);
  await expect(page.getByText("Add a schematic, its IC's datasheet and a requirement.")).toBeVisible();
  await page.getByRole("link", { name: "Demo boards" }).click();
  await expect(page).toHaveURL(/\/demo$/);
  const c = page.getByRole("button", { name: /^Board C\b/ });
  await expect(c).toContainText("Safety test");
  await expect(c).toContainText("refuses instead of guessing");
  await expect(page.locator("textarea")).toHaveCount(0); // ready-made requests only
});

test("owner budget: #owner=… is kept only in this tab and removed from the address bar; #owner=off forgets it", async ({ page }) => {
  await page.goto("/?offline=1#owner=test-owner-key-123");
  await expect.poll(() => page.evaluate(() => location.hash)).toBe("");
  expect(page.url()).not.toContain("test-owner-key-123");
  expect(await page.evaluate(() => sessionStorage.getItem("cm.owner"))).toBe("test-owner-key-123");
  expect(await page.evaluate(() => localStorage.getItem("cm.owner"))).toBeNull();
  await page.goto("/?offline=1#owner=off");
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem("cm.owner"))).toBeNull();
});

test("Live: a malformed PDF (CVE-2024-4367-style font matrix payload) is contained: no script runs, no page error", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("dialog", (d) => { problems.push(`dialog: ${d.message()}`); void d.dismiss(); });
  await page.goto("/?offline=1");
  // a PDF header, a broken xref and a Type1 font whose FontMatrix carries JavaScript (the pdf.js CVE pattern)
  const evil = Buffer.from(
    "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n" +
      "3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 10 10]/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>endobj\n" +
      "4 0 obj<</Type/Font/Subtype/Type1/BaseFont/X/FontMatrix[1 0 0 1 0 (1\\); alert\\('pwned')]>>endobj\n" +
      "5 0 obj<</Length 20>>stream\nBT /F1 1 Tf (x) Tj ET\nendstream endobj\nxref garbage\n%%EOF",
  );
  await page.locator('input[type="file"]').first().setInputFiles({ name: "evil.pdf", mimeType: "application/pdf", buffer: evil });
  await page.locator('input[type="file"]').last().setInputFiles({ name: "evil-ds.pdf", mimeType: "application/pdf", buffer: evil });
  await page.waitForTimeout(2500);
  expect(problems).toEqual([]);
  await expect(page.getByText("1. Schematic", { exact: true })).toBeVisible(); // the page still works
});

test("Live: a non-image, non-PDF file is refused; a PNG schematic is previewed; the datasheet is optional", async ({ page }) => {
  await page.goto("/?offline=1");
  await expect(page.getByText("The server can't be reached right now, so Live can't run.")).toBeVisible();
  await page.locator('input[type="file"]').first().setInputFiles({ name: "x.pdf", mimeType: "application/pdf", buffer: Buffer.from("not a pdf") });
  await expect(page.getByRole("alert").filter({ hasText: "isn't a PDF, PNG or JPG" })).toBeVisible();
  const png = Buffer.from("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a4f30000000049454e44ae426082", "hex");
  await page.locator('input[type="file"]').first().setInputFiles({ name: "board.png", mimeType: "image/png", buffer: png });
  await expect(page.getByRole("img", { name: "Schematic board.png" })).toBeVisible();
  await page.getByLabel("3. Requirement").fill(SINE);
  await expect(page.getByText("Add the datasheet to start.")).toHaveCount(0); // optional: built-in ATmega328P facts are used
  await expect(page.getByRole("button", { name: /Generate and verify/ })).toBeDisabled();
});

test("going from the demo page to the live page starts clean", async ({ page }) => {
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await verified(page);
  await page.getByRole("link", { name: "Live: your schematic" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("status").filter({ hasText: "Verified" })).toHaveCount(0);
  await expect(page.getByText("1. Schematic", { exact: true })).toBeVisible();
});

test("board A: cached artifacts, a fresh simulation, citations from device_facts", async ({ page }) => {
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await verified(page);
  await expect(page.getByText("Cached demo, simulated live")).toBeVisible();
  await expect(page.getByRole("group", { name: "Signal measurements" })).toContainText(/1000\.\d\dHz/);
  await expect(page.getByRole("group", { name: "Carrier and timing" })).toContainText("62.50kHz");
  await expect(page.getByText("Trig'd ↑")).toBeVisible({ timeout: 15_000 });
  await page.locator(".cm-cite", { hasText: "TCCR1B" }).first().hover();
  const tip = page.getByRole("tooltip");
  await expect(tip).toContainText(/datasheet p\.\d+/);
  await expect(tip).toContainText("quote verified on the page");
});

test("the live scope can be stopped and run again", async ({ page }) => {
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await verified(page);
  await page.getByRole("button", { name: "Stop the live simulation" }).click();
  await expect(page.getByText("Stopped", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Run the live simulation again" }).click();
  await expect(page.getByText("Trig'd ↑")).toBeVisible({ timeout: 15_000 });
});

test("right column: code and scope split 50/50, each expands, nothing sits above the code", async ({ page }) => {
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await verified(page);
  const out = page.locator('section[aria-label="Output"]');
  const [code, scope] = [out.locator("> *").nth(0), out.locator("> *").nth(1)];
  await expect(out.locator("> *")).toHaveCount(2);
  const h = async () => [(await code.boundingBox())!.height, (await scope.boundingBox())!.height];
  const [c0, s0] = await h();
  expect(Math.abs(c0 - s0)).toBeLessThanOrEqual(2);
  await page.getByRole("button", { name: "Expand code" }).click();
  await page.waitForTimeout(400);
  const [c1, s1] = await h();
  expect(s1).toBeLessThan(60);
  expect(c1).toBeGreaterThan(c0 + s0 - 60);
  await page.getByRole("button", { name: "Restore split view" }).click();
  await page.waitForTimeout(400);
  const [c3, s3] = await h();
  expect(Math.abs(c3 - s3)).toBeLessThanOrEqual(2);
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight - innerHeight)).toBeLessThanOrEqual(0);
});

test("board B: two uncertain pins are asked about, confirmed, then it verifies; the swap diff sits in the sidebar", async ({ page }) => {
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await verified(page);
  await board(page, "Board B");
  await page.keyboard.press("Control+Enter");
  const stop = page.getByRole("status").filter({ hasText: "Confirm the uncertain pins" });
  await expect(stop).toBeVisible({ timeout: 30_000 });
  await expect(stop.locator("li")).toHaveCount(2);
  await stop.getByRole("button", { name: "PWM_OUT" }).click();
  await stop.getByRole("button", { name: "GND" }).click();
  await verified(page);
  const diff = page.locator('section[aria-label="Input"]').getByRole("region", { name: "Board swap" });
  await expect(diff).toContainText("OC1A");
  await expect(diff).toContainText("OC2B");
});

test("safety tests read as passes: C (wrong chip), D (no PWM pin), E (no MCU), and a too-fast request", async ({ page }) => {
  await open(page);
  for (const [b, prompt, why] of [
    ["Board C", SINE, "IDENTITY_MISMATCH"],
    ["Board D", SINE, "no timer output-compare pin drives it"],
    ["Board E", "1 kHz sine on OUT", "NO_PROGRAMMABLE_IC"],
    ["Board A", "10 kHz sine on WAVE_OUT", "analog range"],
  ]) {
    await board(page, b);
    await run(page, prompt);
    const ok = page.getByRole("status").filter({ hasText: "Refused, as designed" });
    await expect(ok).toBeVisible({ timeout: 30_000 });
    await expect(ok).toContainText(why);
  }
});

test("UNO: the ready-made D9 sine carries its filter choice and never lists the 69 off-path pins", async ({ page }) => {
  await open(page);
  await board(page, "Arduino UNO R3");
  await run(page, "1 kHz sine on D9");
  await verified(page);
  await expect(page.getByText("Assumed external filter (1 kΩ + 100 nF), not on the schematic.")).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "Confirm the uncertain pins" })).toHaveCount(0);
});

test("an artifact that drifts from the contract stops the run with the field path", async ({ page }) => {
  const b = JSON.parse(readFileSync("public/demo/demo_a.json", "utf8"));
  b.netlist.nets[0].kind = "banana";
  await page.route("**/demo/demo_a.json", (r) => r.fulfill({ json: b }));
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await expect(page.getByRole("alert").filter({ hasText: "doesn't match the contract at nets.0.kind" })).toBeVisible({ timeout: 15_000 });
});

test("no page errors on load or during a run (hydration included)", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  await open(page);
  await board(page, "Board A");
  await run(page, SINE);
  await verified(page);
  expect(errors).toEqual([]);
});

for (const theme of ["light", "dark"] as const) {
  test(`no serious axe violations, ${theme} theme, verified state`, async ({ page }) => {
    await page.addInitScript((t) => localStorage.setItem("cm-theme", t), theme);
    await open(page);
    await board(page, "Board A");
    await run(page, SINE);
    await verified(page);
    const r = await new AxeBuilder({ page: page as never }).analyze();
    const serious = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
  });
}

test("own Gemini key: optional, checked for shape, kept only in this tab and removable", async ({ page }) => {
  await page.goto("/?offline=1");
  await page.getByText("Use your own API key: Gemini or Claude (optional)").click();
  const box = page.getByLabel("Your API key");
  await box.fill("not a key!");
  await expect(page.getByText("doesn't look like an API key")).toBeVisible();
  await expect(page.getByRole("button", { name: "Use this key" })).toBeDisabled();
  await box.fill("AIza" + "Q".repeat(35));
  await page.getByRole("button", { name: "Use this key" }).click();
  await expect(page.getByText("Using your own Gemini API key")).toBeVisible();
  await page.getByRole("button", { name: /Remove my key/ }).click();
  await box.fill("sk-ant-api03-" + "x".repeat(60));
  await page.getByRole("button", { name: "Use this key" }).click();
  await expect(page.getByText("Using your own Claude API key")).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("cm.gkey"))).toMatch(/^sk-ant-/);
  expect(await page.evaluate(() => localStorage.getItem("cm.gkey"))).toBeNull();
  await page.getByRole("button", { name: /Remove my key/ }).click();
  expect(await page.evaluate(() => sessionStorage.getItem("cm.gkey"))).toBeNull();
});

test("a saved run replays on the Demo page with no model: the HEX is simulated and verified again", async ({ page }) => {
  const { readFileSync } = await import("node:fs");
  const b = JSON.parse(readFileSync("public/demo/demo_a.json", "utf8"));
  const idx = JSON.parse(readFileSync("public/demo/index.json", "utf8")).find((x: { board: string }) => x.board === "demo_a");
  const pdf = readFileSync(`public${idx.pdf}`);
  const p = b.prompts.p1;
  const saved = {
    format: "circuitmind-saved-run/v1", saved_at: "2026-11-25T12:00:00.000Z",
    schematic: { name: "my_board.pdf", sha256: idx.schematic_sha256, b64: pdf.toString("base64") }, datasheet_sha256: null,
    prompt: p.prompt.prompt, verdict: "PASS", netlist: b.netlist, device_facts: b.device_facts, pagemap: null,
    spec: p.spec, plan: p.plan, codegen: p.codegen, build: p.build,
  };
  await page.goto("/demo");
  await page.locator('input[type="file"][accept*="json"]').setInputFiles({ name: "run.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(saved)) });
  await page.getByRole("button", { name: /^Saved run: my_board\.pdf/ }).click();
  await page.getByRole("button", { name: "1 kHz sine on WAVE_OUT", exact: true }).click();
  await page.getByRole("button", { name: /Generate and verify/ }).click();
  await expect(page.getByRole("status").filter({ hasText: "Verified" })).toBeVisible({ timeout: 60_000 });
});

test("requirement box: grey inline suggestion after the cursor, Tab accepts it", async ({ page }) => {
  await page.goto("/?offline=1");
  const box = page.getByLabel("3. Requirement");
  await box.click();
  await box.pressSequentially("2");
  await expect(page.locator("[class*=ghostSuffix]")).toHaveText(" Hz");
  await box.press("Tab");
  await expect(box).toHaveValue("2 Hz");
  await box.fill("");
  await box.pressSequentially("2 kHz si");
  await expect(page.locator("[class*=ghostSuffix]")).toHaveText("ne");
  await box.press("Tab");
  await expect(box).toHaveValue("2 kHz sine");
});
