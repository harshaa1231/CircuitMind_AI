#!/usr/bin/env bash
# S2 (DEMO_BOARDS.md "Export"): generate each demo board, prove it (ERC 0 errors + netlist == table), export the PDF.
# Flags checked with --help on KiCad 10.0.8 (24 Nov 2026). real_uno_r3 is never exported: it's the downloaded PDF.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
KC="${KICAD_CLI:-$HOME/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli}"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
boards=("$@"); [ ${#boards[@]} -gt 0 ] || boards=(demo_a demo_b demo_c_mismatch demo_d_no_oc demo_e_no_mcu)
for b in "${boards[@]}"; do
  d="$ROOT/data/boards/$b"
  "$PY" "$ROOT/scripts/gen_board.py" "$b" >/dev/null
  "$KC" sch erc --severity-all --output "$d/erc.rpt" "$d/board.kicad_sch" >/dev/null 2>&1
  errs=$(grep -oE "Errors [0-9]+" "$d/erc.rpt" | grep -oE "[0-9]+")
  other=$(grep "^\[" "$d/erc.rpt" | grep -cvE "lib_symbol_issues|footprint_link_issues" || true)
  [ "$errs" = "0" ] || { echo "$b: ERC errors $errs" >&2; exit 1; }
  "$KC" sch export netlist --format kicadxml --output "$d/gt.xml" "$d/board.kicad_sch" >/dev/null 2>&1
  "$KC" sch export pdf --output "$d/board.pdf" "$d/board.kicad_sch" >/dev/null 2>&1
  printf "%-16s ERC errors 0, circuit warnings %s | " "$b" "$other"
  "$PY" "$ROOT/scripts/check_board.py" "$b" | tail -1
done
