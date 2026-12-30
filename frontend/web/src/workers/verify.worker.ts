/// <reference lib="webworker" />
// simverify in a Web Worker: the backend's own simulator + verifier (SIMVERIFY_SPEC.md §7), the same engine as
// the Node CLI. It, not the UI, produces verify/v1: the UI only displays the report.
import "@circuitmind/simverify/worker";
