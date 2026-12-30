// Measure reference sites in a real browser: computed type, colour, spacing, motion.
import { chromium } from "playwright";
import { writeFileSync } from "node:fs";
const sites = JSON.parse(process.argv[3] ?? "null") ?? {};
const out = process.argv[2];
const b = await chromium.launch();
const res = {};
for (const [k, url] of Object.entries(sites)) {
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  try {
    await p.goto(url, { waitUntil: "domcontentloaded", timeout: 30000 });
    await p.waitForTimeout(3500);
    await p.screenshot({ path: `${out}/${k}.png` });
    res[k] = await p.evaluate(() => {
      const tally = (m, key, w = 1) => m.set(key, (m.get(key) || 0) + w);
      const fam = new Map(), size = new Map(), color = new Map(), bg = new Map(), pad = new Map(), gap = new Map(), dur = new Map(), ease = new Map(), radius = new Map(), lh = new Map(), ls = new Map(), weight = new Map();
      const els = Array.from(document.querySelectorAll("body *")).slice(0, 4000);
      for (const el of els) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        const cs = getComputedStyle(el);
        const hasText = Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim().length > 1);
        if (hasText) {
          tally(fam, cs.fontFamily.split(",")[0].replace(/["']/g, "").trim());
          tally(size, cs.fontSize);
          tally(color, cs.color);
          tally(lh, `${cs.fontSize}/${cs.lineHeight}`);
          tally(ls, cs.letterSpacing);
          tally(weight, cs.fontWeight);
        }
        if (cs.backgroundColor !== "rgba(0, 0, 0, 0)") tally(bg, cs.backgroundColor, Math.min(50, (r.width * r.height) / 20000));
        for (const v of [cs.paddingTop, cs.paddingLeft]) if (v !== "0px") tally(pad, v);
        if (cs.gap && cs.gap !== "normal" && cs.gap !== "0px") tally(gap, cs.gap);
        if (cs.transitionDuration !== "0s") { tally(dur, cs.transitionDuration); tally(ease, cs.transitionTimingFunction); }
        if (cs.borderRadius !== "0px") tally(radius, cs.borderRadius);
      }
      const top = (m, n = 10) => Array.from(m.entries()).sort((a, b) => b[1] - a[1]).slice(0, n).map(([k, v]) => `${k} ×${Math.round(v)}`);
      return { title: document.title, fonts: top(fam, 6), sizes: top(size, 12), weights: top(weight, 6), lineHeights: top(lh, 8), letterSpacing: top(ls, 6), text: top(color, 8), bg: top(bg, 8), padding: top(pad, 12), gap: top(gap, 8), durations: top(dur, 8), easings: top(ease, 6), radius: top(radius, 8) };
    });
    console.log("ok", k);
  } catch (e) {
    res[k] = { error: String(e).slice(0, 200) };
    console.log("fail", k, String(e).slice(0, 100));
  }
  await p.close();
}
await b.close();
writeFileSync(`${out}/measurements.json`, JSON.stringify(res, null, 2));
