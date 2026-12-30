#!/usr/bin/env bash
# Minimal avr-gcc 7.3.0 toolchain archive for the build service (DEPLOY.md §3.1). The ARCHIVE contains the Linux
# x86_64 compiler; the script itself runs on Linux or macOS (it only downloads, verifies, copies and packs).
# Source: Arduino's package_index.json → tools → avr-gcc → 7.3.0-atmel3.6.1-arduino7 → x86_64-linux-gnu
# (URL + checksum recorded in toolchain/README.md, read 24 Nov 2026). The checksum is verified before use.
set -euo pipefail
URL="https://downloads.arduino.cc/tools/avr-gcc-7.3.0-atmel3.6.1-arduino7-x86_64-pc-linux-gnu.tar.bz2"
SHA="bd8c37f6952a2130ac9ee32c53f6a660feb79bee8353c8e289eb60fdcefed91e"
HERE="$(cd "$(dirname "$0")" && pwd)"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
curl -fsSL -o "$W/gcc.tar.bz2" "$URL"
GOT=$(python3 -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$W/gcc.tar.bz2")
[ "$GOT" = "$SHA" ] || { echo "checksum mismatch: $GOT" >&2; exit 1; }
tar -xjf "$W/gcc.tar.bz2" -C "$W"
S="$(dirname "$(tar -tjf "$W/gcc.tar.bz2" | grep -m1 "/bin/avr-gcc$")")/.."; S="$W/${S#./}"; D="$W/min"; G=lib/gcc/avr/7.3.0   # top folder differs by host (Linux: avr/)
mkdir -p "$D/bin" "$D/libexec/gcc/avr/7.3.0" "$D/avr/bin" "$D/$G" "$D/avr/lib"
cp "$S"/bin/{avr-gcc,avr-g++,avr-objcopy,avr-size,avr-nm} "$D/bin/"
cp "$S"/libexec/gcc/avr/7.3.0/{cc1,cc1plus,collect2} "$D/libexec/gcc/avr/7.3.0/"
cp "$S"/avr/bin/* "$D/avr/bin/"       # all binutils: collect2 also runs nm (a first cut with only as + ld failed to link)
cp -R "$S/$G"/{avr5,include,include-fixed,libgcc.a,device-specs} "$D/$G/"
cp -R "$S/avr/lib/avr5" "$D/avr/lib/"
cp -R "$S/avr/lib/ldscripts" "$D/avr/lib/"     # ld's default scripts (avr5.xn …): without them every link fails
cp -R "$S/avr/include" "$D/avr/"
# liblto_plugin is not shipped (no LTO): safe_compile links with -fno-use-linker-plugin. Keep the directory structure:
# gcc finds its parts relative to itself
# reproducible archive on Linux or macOS: sorted entries, fixed mtime/owner (Python tarfile, not GNU-only tar flags)
python3 - "$D" "$HERE/avr-min.tar.xz" <<'PY'
import os, sys, tarfile
src, out = sys.argv[1], sys.argv[2]
def norm(ti):
    ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = 1577836800, 0, 0, "", ""
    return ti
with tarfile.open(out, "w:xz") as t:
    for root, dirs, files in os.walk(src):
        dirs.sort()
        for name in sorted(dirs + files):
            full = os.path.join(root, name)
            t.add(full, arcname=os.path.relpath(full, src), recursive=False, filter=norm)
PY
python3 -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$HERE/avr-min.tar.xz" > "$HERE/avr-min.tar.xz.sha256"
echo "avr-min.tar.xz: $(du -h "$HERE/avr-min.tar.xz" | cut -f1) packed, $(du -sh "$D" | cut -f1) unpacked, sha256 $(cat "$HERE/avr-min.tar.xz.sha256")"
