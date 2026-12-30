// Phase 0/1 spike: Timer1 8-bit fast PWM (WGM=5), prescaler 1 -> 62.5 kHz on D9 (PB1/OC1A),
// 32-bit DDS, 256-entry sine LUT in PROGMEM, OVF ISR writes OCR1AL.
#include <Arduino.h>
#include <avr/pgmspace.h>

static const uint8_t SINE[256] PROGMEM = {
// LUT-BEGIN
// sine table, 256 entries, clamped to 1..254 (see ARCHITECTURE.md)
128,131,134,137,140,143,146,149,152,155,158,162,165,167,170,173,
176,179,182,185,188,190,193,196,198,201,203,206,208,211,213,215,
218,220,222,224,226,228,230,232,234,235,237,238,240,241,243,244,
245,246,248,249,250,250,251,252,253,253,254,254,254,254,254,254,
254,254,254,254,254,254,254,253,253,252,251,250,250,249,248,246,
245,244,243,241,240,238,237,235,234,232,230,228,226,224,222,220,
218,215,213,211,208,206,203,201,198,196,193,190,188,185,182,179,
176,173,170,167,165,162,158,155,152,149,146,143,140,137,134,131,
128,124,121,118,115,112,109,106,103,100,97,93,90,88,85,82,
79,76,73,70,67,65,62,59,57,54,52,49,47,44,42,40,
37,35,33,31,29,27,25,23,21,20,18,17,15,14,12,11,
10,9,7,6,5,5,4,3,2,2,1,1,1,1,1,1,
1,1,1,1,1,1,1,2,2,3,4,5,5,6,7,9,
10,11,12,14,15,17,18,20,21,23,25,27,29,31,33,35,
37,40,42,44,47,49,52,54,57,59,62,65,67,70,73,76,
79,82,85,88,90,93,97,100,103,106,109,112,115,118,121,124
// LUT-END
};

volatile uint32_t phase = 0;
volatile uint32_t tuning = 68719477UL;  // 1000 Hz at 62500 Hz update rate

ISR(TIMER1_OVF_vect) {
  phase += tuning;
  OCR1AL = pgm_read_byte(&SINE[(uint8_t)(phase >> 24)]);
}

void setup() {
  DDRB |= _BV(DDB1);                       // D9 as output, required for OC1A to reach the pin
  cli();
  TCCR1A = _BV(COM1A1) | _BV(WGM10);       // assign (not OR): init() left WGM10 + prescaler 64
  TCCR1B = _BV(WGM12) | _BV(CS10);         // WGM=5 (8-bit fast PWM), prescaler 1
  OCR1A = 128;
  TIMSK1 = _BV(TOIE1);
  sei();
}

void loop() {}
