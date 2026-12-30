// Intel HEX → 32 KB program memory (SIMVERIFY_SPEC.md §1; SECURITY.md §4.5).
// Every record is validated: ':' start, hex digits only, length matches, checksum, type ∈ {00, 01},
// address + length ≤ 32768. Anything else is rejected, so a malicious HEX can't write outside program memory.
export const FLASH_BYTES = 0x8000;

export class HexError extends Error {}

export function parseHex(text: string): Uint16Array {
  const bytes = new Uint8Array(FLASH_BYTES);
  let sawEof = false;
  const lines = text.split(/\r?\n/);
  for (let ln = 0; ln < lines.length; ln++) {
    const line = lines[ln].trim();
    if (line === '') continue;
    if (sawEof) throw new HexError(`line ${ln + 1}: data after EOF record`);
    if (line[0] !== ':' || !/^:[0-9A-Fa-f]+$/.test(line) || line.length % 2 !== 1 || line.length < 11)
      throw new HexError(`line ${ln + 1}: not an Intel HEX record`);
    const rec = new Uint8Array((line.length - 1) / 2);
    for (let i = 0; i < rec.length; i++) rec[i] = parseInt(line.substr(1 + 2 * i, 2), 16);
    const n = rec[0], addr = (rec[1] << 8) | rec[2], type = rec[3];
    if (rec.length !== n + 5) throw new HexError(`line ${ln + 1}: length mismatch`);
    let sum = 0;
    for (const b of rec) sum = (sum + b) & 0xff;
    if (sum !== 0) throw new HexError(`line ${ln + 1}: bad checksum`);
    if (type === 0x01) { sawEof = true; continue; }
    if (type !== 0x00) throw new HexError(`line ${ln + 1}: record type ${type.toString(16).padStart(2, '0')} not allowed`);
    if (addr + n > FLASH_BYTES) throw new HexError(`line ${ln + 1}: address 0x${addr.toString(16)} + ${n} beyond 32 KB`);
    bytes.set(rec.subarray(4, 4 + n), addr);
  }
  if (!sawEof) throw new HexError('missing EOF record');
  return new Uint16Array(bytes.buffer);
}
