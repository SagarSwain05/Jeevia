"use client";

import { useState } from "react";
import { RefreshCw, Sparkles } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useAsync, fmtDateTime } from "@/lib/hooks";
import { usePrefs } from "@/components/providers";
import { Badge, Button, Card, CardHeader } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import type { AiSummary } from "@/lib/types";

/** Doctor queue: how many briefs are ready / being made / out of date, and a button to refresh them in batches. */
export function SummaryBar({ scope, onDone }: { scope: "mine" | "facility"; onDone?: () => void }) {
  const { tr } = usePrefs();
  const { data, reload } = useAsync(() => api.summaryStatus(scope), [scope], { pollMs: 10_000 });
  const [busy, setBusy] = useState(false);
  if (!data || data.ready + data.pending + data.stale === 0) return null;
  async function run() {
    setBusy(true);
    try {
      await api.runSummaries(scope);
      toast(tr("Summaries are being prepared in batches"));
      setTimeout(() => {
        reload();
        onDone?.();
      }, 2500);
    } catch (e) {
      toast(e instanceof ApiError ? tr(e.message) : tr("Action failed"), "error");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card className="mb-4 flex flex-wrap items-center gap-3 px-4 py-3">
      <Sparkles className="size-4 text-teal-600" />
      <span className="text-sm font-semibold text-ink">{tr("Queue summaries")}</span>
      <Badge tone="rout">{tr("{n} ready", { n: data.ready })}</Badge>
      <Badge tone="semi">{tr("{n} pending", { n: data.pending })}</Badge>
      <Badge tone={data.stale ? "crit" : "neutral"}>{tr("{n} stale (record changed)", { n: data.stale })}</Badge>
      <span className="text-xs text-subtle">{data.provider === "anthropic" ? tr("AI briefs") : tr("Template briefs")}</span>
      <Button size="sm" variant="secondary" className="ml-auto" loading={busy || data.running} disabled={!data.pending && !data.stale} icon={<RefreshCw className="size-4" />} onClick={run}>
        {tr("Prepare summaries")}
      </Button>
    </Card>
  );
}

/** The brief beside the original record. Never a diagnosis; never changes urgency. */
export function SummaryCard({ s }: { s: AiSummary | null | undefined }) {
  const { tr } = usePrefs();
  if (!s) return null;
  return (
    <Card className={s.current ? "border-teal-200" : "border-amber-200"}>
      <CardHeader
        icon={<Sparkles className="size-4" />}
        title={tr("Pre-consultation brief")}
        subtitle={tr("Made from record version {v} · {m} · {t}", { v: s.source_version, m: s.model, t: fmtDateTime(s.created_at) })}
        action={s.current ? <Badge tone="rout">{tr("Up to date")}</Badge> : <Badge tone="semi">{tr("Stale — record changed since")}</Badge>}
      />
      <div className="space-y-2 px-4 pb-4">
        <p className="font-semibold text-ink">{s.short}</p>
        <dl className="grid gap-1.5 text-sm sm:grid-cols-[10rem_1fr]">
          {s.bullets.map((b, i) => (
            <div key={i} className="contents">
              <dt className="text-muted">{tr(b.label)}</dt>
              <dd className="text-ink-2">{b.text}</dd>
            </div>
          ))}
        </dl>
        <p className="text-xs text-subtle">{tr("A documentation helper made from the record below — check it against the original. It never sets urgency and is not a diagnosis.")}</p>
      </div>
    </Card>
  );
}
