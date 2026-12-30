/**
 * Write-log reconstruction of a Fast PWM 8-bit output.
 *
 * avr8js 0.21.1 mis-orders compare match and set-at-BOTTOM on the overflow
 * tick, so its *pin* can stay high for a whole period when OCR is small (the
 * cutoff depends on how late in the period the ISR writes OCR). Real silicon
 * doesn't do this: OCR is double-buffered and applied at BOTTOM
 * (DS40002061B Table 16-4 / 18-8, "Update of OCRx at BOTTOM").
 *
 * So the analog view is rebuilt from what the firmware *wrote*, not from the
 * emulated pin: for each PWM period the duty is the last OCR value written
 * before that period's BOTTOM; the pin is high for OCR+1 timer counts
 * (non-inverting, set at BOTTOM, clear on compare match), or the whole period
 * at OCR = TOP. This is the same model the verifier uses, so the live view and
 * the report cannot disagree. Raw pin edges are kept only for the PWM lane.
 */
import type { Edge } from "./rc";

export interface OcrWrite {
  cycle: number;
  value: number;
}

export interface PwmClock {
  /** CPU cycle at which the timer clock was started (CS bits ≠ 0) */
  startCycle: number;
  /** prescaler N */
  prescaler: number;
  /** TOP (plan/v1 timer.top; 255 for the 8-bit fast PWM the DDS strategy uses) */
  top: number;
}

/**
 * Incremental generator: call `advance(log, untilCycle)` repeatedly; it emits
 * ideal pin edges for every complete PWM period up to `untilCycle`.
 */
export class WriteLogPwm {
  private period = 0; // index of the next period to emit
  private logIdx = 0;
  private duty = 0; // buffered OCR (reset value 0)
  private level: 0 | 1 = 0;

  constructor(
    readonly clock: PwmClock,
    readonly clockHz: number,
  ) {}

  /**
   * Number of log entries already applied; the caller may drop them
   * (runner.trimLog) and must then call this again before the next advance.
   */
  consumed(): number {
    const n = this.logIdx;
    this.logIdx = 0;
    return n;
  }

  get periodCycles() {
    return (this.clock.top + 1) * this.clock.prescaler;
  }

  advance(log: OcrWrite[], untilCycle: number): Edge[] {
    const out: Edge[] = [];
    const P = this.periodCycles;
    for (;;) {
      const start = this.clock.startCycle + this.period * P;
      if (start + P > untilCycle) break;
      // OCR is double-buffered: the value in force is the last write before BOTTOM
      while (this.logIdx < log.length && log[this.logIdx].cycle < start) {
        this.duty = log[this.logIdx].value;
        this.logIdx++;
      }
      const t0 = start / this.clockHz;
      if (this.duty >= this.clock.top) {
        if (this.level !== 1) out.push({ t: t0, v: 1 });
        this.level = 1;
      } else {
        if (this.level !== 1) out.push({ t: t0, v: 1 });
        const tFall = (start + (this.duty + 1) * this.clock.prescaler) / this.clockHz;
        out.push({ t: tFall, v: 0 });
        this.level = 0;
      }
      this.period++;
    }
    return out;
  }
}
