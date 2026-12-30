# DEPLOY.md — web on Vercel, backend on Modal

> **Current plan (owner's decision, 24 Nov 2026): frontend on Vercel, API + build service on Modal.** It replaces
> the all-Vercel topology below (kept for history and as fallback). Why: a live schematic parse takes 2–4 minutes
> and a retry should resume from answers already paid for; Vercel Hobby caps a function at 300 s and has no storage
> that survives a request. **This changes the original "$0, no card" rule (the project's cost rule):** Modal requires a
> payment method on file. The owner accepted that; keep it at $0 with a spend limit (step 2).

## 0. Deploy now: Vercel (web) + Modal (API + build)

```
Browser ──► Vercel: frontend/web (Next.js; no secrets; NEXT_PUBLIC_CIRCUITMIND_API / _BUILD = the two Modal URLs)
   │            └─ Web Worker: simverify (simulation + verification run here)
   ├──────► Modal app circuitmind-api   (infra/modal/api.py; Secret circuitmind-api: GEMINI_API_KEY, DEMO_KEY,
   │            BUILD_SIG_KEY, WEB_ORIGIN; Volume circuitmind-results: saved model answers, 7-day expiry)
   └──────► Modal app circuitmind-build (infra/modal/build.py; Secret circuitmind-build: BUILD_SIG_KEY, WEB_ORIGIN only)
```

**Modal costs** [modal.com/pricing and /docs/guide/billing, read 24 Nov 2026]: Starter plan $0/month with **$30/month
of free compute credits**; "you must have a payment method on file in order to use Modal"; usage beyond the credits
is billed. CPU $0.0000131 / core / s, memory $0.00000222 / GiB / s, Volumes 1 TiB/month free. The API container
(0.25 core, 1 GiB) costs ≈ $0.02 per busy hour: one 4-minute live parse plus 2 idle minutes ≈ $0.002; the cached
demo is a few seconds. `max_containers=1` for both apps bounds the spend (owner's cap: under $20/month); containers scale to zero when idle.

1. `.venv/bin/pip install -r requirements-dev.txt` (adds the `modal` CLI), then **`.venv/bin/modal setup`** (you: browser login).
2. **You:** Modal dashboard → Settings → Usage / Budgets: Workspace **budget = $20** (the project's monthly cap) and
   **spend limit = $0** (out-of-pocket). Per Modal's
   budgets guide, at the spend limit "Modal stops workloads that would incur additional out-of-pocket charges";
   work covered by the free credits continues.
3. `scripts/deploy_modal.sh` → creates both Secrets from `.env` (values never printed), deploys build then API,
   prints the two `*.modal.run` URLs and their `/health`.
4. Vercel, from the repo root: `vercel link --yes --project circuitmind-web`; dashboard → Settings → Build: **Root
   Directory = `frontend/web`** (it builds `../../packages/simverify` too); Environment Variables (Production):
   `NEXT_PUBLIC_CIRCUITMIND_API=<api modal URL>`, `NEXT_PUBLIC_CIRCUITMIND_BUILD=<build modal URL>`; then
   `vercel deploy --prod`.
5. Lock CORS to the web origin: `scripts/deploy_modal.sh https://<your-web>.vercel.app` (re-creates the Secrets
   with that WEB_ORIGIN and redeploys).
6. Check: the web URL in a private window → Cached → Board A → verified; Live → Board B → confirm 2 pins → verified;
   `curl -sI <web>` shows the CSP; `curl -s <api>/health` lists no secrets.

---

# (History) DEPLOY.md — $0 deployment, no credit card

Constraints: **Vercel frontend, free versions only, spend nothing.**

Everything below is a free tier that needs no card: Vercel Hobby, the Gemini API free tier, GitHub, and the visitor's browser. Vercel Hobby is for personal, non-commercial use, which a prototype is.

## 1. Topology
```
Browser ──► circuitmind-web.vercel.app     (project 1: Next.js, static + Worker; no secrets)
   │            └─ Web Worker: avr8js + simverify (simulation + verification run here)
   ├──────► circuitmind-api.vercel.app     (project 2: FastAPI; GEMINI_API_KEY, DEMO_KEY, BUILD_SIG_KEY)
   │             ├─ parse / plan / generate / repair (+ sign)  → Gemini API (free tier)
   │             ├─ demo artifacts                             → committed JSON in data/demo_cache
   │             └─ /mcp                                       → stateless MCP 2026-07-28, read-only
   └──────► circuitmind-build.vercel.app   (project 3: ONLY BUILD_SIG_KEY; SECURITY.md §4.1)
                 └─ /build: signature → source policy → sandboxed avr-gcc + core.a → filtered output
```

## 2. Vercel limits that shape the design [source: Vercel docs, checked 24 Nov 2026]

| Limit | Value | Consequence |
|---|---|---|
| Request **and** response body | 4.5 MB | Datasheets (several MB) never travel whole. The browser finds the relevant pages and sends only a ≤ 12-page subset (**upload mode**, BACKEND_SPEC.md §2.6); a known file (sha256 match) uses **library mode** with cached facts. Schematic uploads are capped at 4 MB. Responses stay small (HEX is a few KB; downsampled series) |
| Python function bundle | 500 MB uncompressed | Toolchain (~84 MB unpacked, shipped compressed) + deps fit. **No scipy, no torch** |
| Max duration (Hobby) | 300 s | Each endpoint is one short step. The browser orchestrates the loop |
| Memory (Hobby) | 2 GB | Plenty |
| Filesystem | Read-only bundle; writable `/tmp` | Extract the toolchain to `/tmp/avr` at cold start |

## 3. The compile toolchain inside the function

**3.1 Build the minimal toolchain archive** (once, locally: `toolchain/make_min.sh`)
1. Get the **Arduino-distributed** avr-gcc 7.3.0 for Linux x86_64. That's the package arduino-cli installs for `arduino:avr`. Find the exact URL in Arduino's `package_index.json` under `tools → avr-gcc → 7.3.0-atmel3.6.1-arduino7`; **[verify the URL and checksum there]**. Use it instead of Ubuntu's apt build, which links against the system's libmpc/libmpfr/libgmp and a newer glibc.
2. Keep only the files needed for `atmega328p` (avr5):
   - `bin/avr-gcc`, `bin/avr-g++`, `bin/avr-objcopy`, `bin/avr-size`
   - `libexec/gcc/avr/7.3.0/{cc1,cc1plus,collect2}`
   - `avr/bin/{as,ld}`
   - `lib/gcc/avr/7.3.0/{avr5/,include/,include-fixed/,libgcc.a,device-specs/}`
   - `avr/lib/avr5/` (crt and device libraries)
   - `avr/include/`
   - Keep the **directory structure**: gcc finds its parts relative to its own location.
3. `tar -cJf toolchain/avr-min.tar.xz -C <root> .` Commit it, with its sha256 in `toolchain/README.md`.
4. Prove it works on clean Linux x86_64: a GitHub Actions `ubuntu-latest` job (free) extracts it, compiles and simulates the `sine_d9` golden **with no system avr-gcc on PATH**. The metrics must equal the golden table.
   - On an Apple Silicon Mac, do this in CI, not locally. The archive is a Linux binary, and Docker would need x86 emulation.
   - `make_min.sh` and `build_core.sh` also run in that job, which uploads the archive and `core.a` as artifacts.

**3.2 `core.a`** (once: `toolchain/build_core.sh <ArduinoCore-avr tag>`)
- Compile every `cores/arduino/*.c`, `*.cpp` and `wiring_pulse.S` with the production flags (BACKEND_SPEC.md §7, no LTO).
- `avr-gcc-ar rcs toolchain/core.a`.
- Copy `cores/arduino/*.h` and `variants/standard/pins_arduino.h` to `toolchain/include/`.
- Commit them. It's ~92 KB **[measured]**.

**3.3 Cold start in the function**
```python
# services/build/toolchain.py (build service only)
ROOT = Path("/tmp/avr")
def ensure_toolchain():
    if (ROOT / ".ok").exists(): return
    arc = BUNDLE / "toolchain/avr-min.tar.xz"
    if hashlib.sha256(arc.read_bytes()).hexdigest() != TOOLCHAIN_SHA256:          # pinned in code + toolchain/README.md
        raise RuntimeError("toolchain archive hash mismatch")
    with tarfile.open(arc) as t: t.extractall(ROOT, filter="data")                 # no traversal, no device files
    for p in ROOT.rglob("*"):
        if p.is_file() and (p.parent.name in ("bin",) or p.name in ("cc1","cc1plus","collect2","as","ld")): p.chmod(0o755)
    (ROOT / ".ok").touch()
```
- Measure the cold-start time (expect a few seconds of extraction) and the warm compile time (sub-second locally **[measured]**).
- `/health` warms the toolchain.

**3.4 Build-service smoke test (S11, first step)**
1. Deploy `circuitmind-build` with `/health` and `/build` (signature + policy + sandbox, SECURITY.md §4.1).
2. Sign the sine_d9 golden locally with your `BUILD_SIG_KEY` (`python -m cm.security.sign`), then `curl -X POST …/build -d '{"sketch": …, "signature": …}'`. It must return `ok:true` and a HEX whose sha256 equals the local build.
3. Run the attack suite **against the deployed URL** (`make security-remote`): every attack → `stage: policy`; unsigned → 401. Check that the sandbox's `setrlimit` calls work on Vercel (if `RLIMIT_AS` can't be set, record it and rely on the wall timeout + the policy).
3. If it fails (the binary won't execute, missing libraries, size), **switch to fallback 1 immediately** and record why in the deployment notes.

## 4. Projects and config

**circuitmind-build** (Vercel project, root `services/build`)
- Env: `BUILD_SIG_KEY`, `CM_TOOLCHAIN=/tmp/avr`, `WEB_ORIGIN`. **Nothing else.** The service refuses to start if `GEMINI_API_KEY` or `DEMO_KEY` is present.
- Ships `toolchain/avr-min.tar.xz` (sha256 checked), `toolchain/core.a`, `toolchain/include/**`.

**circuitmind-api** (Vercel project, root `services/api`)
- FastAPI app exported as `app` in the entry file Vercel's FastAPI preset expects. **[verify the current convention in Vercel's Python/FastAPI docs; it has changed over time]**
- Make sure `toolchain/avr-min.tar.xz`, `toolchain/core.a`, `toolchain/include/**`, `data/datasheets/**`, `data/atdf/**`, `data/demo_cache/**`, `config/**` and `firmware/templates/**` ship with the function. Use the project's include-files setting; **[verify the key name for Python functions]**. Copying them under `services/api/` at build time also works.
- Env vars:
  - `GEMINI_API_KEY`
  - `DEMO_KEY` (the passcode you share with reviewers)
  - `BUILD_SIG_KEY` (32 random bytes, base64; the same value as the build project)
  - `WEB_ORIGIN=https://circuitmind-web.vercel.app`
- **Google side:** restrict the API key to the Generative Language API, and keep the project **without a billing account**, so the free tier can never charge (SECURITY.md §4.7) **[verify the key-restriction UI]**.

**circuitmind-web** (Vercel project, root `frontend/web`)
- Next.js. Env: `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_BUILD_URL`. **No secrets.**
- Security headers and the nonce-based CSP from SECURITY.md §4.4 (Next.js middleware + `headers()` config).
- The Worker bundles `packages/simverify` (workspace dependency).

**Protecting the free quota on a public URL**
- Demo boards need no key (cached).
- Live parse and new prompts need `X-Demo-Key`.
- Responses to the 10 demo prompts are pre-cached (`make demo-cache`).
- A visitor without a key gets: "Live model calls need the demo key; cached demo boards work for everyone."

## 5. Fallbacks (all $0, no card)

| # | When | How |
|---|---|---|
| 1 | Vercel can't run the compiler | **Render free web service** from `infra/Dockerfile` (Python 3.11 slim + the same toolchain archive + app). Free instances sleep after 15 minutes idle and take about a minute to wake, so open `/health` 2 minutes before a session. **[verify that Render's free tier still needs no card when you sign up]**. Compile is sub-second with core.a, so the 0.1 CPU is acceptable |
| 2 | Any hosted backend is down during a live demo | Run the API on your laptop (`make dev-api`) and expose it with `cloudflared tunnel --url http://localhost:8000` (a quick tunnel: no account, prints a `*.trycloudflare.com` URL). Point the web app at it with the "API URL" override in the settings drawer (stored in localStorage) |
| 1b | Vercel can't run the compiler **and** Modal's Starter plan gives credits without a card on the day you sign up | **Modal** for the build service only: a FastAPI web endpoint that runs each compile in a **Modal Sandbox** (gVisor isolation, a stronger second layer than rlimits), image built from the same toolchain archive. Starter is $0 + compute with monthly free credits; Sandboxes bill at 3× list price, still a fraction of a cent per sub-second compile. **Sources disagree on whether a card is needed** (some say $5/month without a card, $30 with one). Rule: if the signup asks for a card, stop and use fallback 1. Never add a card. The source policy and HMAC signature stay exactly the same: the sandbox is layer 2, never a replacement for layer 1 |

## 6. Release checklist (before sending the link)
1. [ ] `make test` green; `make ref-build-check` green.
2. [ ] Cold-open the web URL in a private window: demo board A → prompt 1 → verified, with no key.
3. [ ] Same for board B (prompt 2) and prompt 4 (hwpwm).
4. [ ] With the key: one live prompt end to end. Record calls used.
5. [ ] Wrong key → clear message. 5 MB upload → clear message.
6. [ ] `/mcp` answers `board_trace_net` from an SDK client.
7. [ ] No secrets in the repo **or its history**: `git log -p | grep -E "AIza|BUILD_SIG|DEMO_KEY"` returns nothing. GitHub secret scanning + push protection enabled.
7b. [ ] `make security-remote` green against the deployed build service. Unsigned `/build` → 401. Model endpoints without the key → 401.
7c. [ ] `curl -I` shows the CSP / nosniff / no-referrer headers on web, and nosniff / no-store on the API.
7d. [ ] The build project's env shows only `BUILD_SIG_KEY` (+ `CM_TOOLCHAIN`, `WEB_ORIGIN`).
7e. [ ] Google project: no billing account; API key restricted.
8. [ ] README states: $0, free tiers, what's cached, what's live, limitations.

---

## Verified during the build (24 Nov 2026, vercel.com docs)
- FastAPI entrypoint: `app.py` (also index.py, server.py, main.py, wsgi.py, asgi.py, or the same under src/ or app/) exporting an ASGI instance named **`app`**. Both services use `app.py`.
- Extra files: `vercel.json` → `"functions": {"app.py": {"includeFiles": "<glob>"}}`, relative to the project root. The docs don't promise files outside the Root Directory, so `scripts/stage_deploy.sh api|build` copies them in first (`_bundle/` for the API with `CM_ROOT=_bundle`; `toolchain/` for the build service).
- Python 3.12 is the default (3.13, 3.14 supported); dependencies from `requirements.txt`. Hobby: 500 MB Python bundle, 300 s, 2 GB / 1 vCPU, 4.5 MB request and response bodies.
- Next.js 16: the per-request nonce CSP lives in **`proxy.ts`** (the convention formerly called `middleware.ts`), checked in `node_modules/next/dist/docs/01-app/02-guides/content-security-policy.md`.
- Toolchain source [verified in Arduino's package_index.json]: `avr-gcc-7.3.0-atmel3.6.1-arduino7-x86_64-pc-linux-gnu.tar.bz2`, SHA-256 `bd8c37f6…fed91e` (toolchain/README.md). There is no arm64 macOS build: on Apple Silicon the x86_64 build needs Rosetta 2.

## Deploy commands (you run these; set secrets in the Vercel dashboard, never on the command line)
```bash
# 0. CI (GitHub Actions) builds toolchain/avr-min.tar.xz + core.a: download the "toolchain" artifact into toolchain/
# 1. build service (env: BUILD_SIG_KEY only; CM_TOOLCHAIN=/tmp/avr; WEB_ORIGIN)
scripts/stage_deploy.sh build && cd services/build && vercel deploy --prod && cd ../..
# 2. API (env: GEMINI_API_KEY, DEMO_KEY, BUILD_SIG_KEY, WEB_ORIGIN, CM_ROOT=_bundle)
scripts/stage_deploy.sh api && cd services/api && vercel deploy --prod && cd ../..
# 3. web (env: NEXT_PUBLIC_API_URL, NEXT_PUBLIC_BUILD_URL; no secrets)
cd frontend/web && vercel deploy --prod
# 4. BUILD_URL=… API_URL=… make security-remote
```

## Copy-paste deploy (24 Nov 2026) — you run these; secrets are typed into Vercel's prompts, never into the chat

```bash
# 0. once: Vercel CLI + login (Hobby account, sign in with GitHub, no card)
npm i -g vercel
vercel login
cd "$REPO"

# 1. BUILD SERVICE (only BUILD_SIG_KEY; refuses to start if any other key is present)
scripts/stage_deploy.sh build
cd services/build
vercel link --yes --project circuitmind-build
vercel env add BUILD_SIG_KEY production        # paste the BUILD_SIG_KEY value from .env
printf '/tmp/avr' | vercel env add CM_TOOLCHAIN production
vercel deploy --prod                           # note the URL it prints → BUILD_URL
cd ../..
curl -s "$BUILD_URL/health"                    # expect {"ok":true,"toolchain":"avr-gcc 7.3.0 + core.a (ArduinoCore-avr 1.8.8)"}

# 2. API
scripts/stage_deploy.sh api
cd services/api
vercel link --yes --project circuitmind-api
vercel env add GEMINI_API_KEY production       # paste from .env
vercel env add DEMO_KEY production             # paste from .env
vercel env add BUILD_SIG_KEY production        # SAME value as the build service
printf '_bundle' | vercel env add CM_ROOT production
vercel env add GROQ_API_KEY production         # optional
vercel env add OPENROUTER_API_KEY production   # optional
vercel deploy --prod                           # note the URL → API_URL
cd ../..
curl -s "$API_URL/health"; curl -s "$API_URL/demo/real_uno_r3" | head -c 200

# 3. WEB (deploy from the repo root; Root Directory = frontend/web)
vercel link --yes --project circuitmind-web
#   then in the Vercel dashboard → circuitmind-web → Settings → Build: Root Directory = frontend/web
printf "$API_URL" | vercel env add NEXT_PUBLIC_API_URL production
printf "$BUILD_URL" | vercel env add NEXT_PUBLIC_BUILD_URL production
vercel deploy --prod                           # note the URL → WEB_URL

# 4. lock CORS to the web origin, redeploy API + build
cd services/api   && printf "$WEB_URL" | vercel env add WEB_ORIGIN production && vercel deploy --prod && cd ../..
cd services/build && printf "$WEB_URL" | vercel env add WEB_ORIGIN production && vercel deploy --prod && cd ../..

# 5. prove it (DEPLOY.md §6): every attack stopped at the deployed engine; unsigned → 401; then open WEB_URL in a
#    private window → Arduino UNO R3 → replay r1 → PASS
BUILD_URL=$BUILD_URL API_URL=$API_URL make security-remote
curl -sI "$WEB_URL" | grep -iE "content-security|x-content|referrer"
```
If step 1's /health fails (the compiler can't run on Vercel), stop after 90 minutes and use fallback 1 (Render, `infra/Dockerfile`).
