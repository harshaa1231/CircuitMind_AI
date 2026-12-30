"use client";

import { Moon, Sun } from "lucide-react";
import Link from "next/link";
import { useSyncExternalStore } from "react";
import type { Server, Tab } from "./Workbench";
import styles from "./TopBar.module.css";

function subscribeTheme(cb: () => void) {
  const mo = new MutationObserver(cb);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => mo.disconnect();
}

function readTheme(): "dark" | "light" {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

const SERVER_TEXT: Record<Server, { label: string; title: string }> = {
  checking: { label: "Connecting", title: "Reaching the CircuitMind server" },
  online: { label: "Live", title: "The CircuitMind server plans, writes and compiles; saved answers come back instantly" },
  offline: { label: "Offline: saved demo runs", title: "The server can't be reached. The demo boards' saved runs still work, simulated in this browser; your own schematic or request needs the server." },
};

export function TopBar(props: { server: Server; page: Tab; owner?: boolean }) {
  const theme = useSyncExternalStore(subscribeTheme, readTheme, () => "light" as const);
  const s = SERVER_TEXT[props.server];

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("cm-theme", next);
    } catch {
      /* storage unavailable: theme still applies for this session */
    }
  };

  return (
    <header className={styles.bar}>
      <div className={styles.mark}>
        <span className={styles.glyph} aria-hidden="true" />
        <span className={styles.word}>CircuitMind</span>
      </div>
      <nav className={styles.nav} aria-label="Pages">
        <Link href="/" className={styles.navLink} aria-current={props.page === "live" ? "page" : undefined}
          title="Your schematic, your datasheet, your requirement: read, planned, written, compiled and simulated now">
          Live: your schematic
        </Link>
        <Link href="/demo" className={styles.navLink} aria-current={props.page === "demo" ? "page" : undefined}
          title="A separate page: six demo boards with ready-made requests (saved model output, simulated again in your browser)">
          Demo boards
        </Link>
      </nav>
      <div className={styles.right}>
        <span className={styles.server} data-server={props.server} role="status"
          title={props.owner ? `${s.title}. Owner budget: this tab's live runs don't count against the public daily cap.` : s.title}>
          <span className={styles.led} aria-hidden="true" />
          {s.label}
          {props.owner && props.server === "online" ? <span className={styles.ownerTag}>owner budget</span> : null}
        </span>
        <button
          type="button"
          className={styles.icon}
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
        >
          {theme === "dark" ? <Sun size={14} strokeWidth={1.5} /> : <Moon size={14} strokeWidth={1.5} />}
        </button>
      </div>
    </header>
  );
}
