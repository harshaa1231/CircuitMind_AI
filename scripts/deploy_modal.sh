#!/usr/bin/env bash
# Deploy the backend to Modal (DEPLOY.md "Modal"): circuitmind-build first, then circuitmind-api.
#   scripts/deploy_modal.sh [WEB_ORIGIN]        e.g. scripts/deploy_modal.sh https://circuitmind-web.vercel.app
# Needs a Modal login once (`.venv/bin/modal setup`, opens a browser). Secret VALUES are copied from .env into the
# two Modal Secrets through a temporary 0600 file that is deleted on exit; nothing is printed or logged.
#   circuitmind-api   GEMINI_API_KEY DEMO_KEY BUILD_SIG_KEY WEB_ORIGIN (+ GROQ_API_KEY OPENROUTER_API_KEY if set)
#   circuitmind-build BUILD_SIG_KEY WEB_ORIGIN only (the build service refuses to start with anything else)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
MODAL="$ROOT/.venv/bin/modal"
ORIGIN="${1:-http://localhost:3000}"
"$MODAL" app list >/dev/null 2>&1 || { echo "Not logged in to Modal. Run: $MODAL setup   (then re-run this script)"; exit 1; }

TMP="$(mktemp -d)"; chmod 700 "$TMP"; trap 'rm -rf "$TMP"' EXIT
pick() {  # pick KEY... → KEY=value lines for the keys present in .env (values never echoed to the terminal)
  for k in "$@"; do grep -E "^${k}=." .env | head -1 || true; done
}
for k in GEMINI_API_KEY DEMO_KEY BUILD_SIG_KEY; do grep -qE "^${k}=." .env || { echo "missing $k in .env"; exit 1; }; done
{ pick GEMINI_API_KEY DEMO_KEY BUILD_SIG_KEY GROQ_API_KEY OPENROUTER_API_KEY; echo "WEB_ORIGIN=$ORIGIN"; } > "$TMP/api.env"
{ pick BUILD_SIG_KEY; echo "WEB_ORIGIN=$ORIGIN"; } > "$TMP/build.env"
chmod 600 "$TMP"/*.env
"$MODAL" secret create circuitmind-api --from-dotenv "$TMP/api.env" --force >/dev/null
"$MODAL" secret create circuitmind-build --from-dotenv "$TMP/build.env" --force >/dev/null
echo "secrets updated: circuitmind-api ($(grep -c . "$TMP/api.env") keys), circuitmind-build ($(grep -c . "$TMP/build.env") keys); WEB_ORIGIN=$ORIGIN"

mkdir -p runs/logs
"$MODAL" deploy infra/modal/build.py 2>&1 | tee runs/logs/modal_build_deploy.log | grep -E "modal.run|Created|App deployed|Error" || true
"$MODAL" deploy infra/modal/api.py   2>&1 | tee runs/logs/modal_api_deploy.log   | grep -E "modal.run|Created|App deployed|Error" || true
for u in $(grep -ohE "https://[a-z0-9.-]+\.modal\.run" runs/logs/modal_build_deploy.log runs/logs/modal_api_deploy.log | sort -u); do
  printf '%s/health → ' "$u"; curl -s --max-time 120 "$u/health" || echo "(no answer yet: first request builds the container)"; echo
done
