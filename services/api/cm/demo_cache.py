"""`cm demo-cache` (DEPLOY.md §4): run each demo prompt LIVE once and commit the artifacts.

Writes data/demo_cache/<board>/{source_manifest,netlist,subsystems,board_graph}.json and
data/demo_cache/<board>/prompts/<id>/{spec,plan,codegen,build,report,run}.json, and stores every model
response in data/demo_cache/llm/ (content-addressed; responses only, never inputs). The hosted app then
serves the demo boards with 0 model calls, each labelled "cached <date>". Needs GEMINI_API_KEY.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml

from cm import cache as cache_mod, config, pipeline

PROMPTS = config.ROOT / "eval" / "prompts.yaml"
BOARD_LEVEL = ("source_manifest", "netlist", "subsystems", "board_graph", "device_facts")
PROMPT_LEVEL = ("spec", "plan", "codegen", "build", "report", "run")


def build(board: str | None = None, netlists: dict[str, str] | None = None) -> None:
    """netlists: optional {board: netlist.json} = a REAL VLM parse chosen for the demo (provenance kept in its stats and
    in the run notes). Without it the board is parsed live (through the response cache)."""
    items = yaml.safe_load(PROMPTS.read_text())["prompts"]
    if board:
        items = [i for i in items if i["board"] == board]
    netlists = netlists or {}
    cache_mod.WRITE_DIR = cache_mod.DEMO_DIR            # model responses → the committed demo cache
    try:
        for it in items:
            ctx = pipeline.run(it["board"], it["prompt"], live=it["board"] not in netlists,
                               netlist_path=netlists.get(it["board"]),
                               assume_external_rc=bool(it["expect"].get("assume_external_rc")))
            src = pipeline.RUNS / ctx.run_id
            dst = config.DATA / "demo_cache" / it["board"]
            (dst / "prompts" / it["id"]).mkdir(parents=True, exist_ok=True)
            for n in BOARD_LEVEL:
                if (src / f"{n}.json").exists():
                    shutil.copy(src / f"{n}.json", dst / f"{n}.json")
            for n in PROMPT_LEVEL:
                if (src / f"{n}.json").exists():
                    shutil.copy(src / f"{n}.json", dst / "prompts" / it["id"] / f"{n}.json")
            (dst / "prompts" / it["id"] / "notes.txt").write_text((src / "notes.txt").read_text())
            (dst / "prompts" / it["id"] / "prompt.json").write_text(json.dumps({"id": it["id"], "prompt": it["prompt"],
                                                                                "expect": it["expect"]}, indent=1))
            print(f"{it['id']:4s} {it['board']:16s} {ctx.artifacts['run'].state:20s} calls={ctx.run.model_calls}")
    finally:
        cache_mod.WRITE_DIR = cache_mod.LOCAL_DIR
