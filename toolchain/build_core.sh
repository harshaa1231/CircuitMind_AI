#!/usr/bin/env bash
# Builds toolchain/core.a + toolchain/include/ from a pinned ArduinoCore-avr tag (DEPLOY.md §3.2).
# Production flags from BACKEND_SPEC.md §7 (no LTO, so the runtime link needs no linker plugin).
# Usage: toolchain/build_core.sh [tag]        (default tag pinned below)
# Needs: CM_TOOLCHAIN = root of the Arduino-distributed avr-gcc 7.3.0 (bin/avr-gcc inside).
set -euo pipefail
TAG="${1:-1.8.8}"                                  # pinned: same release as arduino-cli's arduino:avr@1.8.8
HERE="$(cd "$(dirname "$0")" && pwd)"
TC="${CM_TOOLCHAIN:-$HOME/Library/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7}"
BIN="$TC/bin"
"$BIN/avr-gcc" --version | head -1 | grep -q " 7.3.0" || { echo "need avr-gcc 7.3.0 at $TC" >&2; exit 1; }
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
curl -fsSL -o "$WORK/core.tgz" "https://github.com/arduino/ArduinoCore-avr/archive/refs/tags/$TAG.tar.gz"
tar -xzf "$WORK/core.tgz" -C "$WORK"
SRC="$WORK/ArduinoCore-avr-$TAG"; CORE="$SRC/cores/arduino"; VAR="$SRC/variants/standard"
FL=(-mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10819 -DARDUINO_AVR_UNO -DARDUINO_ARCH_AVR
    -Os -ffunction-sections -fdata-sections -I"$CORE" -I"$VAR")
mkdir -p "$WORK/obj"
for f in "$CORE"/*.c;   do "$BIN/avr-gcc" "${FL[@]}" -std=gnu11 -c "$f" -o "$WORK/obj/$(basename "$f").o"; done
for f in "$CORE"/*.cpp; do "$BIN/avr-g++" "${FL[@]}" -std=gnu++11 -fno-exceptions -fno-threadsafe-statics -c "$f" -o "$WORK/obj/$(basename "$f").o"; done
"$BIN/avr-gcc" "${FL[@]}" -x assembler-with-cpp -c "$CORE/wiring_pulse.S" -o "$WORK/obj/wiring_pulse.S.o"
rm -f "$HERE/core.a"
# sorted object order + deterministic mode -> reproducible archive
AR="$BIN/avr-gcc-ar"; [ -x "$AR" ] || AR="$BIN/avr-ar"
( cd "$WORK/obj" && "$AR" rcsD "$HERE/core.a" $(ls *.o | LC_ALL=C sort) )
rm -rf "$HERE/include"; mkdir -p "$HERE/include"
cp "$CORE"/*.h "$HERE/include/"; cp "$VAR/pins_arduino.h" "$HERE/include/"
echo "$TAG" > "$HERE/CORE_TAG"
{ command -v sha256sum >/dev/null && sha256sum "$HERE/core.a" || shasum -a 256 "$HERE/core.a"; } | cut -d' ' -f1 > "$HERE/core.a.sha256"
echo "core.a built from ArduinoCore-avr $TAG: $(wc -c < "$HERE/core.a") bytes, sha256 $(cat "$HERE/core.a.sha256")"
