"""Sandboxed compile (layer 2 of the compile guardrail). Assumes layer 1 may someday be wrong.

What it limits:
  * what the compiler can SEE:   empty per-request temp dir as cwd; -nostdinc + explicit -isystem dirs;
                                 a clean environment (no API keys, no tokens) passed to every subprocess.
  * what it can CONSUME:         RLIMIT_AS (memory), RLIMIT_CPU, RLIMIT_FSIZE, RLIMIT_NOFILE, wall timeout,
                                 whole process group killed on timeout; stdin = /dev/null.
  * what it can RETURN:          only diagnostics that point at sketch.cpp, no caret/source echo, truncated;
                                 the HEX only if flash/RAM sizes fit an ATmega328P.
It must run in the BUILD service, which holds no secrets (SECURITY.md §4.1).
"""
import os, re, resource, signal, subprocess, sys, tempfile, hashlib, shutil
from pathlib import Path
from cm.security.policy import check

FLASH_MAX = 32256     # Uno: 32 KB flash minus the 512-byte optiboot bootloader
RAM_MAX = 2048
DIAG_RE = re.compile(r"^sketch\.cpp:(\d+):(\d+): (error|warning): (.*)$")
# a kept message must not carry the server's paths (toolchain, temp dir, home): only the sketch's own lines go back
PATH_RE = re.compile(r"(?<![\w.])(?:[A-Za-z]:)?(?:/[^\s'\"`:;,()]+)+")


def scrub(msg: str) -> str:
    return PATH_RE.sub("<path>", msg)[:300]


def _limits():
    os.setsid()                                             # own process group -> killable as a unit
    try:
        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))      # 1 GiB address space
    except ValueError:
        # macOS refuses to lower RLIMIT_AS (measured 24 Nov 2026). Dev machines only: memory is then bounded by the
        # CPU limit + wall timeout + source policy (DEPLOY.md §3.4). On Linux (the build service) this stays fatal.
        if sys.platform != "darwin":
            raise
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))                   # 20 s CPU
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 << 20, 16 << 20))     # 16 MiB per output file
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))


def _run(args, cwd, env, timeout):
    p = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, preexec_fn=_limits, text=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL); p.communicate()
        return 124, "", "timeout"
    return p.returncode, out, err


def compile_sketch(src: bytes, tc: dict, timeout=25):
    """tc = {bin: dir with avr-g++/avr-gcc/avr-objcopy/avr-size, isystem: [dirs], core_inc: [dirs], core_a: path}"""
    violations = check(src)
    if violations:
        return {"ok": False, "stage": "policy", "violations": violations}
    d = tempfile.mkdtemp(prefix="cm-build-")
    env = {"PATH": tc["bin"], "LANG": "C", "TMPDIR": d}     # nothing else: no keys, no tokens
    try:
        Path(d, "sketch.cpp").write_bytes(src)
        # toolchain dirs as -isystem; Arduino core dirs as -I (on AVR, -isystem headers get implicit
        # extern "C", which breaks Arduino's C++ headers: measured "conflicting declaration of atexit").
        inc = (["-nostdinc"] + sum((["-isystem", p] for p in tc["isystem"]), [])
               + sum((["-I", p] for p in tc["core_inc"]), []))
        cflags = ["-mmcu=atmega328p", "-DF_CPU=16000000L", "-DARDUINO=10819", "-DARDUINO_AVR_UNO",
                  "-DARDUINO_ARCH_AVR", "-Os", "-ffunction-sections", "-fdata-sections", "-std=gnu++11",
                  "-fno-exceptions", "-fno-threadsafe-statics", "-fno-diagnostics-show-caret",
                  "-fdiagnostics-color=never", "-ftemplate-depth=64", "-fconstexpr-depth=64"]
        rc, _, err = _run([f'{tc["bin"]}/avr-g++', *cflags, *inc, "-c", "sketch.cpp", "-o", "sketch.o"], d, env, timeout)
        if rc != 0:
            diags = []
            for line in err.splitlines():
                m = DIAG_RE.match(line)
                if m:
                    diags.append({"line": int(m.group(1)), "severity": m.group(3), "message": scrub(m.group(4))})
            if not diags:
                diags = [{"line": None, "severity": "error",
                          "message": "compilation failed (timeout or resource limit)" if rc in (124, -9, 137) else "compilation failed"}]
            return {"ok": False, "stage": "compile", "diagnostics": diags[:20]}
        # -fno-use-linker-plugin: this GCC asks for liblto_plugin.so at every link by default; nothing here uses LTO
        # and the minimal Linux toolchain (toolchain/make_min.sh) leaves the plugin out, so without this flag every
        # link on the deployed build service failed ("-fuse-linker-plugin, but liblto_plugin.so not found")
        rc, _, _ = _run([f'{tc["bin"]}/avr-gcc', "-mmcu=atmega328p", "-Os", "-fno-use-linker-plugin", "-Wl,--gc-sections",
                         "-o", "fw.elf", "sketch.o", tc["core_a"], "-lm"], d, env, timeout)
        if rc != 0:
            return {"ok": False, "stage": "link", "diagnostics": [{"line": None, "severity": "error", "message": "link failed"}]}
        rc, out, _ = _run([f'{tc["bin"]}/avr-size', "-A", "fw.elf"], d, env, 10)
        sec = {m.group(1): int(m.group(2)) for m in re.finditer(r"^(\.\w+)\s+(\d+)", out, re.M)}
        flash = sec.get(".text", 0) + sec.get(".data", 0)
        ram = sec.get(".data", 0) + sec.get(".bss", 0)
        if flash > FLASH_MAX or ram > RAM_MAX:
            return {"ok": False, "stage": "size", "diagnostics": [{"line": None, "severity": "error",
                    "message": f"firmware too large: flash {flash}/{FLASH_MAX}, RAM {ram}/{RAM_MAX}"}]}
        rc, _, _ = _run([f'{tc["bin"]}/avr-objcopy', "-O", "ihex", "-R", ".eeprom", "fw.elf", "fw.hex"], d, env, 10)
        hexd = Path(d, "fw.hex").read_text()
        return {"ok": True, "flash_bytes": flash, "ram_bytes": ram, "hex": hexd,
                "hex_sha256": hashlib.sha256(hexd.encode()).hexdigest()}
    finally:
        shutil.rmtree(d, ignore_errors=True)
