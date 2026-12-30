"""Paths and configuration (BACKEND_SPEC.md §1). Model IDs live in config/models.yaml, never in code."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

_HERE = Path(__file__).resolve()
# Repo root locally; on Vercel the API project root is services/api, and scripts/stage_deploy.sh copies the needed
# files into services/api/_bundle → set CM_ROOT=_bundle (relative to services/api) in the project env.
ROOT = (_HERE.parents[1] / os.environ["CM_ROOT"]).resolve() if os.environ.get("CM_ROOT") else _HERE.parents[3]
CONFIG_DIR = ROOT / "config"
DATA = ROOT / "data"
TOOLCHAIN_DIR = ROOT / "toolchain"
DEFAULT_AVR_ROOT = Path.home() / "Library/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7"


@lru_cache
def models_config() -> dict:
    return yaml.safe_load((CONFIG_DIR / "models.yaml").read_text())


def toolchain() -> dict:
    """The dict safe_compile.compile_sketch expects. CM_TOOLCHAIN = avr-gcc 7.3.0 root."""
    root = Path(os.environ.get("CM_TOOLCHAIN", str(DEFAULT_AVR_ROOT)))
    return {"bin": str(root / "bin"),
            "isystem": [str(root / "lib/gcc/avr/7.3.0/include"), str(root / "lib/gcc/avr/7.3.0/include-fixed"),
                        str(root / "avr/include")],
            "core_inc": [str(TOOLCHAIN_DIR / "include")],
            "core_a": str(TOOLCHAIN_DIR / "core.a")}


def toolchain_label() -> str:
    tag = (TOOLCHAIN_DIR / "CORE_TAG").read_text().strip() if (TOOLCHAIN_DIR / "CORE_TAG").exists() else "?"
    return f"avr-gcc 7.3.0 + core.a (ArduinoCore-avr {tag})"


def primary_model(key: str) -> str:
    """First model id configured for a task key (schematic / datasheet / text)."""
    m = models_config()["models"][key]
    return (m[0] if isinstance(m, list) else m)["model_id"]
