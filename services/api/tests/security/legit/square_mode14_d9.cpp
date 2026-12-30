// Digital square on D9: Timer1 mode 14 (Fast PWM, TOP=ICR1), prescaler 1.
// f = 16e6 / (1 * (1 + ICR1)); ICR1 = 15999 -> 1000 Hz. Duty = (OCR1A + 1) / (ICR1 + 1); OCR1A = 7999 -> 50%.
#include <Arduino.h>
void setup() {
  DDRB |= _BV(DDB1);
  TCCR1A = 0; TCCR1B = 0;                       // clear what init() left (WGM10, prescaler 64)
  ICR1 = 15999;
  OCR1A = 7999;
  TCCR1A = _BV(COM1A1) | _BV(WGM11);            // non-inverting, WGM 14 low bits
  TCCR1B = _BV(WGM13) | _BV(WGM12) | _BV(CS10); // WGM 14 high bits, prescaler 1
}
void loop() {}
