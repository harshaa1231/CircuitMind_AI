// @circuitmind/simverify: one engine for the browser Worker and the Node CLI (SIMVERIFY_SPEC.md).
export { parseHex, HexError, FLASH_BYTES } from './hex.js';
export { TARGETS, targetFor, type Target } from './targets.js';
export { runSim, F_CPU, MAX_MS, type Trace } from './sim.js';
export { analogMetrics, digitalMetrics, median, roundHalfEven, type Metrics } from './metrics.js';
export { verify, simMs, VERIFIER, type Plan, type Spec, type Report } from './verify.js';
export { runI2c, verifyI2c, simMsI2c, type I2cPlan, type I2cTrace } from './i2c.js';
export { runDac, verifyDac, simMsDac, type DacPlan, type DacTrace } from './dac.js';
