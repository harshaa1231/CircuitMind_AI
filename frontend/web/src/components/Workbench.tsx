"use client";

import { useCallback, useEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore } from "react";
import type { RunEventT } from "@/contracts/v1";
import { initialRunState, runReducer } from "@/lib/run/state";
import { API_BASE, claimOwnerFragment, registerSavedRun, savedRunFile, fetchRetry, liveAvailable, loadDemoIndex, ownerKey, sha256Hex, startRun, suggestFixes, type Confirmation, type DemoEntry, type RunHandle, type Suggestion } from "@/lib/run/backend";
import { TopBar } from "./TopBar";
import { InputPanel, type FileSlot, type PromptChoice } from "./InputPanel";
import { CodePanel } from "./CodePanel";
import { ScopePanel } from "./ScopePanel";
import { RunStrip } from "./RunStrip";
import { BoardDiff } from "./BoardDiff";
import styles from "./Workbench.module.css";

/** live: the servers (Modal) plan, write and compile, cache-first · cached: the saved demo runs only, used
 *  automatically when the server can't be reached (every HEX is still simulated and verified in this browser) */
export type Mode = "cached" | "live";
export type Server = "checking" | "online" | "offline";
/** two separate pages: "/" live (the brief's flow: your schematic + datasheet + requirement) and "/demo"
 *  (the demo boards' saved runs). This component renders either one; nothing is shared between them. */
export type Tab = "live" | "demo";
export interface SuggestState {
  loading: boolean;
  items: Suggestion[];
  model: string | null;
  note?: string;
  error?: string;
}

const MAX_SCHEMATIC = 15 * 1024 * 1024; // the API's limit on Modal (CM_MAX_UPLOAD_MB)
const MAX_DATASHEET = 60 * 1024 * 1024;

/** file type by its first bytes (never by name), the same check the API makes */
function sniff(buf: ArrayBuffer): string | null {
  const b = new Uint8Array(buf, 0, Math.min(8, buf.byteLength));
  if (b[0] === 0x25 && b[1] === 0x50 && b[2] === 0x44 && b[3] === 0x46 && b[4] === 0x2d) return "application/pdf";
  if (b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) return "image/png";
  if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return "image/jpeg";
  return null;
}

async function readSlot(file: File, max: number, what: string, images = false): Promise<FileSlot> {
  if (file.size > max) {
    return { file, error: `${what} is ${(file.size / 1048576).toFixed(1)} MB. The limit is ${max / 1048576} MB.` };
  }
  try {
    const buf = await file.arrayBuffer();
    const mime = sniff(buf);
    if (!mime || (!images && mime !== "application/pdf")) {
      return { file, error: images ? `${file.name} isn't a PDF, PNG or JPG schematic.` : `${file.name} isn't a PDF. Use the ${what.toLowerCase()} PDF.` };
    }
    return { file, bytes: buf, sha256: await sha256Hex(buf), mime };
  } catch (e) {
    // never an unhandled rejection: the slot shows what went wrong
    return { file, error: `Couldn't read ${file.name}: ${e instanceof Error ? e.message : String(e)}` };
  }
}

export function Workbench({ nonce = "", page = "live" }: { nonce?: string; page?: Tab }) {
  const [state, dispatch] = useReducer(runReducer, initialRunState);
  // one mode for people: the server. If it can't be reached, the saved demo runs keep working (and say so).
  const [server, setServer] = useState<Server>(liveAvailable ? "checking" : "offline");
  const tab = page;
  const mode: Mode = tab === "demo" ? "cached" : "live";
  const [suggest, setSuggest] = useState<SuggestState | null>(null);
  const [schematic, setSchematic] = useState<FileSlot | null>(null);
  const [datasheet, setDatasheet] = useState<FileSlot | null>(null);
  const [prompt, setPrompt] = useState("");
  const [index, setIndex] = useState<DemoEntry[]>([]);
  const [runError, setRunError] = useState<string | null>(null);
  const [confirmations, setConfirmations] = useState<Confirmation[]>([]);
  // the person's answer to the planner's "raw pin, no filter" question: option (b), an assumed external RC
  const [assumeRc, setAssumeRc] = useState(false);
  // multi-page documents with several candidate MCUs: the person's answer to the router's question ("<page>:<refdes>")
  const [target, setTarget] = useState<string | null>(null);
  const [clockOk, setClockOk] = useState(false);
  // the prompt that the current run used (outcome framing compares it with the board's designed outcomes)
  const [ranPrompt, setRanPrompt] = useState("");
  const [consent, setConsent] = useState(false);
  // right column: code and scope split 50/50; either can take the whole column (the other folds to its header)
  const [expanded, setExpanded] = useState<"code" | "scope" | null>(null);
  const handle = useRef<RunHandle | null>(null);
  // the owner's reserved budget: #owner=<key> once per tab (read client-side only; never rendered, never in the bundle)
  const owner = useSyncExternalStore(
    (cb) => {
      const on = () => {
        claimOwnerFragment();
        cb();
      };
      on();
      window.addEventListener("hashchange", on);
      return () => window.removeEventListener("hashchange", on);
    },
    () => ownerKey() !== null,
    () => false,
  );

  useEffect(() => {
    loadDemoIndex()
      .then(setIndex)
      .catch(() => setIndex([]));
    // ?offline=1 forces the saved-runs mode (tests, presenting without network)
    // the demo page never needs the server: saved runs only, simulated in this browser
    if (page === "demo" || !liveAvailable || new URLSearchParams(window.location.search).get("offline") === "1") {
      setTimeout(() => setServer("offline"), 0);
    } else {
      // keep checking until the server answers (a cold Modal container, or a redeploy, can miss the first try);
      // while it can't be reached the saved demo runs work and the banner says so
      let stop = false;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const check = async (attempt: number) => {
        const ctrl = new AbortController();
        const t = setTimeout(() => ctrl.abort(), 20_000);
        try {
          const r = await fetch(`${API_BASE}/health`, { signal: ctrl.signal });
          if (r.ok) return setServer("online");
        } catch {
          /* unreachable: retry below */
        } finally {
          clearTimeout(t);
        }
        if (stop) return;
        setServer("offline");
        timer = setTimeout(() => check(attempt + 1), Math.min(60_000, 5_000 * 2 ** attempt));
      };
      check(0);
      return () => {
        stop = true;
        if (timer) clearTimeout(timer);
        handle.current?.cancel();
      };
    }
    return () => handle.current?.cancel();
  }, [page]);

  const demo = useMemo(() => (schematic?.sha256 ? (index.find((d) => d.schematic_sha256 === schematic.sha256) ?? null) : null), [schematic, index]);
  const names = useMemo(() => Object.fromEntries(index.map((d) => [d.board, d.name])), [index]);

  const blockers = useMemo(() => {
    const b: string[] = [];
    if (!schematic?.bytes) b.push("schematic");
    // no datasheet is allowed for an ATmega328P: the run then uses the built-in facts (labelled as such)
    if (!prompt.trim()) b.push("prompt");
    if (mode === "live" && !consent) b.push("consent");
    return b;
  }, [schematic, prompt, mode, consent]);

  const running = state.status === "running";
  const canRun = blockers.length === 0 && !running && !(mode === "live" && server === "offline");

  const launch = useCallback(
    (conf: Confirmation[], assume = assumeRc, tgt = target, clock = clockOk, promptOverride?: string) => {
      const pr = (promptOverride ?? prompt).trim();
      if (!schematic?.bytes) return;
      if (mode === "cached" && !demo) {
        setRunError(`${schematic.file.name} isn't one of the demo boards. Live mode parses new schematics (needs the API).`);
        return;
      }
      setRunError(null);
      setSuggest(null);
      setRanPrompt(pr);
      handle.current?.cancel();
      dispatch({ type: "reset" });
      handle.current = startRun(
        {
          mode,
          demo,
          schematic: schematic.file,
          datasheet: datasheet?.file ?? null,
          datasheetSha: datasheet?.sha256 ?? null,
          prompt: pr,
          confirmations: conf,
          consent,
          assumeExternalRc: assume,
          target: tgt,
          clockConfirmed: clock,
        },
        (event: RunEventT) => dispatch({ type: "event", event }),
      );
    },
    [schematic, datasheet, prompt, mode, demo, consent, assumeRc, target, clockOk],
  );

  const run = useCallback(() => {
    if (canRun) launch(confirmations);
  }, [canRun, launch, confirmations]);

  const stop = useCallback(() => {
    handle.current?.cancel();
    dispatch({ type: "fail", message: "Run stopped." });
  }, []);

  // a person picks the net for a disputed pin; once every dispute has a choice, the run restarts with them
  const onConfirm = useCallback(
    (c: Confirmation) => {
      const next = [...confirmations.filter((x) => !(x.refdes === c.refdes && x.pin === c.pin)), c];
      setConfirmations(next);
      const open = (state.netlist?.disputes ?? []).filter((d) => !next.some((x) => x.refdes === d.refdes && x.pin === d.pin));
      if (!open.length && blockers.length === 0) launch(next);
    },
    [confirmations, state.netlist, blockers, launch],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        run();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [run]);

  const onSchematic = useCallback(async (f: File | null) => {
    setRunError(null);
    setConfirmations([]);
    setAssumeRc(false);
    setTarget(null);
    setClockOk(false);
    if (!f) {
      handle.current?.cancel();
      dispatch({ type: "reset" });
    }
    setSchematic(f ? await readSlot(f, MAX_SCHEMATIC, "Schematic", true) : null);
  }, []);
  const onDatasheet = useCallback(async (f: File | null) => {
    setRunError(null);
    setDatasheet(f ? await readSlot(f, MAX_DATASHEET, "Datasheet") : null);
  }, []);

  const loadDemo = useCallback(
    async (board: string) => {
      const d = index.find((x) => x.board === board);
      if (!d) return;
      try {
        const sf = savedRunFile(board);
        if (sf) {
          await onSchematic(sf.size ? sf : null);
          setPrompt(d.prompts[0]?.prompt ?? "");
          return;
        }
        const r = await fetchRetry(d.pdf);
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        await onSchematic(new File([await r.blob()], `${board}.pdf`, { type: "application/pdf" }));
      } catch (e) {
        setRunError(`Couldn't load ${d.name}'s schematic: ${e instanceof Error ? e.message : String(e)}`);
        return;
      }
      const first = d.prompts[0];
      setPrompt((p) => (d.prompts.some((x) => x.prompt === p.trim()) ? p : (first?.prompt ?? p)));
      setAssumeRc((a) => (d.prompts.some((x) => x.prompt === prompt.trim()) ? a : !!first?.assume_external_rc));
    },
    [onSchematic, index, prompt],
  );

  // ask for corrected requests (Groq first); each one comes back already checked by the planner
  const onSuggest = useCallback(async () => {
    if (!state.netlist || !state.facts || !state.stopped) return;
    setSuggest({ loading: true, items: [], model: null });
    try {
      const r = await suggestFixes(
        { prompt: ranPrompt, outcome: state.stopped.state, reasons: state.stopped.reasons, netlist: state.netlist, facts: state.facts, clockConfirmed: clockOk },
        new AbortController().signal,
      );
      setSuggest({ loading: false, items: r.suggestions, model: r.model, note: r.note });
    } catch (e) {
      setSuggest({ loading: false, items: [], model: null, error: e instanceof Error ? e.message : String(e) });
    }
  }, [state.netlist, state.facts, state.stopped, ranPrompt, clockOk]);

  // option (a) of the planner's question: the same frequency as a square wave on the pin the planner named
  const onOptionA = useCallback(() => {
    const opt = state.stopped?.options[0] ?? "";
    const pin = /\bon\s+(\w+)/.exec(opt)?.[1];
    const f = state.spec?.freq_hz.value;
    if (!pin || !f) return;
    const freq = f >= 1000 ? `${+(f / 1000).toPrecision(4)} kHz` : `${+f.toPrecision(4)} Hz`;
    setPrompt(`${freq} square wave, 50% duty, on ${pin}`);
    setAssumeRc(false);
  }, [state.stopped, state.spec]);

  const showDiff = state.previous && state.plan?.status === "ok" && state.board && state.previous.board !== state.board;

  return (
    <div className={styles.app}>
      <TopBar server={server} page={tab} owner={owner} />
      <main className={styles.columns}>
        <section className={styles.left} aria-label="Input">
          <InputPanel
            mode={mode}
            server={server}
            index={index}
            demo={demo}
            schematic={schematic}
            datasheet={datasheet}
            prompt={prompt}
            assumeRc={assumeRc}
            ranPrompt={ranPrompt}
            onSchematic={onSchematic}
            onDatasheet={onDatasheet}
            onPrompt={(c: PromptChoice) => {
              setPrompt(c.prompt);
              setAssumeRc(c.assumeRc);
            }}
            onOptionA={onOptionA}
            suggest={suggest}
            onSuggest={onSuggest}
            onAssumeRc={() => {
              setAssumeRc(true);
              launch(confirmations, true);
            }}
            onRunEdited={(text: string) => {
              setPrompt(text);
              launch(confirmations, assumeRc, target, clockOk, text);
            }}
            onPickOutput={(net: string) => {
              const next = `${ranPrompt || prompt} on ${net}`;
              setPrompt(next);
              launch(confirmations, assumeRc, target, clockOk, next);
            }}
            onConfirmClock={() => {
              setClockOk(true);
              launch(confirmations, assumeRc, target, true);
            }}
            onPickTarget={(t: string) => {
              setTarget(t);
              launch(confirmations, assumeRc, t);
            }}
            onDemo={loadDemo}
            onReplayFile={async (f: File) => {
              try {
                const { entry } = registerSavedRun(JSON.parse(await f.text()));
                setIndex((xs) => [entry, ...xs.filter((x) => x.board !== entry.board)]);
                setRunError(null);
              } catch (e) {
                setRunError(e instanceof Error ? e.message : String(e));
              }
            }}
            onRun={run}
            onStop={stop}
            onConfirm={onConfirm}
            confirmations={confirmations}
            canRun={canRun}
            running={running}
            blockers={blockers}
            runError={runError}
            state={state}
            facts={state.facts}
            consent={consent}
            onConsent={setConsent}
            diff={
              showDiff && state.previous && state.plan && state.netlist && state.board ? (
                <BoardDiff before={state.previous} after={{ plan: state.plan, netlist: state.netlist, board: state.board }} names={names} />
              ) : null
            }
          />
        </section>
        <section className={styles.right} aria-label="Output" data-expanded={expanded ?? undefined}>
          <CodePanel state={state} expanded={expanded} onExpand={setExpanded} nonce={nonce} />
          <ScopePanel state={state} expanded={expanded} onExpand={setExpanded} />
        </section>
      </main>
      <RunStrip state={state} onRetry={canRun ? run : undefined} />
    </div>
  );
}
