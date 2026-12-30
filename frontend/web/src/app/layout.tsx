import type { Metadata, Viewport } from "next";
import { headers } from "next/headers";
import Script from "next/script";
import { Host_Grotesk, JetBrains_Mono } from "next/font/google";
import "./tokens.css";
import "./globals.css";

// Host Grotesk + JetBrains Mono: taste-skill pairing for software ("calm, precise")
const sans = Host_Grotesk({ subsets: ["latin"], variable: "--font-ui-sans", display: "swap" });
const mono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-ui-mono", display: "swap" });

export const metadata: Metadata = {
  title: "CircuitMind",
  description: "Schematic, datasheet and one sentence in; verified Arduino waveform firmware out.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#121316" },
    { media: "(prefers-color-scheme: light)", color: "#f4f5f7" },
  ],
};

export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  // per-request CSP nonce from src/proxy.ts; the stored-theme script is a file, never inline HTML
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <html lang="en" data-theme="light" className={`${sans.variable} ${mono.variable}`} suppressHydrationWarning>
      <head>
        <Script id="cm-theme" src="/theme.js" strategy="beforeInteractive" nonce={nonce} />
      </head>
      <body>{children}</body>
    </html>
  );
}
