#!/usr/bin/env bash
# Spike build without arduino-cli: compiles ArduinoCore-avr from source with avr-gcc 7.3.0
# (the same compiler version the arduino:avr core ships) for an Uno (ATmega328P @ 16 MHz).
# In the real backend, replace this with:
#   arduino-cli compile --fqbn arduino:avr:uno --output-dir build <sketch_dir>
# Usage: ./build.sh <path-to-ArduinoCore-avr> sketch/dds.cpp build/dds
set -euo pipefail
CORE_ROOT="$1"; SRC="$2"; OUT="$3"
CORE="$CORE_ROOT/cores/arduino"; VAR="$CORE_ROOT/variants/standard"
FL="-mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10819 -DARDUINO_AVR_UNO -DARDUINO_ARCH_AVR -Os -ffunction-sections -fdata-sections -flto -I$CORE -I$VAR"
OBJ="$(dirname "$OUT")/obj"; mkdir -p "$OBJ"; rm -f "$OBJ"/*.o
for f in "$CORE"/*.c;   do avr-gcc $FL -std=gnu11 -c "$f" -o "$OBJ/$(basename "$f").o"; done
for f in "$CORE"/*.cpp; do avr-g++ $FL -std=gnu++11 -fno-exceptions -fno-threadsafe-statics -c "$f" -o "$OBJ/$(basename "$f").o"; done
avr-gcc $FL -x assembler-with-cpp -c "$CORE/wiring_pulse.S" -o "$OBJ/wiring_pulse.S.o"
avr-g++ $FL -std=gnu++11 -fno-exceptions -fno-threadsafe-statics -I"$(dirname "$SRC")" -c "$SRC" -o "$OBJ/sketch.o"
avr-gcc -mmcu=atmega328p -Os -flto -fuse-linker-plugin -Wl,--gc-sections -o "$OUT.elf" "$OBJ"/*.o -lm
avr-objcopy -O ihex -R .eeprom "$OUT.elf" "$OUT.hex"
avr-size "$OUT.elf"
