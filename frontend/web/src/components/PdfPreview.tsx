"use client";

import { useEffect, useRef, useState } from "react";
import styles from "./PdfPreview.module.css";

/** View-only first-page render of the user's schematic (pdf.js, lazy-loaded). */
export function PdfPreview({ bytes, name }: { bytes: ArrayBuffer; name: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [pages, setPages] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let destroy: (() => void) | undefined;
    (async () => {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
        // pdf.js transfers the buffer; give it a copy so the caller's bytes stay usable
        const task = pdfjs.getDocument({ data: new Uint8Array(bytes.slice(0)) });
        destroy = () => void task.destroy();
        const doc = await task.promise;
        if (cancelled) return;
        setPages(doc.numPages);
        const page = await doc.getPage(1);
        const cssW = box.current?.clientWidth ?? 480;
        const base = page.getViewport({ scale: 1 });
        const scale = (cssW / base.width) * Math.min(2, window.devicePixelRatio || 1);
        const vp = page.getViewport({ scale });
        const c = canvas.current;
        if (!c || cancelled) return;
        c.width = Math.floor(vp.width);
        c.height = Math.floor(vp.height);
        c.style.aspectRatio = `${vp.width} / ${vp.height}`;
        await page.render({ canvas: c, viewport: vp }).promise;
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not render this PDF.");
      }
    })();
    return () => {
      cancelled = true;
      destroy?.();
    };
  }, [bytes]);

  return (
    <figure className={styles.fig} ref={box}>
      {error ? (
        <p className={styles.err} role="alert">
          Preview unavailable: {error}
        </p>
      ) : (
        <canvas ref={canvas} className={styles.canvas} role="img" aria-label={`First page of ${name}`} />
      )}
      {pages && pages > 1 ? <figcaption className={styles.cap}>p.1 of {pages}</figcaption> : null}
    </figure>
  );
}
