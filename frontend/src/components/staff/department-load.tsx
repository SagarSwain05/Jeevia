"use client";

import { Activity } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync } from "@/lib/hooks";
import { usePrefs } from "@/components/providers";
import { Badge, Card, CardHeader, Spinner, cx } from "@/components/ui";

const DOT = { red: "bg-crit", orange: "bg-orange-500", yellow: "bg-amber-400", green: "bg-rout" } as const;

/** Live: patients waiting per department (by urgency) and each doctor's / nurse's open load. No clinical content. */
export function DepartmentLoadPanel() {
  const { tr } = usePrefs();
  const { data } = useAsync(() => api.departmentLoad(), [], { pollMs: 20_000 });
  return (
    <Card className="mt-4">
      <CardHeader icon={<Activity className="size-4" />} title={tr("Department load")} subtitle={tr("Who is waiting where, and how busy each doctor and nurse is. Patients are routed to the least-loaded person on duty.")} />
      {!data ? (
        <Spinner />
      ) : (
        <div className="grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-3">
          {data.map((row) => {
            const total = Object.values(row.waiting).reduce((a, b) => a + b, 0);
            return (
              <div key={row.department?.id ?? "none"} className="rounded-xl border border-line p-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="font-semibold text-ink">{row.department ? tr(row.department.name) : tr("Not yet routed")}</p>
                  <Badge>{tr("{n} open", { n: total })}</Badge>
                </div>
                <div className="mt-2 flex gap-2">
                  {(["red", "orange", "yellow", "green"] as const).map((u) => (
                    <span key={u} className="inline-flex items-center gap-1 text-xs text-muted tabular-nums">
                      <span className={cx("size-2 rounded-full", DOT[u])} /> {row.waiting[u] ?? 0}
                    </span>
                  ))}
                </div>
                <ul className="mt-2 space-y-1 text-xs">
                  {[...row.doctors, ...row.nurses].map((s) => (
                    <li key={s.id} className="flex items-center justify-between gap-2">
                      <span className={cx("truncate", s.on_duty && s.in_shift ? "text-ink-2" : "text-subtle line-through")}>
                        {s.name} <span className="text-subtle">· {tr(s.role)}</span>
                      </span>
                      <span className="tabular-nums text-muted">{s.open_patients}</span>
                    </li>
                  ))}
                  {!row.doctors.length && row.department && <li className="text-subtle">{tr("No doctor in this department — patients go to the General OPD")}</li>}
                </ul>
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
}
