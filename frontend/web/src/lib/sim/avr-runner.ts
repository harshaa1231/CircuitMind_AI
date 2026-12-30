import {
  AVRIOPort,
  AVRTimer,
  CPU,
  avrInstruction,
  portBConfig,
  portCConfig,
  portDConfig,
  timer0Config,
  timer1Config,
  timer2Config,
} from "avr8js";
import { loadHex } from "./hex";
import type { Edge } from "./rc";
import type { OcrWrite, PwmClock } from "./writelog";

export type PortName = "B" | "C" | "D";

export interface ProbeTarget {
  port: PortName;
  bit: number;
}

export interface RunnerOptions {
  hex: string;
  clockHz: number;
  probe: ProbeTarget;
  /** input pin driven by the simulated push-button (idle high, pull-up) */
  button?: ProbeTarget;
  /** interrupt vector word address to time, e.g. 0x1a for TIMER1_OVF */
  isrVector?: number;
  /** log writes to this compare register, e.g. { timer: "Timer1", oc: "OC1A", top: 255 } (TOP from plan/v1) */
  pwm?: { timer: string; oc: string; top: number };
}

const TIMERS = { Timer0: timer0Config, Timer1: timer1Config, Timer2: timer2Config } as const;

/**
 * Runs a compiled HEX on avr8js and records every level change of the probed
 * pin with its exact CPU cycle. This is the same engine the backend uses, so
 * the live view replays what the verifier measured.
 */
export class AvrRunner {
  readonly cpu: CPU;
  readonly clockHz: number;
  private ports: Record<PortName, AVRIOPort>;
  private pending: Edge[] = [];
  level: 0 | 1 = 0;
  private isrVector?: number;
  private isrStart = -1;
  private isrSp = 0;
  isrMaxCycles = 0;
  isrCount = 0;
  private button?: ProbeTarget;
  private releaseAt = -1;
  /** every write the firmware made to the PWM compare register */
  readonly ocrLog: OcrWrite[] = [];
  /** the PWM timer's current clock (replaced whenever the sketch changes the prescaler) */
  pwmClock: PwmClock | null = null;

  constructor(opts: RunnerOptions) {
    this.clockHz = opts.clockHz;
    this.cpu = new CPU(loadHex(opts.hex));
    new AVRTimer(this.cpu, timer0Config);
    new AVRTimer(this.cpu, timer1Config);
    new AVRTimer(this.cpu, timer2Config);
    this.ports = {
      B: new AVRIOPort(this.cpu, portBConfig),
      C: new AVRIOPort(this.cpu, portCConfig),
      D: new AVRIOPort(this.cpu, portDConfig),
    };
    this.isrVector = opts.isrVector;
    if (opts.pwm) this.hookPwm(opts.pwm.timer, opts.pwm.oc, opts.pwm.top);
    this.button = opts.button;
    if (this.button) this.ports[this.button.port].setPin(this.button.bit, true);
    const mask = 1 << opts.probe.bit;
    this.ports[opts.probe.port].addListener((value) => {
      const v = (value & mask ? 1 : 0) as 0 | 1;
      if (v !== this.level) {
        this.level = v;
        this.pending.push({ t: this.cpu.cycles / this.clockHz, v });
      }
    });
  }

  /**
   * Wrap the timer's own write hooks (they still run) to record OCR writes and
   * the cycle the timer clock starts. Addresses and dividers come from the
   * simulator's own timer configs.
   */
  private hookPwm(timer: string, oc: string, top: number) {
    const cfg = TIMERS[timer as keyof typeof TIMERS];
    if (!cfg) throw new Error(`no simulator timer for ${timer}`);
    const ocr = oc.endsWith("A") ? cfg.OCRA : cfg.OCRB;
    const hooks = this.cpu.writeHooks;
    const prevOcr = hooks[ocr];
    hooks[ocr] = (value, old, addr, mask) => {
      this.ocrLog.push({ cycle: this.cpu.cycles, value });
      return prevOcr ? prevOcr(value, old, addr, mask) : false;
    };
    const prevB = hooks[cfg.TCCRB];
    hooks[cfg.TCCRB] = (value, old, addr, mask) => {
      const cs = value & 7;
      const divider = (cfg.dividers as unknown as Record<number, number>)[cs];
      // follow the LATEST clock select: Arduino's init() starts Timer1/Timer2 at /64 (CS11 then CS10) before the
      // sketch's setup() assigns its own prescaler; locking onto the first write rebuilt every pulse 8-64x too long
      if (cs && divider && (!this.pwmClock || this.pwmClock.prescaler !== divider)) {
        this.pwmClock = { startCycle: this.cpu.cycles, prescaler: divider, top };
      }
      return prevB ? prevB(value, old, addr, mask) : false;
    };
  }

  /** Drop OCR writes older than `cycle` (callers keep only what they still need). */
  trimLog(beforeIndex: number) {
    if (beforeIndex > 0) this.ocrLog.splice(0, beforeIndex);
  }

  get time(): number {
    return this.cpu.cycles / this.clockHz;
  }

  /** Press the shape button for `holdSeconds` of simulated time. */
  pressButton(holdSeconds = 0.03) {
    if (!this.button) return;
    this.ports[this.button.port].setPin(this.button.bit, false);
    this.releaseAt = this.cpu.cycles + Math.round(holdSeconds * this.clockHz);
  }

  /** Execute until the CPU clock reaches `tEnd` seconds. Returns new edges. */
  runUntil(tEnd: number): Edge[] {
    const cpu = this.cpu;
    const endCycles = Math.round(tEnd * this.clockHz);
    const vec = this.isrVector;
    while (cpu.cycles < endCycles) {
      avrInstruction(cpu);
      cpu.tick();
      if (vec !== undefined) {
        if (this.isrStart < 0) {
          if (cpu.pc === vec) {
            this.isrStart = cpu.cycles;
            this.isrSp = cpu.dataView.getUint16(93, true);
          }
        } else if (cpu.dataView.getUint16(93, true) === this.isrSp + 2) {
          const n = cpu.cycles - this.isrStart;
          if (n > this.isrMaxCycles) this.isrMaxCycles = n;
          this.isrCount++;
          this.isrStart = -1;
        }
      }
      if (this.releaseAt >= 0 && cpu.cycles >= this.releaseAt && this.button) {
        this.ports[this.button.port].setPin(this.button.bit, true);
        this.releaseAt = -1;
      }
    }
    const out = this.pending;
    this.pending = [];
    return out;
  }
}
