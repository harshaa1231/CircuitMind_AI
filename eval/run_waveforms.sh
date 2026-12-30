#!/usr/bin/env bash
# Step 5.5 on the public Live page: every request of eval/coverage.py through the model's spec reader, code generation,
# the build service and the in-browser verifier. Board A's PDF (its schematic read is already saved: 0 vision calls).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT/frontend/web"
export CM_OWNER_KEY="$(grep '^DEMO_KEY=' "$ROOT/.env" | cut -d= -f2- | tr -d '"')"
URL=https://circuitmind-web.vercel.app; DS="$ROOT/data/datasheets/ATmega328P.pdf"; A="$ROOT/data/boards/demo_a/board.pdf"
OUT="$ROOT/eval/results/waveforms_live.jsonl"; : > "$OUT"
i=0
"$ROOT/.venv/bin/python" -c "
import sys; sys.path.insert(0, '$ROOT/eval')
from coverage import CASES
for p, _ in CASES: print(p)" | while IFS= read -r req; do
  i=$((i + 1))
  node scripts/accept.mjs "$URL" "w$i" "$A" "$DS" "$req" --out "$ROOT/eval/results/step5_shots" >> "$OUT" 2>/dev/null || echo "{\"id\":\"w$i\",\"outcome\":\"driver error\"}" >> "$OUT"
done
echo "waveforms done: $(wc -l < "$OUT") requests"
