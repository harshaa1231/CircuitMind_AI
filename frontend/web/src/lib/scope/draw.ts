/**
 * Mixed-signal scope renderer. Analog area on top (10 × 8 graticule, the
 * reconstructed RC output), a digital lane underneath for the raw PWM pin,
 * like an MSO or a logic analyser. Keeping the 62.5 kHz carrier in its own
 * lane stops it washing out the signal. One pass, no allocation per frame.
 */
export interface ScopeColors {
  major: string;
  minor: string;
  pwm: string;
  analog: string;
  ink3: string;
  font: string;
}

export interface ScopeFrame {
  ta: Float64Array;
  va: Float64Array;
  tp: Float64Array;
  vp: Float64Array;
  trigLevel?: number | null;
}

export interface ScopeLabels {
  analog: string;
  digital: string;
}

export const DIV_X = 10;
export const DIV_Y = 8;
/** fraction of the plot height used by the digital lane (incl. its gap) */
export const LANE = 0.16;

export function readColors(el: Element): ScopeColors {
  const cs = getComputedStyle(el);
  const v = (n: string) => cs.getPropertyValue(n).trim();
  return {
    major: v("--grid-major"),
    minor: v("--grid-minor"),
    pwm: v("--trace-pwm"),
    analog: v("--trace-analog"),
    ink3: v("--ink-3"),
    font: `500 11px ${v("--font-ui-sans") || "ui-sans-serif"}, ui-sans-serif, sans-serif`,
  };
}

export function drawScope(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  dpr: number,
  colors: ScopeColors,
  frame: ScopeFrame | null,
  windowS: number,
  vMin: number,
  vMax: number,
  labels: ScopeLabels,
) {
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const laneH = Math.round(h * LANE);
  const ah = h - laneH; // analog area height
  const laneTop = ah + 8;
  const laneBot = h - 4;

  // ── analog graticule ──
  const dx = w / DIV_X;
  const dy = ah / DIV_Y;
  ctx.lineWidth = 1;
  ctx.strokeStyle = colors.minor;
  ctx.beginPath();
  for (let i = 1; i < DIV_X; i++) {
    const x = Math.round(i * dx) + 0.5;
    ctx.moveTo(x, 0);
    ctx.lineTo(x, ah);
  }
  for (let j = 1; j < DIV_Y; j++) {
    const y = Math.round(j * dy) + 0.5;
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
  }
  ctx.stroke();
  ctx.strokeStyle = colors.major;
  ctx.beginPath();
  const cx = Math.round(w / 2) + 0.5;
  const cy = Math.round(ah / 2) + 0.5;
  ctx.moveTo(cx, 0);
  ctx.lineTo(cx, ah);
  ctx.moveTo(0, cy);
  ctx.lineTo(w, cy);
  for (let i = 0; i < DIV_X * 5; i++) {
    const x = Math.round((i * dx) / 5) + 0.5;
    ctx.moveTo(x, cy - 3);
    ctx.lineTo(x, cy + 3);
  }
  for (let j = 0; j < DIV_Y * 5; j++) {
    const y = Math.round((j * dy) / 5) + 0.5;
    ctx.moveTo(cx - 3, y);
    ctx.lineTo(cx + 3, y);
  }
  ctx.stroke();
  ctx.strokeRect(0.5, 0.5, w - 1, ah - 1);

  // ── digital lane: its own framed strip under the analog area ──
  ctx.strokeStyle = colors.minor;
  ctx.beginPath();
  for (let i = 1; i < DIV_X; i++) {
    const x = Math.round(i * dx) + 0.5;
    ctx.moveTo(x, laneTop);
    ctx.lineTo(x, laneBot);
  }
  ctx.stroke();
  ctx.strokeStyle = colors.major;
  ctx.strokeRect(0.5, laneTop + 0.5, w - 1, laneBot - laneTop - 1);

  // labels (drawn on canvas so they sit exactly on their channel)
  ctx.font = colors.font;
  ctx.textBaseline = "top";
  ctx.fillStyle = colors.analog;
  ctx.fillText(labels.analog, 8, 7);
  ctx.fillStyle = colors.pwm;
  ctx.textBaseline = "bottom";
  ctx.fillText(labels.digital, 8, laneTop - 2);

  if (!frame) return;
  const sx = w / windowS;
  const sy = ah / (vMax - vMin);
  const X = (t: number) => t * sx;
  const Y = (v: number) => ah - (v - vMin) * sy;
  const L = (v: number) => (v > 0 ? laneTop + 2 : laneBot - 2);

  // digital lane: the raw pin
  ctx.strokeStyle = colors.pwm;
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i < frame.tp.length; i++) {
    const x = Math.round(X(frame.tp[i])) + 0.5;
    const y = L(frame.vp[i]) + 0.5;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.stroke();

  // trigger-level marker at the left edge, like a bench scope (only when locked)
  if (frame.trigLevel != null) {
    const ty = Math.round(Y(frame.trigLevel));
    ctx.fillStyle = colors.analog;
    ctx.beginPath();
    ctx.moveTo(0, ty - 5);
    ctx.lineTo(7, ty);
    ctx.lineTo(0, ty + 5);
    ctx.closePath();
    ctx.fill();
  }

  // analog: the signal
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, w, ah);
  ctx.clip();
  ctx.strokeStyle = colors.analog;
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.beginPath();
  for (let i = 0; i < frame.ta.length; i++) {
    const x = X(frame.ta[i]);
    const y = Y(frame.va[i]);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.stroke();
  ctx.restore();
}
