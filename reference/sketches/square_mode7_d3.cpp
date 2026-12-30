// Digital square on D3: Timer2 mode 7 (Fast PWM, TOP = OCR2A), output on OC2B, prescaler 64.
// f = 16e6 / (64 * (1 + OCR2A)); OCR2A = 249 -> 1000 Hz. Duty = (OCR2B + 1) / (OCR2A + 1); OCR2B = 124 -> 50%.
#include <Arduino.h>
void setup() {
  DDRD |= _BV(DDD3);
  TCCR2A = 0; TCCR2B = 0;                        // clear what init() left (WGM20, prescaler 64)
  OCR2A = 249;                                   // TOP, written before the clock starts
  OCR2B = 124;
  TCCR2A = _BV(COM2B1) | _BV(WGM21) | _BV(WGM20); // non-inverting OC2B, WGM 7 low bits
  TCCR2B = _BV(WGM22) | _BV(CS22);               // WGM 7 high bit, prescaler 64 (Timer2: CS22 alone = /64)
}
void loop() {}
