// OC function → simulator target (SIMVERIFY_SPEC.md §1; BACKEND_SPEC.md §5.2).
// Checked against avr8js 0.21.1 timer configs: timer1Config.OCRA 0x88, OCRB 0x8a; timer2Config.OCRA 0xb3,
// OCRB 0xb4; ovfInterrupt (vector word) 0x1a (TIMER1) and 0x12 (TIMER2).
export interface Target { port: 'B' | 'C' | 'D'; bit: number; ocrAddr: number; ovfVectorWord: number }

export const TARGETS: Record<string, Target> = {
  OC1A: { port: 'B', bit: 1, ocrAddr: 0x88, ovfVectorWord: 0x1a },
  OC1B: { port: 'B', bit: 2, ocrAddr: 0x8a, ovfVectorWord: 0x1a },
  OC2A: { port: 'B', bit: 3, ocrAddr: 0xb3, ovfVectorWord: 0x12 },
  OC2B: { port: 'D', bit: 3, ocrAddr: 0xb4, ovfVectorWord: 0x12 },
};

export function targetFor(func: string): Target {
  const t = TARGETS[func];
  if (!t) throw new Error(`no simulator target for ${func}`);
  return t;
}
