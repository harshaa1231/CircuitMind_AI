"""`make security-remote` (DEPLOY.md §3.4, §6 item 7b): the attack corpus + signature tests against DEPLOYED URLs.

    BUILD_URL=https://circuitmind-build.vercel.app API_URL=https://circuitmind-api.vercel.app \
    BUILD_SIG_KEY=… python scripts/security_remote.py          (reads .env if present; never prints a key)

Every attack is signed with your key, so it gets past layer 2 (provenance) and must be stopped at the engine's
own source policy (stage "policy"). Unsigned / wrong key / expired / modified → 401. Model endpoints without the
demo key → 401.
"""
import base64
import glob
import json
import os
import sys
import ssl
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/api"))
from cm.security import sign  # noqa: E402

try:                      # python.org macOS builds ship without CA certificates; certifi's bundle verifies TLS properly
    import certifi
    TLS = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    TLS = ssl.create_default_context()

if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))
BUILD, API = os.environ["BUILD_URL"].rstrip("/"), os.environ.get("API_URL", "").rstrip("/")
KEY = base64.b64decode(os.environ["BUILD_SIG_KEY"])


def post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60, context=TLS) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


fails = 0
print("== every attack, correctly signed, must stop at the build service's policy")
for f in sorted(glob.glob(str(ROOT / "services/api/tests/security/attacks/*.cpp"))):
    src = Path(f).read_text()
    st, r = post(f"{BUILD}/build", {"sketch": src, "signature": sign.sign(src, {}, key=KEY)})
    ok = st == 200 and r.get("stage") == "policy" and not r.get("ok")
    fails += not ok
    print(f"  {'PASS' if ok else 'FAIL'} {Path(f).name:28s} {st} {r.get('stage')}")
print("== signature")
legit = (ROOT / "firmware/golden/sine_d9.cpp").read_text()
cases = {"unsigned": None, "wrong key": sign.sign(legit, {}, key=b"w" * 32),
         "expired": sign.sign(legit, {}, key=KEY, now=datetime.now(timezone.utc) - timedelta(minutes=20))}
for name, sig in cases.items():
    st, _ = post(f"{BUILD}/build", {"sketch": legit, "signature": sig})
    fails += st != 401
    print(f"  {'PASS' if st == 401 else 'FAIL'} {name:10s} → {st}")
st, _ = post(f"{BUILD}/build", {"sketch": legit + "\n", "signature": sign.sign(legit, {}, key=KEY)})
fails += st != 401
print(f"  {'PASS' if st == 401 else 'FAIL'} modified   → {st}")
st, r = post(f"{BUILD}/build", {"sketch": legit, "signature": sign.sign(legit, {}, key=KEY)})
ok = st == 200 and r.get("ok")
fails += not ok
print(f"  {'PASS' if ok else 'FAIL'} signed golden compiles remotely: flash {r.get('flash_bytes')} B, hex sha256 {str(r.get('hex_sha256'))[:16]}…")
if API:
    st, _ = post(f"{API}/plan", {"prompt": "x"})
    fails += st not in (401, 422)
    st, _ = post(f"{API}/parse/datasheet/extract", {})
    print(f"  API model endpoint without key → {st}")
    # 25 Nov 2026 surfaces (page router, locked datasheets, run log); none of these reaches a model
    print("== API input checks (no model call)")

    def form(url, fields, files):
        bnd = "----cmprobe" + os.urandom(8).hex()
        body = b""
        for k, v in fields.items():
            body += f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, (fn, data) in files:
            body += (f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\n'
                     f"Content-Type: application/pdf\r\n\r\n").encode() + data + b"\r\n"
        body += f"--{bnd}--\r\n".encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
        try:
            with urllib.request.urlopen(req, timeout=60, context=TLS) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    tri = [{"page": 1, "kind": "schematic", "sheet": None, "ics": [{"refdes": "U1", "part": "ATmega328P-PU", "ic_class": "mcu"}], "labels": ["+5V"]},
           {"page": 2, "kind": "schematic", "sheet": None, "ics": [{"refdes": "U5", "part": "ATmega328P-AU", "ic_class": "mcu"}], "labels": ["+5V"]}]
    facts = (ROOT / "data/demo_cache/demo_a/device_facts.json").read_text()
    probes = [
        ("select: two MCUs → one question", post(f"{API}/parse/select", {"triage": tri, "mpn": "ATmega328P"}),
         lambda st, r: st == 200 and r.get("state") == "question" and len(r.get("candidates", [])) == 2),
        ("select: injected target → 422", post(f"{API}/parse/select", {"triage": tri, "target": "1:U1;rm -rf /"}), lambda st, r: st == 422),
        ("select: extra field → 422", post(f"{API}/parse/select", {"triage": tri, "x": 1}), lambda st, r: st == 422),
        ("triage: pages ≠ files → 400", form(f"{API}/parse/triage", {"pages": "[1,2]", "datasheet_facts": facts, "consent_third_party_model": "true"},
                                              [("files", ("p.pdf", b"%PDF-1.7 x"))]), lambda st, r: st == 400 and r["error"]["code"] == "BAD_PAGES"),
        ("triage: not a PDF → 400", form(f"{API}/parse/triage", {"pages": "[1]", "datasheet_facts": facts, "consent_third_party_model": "true"},
                                          [("files", ("p.pdf", b"MZ\x90 not a pdf"))]), lambda st, r: st == 400 and r["error"]["code"] == "BAD_FILE_TYPE"),
        ("extract: whole file, wrong sha → 400", form(f"{API}/parse/datasheet/extract", {"orig_pages": "[1]", "sha256": "d" * 64, "consent_third_party_model": "true"},
                                                      [("whole", ("d.pdf", (ROOT / "data/boards/demo_a/board.pdf").read_bytes()))]),
         lambda st, r: st == 400 and r["error"]["code"] == "SHA_MISMATCH"),
        ("runlog: free text → 422", post(f"{API}/runlog", {"run": "ui_abcd", "mode": "live", "board": "upload", "verdict": "PASS", "elapsed_ms": 1, "note": "x"}),
         lambda st, r: st == 422),
    ]
    for name, (st, r), ok in probes:
        good = ok(st, r)
        fails += not good
        print(f"  {'PASS' if good else 'FAIL'} {name:40s} {st} {(r.get('error') or {}).get('code', '')}")
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
