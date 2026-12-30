// MIMIC mode D capture: runs the skill's own detect/measure/motion payloads plus a
// surface-texture probe on each reference and writes the baseline JSON.
//   node scripts/mimic-capture.mjs <outDir> <name>=<url> ...
import { chromium } from "playwright";
import { readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
const lib = `${homedir()}/.claude/skills/mimic/scripts/lib`;
const payload = (f) => readFileSync(`${lib}/${f}`, "utf8");
const [out, ...pairs] = process.argv.slice(2);
const texture = `(() => {
  const tally = (m, k, w = 1) => { if (k) m.set(k, (m.get(k) || 0) + w); };
  const sh = new Map(), bd = new Map(), bgi = new Map(), bf = new Map(), smooth = new Map(), feat = new Map(), op = new Map(), rad = new Map();
  for (const el of Array.from(document.querySelectorAll("body *")).slice(0, 5000)) {
    const r = el.getBoundingClientRect(); if (!r.width || !r.height) continue;
    const cs = getComputedStyle(el);
    if (cs.boxShadow !== "none") tally(sh, cs.boxShadow);
    if (cs.borderTopWidth !== "0px" && cs.borderTopStyle !== "none") tally(bd, cs.borderTopWidth + " " + cs.borderTopColor);
    if (cs.backgroundImage !== "none" && !cs.backgroundImage.startsWith("url(")) tally(bgi, cs.backgroundImage.slice(0, 160));
    if (cs.backgroundImage.startsWith("url(") && /noise|grain|texture/i.test(cs.backgroundImage)) tally(bgi, "TEXTURE " + cs.backgroundImage.slice(0, 120));
    if (cs.backdropFilter && cs.backdropFilter !== "none") tally(bf, cs.backdropFilter);
    tally(smooth, cs.webkitFontSmoothing + "/" + cs.textRendering);
    if (cs.fontFeatureSettings !== "normal") tally(feat, cs.fontFeatureSettings);
    if (cs.borderRadius !== "0px") tally(rad, cs.borderRadius);
  }
  const top = (m, n = 10) => Array.from(m.entries()).sort((a, b) => b[1] - a[1]).slice(0, n);
  return { shadows: top(sh, 14), borders: top(bd, 12), bgImages: top(bgi, 12), backdrop: top(bf, 6), smoothing: top(smooth, 4), fontFeatures: top(feat, 6), radii: top(rad, 10) };
})()`;
const b = await chromium.launch();
const all = {};
for (const pair of pairs) {
  const i = pair.indexOf("=");
  const [name, url] = [pair.slice(0, i), pair.slice(i + 1)];
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  await p.goto(url, { waitUntil: "domcontentloaded", timeout: 40000 });
  await p.evaluate(() => document.fonts.ready);
  await p.waitForTimeout(4000);
  const res = { url };
  for (const f of ["detect.js", "measure.js", "motion-probe.js"]) {
    try { res[f] = await p.evaluate(payload(f)); } catch (e) { res[f] = { error: String(e).slice(0, 200) }; }
  }
  res.texture = await p.evaluate(texture);
  await p.screenshot({ path: `${out}/${name}-1440.png` });
  await p.evaluate(() => window.scrollTo(0, 1100));
  await p.waitForTimeout(1500);
  await p.screenshot({ path: `${out}/${name}-1440-scrolled.png` });
  all[name] = res;
  console.log("captured", name);
  await p.close();
}
await b.close();
writeFileSync(`${out}/reference.baseline.json`, JSON.stringify(all, null, 2));
