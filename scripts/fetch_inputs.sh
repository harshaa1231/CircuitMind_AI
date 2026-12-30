#!/usr/bin/env bash
# Downloads the third-party input that is not redistributed here (Microchip's ATmega328P datasheet) and checks its
# sha256 against data/SOURCES.md. Needed by some tests and by the evaluation scripts.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="https://ww1.microchip.com/downloads/aemDocuments/documents/MCU08/ProductDocuments/DataSheets/ATmega48A-PA-88A-PA-168A-PA-328-P-DS-DS40002061B.pdf"
SHA="b9b9d83cda56a95d999ea8d54fe5a540748ae9020e5e7ae19b913d384ba9320e"
OUT="$ROOT/data/datasheets/ATmega328P.pdf"
mkdir -p "$(dirname "$OUT")"
curl -fL --retry 3 -o "$OUT" "$URL"
GOT="$(shasum -a 256 "$OUT" | cut -d' ' -f1)"
if [ "$GOT" != "$SHA" ]; then
  echo "sha256 mismatch: got $GOT, expected $SHA (Microchip may have published a new revision)" >&2
  exit 1
fi
echo "ok: $OUT"
