"use client";

import { useState } from "react";
import { FileText, ScanText } from "lucide-react";
import { usePrefs } from "@/components/providers";
import { api, ApiError } from "@/lib/api";
import { readImageText } from "@/lib/ocr";
import { Badge, Button, Modal, Textarea } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import type { FileObject } from "@/lib/types";

const SOURCE: Record<string, string> = { "pdf-text": "Read from PDF", "device-ocr": "Read on this device (OCR)", typed: "Typed by staff" };

/**
 * Doctors and nurses: read a report's text without any AI service. Photos are read by Tesseract on this device;
 * scanned PDFs (no text layer) are typed in. The text is checked by the person before it is saved, then the
 * lab reader turns it into values on the note and the doctor's brief is redone.
 */
export function ReportReader({ file, onSaved }: { file: FileObject; onSaved: (f: FileObject) => void }) {
  const { tr } = usePrefs();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(file.text ?? "");
  const [progress, setProgress] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [engine, setEngine] = useState<"device-ocr" | "typed">("typed");
  const isImage = file.content_type.startsWith("image/") && file.content_type !== "image/svg+xml";

  async function ocr() {
    if (!file.url) return;
    setProgress(0);
    try {
      const r = await readImageText(file.url, (p) => setProgress(p));
      setText(r.text.trim());
      setEngine("device-ocr");
      if (r.confidence < 60) toast(tr("Low OCR confidence — check every value against the image"), "error");
    } catch (e) {
      toast(e instanceof Error ? tr(e.message) : tr("Could not read the report"), "error");
    } finally {
      setProgress(null);
    }
  }

  async function save() {
    setBusy(true);
    try {
      const f = await api.saveReportText(file.id, text, engine);
      onSaved(f);
      setOpen(false);
      toast(tr("Report values added to the note"));
    } catch (e) {
      toast(e instanceof ApiError ? tr(e.message) : tr("Failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  if (file.kind !== "report" || file.purged_at) return null;
  return (
    <>
      {file.text_source ? (
        <button type="button" onClick={() => setOpen(true)} className="mt-1 block">
          <Badge tone="rout">{tr(SOURCE[file.text_source] ?? "Text read")}</Badge>
        </button>
      ) : (
        <Button size="sm" variant="secondary" className="mt-1" icon={<ScanText className="size-3.5" />} onClick={() => setOpen(true)}>
          {tr("Read report text")}
        </Button>
      )}
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title={tr("Report text")}
        subtitle={tr("Read on this device — no AI, nothing sent to another service. Check the text against the report before saving.")}
        size="lg"
        footer={
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="ghost" onClick={() => setOpen(false)}>{tr("Cancel")}</Button>
            <Button variant="teal" loading={busy} disabled={text.trim().length < 3} onClick={save}>{tr("Save values to the note")}</Button>
          </div>
        }
      >
        <div className="space-y-3">
          {isImage && (
            <Button variant="secondary" icon={<ScanText className="size-4" />} loading={progress !== null} onClick={ocr}>
              {progress !== null ? tr("Reading… {p}%", { p: Math.round(progress * 100) }) : tr("Read the photo (OCR)")}
            </Button>
          )}
          {!isImage && !file.text && (
            <p className="flex items-center gap-2 text-sm text-muted">
              <FileText className="size-4" /> {tr("This PDF has no text layer (a scan). Type the values as printed, one per line — e.g. Haemoglobin 9.4 g/dL.")}
            </p>
          )}
          <Textarea
            rows={10}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              if (engine !== "device-ocr" || !text) setEngine("typed");
            }}
            placeholder={tr("Haemoglobin 9.4 g/dL 12-15\nPlatelets 96,000 /µL\nFasting blood sugar 310 mg/dL")}
            className="font-mono text-xs"
          />
        </div>
      </Modal>
    </>
  );
}
