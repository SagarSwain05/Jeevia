/**
 * Report OCR on the staff member's own device — no AI service, nothing sent to a third party.
 * Tesseract (WebAssembly) is loaded from the jsDelivr CDN only when a doctor or nurse asks to read a report;
 * the English model (~10 MB) is cached by the browser after the first use.
 */

const SRC = "https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js";

type Worker = { recognize: (img: Blob) => Promise<{ data: { text: string; confidence: number } }>; terminate: () => Promise<unknown> };
type TesseractGlobal = { createWorker: (lang: string, oem?: number, opts?: { logger?: (m: { status: string; progress: number }) => void }) => Promise<Worker> };

let loading: Promise<TesseractGlobal> | null = null;

function load(): Promise<TesseractGlobal> {
  const w = window as unknown as { Tesseract?: TesseractGlobal };
  if (w.Tesseract) return Promise.resolve(w.Tesseract);
  if (!loading)
    loading = new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = SRC;
      s.async = true;
      s.crossOrigin = "anonymous";
      s.onload = () => (w.Tesseract ? resolve(w.Tesseract) : reject(new Error("OCR engine failed to start")));
      s.onerror = () => {
        loading = null;
        reject(new Error("Could not load the OCR engine — check the internet connection"));
      };
      document.head.appendChild(s);
    });
  return loading;
}

/** Read the text of an image report. `onProgress` gets 0–1. */
export async function readImageText(url: string, onProgress?: (p: number, status: string) => void): Promise<{ text: string; confidence: number }> {
  const res = await fetch(url);
  if (!res.ok) throw new Error("Could not open the report image");
  const blob = await res.blob();
  const T = await load();
  const worker = await T.createWorker("eng", 1, { logger: (m) => onProgress?.(m.progress ?? 0, m.status) });
  try {
    const { data } = await worker.recognize(blob);
    return { text: data.text, confidence: data.confidence };
  } finally {
    worker.terminate().catch(() => {});
  }
}
