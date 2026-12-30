#!/usr/bin/env bash
# Step 5 upload acceptance on the public Live page (EVAL.md). One JSON line per case → eval/results/step5_live.jsonl.
# Uses the owner's budget (DEMO_KEY from .env, never printed) so the public daily cap stays for visitors.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT/frontend/web"
export CM_OWNER_KEY="$(grep '^DEMO_KEY=' "$ROOT/.env" | cut -d= -f2- | tr -d '"')"
URL=https://circuitmind-web.vercel.app; DS="$ROOT/data/datasheets/ATmega328P.pdf"; D="$ROOT/eval/docs"; B="$ROOT/data/boards"
OUT="$ROOT/eval/results/step5_live.jsonl"; : > "$OUT"
run() { node scripts/accept.mjs "$URL" "$@" --out "$ROOT/eval/results/step5_shots" >> "$OUT" 2>/dev/null || echo "{\"id\":\"$1\",\"outcome\":\"driver error\"}" >> "$OUT"; }
run a   "$B/demo_nano/board.pdf"     "$DS" "1 kHz sine on AUDIO_OUT"
run b1  "$D/public_akx00037.pdf"     "$DS" "1 kHz square wave, 50% duty, on D9"
run b3  "$B/demo_a3/board.pdf"       "$DS" "1 kHz sine on WAVE_OUT"
run b5  "$D/buried60.pdf"            "$DS" "1 kHz sine on WAVE_OUT"
run b6  "$D/two_mcu.pdf"             "$DS" "1 kHz sine on WAVE_OUT" --answer "Use U1 on page 2"
run c1  "$D/a_raster.pdf"            "$DS" "1 kHz sine on WAVE_OUT"
run c2  "$D/a_noisy_rot.png"         "$DS" "1 kHz sine on WAVE_OUT"
run c3  "$D/a.png"                   "$DS" "1 kHz sine on WAVE_OUT"
run d1  "$B/demo_stm32/board.pdf"    "$DS" "1 kHz sine on WAVE_OUT"
run d2  "$B/demo_esp32/board.pdf"    "$DS" "1 kHz sine on WAVE_OUT"
run e   "$D/not_schematic.pdf"       "$DS" "1 kHz sine on WAVE_OUT"
run g   "$B/demo_a/board.pdf"        "$D/datasheet_revA.pdf" "1 kHz sine on WAVE_OUT"
run m20 "$D/manual20.pdf"            "$DS" "1 kHz sine on AUDIO_OUT"
echo "step5 done: $(wc -l < "$OUT") cases"
