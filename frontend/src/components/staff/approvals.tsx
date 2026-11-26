"use client";

import { useState } from "react";
import { Check, UserPlus, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { timeAgo } from "@/lib/hooks";
import { usePrefs } from "@/components/providers";
import { Badge, Button, Card, CardHeader } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import type { User } from "@/lib/types";

/**
 * Staff who registered for this workplace and are waiting. Approving lets them see patients; declining keeps them out.
 * Used by supervisors (own facility) and employers (their organisation's workplaces).
 */
export function ApprovalRequests({ staff, decide, onChange, facilityName }: { staff: User[]; decide: (id: string, approve: boolean) => Promise<User>; onChange: () => void; facilityName?: (u: User) => string | null }) {
  const { tr } = usePrefs();
  const [busy, setBusy] = useState<string | null>(null);
  const waiting = staff.filter((u) => u.approval_status === "pending");
  if (!waiting.length) return null;

  async function go(u: User, approve: boolean) {
    setBusy(u.id);
    try {
      await decide(u.id, approve);
      toast(approve ? tr("{n} can now start work", { n: u.name }) : tr("Request from {n} declined", { n: u.name }));
      onChange();
    } catch (e) {
      toast(e instanceof ApiError ? tr(e.message) : tr("Action failed"), "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card className="mb-4 border-amber-200">
      <CardHeader icon={<UserPlus className="size-4" />} title={tr("Requests to join ({n})", { n: waiting.length })} subtitle={tr("Check each person's name, role and registration number before approving. Approved staff can see patients at this workplace.")} />
      <ul className="divide-y divide-line">
        {waiting.map((u) => (
          <li key={u.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
            <div className="min-w-0 flex-1">
              <p className="font-semibold text-ink">{u.name}</p>
              <p className="text-xs text-muted">
                {tr(u.role)} · +91 {u.phone.slice(0, 5)}••••• · {tr("asked")} {timeAgo(u.created_at)}
                {facilityName?.(u) ? ` · ${facilityName(u)}` : ""}
              </p>
            </div>
            {u.registration_no && <Badge>{u.registration_no}</Badge>}
            <Button size="sm" icon={<Check className="size-4" />} loading={busy === u.id} onClick={() => go(u, true)}>
              {tr("Approve")}
            </Button>
            <Button size="sm" variant="ghost" icon={<X className="size-4" />} disabled={busy === u.id} onClick={() => go(u, false)}>
              {tr("Decline")}
            </Button>
          </li>
        ))}
      </ul>
    </Card>
  );
}
