// Per-request nonce CSP (SECURITY.md §4.4), Next.js 16 `proxy` convention (renamed from middleware).
// connect-src lists only this origin, the CircuitMind API and the build service (no other network access).
// Dev only: style-src is 'unsafe-inline' WITHOUT a nonce (browsers ignore 'unsafe-inline' once a nonce is present,
// and Next's dev overlay sets inline styles); production keeps the nonce.
import { NextRequest, NextResponse } from "next/server";

export function proxy(request: NextRequest) {
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const dev = process.env.NODE_ENV === "development";
  const api = process.env.NEXT_PUBLIC_CIRCUITMIND_API ?? "";
  const build = process.env.NEXT_PUBLIC_CIRCUITMIND_BUILD ?? "";
  const csp = `
    default-src 'self';
    script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""};
    style-src 'self' ${dev ? "'unsafe-inline'" : `'nonce-${nonce}'`};
    worker-src 'self' blob:;
    connect-src 'self' ${api} ${build};
    img-src 'self' data: blob:;
    font-src 'self';
    frame-src blob:;
    object-src 'none';
    base-uri 'none';
    form-action 'self';
    frame-ancestors 'none';
  `
    .replace(/\s{2,}/g, " ")
    .trim();
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  return response;
}

export const config = {
  matcher: [
    {
      source: "/((?!_next/static|_next/image|favicon.ico|demo/|pdf.worker.min.mjs|theme.js).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
