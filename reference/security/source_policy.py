"""Source policy for firmware sent to the compiler (layer 1 of the compile guardrail).

The question this answers is not "is this valid C++?" but "what could this text make the toolchain do?".
gcc/as can read ANY file the process can read (#include, #import, .incbin) and echo it back through
diagnostics or embed it in the HEX. So we allow-list the language surface the firmware actually needs and
reject everything else before the compiler ever runs. Layer 2 (safe_compile.py) sandboxes the compiler
in case this layer is ever wrong.

check(src) -> list of violations (empty list = allowed). Pure function, no I/O.
"""
import re

MAX_BYTES = 64 * 1024
MAX_LINES = 3000

# The only headers firmware needs (angle form only; quote form searches the sketch directory).
ALLOWED_INCLUDES = {"Arduino.h", "avr/io.h", "avr/interrupt.h", "avr/pgmspace.h", "stdint.h"}
# Directives that cannot read files or change how the compiler/assembler behaves.
ALLOWED_DIRECTIVES = {"include", "define", "undef", "if", "ifdef", "ifndef", "elif", "else", "endif"}
# Identifiers that reach the assembler, pragmas or the filesystem.
BANNED_IDENTIFIERS = {"asm", "__asm", "__asm__", "_Pragma", "__has_include", "__has_include_next",
                      "__builtin_frame_address", "__builtin_return_address"}
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
INCLUDE_RE = re.compile(r"^\s*#\s*include\s*<([A-Za-z0-9_./]+)>\s*$")
DIRECTIVE_RE = re.compile(r"^\s*#\s*([A-Za-z_]*)")


def _split(src):
    """One pass over the text. Returns (code_with_literals, code_without_literals, violations).
    Comments become spaces in both; string/char literal *contents* are removed from the second."""
    keep, bare, v = [], [], []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            keep.append(" "); bare.append(" "); i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                v.append("unterminated block comment"); break
            # keep line structure so directive checks stay line-based
            nl = src.count("\n", i, j + 2)
            keep.append(" " + "\n" * nl); bare.append(" " + "\n" * nl); i = j + 2
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    j += 1
                if j < n and src[j] == "\n":
                    break
                j += 1
            if j >= n or src[j] != c:
                v.append("unterminated literal"); break
            keep.append(src[i:j + 1]); bare.append(c + c); i = j + 1
        else:
            keep.append(c); bare.append(c); i += 1
    return "".join(keep), "".join(bare), v


def check(src_bytes: bytes):
    v = []
    if len(src_bytes) > MAX_BYTES:
        return [f"source larger than {MAX_BYTES} bytes"]
    try:
        src = src_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return ["source is not UTF-8"]
    # ASCII printable + \t \n \r only: blocks bidi/homoglyph (Trojan Source) and UCN tricks.
    bad = [ch for ch in set(src) if not (ch in "\t\n\r" or 32 <= ord(ch) < 127)]
    if bad:
        v.append("non-ASCII or control characters are not allowed")
    if src.count("\n") > MAX_LINES:
        v.append(f"more than {MAX_LINES} lines")
    # Translation-phase tricks that hide a directive from line-based checks:
    if re.search(r"\\\r?\n", src):
        v.append("line continuation (backslash-newline) is not allowed")
    if "%:" in src:
        v.append("digraph '%:' (spelling of '#') is not allowed")
    if "??" in src:
        v.append("trigraph sequence '??' is not allowed")
    if re.search(r'\b(?:u8|u|U|L)?R"', src):
        v.append("raw string literals are not allowed")

    keep, bare, sv = _split(src)
    v += sv
    for no, line in enumerate(keep.split("\n"), 1):
        m = DIRECTIVE_RE.match(line)
        if not m:
            continue
        name = m.group(1)
        if name == "":
            if line.strip() == "#":
                continue  # null directive
            v.append(f"line {no}: malformed directive"); continue
        if name not in ALLOWED_DIRECTIVES:
            v.append(f"line {no}: directive #{name} is not allowed"); continue
        if name == "include":
            inc = INCLUDE_RE.match(line)
            if not inc or inc.group(1) not in ALLOWED_INCLUDES:
                v.append(f"line {no}: only #include <{'|'.join(sorted(ALLOWED_INCLUDES))}> is allowed")
    if "##" in bare:
        v.append("token pasting '##' is not allowed (can build banned identifiers)")
    if "\\" in bare:
        v.append("backslash outside string/char literals is not allowed (UCN identifiers)")
    for tok in set(IDENT.findall(bare)):
        if tok in BANNED_IDENTIFIERS:
            v.append(f"identifier '{tok}' is not allowed")
    return sorted(set(v))
