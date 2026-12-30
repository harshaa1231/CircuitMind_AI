// As-you-type suggestions for the requirement box (Tab accepts the first). Pure and local: no model call, no network.
// Built from the vocabulary the planner understands (shape, frequency with units, duty, an output) and, once a board has
// been read in this tab, its real output names. Each suggestion is the WHOLE new text, so accepting it is one assignment.

export interface OutputName {
  name: string;
  smooth: boolean; // an RC-filtered net (sine/triangle/sawtooth possible), else a PWM pin
}

const SHAPES = ["sine", "square wave", "triangle", "sawtooth"];
const PINS = ["D3", "D9", "D10", "D11"];
const HAS_SHAPE = /\b(sine|square|triangle|sawtooth|saw|pwm|clock|beep|blink|tone)\b/i;
const HAS_FREQ = /\d\s*(k?hz)\b/i;
const HAS_OUTPUT = /\bon\s+\S+/i;

/** outputs worth offering, from a netlist the tab has read: signal nets that look like outputs, smooth first */
export function outputsFromNets(nets: { name: string; kind: string }[]): OutputName[] {
  const out = nets
    .filter((n) => n.kind === "signal" && /(OUT|AUDIO|WAVE|DAC|PWM|SIG)/i.test(n.name))
    .map((n) => ({ name: n.name, smooth: !/PWM/i.test(n.name) }));
  return out.sort((a, b) => Number(b.smooth) - Number(a.smooth)).slice(0, 4);
}

export function completions(text: string, outputs: OutputName[] = []): string[] {
  const smooth = outputs.find((o) => o.smooth)?.name;
  const targets = [...outputs.map((o) => o.name), ...PINS];
  if (!text.trim()) {
    return [
      `1 kHz sine on ${smooth ?? "D9"}`,
      "500 Hz square wave, 25% duty, on D9",
      `200 Hz triangle on ${smooth ?? "D10"}`,
    ];
  }
  const m = /(\S*)$/.exec(text);
  const last = m ? m[1] : "";
  const head = text.slice(0, text.length - last.length);
  const out: string[] = [];
  if (/^\d+(\.\d+)?$/.test(last)) {
    out.push(`${text} Hz`, `${text} kHz`);
  } else if (last) {
    const low = last.toLowerCase();
    if (low === "on") targets.forEach((t) => out.push(`${text} ${t}`));
    else {
      const vocab = [...SHAPES, "kHz", "Hz", "duty", ...targets.map((t) => `on ${t}`)];
      for (const v of vocab) {
        const cand = v.startsWith("on ") ? v.slice(3) : v;
        if (cand.toLowerCase().startsWith(low) && cand.toLowerCase() !== low) out.push(head + cand);
      }
    }
  } else {
    // the text ends with a space: offer the next missing part of a complete request
    if (!HAS_SHAPE.test(text)) SHAPES.forEach((sh) => out.push(text + sh));
    else if (!HAS_FREQ.test(text)) out.push(`${text}at 1 kHz`, `${text}at 200 Hz`);
    else if (!HAS_OUTPUT.test(text)) targets.forEach((t) => out.push(`${text}on ${t}`));
    else if (/square/i.test(text) && !/duty|%/i.test(text)) out.push(`${text.trimEnd()}, 50% duty`);
  }
  return [...new Set(out)].filter((s) => s !== text).slice(0, 3);
}
