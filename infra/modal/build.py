"""circuitmind-build on Modal (DEPLOY.md "Modal"; SECURITY.md §4.1).

    modal deploy infra/modal/build.py      → https://<workspace>--circuitmind-build.modal.run

Signature check + source policy + sandboxed avr-gcc compile, and nothing else. A separate Modal app from the API,
with its own Secret `circuitmind-build` holding ONLY BUILD_SIG_KEY (and WEB_ORIGIN): services/build/app.py refuses
to start if a model key or DEMO_KEY is present. The Linux toolchain archive (toolchain/avr-min.tar.xz, sha256
pinned) is extracted to /tmp/avr on the first compile, exactly as on any other Linux host. A compile takes well
under a second; idle containers stop after 60 s.
"""
from __future__ import annotations

from pathlib import Path

import modal

# the repo root, on the machine that runs `modal deploy`; inside the container this file is /root/<name>.py and the
# image is already built, so no local path is needed (computing parents[2] there crashed every container on start)
REPO = Path(__file__).resolve().parents[2] if modal.is_local() else Path("/")
SRV = "/root/build"               # services/build/toolchain.py expects its toolchain bundle at <app dir>/toolchain

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install_from_requirements(str(REPO / "services/build/requirements.txt"))
    .env({"PYTHONPATH": SRV})
    .add_local_dir(REPO / "services/build", SRV, ignore=["**/__pycache__", "**/*.pyc", "tests", "toolchain", "vercel.json", ".vercelignore"])
    .add_local_dir(REPO / "toolchain", f"{SRV}/toolchain",
                   ignore=["*.sh", "README.md"])
)

app = modal.App("circuitmind-build")
secret = modal.Secret.from_name("circuitmind-build", required_keys=["BUILD_SIG_KEY", "WEB_ORIGIN"])


@app.function(image=image, secrets=[secret], timeout=60, scaledown_window=60, max_containers=1, cpu=0.25, memory=512)
@modal.concurrent(max_inputs=4)
@modal.asgi_app(label="circuitmind-build")
def build():
    import app as build_app                # services/build/app.py: refuses to start with any model key present
    return build_app.app
