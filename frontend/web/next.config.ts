// Security headers (SECURITY.md §4.4); the nonce CSP is set per request in src/proxy.ts (Next.js 16 convention).
import path from "node:path";
import type { NextConfig } from "next";

// monorepo root: packages/simverify (the backend's simulator + verifier) lives outside this app
const REPO = path.join(__dirname, "../..");

const config: NextConfig = {
  poweredByHeader: false,
  turbopack: { root: REPO },
  outputFileTracingRoot: REPO,
  reactStrictMode: true,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};
export default config;
