"""`cm` command line (BACKEND_SPEC.md §9). Run from the repo root: `python -m cm.cli <command>` (or ./cm).

    cm datasheet <pdf> [--datasheet-only] [--save-library]
    cm schematic <file> --facts <device_facts.json> [--out netlist.json]
    cm score --pred <netlist.json> --gt <gt_netlist.json>
    cm run --board demo_a --prompt "1 kHz sine on WAVE_OUT" [--live] [--assume-external-rc] [--netlist F] [--facts F] [--template]
    cm demo-cache --board demo_a | --all
    cm compile <sketch.cpp>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cm import llm


def progress_printer():
    """Per-pass progress on stderr: elapsed, stage, model, status, seconds. Metadata only (never prompts or outputs)."""
    import time
    t0 = time.monotonic()

    def show(e: dict):
        el = f"[{time.monotonic() - t0:6.1f}s]"
        if "stage" in e:
            if e.get("phase") == "start":
                print(f"{el} {e['stage']:10s} started", file=sys.stderr, flush=True)
            else:
                print(f"{el} {e['stage']:10s} done in {e['seconds']}s", file=sys.stderr, flush=True)
        elif e.get("cached"):
            print(f"{el}   {e['task']:10s} {e['model']} cache hit", file=sys.stderr, flush=True)
        else:
            what = f"HTTP {e['status']}" if "status" in e else f"invalid output ({e.get('invalid')})"
            print(f"{el}   {e['task']:10s} {e['model']} {what} after {e.get('ms', 0) / 1000:.1f}s", file=sys.stderr, flush=True)
    return show


def main(argv=None):
    from cm import env
    env.load()
    ap = argparse.ArgumentParser(prog="cm")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("datasheet")
    d.add_argument("pdf")
    d.add_argument("--datasheet-only", action="store_true")
    d.add_argument("--save-library", action="store_true")
    d.add_argument("--no-cache", action="store_true")
    s = sub.add_parser("schematic")
    s.add_argument("file")
    s.add_argument("--facts", required=True)
    s.add_argument("--out")
    s.add_argument("--no-cache", action="store_true")
    s.add_argument("--sequential", action="store_true", help="run B1/B2 one after another (for timing comparisons)")
    sc = sub.add_parser("score")
    sc.add_argument("--pred", required=True)
    sc.add_argument("--gt", required=True)
    r = sub.add_parser("run")
    r.add_argument("--board", required=True)
    r.add_argument("--prompt", required=True)
    r.add_argument("--live", action="store_true")
    r.add_argument("--assume-external-rc", action="store_true")
    r.add_argument("--netlist")
    r.add_argument("--facts")
    r.add_argument("--template", action="store_true", help="skip the LLM: deterministic template (labelled template_fallback)")
    dc = sub.add_parser("demo-cache")
    dc.add_argument("--board")
    dc.add_argument("--all", action="store_true")
    cp = sub.add_parser("cache-purge", help="delete one saved model answer by its 64-hex key (local cache)")
    cp.add_argument("key")
    c = sub.add_parser("compile")
    c.add_argument("sketch")
    a = ap.parse_args(argv)

    if a.cmd == "datasheet":
        from cm.datasheet import facts as facts_mod, service
        run = llm.RunAccount.from_config()
        df, dbg = service.run_full(Path(a.pdf).read_bytes(), run=run, use_cache=not a.no_cache,
                                   mode="datasheet_only" if a.datasheet_only else "datasheet+atdf")
        if a.save_library and not a.datasheet_only:
            service.save_library(df)
        print(json.dumps(df.dump(), indent=1))
        print(json.dumps({"missing": facts_mod.missing(df), "scores": df.scores.model_dump(), "model_calls": run.model_calls,
                          "cache_hits": run.cache_hits, "located": dbg["located"], "call_log": run.log}, indent=1), file=sys.stderr)
    elif a.cmd == "schematic":
        from cm.contracts import DeviceFacts
        from cm.uploads import mime_of
        from cm.schematic import parse
        data = Path(a.file).read_bytes()
        if mime_of(data) is None:
            raise SystemExit("schematic must be a PDF, PNG or JPEG (checked by magic bytes)")
        run = llm.RunAccount.from_config()
        run.on_event = progress_printer()
        nl, state, dbg = parse.parse(data, mime_of(data), DeviceFacts.model_validate_json(Path(a.facts).read_text()), run,
                                     use_cache=not a.no_cache, sequential=a.sequential)
        out = json.dumps(nl.dump(), indent=1)
        Path(a.out).write_text(out) if a.out else print(out)
        print(f"state={state} calls={run.model_calls} cache_hits={run.cache_hits} wall={dbg.get('wall_s')}s", file=sys.stderr)
        print(json.dumps({"call_log": run.log}), file=sys.stderr)
    elif a.cmd == "score":
        from cm.contracts import Netlist
        from cm.schematic.score import score
        print(json.dumps(score(Netlist.model_validate_json(Path(a.pred).read_text()),
                               Netlist.model_validate_json(Path(a.gt).read_text())), indent=1))
    elif a.cmd == "run":
        from cm import pipeline
        ctx = pipeline.run(a.board, a.prompt, live=a.live, assume_external_rc=a.assume_external_rc,
                           netlist_path=a.netlist, facts_path=a.facts, llm_codegen=not a.template)
        print(pipeline.summary(ctx))
    elif a.cmd == "cache-purge":
        from cm import cache as cache_mod
        gone = cache_mod.purge(a.key)
        print(f"removed {len(gone)} entr{'y' if len(gone) == 1 else 'ies'}" + "".join(f"\n  {g}" for g in gone))
    elif a.cmd == "demo-cache":
        from cm import demo_cache
        demo_cache.build(None if a.all else a.board)
    elif a.cmd == "compile":
        from cm.build.local import compile_source
        b = compile_source(Path(a.sketch).read_text())
        print(json.dumps({k: v for k, v in b.dump().items() if k != "hex"}, indent=1))


if __name__ == "__main__":
    main()
