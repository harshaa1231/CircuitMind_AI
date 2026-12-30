#!/usr/bin/env bash
# Stage the files each Vercel project needs INSIDE its own folder before `vercel deploy` (DEPLOY.md §4).
# Vercel's docs don't promise files outside a project's Root Directory are bundled, so we copy them in.
#   scripts/stage_deploy.sh api     → services/api/_bundle/{config,data,firmware/templates}
#   scripts/stage_deploy.sh build   → services/build/toolchain/{avr-min.tar.xz,.sha256,core.a,include,CORE_TAG}
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "${1:-}" in
  api)
    B="$ROOT/services/api/_bundle"; rm -rf "$B"; mkdir -p "$B/data" "$B/firmware"
    cp -R "$ROOT/config" "$B/config"
    cp -R "$ROOT/data/demo_cache" "$ROOT/data/atdf" "$ROOT/data/datasheets" "$B/data/"
    cp -R "$ROOT/firmware/templates" "$B/firmware/templates"
    echo "staged $(du -sh "$B" | cut -f1) into services/api/_bundle (set CM_ROOT=_bundle in the project env)";;
  build)
    T="$ROOT/services/build/toolchain"; mkdir -p "$T"
    for f in avr-min.tar.xz avr-min.tar.xz.sha256 core.a CORE_TAG; do cp "$ROOT/toolchain/$f" "$T/"; done
    rm -rf "$T/include"; cp -R "$ROOT/toolchain/include" "$T/include"
    for f in policy.py safe_compile.py sign.py; do cmp -s "$ROOT/services/api/cm/security/$f" "$ROOT/services/build/cm/security/$f" \
      || { echo "services/build/cm/security/$f differs from the API copy" >&2; exit 1; }; done
    echo "staged toolchain ($(du -sh "$T" | cut -f1)) into services/build/toolchain";;
  *) echo "usage: $0 api|build" >&2; exit 2;;
esac
