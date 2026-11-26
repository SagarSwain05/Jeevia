"use client";

import { useState } from "react";
import { Plus, Power, Workflow } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useAsync } from "@/lib/hooks";
import { PageHeader } from "@/components/layout/app-shell";
import { usePrefs } from "@/components/providers";
import { Badge, Button, Card, CardHeader, ErrorNote, Input, Select, Spinner } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import { DepartmentLoadPanel } from "@/components/staff/department-load";

/** Supervisor: the facility's branches. Patients are routed to a department, then to a doctor and nurse there. */
export default function DepartmentsPage() {
  const { tr } = usePrefs();
  const deps = useAsync(() => api.listDepartments(), []);
  const catalog = useAsync(() => api.departmentCatalog(), []);
  const [code, setCode] = useState("");
  const [custom, setCustom] = useState({ code: "", name: "" });
  const [busy, setBusy] = useState(false);
  const have = new Set((deps.data ?? []).map((d) => d.code));

  async function run(fn: () => Promise<unknown>, msg: string) {
    setBusy(true);
    try {
      await fn();
      toast(msg);
      deps.reload();
    } catch (e) {
      toast(e instanceof ApiError ? tr(e.message) : tr("Action failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader title={tr("Departments")} subtitle={tr("Critical patients go to Emergency, others to the department their complaint points to — if a doctor there is on duty; otherwise to the General OPD. Put doctors and nurses in departments on the Staff page.")} />
      {deps.error ? (
        <ErrorNote error={deps.error} onRetry={deps.reload} />
      ) : !deps.data ? (
        <Spinner />
      ) : (
        <Card>
          <CardHeader icon={<Workflow className="size-4" />} title={tr("This facility's departments")} />
          <ul className="divide-y divide-line">
            {deps.data.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                <span className="w-14 font-mono text-xs font-bold text-muted">{d.code}</span>
                <span className={d.active ? "flex-1 font-semibold text-ink" : "flex-1 text-subtle line-through"}>{tr(d.name)}</span>
                <Badge tone={d.kind === "emergency" ? "crit" : d.kind === "general" ? "teal" : "neutral"}>{tr(d.kind)}</Badge>
                {d.kind !== "general" && (
                  <Button size="sm" variant="ghost" icon={<Power className="size-4" />} disabled={busy} onClick={() => run(() => api.updateDepartment(d.id, { active: !d.active }), d.active ? tr("Department closed") : tr("Department reopened"))}>
                    {d.active ? tr("Close") : tr("Reopen")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-end gap-2 border-t border-line p-4">
            <div className="min-w-56 flex-1">
              <Select aria-label={tr("Add a department")} value={code} onChange={(e) => setCode(e.target.value)}>
                <option value="">{tr("Add a standard department…")}</option>
                {(catalog.data ?? []).filter((c) => !have.has(c.code)).map((c) => (
                  <option key={c.code} value={c.code}>{tr(c.name)}</option>
                ))}
              </Select>
            </div>
            <Button disabled={!code || busy} icon={<Plus className="size-4" />} onClick={() => run(() => api.addDepartment(code), tr("Department added")).then(() => setCode(""))}>
              {tr("Add")}
            </Button>
          </div>
          <div className="flex flex-wrap items-end gap-2 border-t border-line p-4">
            <Input className="w-28 font-mono uppercase" placeholder={tr("CODE")} value={custom.code} onChange={(e) => setCustom({ ...custom, code: e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 8) })} />
            <Input className="min-w-56 flex-1" placeholder={tr("Other department name")} value={custom.name} onChange={(e) => setCustom({ ...custom, name: e.target.value })} />
            <Button variant="secondary" disabled={custom.code.length < 2 || custom.name.trim().length < 2 || busy} onClick={() => run(() => api.addDepartment(custom.code, custom.name.trim()), tr("Department added")).then(() => setCustom({ code: "", name: "" }))}>
              {tr("Add custom")}
            </Button>
          </div>
        </Card>
      )}
      <DepartmentLoadPanel />
    </div>
  );
}
