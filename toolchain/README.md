# toolchain/

| File | What | Made by |
|---|---|---|
| `build_core.sh` | Builds `core.a` + `include/` from ArduinoCore-avr at a pinned tag with avr-gcc 7.3.0 and the production flags (BACKEND_SPEC.md §7, no LTO) | you / CI, once |
| `core.a`, `core.a.sha256`, `CORE_TAG` | The prebuilt Arduino core the runtime links against | `build_core.sh` |
| `include/` | `cores/arduino/*.h` + `variants/standard/pins_arduino.h` (passed with `-I`, never `-isystem`) | `build_core.sh` |
| `make_min.sh` | Minimal Linux x86_64 toolchain archive `avr-min.tar.xz` (DEPLOY.md §3.1) | CI (S11) |

## Pinned sources
- ArduinoCore-avr tag **1.8.8** (`https://github.com/arduino/ArduinoCore-avr/archive/refs/tags/1.8.8.tar.gz`), the same release arduino-cli installs as `arduino:avr@1.8.8`.
- avr-gcc **7.3.0-atmel3.6.1-arduino7**, from Arduino's `package_index.json` (read 24 Nov 2026):
  - linux x86_64: `https://downloads.arduino.cc/tools/avr-gcc-7.3.0-atmel3.6.1-arduino7-x86_64-pc-linux-gnu.tar.bz2`, `SHA-256:bd8c37f6952a2130ac9ee32c53f6a660feb79bee8353c8e289eb60fdcefed91e`, 37,630,618 bytes
  - macOS: `x86_64-apple-darwin14` only (no arm64 build exists), so on Apple Silicon it needs Rosetta 2.

Local toolchain root: `CM_TOOLCHAIN` (default `~/Library/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7`).

## Built artifacts (24 Nov 2026)
| File | sha256 | Notes |
|---|---|---|
| `core.a` | `bf4f532dbc10dc84b78018f1c8a18fcce35d7727c0ca8076564198fec476e8cb` | 91,760 B; ArduinoCore-avr 1.8.8, avr-gcc 7.3.0 (macOS build under Rosetta) |
| `avr-min.tar.xz` | `4a83eac0f65bc0b150544ae5d09e6bf2d334c4ff3cf7569097c08ce2ded2c018` | 13 MB packed / 86 MB unpacked (incl. `avr/lib/ldscripts` and all of `avr/bin`); Linux x86_64 binaries from the checksum-verified Arduino tarball (top folder `avr/`); packed by `make_min.sh` (sorted entries, fixed mtime/owner) |
The build service checks `avr-min.tar.xz` against `avr-min.tar.xz.sha256` before extracting. First executed on Linux on Modal (25 Nov 2026): it exposed three gaps, all fixed: `collect2` needs `nm` (all of `avr/bin` now ships), ld's default scripts (`avr/lib/ldscripts`) were missing, and this GCC requests liblto_plugin.so at every link (safe_compile now links with `-fno-use-linker-plugin`).
