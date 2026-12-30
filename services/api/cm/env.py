"""Load .env into the process environment for CLI runs (never printed, never logged). Vercel injects env itself."""
import os

from cm import config


def load() -> None:
    p = config.ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            if v.strip():
                os.environ.setdefault(k.strip(), v.strip())
