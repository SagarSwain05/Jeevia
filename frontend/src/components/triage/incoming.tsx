"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowDownToLine, Check, Search } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useAsync, timeAgo } from "@/lib/hooks";
import { usePrefs, useSession } from "@/components/providers";
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, Spinner } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import { UrgencyBadge } from "./note";
import type { Referral } from "@/lib/types";

/**
 * Referrals sent to this facility, and opening any referral by the ID on the patient's letter. Accepting creates
 * today's visit under the same patient ID, re-runs triage and puts the patient in the queue (ahead of others at
 * the same urgency).
 */
export function IncomingReferrals() {
  const { tr } = usePrefs();
  const { user } = useSession();
  const router = useRouter();
  const { data, error, loading, reload } = useAsync(() => api.listReferrals("incoming"), [], { pollMs: 30_000 });
  const [code, setCode] = useState("");
  const [found, setFound] = useState<Referral | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function lookup() {
    setErr(null);
    setFound(null);
    try {
      setFound(await api.referralByCode(code));
    } catch (e) {
      setErr(e instanceof ApiError ? tr(e.message) : tr("Search failed"));
    }
  }

  async function accept(r: Referral) {
    if (!r.code) return;
    setBusy(r.id);
    try {
      const enc = await api.acceptReferral(r.code);
      toast(tr("Referral accepted — token {t}", { t: enc.token ?? "" }));
      reload();
      setFound(null);
      if (user?.role === "doctor") router.push(`/reviewer/case/${enc.id}`);
      else if (user?.role === "nurse") router.push(`/nurse/patient/${enc.id}`);
    } catch (e) {
      toast(e instanceof ApiError ? tr(e.message) : tr("Failed"), "error");
    } finally {
      setBusy(null);
    }
  }

  const row = (r: Referral) => (
    <li key={r.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-ink">
          {r.patient_name} <span className="font-mono text-xs font-normal text-muted">{r.patient_code}</span>
        </p>
        <p className="text-sm text-muted">
          {tr("From {f}", { f: r.from_facility_name ?? "—" })} · {tr(r.specialty)} · {r.reason}
        </p>
        <p className="text-xs text-subtle">
          {r.code} · {tr("by")} {r.created_by} · {timeAgo(r.created_at)}
          {r.to_department_code ? ` · ${r.to_department_code}` : ""}
        </p>
      </div>
      {r.urgency && <UrgencyBadge u={r.urgency} size="sm" />}
      {r.status === "accepted" ? (
        <Badge tone="rout">{tr("Accepted by {n}", { n: r.accepted_by ?? "" })}</Badge>
      ) : (
        <Button size="sm" icon={<Check className="size-4" />} loading={busy === r.id} onClick={() => accept(r)}>
          {tr("Accept & add to queue")}
        </Button>
      )}
    </li>
  );

  return (
    <div className="space-y-4">
      <Card className="p-4">
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            lookup();
          }}
        >
          <div className="relative flex-1">
            <Search className="absolute top-3 left-3 size-4 text-subtle" />
            <Input value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} placeholder="REF-XXXXXX" className="pl-9 font-mono" aria-label={tr("Referral ID")} />
          </div>
          <Button type="submit" disabled={code.trim().length < 6}>
            {tr("Open referral")}
          </Button>
        </form>
        <p className="mt-2 text-xs text-muted">{tr("Type the referral ID printed on the patient's referral letter.")}</p>
        {err && <p className="mt-2 text-sm text-crit">{err}</p>}
        {found && <ul className="mt-3 rounded-xl border border-line">{row(found)}</ul>}
      </Card>
      <Card>
        <CardHeader icon={<ArrowDownToLine className="size-4" />} title={tr("Referred to this facility")} />
        {error ? (
          <div className="p-4"><ErrorNote error={error} onRetry={reload} /></div>
        ) : loading && !data ? (
          <Spinner />
        ) : !data?.length ? (
          <Empty title={tr("No incoming referrals")} body={tr("Referrals sent to this facility from other facilities on Jeevia appear here.")} />
        ) : (
          <ul className="divide-y divide-line">{data.map(row)}</ul>
        )}
      </Card>
    </div>
  );
}
