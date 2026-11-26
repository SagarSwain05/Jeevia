"use client";

import { UserCog } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync, timeAgo } from "@/lib/hooks";
import { PageHeader } from "@/components/layout/app-shell";
import { usePrefs } from "@/components/providers";
import { Badge, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { ApprovalRequests } from "@/components/staff/approvals";

/** Employer: approve the doctors, nurses and front-desk staff who ask to work at the organisation's workplaces. */
export default function EmployerStaff() {
  const { tr } = usePrefs();
  const staff = useAsync(() => api.listOrgStaff(), []);
  const home = useAsync(() => api.myOrganisation(), []);
  const facName = (id: string | null) => home.data?.facilities.find((f) => f.id === id)?.name ?? null;
  const rows = staff.data ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title={tr("Workplace staff")} subtitle={tr("People who work at your organisation's workplaces. You approve who may join; you never see any patient's clinical record.")} />
      {staff.error ? (
        <ErrorNote error={staff.error} onRetry={staff.reload} />
      ) : staff.loading && !staff.data ? (
        <Spinner />
      ) : (
        <>
          <ApprovalRequests staff={rows} decide={api.approveOrgStaff} onChange={staff.reload} facilityName={(u) => facName(u.facility_id)} />
          <Card>
            {!rows.filter((u) => u.approval_status !== "pending").length ? (
              <Empty icon={<UserCog className="size-6" />} title={tr("No staff yet")} body={tr("Doctors and nurses register themselves and pick your workplace; their requests appear here.")} />
            ) : (
              <ul className="divide-y divide-line">
                {rows
                  .filter((u) => u.approval_status !== "pending")
                  .map((u) => (
                    <li key={u.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                      <div className="min-w-0 flex-1">
                        <p className="font-semibold text-ink">{u.name}</p>
                        <p className="text-xs text-muted">
                          {tr(u.role)} · {facName(u.facility_id) ?? "—"} {tr("· joined")} {timeAgo(u.created_at)}
                        </p>
                      </div>
                      {u.approval_status === "rejected" ? <Badge tone="crit">{tr("Declined")}</Badge> : u.is_active === false ? <Badge tone="crit">{tr("Deactivated")}</Badge> : <Badge tone="teal">{tr("Approved")}</Badge>}
                    </li>
                  ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
