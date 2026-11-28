"use client";

import { useState } from "react";
import { Printer, ScrollText } from "lucide-react";
import { usePrefs } from "@/components/providers";
import { api } from "@/lib/api";
import { Button, Card, CardHeader, Segmented } from "@/components/ui";
import type { PatientSummary } from "@/lib/types";

const LANGS = [
  { value: "en", label: "English" },
  { value: "hi", label: "हिन्दी" },
  { value: "or", label: "ଓଡ଼ିଆ" },
] as const;

/** The patient's own summary (what they told us, what happens next, when to call for help) in their language. */
export function PatientSummaryCard({ summary, encounterId, switchable = false, className }: { summary: PatientSummary; encounterId: string; switchable?: boolean; className?: string }) {
  const { tr } = usePrefs();
  const [s, setS] = useState(summary);
  const [lang, setLang] = useState(summary.language);
  return (
    <Card className={className}>
      <CardHeader
        icon={<ScrollText className="size-4" />}
        title={s.title}
        subtitle={switchable ? tr("For the patient — print or read aloud in their language") : undefined}
        action={
          switchable ? (
            <div className="flex items-center gap-2 print:hidden">
              <Segmented
                value={lang as "en" | "hi" | "or"}
                onChange={async (l) => {
                  setLang(l);
                  try {
                    setS(await api.patientSummary(encounterId, l));
                  } catch {
                    setLang(s.language);
                  }
                }}
                options={LANGS.map((l) => ({ value: l.value, label: l.label }))}
              />
              <Button size="sm" variant="ghost" icon={<Printer className="size-4" />} onClick={() => window.print()} aria-label={tr("Print")} />
            </div>
          ) : undefined
        }
      />
      <div className="space-y-3 px-4 pb-4" lang={s.language}>
        {s.sections.map((sec) => (
          <section key={sec.title}>
            <h4 className="text-sm font-semibold text-ink">{sec.title}</h4>
            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-ink-2">
              {sec.items.map((it, i) => (
                <li key={i}>{it}</li>
              ))}
            </ul>
          </section>
        ))}
        <p className="text-xs text-muted">{s.note}</p>
      </div>
    </Card>
  );
}
