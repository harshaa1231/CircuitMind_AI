#!/usr/bin/env bash
# Local stack for the web UI (DEPLOY.md local section): API :8000, build service :8001.
#   API           gets .env (model keys, DEMO_KEY, BUILD_SIG_KEY)
#   build service gets ONLY BUILD_SIG_KEY + CM_TOOLCHAIN (SECURITY.md §4.1; it refuses to start otherwise)
# Values are read from .env and never printed. Logs: runs/logs/api.log, runs/logs/build.log.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p runs/logs
TC="${CM_TOOLCHAIN:-$HOME/Library/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7}"
# the build service reads core.a + include from services/build/toolchain (deploy stages a copy; locally a link)
[ -e services/build/toolchain ] || ln -s ../../toolchain services/build/toolchain
SIG="$(grep -E '^BUILD_SIG_KEY=' .env | head -1 | cut -d= -f2-)"
( set -a; . ./.env; set +a; cd services/api && exec "$ROOT/.venv/bin/python" -m uvicorn app:app --port 8000 ) > runs/logs/api.log 2>&1 &
echo "api pid $!"
( cd services/build && exec env -i PATH="/usr/bin:/bin" HOME="$HOME" BUILD_SIG_KEY="$SIG" CM_TOOLCHAIN="$TC" \
    "$ROOT/.venv/bin/python" -m uvicorn app:app --port 8001 ) > runs/logs/build.log 2>&1 &
echo "build pid $!"
