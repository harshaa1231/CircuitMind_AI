"""circuitmind-api on Modal (DEPLOY.md "Modal"; SECURITY.md §4.1-4.3).

    modal deploy infra/modal/api.py        → https://<workspace>--circuitmind-api.modal.run

Why Modal for the API: a live schematic parse takes 2-4 minutes (several VLM passes with 503 back-offs), longer
than a free Vercel function may run, and a retry should resume from the answers already paid for. Here:
  * the function may run 10 minutes per request;
  * validated model ANSWERS (never files, never prompts) persist on the `circuitmind-results` Volume, filed under
    sha256 of their inputs, and expire after RETENTION_DAYS (daily `expire` job);
  * one container at most (max_containers=1) bounds the cost and keeps the store consistent; it serves up to 16
    requests at once and scales to zero after 2 idle minutes.
Secrets come from the Modal Secret `circuitmind-api` (GEMINI_API_KEY, DEMO_KEY, BUILD_SIG_KEY, WEB_ORIGIN; GROQ /
OPENROUTER keys optional). The build service is a separate app with only BUILD_SIG_KEY (infra/modal/build.py).
Cost at Modal's listed CPU-container rates ($0.0000131 / core-s, $0.00000222 / GiB-s): 0.25 core + 1 GiB ≈
$0.020 per busy hour, so one 4-minute live parse plus 2 idle minutes ≈ $0.002. Cap: $20/month (README rule 7): one container at most, and the Modal workspace budget is the hard stop.
"""
from __future__ import annotations

import time
from pathlib import Path

import modal

# the repo root, on the machine that runs `modal deploy`; inside the container this file is /root/<name>.py and the
# image is already built, so no local path is needed (computing parents[2] there crashed every container on start)
REPO = Path(__file__).resolve().parents[2] if modal.is_local() else Path("/")
ROOT = "/root/cm"                 # the repo layout inside the image: cm/config.py resolves ROOT = parents[3] = /root/cm
STORE = "/store"
RETENTION_DAYS = 7
IGNORE = ["**/__pycache__", "**/.pytest_cache", "**/*.pyc", "tests", "_bundle", ".vercelignore", "vercel.json"]

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install_from_requirements(str(REPO / "services/api/requirements.txt"))
    # visitors need no key: a public daily budget of live model calls (300 total, 60 per visitor) protects the free
    # Gemini quota (cm.api_support.LiveBudget); the demo key still bypasses it
    .env({"CM_RESULT_STORE": STORE, "PYTHONPATH": f"{ROOT}/services/api", "PUBLIC_LIVE_PER_DAY": "300", "PUBLIC_LIVE_PER_IP": "60",
          "CM_MAX_UPLOAD_MB": "15", "CM_RUNLOG_DIR": f"{STORE}/runlog"})
    .add_local_dir(REPO / "services/api", f"{ROOT}/services/api", ignore=IGNORE)
    .add_local_dir(REPO / "config", f"{ROOT}/config")
    .add_local_dir(REPO / "data/demo_cache", f"{ROOT}/data/demo_cache")
    .add_local_dir(REPO / "data/atdf", f"{ROOT}/data/atdf")
    # the datasheet library (facts JSON by sha256); the 33 MB PDF itself is not needed by the API
    .add_local_dir(REPO / "data/datasheets", f"{ROOT}/data/datasheets", ignore=["*.pdf"])
    .add_local_dir(REPO / "firmware/templates", f"{ROOT}/firmware/templates")
)

app = modal.App("circuitmind-api")
results = modal.Volume.from_name("circuitmind-results", create_if_missing=True)
# job id → spawned FunctionCall id + plain-word progress lines (cm/jobs.py ModalBackend); survives restarts
job_store = modal.Dict.from_name("circuitmind-jobs", create_if_missing=True)
secret = modal.Secret.from_name("circuitmind-api", required_keys=["GEMINI_API_KEY", "DEMO_KEY", "BUILD_SIG_KEY", "WEB_ORIGIN"])


@app.function(image=image, secrets=[secret], volumes={STORE: results}, timeout=600, scaledown_window=120,
              max_containers=1, cpu=0.25, memory=1024)
@modal.concurrent(max_inputs=16)
@modal.asgi_app(label="circuitmind-api")
def api():
    from cm import cache, jobs, runlog
    cache.ON_PUT = results.commit          # every saved answer survives the container
    runlog.ON_WRITE = results.commit       # run-log lines (metadata only) too
    import app as app_mod                  # services/api/app.py; reads CM_RESULT_STORE at import
    jobs.BACKEND = jobs.ModalBackend(run_job, job_store)   # long work runs as spawned functions, not in this container
    return app_mod.app


@app.function(image=image, secrets=[secret], volumes={STORE: results}, timeout=900, max_containers=2, cpu=0.25,
              memory=1024)
def run_job(kind: str, payload: dict, token: str) -> dict:
    """One long job (cm/jobwork.py), spawned by the API. A restart or redeploy of the web container doesn't lose
    it; Stop calls FunctionCall.cancel(). Progress lines go to job_store for the browser's polls."""
    from cm import cache, jobs, jobwork, runlog
    cache.ON_PUT = results.commit
    runlog.ON_WRITE = results.commit
    import app as _app  # noqa: F401  (sets the result-store cache dirs from CM_RESULT_STORE)
    return jobwork.execute(kind, payload, progress=jobs.modal_progress(job_store, token))


@app.function(image=image, volumes={STORE: results}, schedule=modal.Period(days=1), timeout=300)
def expire():
    """Delete saved answers older than RETENTION_DAYS (SECURITY.md §4.2: bounded retention)."""
    results.reload()
    cutoff = time.time() - RETENTION_DAYS * 86400
    gone = 0
    for p in Path(STORE).rglob("*.json"):
        if p.stat().st_mtime < cutoff:
            p.unlink()
            gone += 1
    for p in Path(STORE).rglob("*.jsonl"):                       # run logs (metadata only): 30 days
        if p.stat().st_mtime < time.time() - 30 * 86400:
            p.unlink()
    results.commit()
    print(f"expired {gone} saved answers older than {RETENTION_DAYS} days")


@app.function(image=image, volumes={STORE: results}, timeout=60)
def purge(key: str) -> int:
    """Delete one saved model answer from the results volume:  modal run infra/modal/api.py::purge --key <64 hex>"""
    from pathlib import Path
    from cm import cache
    results.reload()
    gone = cache.purge(key, dirs=[Path(STORE) / "llm"])
    results.commit()
    print(f"removed {len(gone)} entr{'y' if len(gone) == 1 else 'ies'} for {key}")
    return len(gone)
