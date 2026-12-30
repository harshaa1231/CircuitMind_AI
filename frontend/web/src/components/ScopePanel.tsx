"use client";

import { Pause, Play, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { F_CPU_HZ } from "@/lib/sim/clock";
import type { MetricT } from "@/contracts/v1";
import { latestReport, reportedHex, type RunState } from "@/lib/run/state";
import { i2cScope, readouts, scopeConfig, timebase } from "@/lib/run/view";
import { drawScope, readColors, DIV_X, DIV_Y, type ScopeColors, type ScopeFrame } from "@/lib/scope/draw";
import type { ScopeIn, ScopeOut } from "@/workers/scope.worker";
import { ExpandButton } from "./CodePanel";
import styles from "./ScopePanel.module.css";

// 1 V/div, 0 V two divisions up from the bottom (5 V logic)
const V_MIN = -2;
const V_MAX = 6;
// the live view stops itself after this long (a scope's single-shot habit; saves the visitor's CPU)
const AUTO_STOP_MS = 20_000;
const SHAPE_LABEL: Record<string, string> = { sine: "Sine", square: "Square", triangle: "Triangle", sawtooth: "Sawtooth" };

function fmt(m: MetricT) {
  if (m.value == null) return { v: "n/a", u: "" };
  if (m.name === "i2c_address") return { v: `0x${m.value.toString(16).toUpperCase().padStart(2, "0")}`, u: "" };
  if (m.unit === "Hz" && m.value >= 10000) return { v: (m.value / 1000).toFixed(2), u: "kHz" };
  return { v: m.value.toFixed(m.precision), u: m.unit };
}

function fmtTime(s: number) {
  return s >= 1 ? `${s} s` : s >= 1e-3 ? `${+(s * 1e3).toPrecision(3)} ms` : `${+(s * 1e6).toPrecision(3)} µs`;
}

function fmtFreq(f: number) {
  return f >= 1000 ? `${+(f / 1000).toPrecision(4)} kHz` : `${+f.toPrecision(4)} Hz`;
}

/** A measurement chip, copied from a verify/v1 metric row: label over value, the gate on hover. */
function Readout({ m, settled }: { m: MetricT; settled: boolean }) {
  const { v, u } = fmt(m);
  return (
    <div className={styles.readout} data-settled={settled || undefined} data-fail={!m.pass || undefined} title={`${m.pass ? "Passes" : "Fails"} gate ${m.gate} · ${m.method} (verify/v1)`}>
      <span className={styles.rLabel}>
        {m.label}
        {!m.pass ? <X size={11} strokeWidth={2.25} aria-label="fails its gate" /> : <span className="sr-only">passes</span>}
      </span>
      <span className={styles.rValue}>
        {v}
        <span className={styles.rUnit}>{u}</span>
      </span>
    </div>
  );
}

export function ScopePanel({
  state,
  expanded,
  onExpand,
}: {
  state: RunState;
  expanded: "code" | "scope" | null;
  onExpand(p: "code" | "scope" | null): void;
}) {
  const result = latestReport(state);
  const report = result?.report ?? null;
  const hex = reportedHex(state);
  const cfg = useMemo(() => scopeConfig(state.plan), [state.plan]);
  const i2c = useMemo(() => i2cScope(state.plan, report), [state.plan, report]);
  const windowS = cfg ? timebase(cfg.freqHz) * DIV_X : i2c ? timebase(i2c.freqHz) * DIV_X : 0.005;
  const canvas = useRef<HTMLCanvasElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const frame = useRef<ScopeFrame | null>(null);
  const colors = useRef<ScopeColors | null>(null);
  const size = useRef({ w: 0, h: 0, dpr: 1 });
  const raf = useRef(0);
  const labelsRef = useRef({ analog: "Output", digital: "PWM pin" });
  const windowRef = useRef(windowS);
  // simulator state is keyed by the HEX it belongs to; a new HEX starts from reset
  const [sim, setSim] = useState({ hex: null as string | null, simT: 0, error: null as string | null, locked: false });
  const cur = sim.hex === hex ? sim : { hex, simT: 0, error: null, locked: false };
  const settleKey = result ? `${result.attempt}-${result.hex_sha256}` : "";
  const [settledKey, setSettledKey] = useState("");
  const settled = settleKey !== "" && settledKey === settleKey;
  const chips = useMemo(() => (report ? readouts(report) : { signal: [], global: [] }), [report]);
  // run / stop for the live simulation, keyed by HEX like the sim state (a new HEX starts running again)
  const [live, setLive] = useState({ hex: null as string | null, on: true, auto: false });
  const scopeOn = live.hex === hex ? live.on : true;
  const scopeOnRef = useRef(scopeOn);
  const worker = useRef<Worker | null>(null);

  useEffect(() => {
    windowRef.current = windowS;
  }, [windowS]);

  // canvas sizing + theme colours
  useEffect(() => {
    const el = wrap.current;
    const c = canvas.current;
    if (!el || !c) return;
    const paint = () => {
      const ctx = c.getContext("2d");
      if (!ctx || !colors.current) return;
      drawScope(ctx, size.current.w, size.current.h, size.current.dpr, colors.current, frame.current, windowRef.current, V_MIN, V_MAX, labelsRef.current);
    };
    const resize = () => {
      const r = el.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      size.current = { w: r.width, h: r.height, dpr };
      c.width = Math.round(r.width * dpr);
      c.height = Math.round(r.height * dpr);
      paint();
    };
    colors.current = readColors(document.documentElement);
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    const mo = new MutationObserver(() => {
      colors.current = readColors(document.documentElement);
      paint();
    });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    resize();
    return () => {
      ro.disconnect();
      mo.disconnect();
    };
  }, []);

  // worker lifecycle: one per verified HEX
  useEffect(() => {
    if (!hex || !cfg) return;
    const w = new Worker(new URL("../workers/scope.worker.ts", import.meta.url), { type: "module" });
    worker.current = w;
    w.onmessage = (ev: MessageEvent<ScopeOut>) => {
      const m = ev.data;
      if (m.type === "error") {
        setSim({ hex, simT: 0, locked: false, error: m.message });
        return;
      }
      frame.current = m;
      setSim((p) => ({ ...(p.hex === hex ? p : { hex, error: null }), simT: m.simT, locked: m.trigLevel != null }));
      cancelAnimationFrame(raf.current);
      raf.current = requestAnimationFrame(() => {
        const ctx = canvas.current?.getContext("2d");
        if (!ctx || !colors.current) return;
        drawScope(ctx, size.current.w, size.current.h, size.current.dpr, colors.current, frame.current, windowRef.current, V_MIN, V_MAX, labelsRef.current);
      });
    };
    const load: ScopeIn = {
      type: "load",
      hex,
      clockHz: F_CPU_HZ,
      probe: cfg.probe,
      pwm: cfg.pwm,
      analog: cfg.analog,
      stages: cfg.stages,
      windowS: windowRef.current,
      vcc: 5,
    };
    w.postMessage(load);
    const onVis = () => w.postMessage({ type: "pause", paused: document.visibilityState === "hidden" || !scopeOnRef.current } satisfies ScopeIn);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      w.postMessage({ type: "stop" } satisfies ScopeIn);
      w.terminate();
      worker.current = null;
      frame.current = null;
      cancelAnimationFrame(raf.current);
    };
  }, [hex, cfg]);

  // i2c_peripheral: a still frame of the verifier's modelled output (nothing runs live: the host drives no pin)
  useEffect(() => {
    if (!i2c || !i2c.t.length) return;
    frame.current = { ta: Float64Array.from(i2c.t, (x) => x / 1000), va: Float64Array.from(i2c.v), tp: new Float64Array(0), vp: new Float64Array(0) };
    labelsRef.current = { analog: i2c.label, digital: i2c.analog ? "PWM pin: none (port-pin DAC)" : "Host pins: none driven (I²C only)" };
    const ctx = canvas.current?.getContext("2d");
    if (ctx && colors.current) drawScope(ctx, size.current.w, size.current.h, size.current.dpr, colors.current, frame.current, windowRef.current, V_MIN, V_MAX, labelsRef.current);
    return () => {
      frame.current = null;
    };
  }, [i2c]);

  // pause / resume the simulation; the readouts are the verifier's and don't change
  useEffect(() => {
    scopeOnRef.current = scopeOn;
    worker.current?.postMessage({ type: "pause", paused: !scopeOn } satisfies ScopeIn);
  }, [scopeOn, hex]);

  // stop automatically a while after it starts, so the page doesn't simulate forever
  useEffect(() => {
    if (!hex || !scopeOn) return;
    const id = setTimeout(() => setLive({ hex, on: false, auto: true }), AUTO_STOP_MS);
    return () => clearTimeout(id);
  }, [hex, scopeOn]);

  // readouts settle shortly after the simulator starts
  useEffect(() => {
    if (!settleKey) return;
    const id = setTimeout(() => setSettledKey(settleKey), 420);
    return () => clearTimeout(id);
  }, [settleKey]);

  useEffect(() => {
    if (i2c) return;
    labelsRef.current = cfg ? { analog: cfg.label.main, digital: cfg.label.lane } : { analog: "Output", digital: "PWM pin" };
  }, [cfg, i2c]);

  const verdict = report ? (report.pass ? "PASS" : "FAIL") : null;
  return (
    <div className={styles.panel}>
      <header className={styles.head}>
        {cfg ? (
          <span className={styles.wave} title={`plan/v1: ${state.plan?.strategy}`}>
            <span className={styles.waveShape}>{SHAPE_LABEL[cfg.shape] ?? cfg.shape}</span>
            <span className={styles.waveFreq}>{fmtFreq(cfg.freqHz)}</span>
            <span className={styles.waveDomain}>{cfg.analog ? "analog, RC node" : "digital, pin"}</span>
          </span>
        ) : i2c ? (
          <span className={styles.wave} title="plan/v1: i2c_peripheral">
            <span className={styles.waveShape}>{SHAPE_LABEL[i2c.shape] ?? i2c.shape}</span>
            <span className={styles.waveFreq}>{fmtFreq(i2c.freqHz)}</span>
            <span className={styles.waveDomain}>{i2c.analog ? "analog, resistor DAC" : "digital, modelled from the datasheet"}</span>
          </span>
        ) : (
          <span className={styles.wave} data-empty="">
            Scope
          </span>
        )}
        <span className={styles.scale} aria-hidden="true">
          {fmtTime(windowS / DIV_X)}/div · {((V_MAX - V_MIN) / DIV_Y).toFixed(0)} V/div
          {hex && !i2c ? (
            <span className={styles.trig} data-locked={cur.locked || undefined} title={cur.locked ? "Triggered on a rising edge" : "No edge to lock on: free-running"}>
              {!scopeOn ? "Stopped" : cur.locked ? "Trig'd ↑" : "Auto"}
            </span>
          ) : null}
        </span>
        {hex && !i2c ? (
          <button
            type="button"
            className={styles.runStop}
            data-on={scopeOn || undefined}
            onClick={() => setLive({ hex, on: !scopeOn, auto: false })}
            aria-label={scopeOn ? "Stop the live simulation" : "Run the live simulation again"}
            title={scopeOn ? "Stop the live simulation" : live.auto ? `Stopped after ${AUTO_STOP_MS / 1000} s. Run it again` : "Run the live simulation"}
          >
            {scopeOn ? <Pause size={13} strokeWidth={2} aria-hidden="true" /> : <Play size={13} strokeWidth={2} aria-hidden="true" />}
            {scopeOn ? "Stop" : "Run"}
          </button>
        ) : null}
        {verdict ? (
          <span key={`${result!.attempt}-${verdict}`} className={styles.verdict} data-verdict={verdict} role="status" title={report!.verifier}>
            <span className={styles.led} aria-hidden="true" />
            {verdict === "PASS" ? "Verified" : "Failed"}
          </span>
        ) : null}
        <ExpandButton panel="scope" expanded={expanded} onExpand={onExpand} className={styles.tool} />
      </header>
      <div className={styles.screen}>
        <div className={styles.plot} ref={wrap}>
          <canvas ref={canvas} className={styles.canvas} role="img" aria-label={hex && cfg ? `Live scope: ${cfg.shape} on ${cfg.label.main}` : i2c && report ? `Modelled output: ${i2c.label}` : "Scope idle"} />
          {!hex ? (
            <p className={styles.idle}>
              {state.compile && !state.compile.build.ok
                ? "Nothing to run: the firmware did not compile"
                : state.status === "running"
                  ? "Starts when the verifier reports"
                  : state.status === "stopped"
                    ? "No firmware yet: see the reason on the left"
                    : state.status === "error"
                      ? "The run stopped before a HEX was verified"
                      : "Your verified waveform runs here, live"}
            </p>
          ) : null}
          {cur.error ? (
            <p className={styles.idle} role="alert">
              Simulator stopped: {cur.error}. Run again to reload the HEX.
            </p>
          ) : null}
        </div>
        <div className={styles.readouts} title={report ? `verify/v1 · attempt ${result!.attempt} · ${report.verifier} · ${report.signal_contract.circuit_model} · live sim t ${(cur.simT * 1000).toFixed(0)} ms` : undefined}>
          <div className={styles.panelRow} role="group" aria-label="Signal measurements">
            {chips.signal.map((m) => (
              <Readout key={m.name} m={m} settled={settled} />
            ))}
          </div>
          <div className={styles.panelRow} role="group" aria-label="Carrier and timing">
            {chips.global.map((m) => (
              <Readout key={m.name} m={m} settled={settled} />
            ))}
          </div>
          {report && !report.pass ? (
            <p className={styles.why}>
              <span className={styles.whyCode}>{report.failure_class}</span>{" "}
              {report.metrics
                .filter((m) => !m.pass)
                .map((m) => `${m.name} ${m.measured ?? "n/a"} (gate ${m.gate})`)
                .join("; ")}
            </p>
          ) : null}
          {cfg?.assumedFilter ? <p className={styles.note}>Assumed external filter (1 kΩ + 100 nF), not on the schematic.</p> : null}
          {i2c && report ? (
            <p className={styles.note}>{i2c.note}</p>
          ) : null}
        </div>
      </div>
    </div>
  );
}
