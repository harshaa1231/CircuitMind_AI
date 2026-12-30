/**
 * CPU clock for the live scope: the simulator engine's own constant (@circuitmind/simverify F_CPU, 16 MHz),
 * the same one the verifier converts cycles with. The product's scope is ATmega328P @ 16 MHz (README rule 6);
 * the backend gate blocks any board whose crystal isn't 16 MHz, so a run that reaches the scope has this clock.
 */
export { F_CPU as F_CPU_HZ } from "@circuitmind/simverify";
