/**
 * Unified diff (`diff -u` format) between two real sketches: the failed attempt and its repair.
 * LCS over lines; hunks with 3 lines of context. Used for the repair view and repaired-line marks
 * (repairedLines() in state.ts parses the hunk headers this writes).
 */
export function unifiedDiff(a: string, b: string, name = "sketch.ino", context = 3): string {
  const A = a.split("\n");
  const B = b.split("\n");
  const n = A.length;
  const m = B.length;
  // LCS table (sketches are ≤ 64 KB, a few hundred lines)
  const L: Uint16Array[] = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  type Op = { k: " " | "-" | "+"; text: string; ai: number; bi: number };
  const ops: Op[] = [];
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && A[i] === B[j]) ops.push({ k: " ", text: A[i], ai: i++, bi: j++ });
    else if (j < m && (i >= n || L[i][j + 1] >= L[i + 1][j])) ops.push({ k: "+", text: B[j], ai: i, bi: j++ });
    else ops.push({ k: "-", text: A[i], ai: i++, bi: j });
  }
  const changed = ops.map((o, idx) => (o.k !== " " ? idx : -1)).filter((x) => x >= 0);
  if (!changed.length) return "";
  const out = [`--- a/${name}`, `+++ b/${name}`];
  let s = 0;
  while (s < changed.length) {
    let e = s;
    while (e + 1 < changed.length && changed[e + 1] - changed[e] <= 2 * context) e++;
    const from = Math.max(0, changed[s] - context);
    const to = Math.min(ops.length - 1, changed[e] + context);
    const hunk = ops.slice(from, to + 1);
    const aStart = hunk[0].ai + 1;
    const bStart = hunk[0].bi + 1;
    const aLen = hunk.filter((o) => o.k !== "+").length;
    const bLen = hunk.filter((o) => o.k !== "-").length;
    out.push(`@@ -${aStart},${aLen} +${bStart},${bLen} @@`);
    for (const o of hunk) out.push(o.k + o.text);
    s = e + 1;
  }
  return out.join("\n") + "\n";
}
