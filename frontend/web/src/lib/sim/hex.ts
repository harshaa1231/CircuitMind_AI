/** Intel HEX -> flash image (Uint16 words, little-endian) for avr8js. */
export function loadHex(hex: string, flashBytes = 0x8000): Uint16Array {
  const bytes = new Uint8Array(flashBytes);
  let base = 0;
  for (const raw of hex.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line.startsWith(":")) continue;
    const len = parseInt(line.slice(1, 3), 16);
    const addr = parseInt(line.slice(3, 7), 16);
    const type = parseInt(line.slice(7, 9), 16);
    if (type === 0x00) {
      for (let i = 0; i < len; i++) {
        bytes[base + addr + i] = parseInt(line.slice(9 + i * 2, 11 + i * 2), 16);
      }
    } else if (type === 0x02) {
      base = parseInt(line.slice(9, 13), 16) << 4;
    } else if (type === 0x04) {
      base = parseInt(line.slice(9, 13), 16) << 16;
    } else if (type === 0x01) {
      break;
    }
  }
  return new Uint16Array(bytes.buffer);
}
