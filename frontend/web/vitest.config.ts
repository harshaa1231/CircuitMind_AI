import { defineConfig } from "vitest/config";

// unit tests only; e2e/ is Playwright's
export default defineConfig({ test: { include: ["tests/**/*.test.ts"] }, resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } } });
