"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowDownToLine, ClipboardCheck, History, PlayCircle, Route, Shuffle, Stethoscope } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useAsync, fmtDateTime, timeAgo } from "@/lib/hooks";
import { usePrefs, useSession } from "@/components/providers";
import { Badge, Button, Card, CardHeader, FieldError, Input, Label, Modal, Select, Textarea } from "@/components/ui";
import { toast } from "@/components/ui/toast";
import type { Encounter, Stability, TreatmentOutcome } from "@/lib/types";

/** Shown when this visit came in on a referral: where from, why, and a link to the referring note (read-only). */
export function ReferralInBanner({ enc, caseBase = "/reviewer/case" }: { enc: Encounter; caseBase?: string }) {
  const { tr } = usePrefs();
  const r = enc.referral_in;
  if (!r) return null;
  return (
    <Card className="mt-4 border-teal-200 bg-teal-50/50 p-4">
      <p className="flex flex-wrap items-center gap-2 font-semibold text-ink">
        <ArrowDownToLine className="size-4 text-teal-700" /> {tr("Referred from {f}", { f: r.from_facility_name ?? tr("another facility") })}
        <Badge tone="teal">{r.code}</Badge>
      </p>
      <p className="mt-1 text-sm text-ink-2">
        {tr("By {d} · {s} · {t}", { d: r.created_by, s: tr(r.specialty), t: timeAgo(r.created_at) })}
      </p>
      <p className="mt-1 text-sm text-ink-2">
        <span className="text-muted">{tr("Reason:")}</span> {r.reason}
      </p>
      <Link href={`${caseBase}/${r.encounter_id}`} className="mt-2 inline-block text-sm font-semibold text-teal-700 hover:underline">
        {tr("Open the referring note (read-only) →")}
      </Link>
    </Card>
  );
}

/** Department, doctor and nurse this visit is assigned to; reassign with a reason; full routing history. */
export function RoutingCard({ enc, onChange }: { enc: Encounter; onChange: (e: Encounter) => void }) {
  const { tr } = usePrefs();
  const { user } = useSession();
  const [open, setOpen] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const own = enc.facility_id === user?.facility_id;
  const history = useAsync(() => (showHistory ? api.assignmentHistory(enc.id) : Promise.resolve([])), [showHistory, enc.id, enc.assigned_at]);
  return (
    <Card className="mt-4">
      <CardHeader
        icon={<Route className="size-4" />}
        title={tr("Routing")}
        subtitle={enc.assigned_at ? tr("Assigned {t}", { t: timeAgo(enc.assigned_at) }) : tr("Not assigned yet")}
        action={
          own ? (
            <div className="flex gap-2">
              <Button size="sm" variant="ghost" icon={<History className="size-4" />} onClick={() => setShowHistory((v) => !v)}>
                {tr("History")}
              </Button>
              <Button size="sm" variant="secondary" icon={<Shuffle className="size-4" />} onClick={() => setOpen(true)}>
                {tr("Reassign")}
              </Button>
            </div>
          ) : null
        }
      />
      <dl className="grid grid-cols-1 gap-3 px-4 pb-4 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-muted">{tr("Department")}</dt>
          <dd className="font-semibold text-ink">{enc.department ? tr(enc.department.name) : tr("Facility queue")}</dd>
        </div>
        <div>
          <dt className="text-muted">{tr("Doctor")}</dt>
          <dd className="font-semibold text-ink">{enc.assigned_doctor_name ?? tr("Waiting for the next doctor on duty")}</dd>
        </div>
        <div>
          <dt className="text-muted">{tr("Nurse")}</dt>
          <dd className="font-semibold text-ink">{enc.assigned_nurse_name ?? tr("Waiting for the next nurse on duty")}</dd>
        </div>
      </dl>
      {showHistory && (
        <ul className="divide-y divide-line border-t border-line text-sm">
          {(history.data ?? []).map((a) => (
            <li key={a.id} className="flex flex-wrap gap-2 px-4 py-2">
              <span className="w-36 shrink-0 text-xs text-muted">{fmtDateTime(a.created_at)}</span>
              <span className="flex-1 text-ink-2">{a.reason}</span>
              <Badge tone={a.auto ? "neutral" : "info"}>{a.auto ? tr("Automatic") : a.by_name}</Badge>
            </li>
          ))}
        </ul>
      )}
      {open && <ReassignModal enc={enc} onClose={() => setOpen(false)} onDone={(e) => { onChange(e); setOpen(false); }} />}
    </Card>
  );
}

function ReassignModal({ enc, onClose, onDone }: { enc: Encounter; onClose: () => void; onDone: (e: Encounter) => void }) {
  const { tr } = usePrefs();
  const deps = useAsync(() => api.listDepartments(), []);
  const load = useAsync(() => api.departmentLoad(), []);
  const [dep, setDep] = useState(enc.department?.id ?? "");
  const [doc, setDoc] = useState("");
  const [nurse, setNurse] = useState("");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const staff = (load.data ?? []).flatMap((r) => [...r.doctors, ...r.nurses]);
  const uniq = <T extends { id: string }>(xs: T[]) => [...new Map(xs.map((x) => [x.id, x])).values()];
  const doctors = uniq(staff.filter((s) => s.role === "doctor"));
  const nurses = uniq(staff.filter((s) => s.role === "nurse"));
  return (
    <Modal
      open
      onClose={onClose}
      title={tr("Reassign patient")}
      subtitle={tr("Move to another department (internal referral) or to a named doctor / nurse. The reason is logged.")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>{tr("Cancel")}</Button>
          <Button
            loading={busy}
            onClick={async () => {
              setErr(null);
              if (reason.trim().length < 3) return setErr(tr("Add a short reason"));
              setBusy(true);
              try {
                onDone(await api.assignEncounter(enc.id, { department_id: dep && dep !== enc.department?.id ? dep : null, doctor_id: doc || null, nurse_id: nurse || null, reason }));
                toast(tr("Patient reassigned"));
              } catch (e) {
                setErr(e instanceof ApiError ? tr(e.message) : tr("Failed"));
              } finally {
                setBusy(false);
              }
            }}
          >
            {tr("Reassign")}
          </Button>
        </>
      }
    >
      <Label htmlFor="ra-dep">{tr("Department")}</Label>
      <Select id="ra-dep" value={dep} onChange={(e) => setDep(e.target.value)}>
        {(deps.data ?? []).filter((d) => d.active).map((d) => (
          <option key={d.id} value={d.id}>{tr(d.name)}</option>
        ))}
      </Select>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor="ra-doc">{tr("Doctor")}</Label>
          <Select id="ra-doc" value={doc} onChange={(e) => setDoc(e.target.value)}>
            <option value="">{tr("Choose automatically")}</option>
            {doctors.map((d) => (
              <option key={d.id} value={d.id} disabled={!d.on_duty}>
                {d.name} · {tr("{n} open", { n: d.open_patients })}{d.on_duty ? "" : ` (${tr("off duty")})`}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <Label htmlFor="ra-nurse">{tr("Nurse")}</Label>
          <Select id="ra-nurse" value={nurse} onChange={(e) => setNurse(e.target.value)}>
            <option value="">{tr("Choose automatically")}</option>
            {nurses.map((d) => (
              <option key={d.id} value={d.id} disabled={!d.on_duty}>
                {d.name} · {tr("{n} open", { n: d.open_patients })}{d.on_duty ? "" : ` (${tr("off duty")})`}
              </option>
            ))}
          </Select>
        </div>
      </div>
      <div className="mt-3">
        <Label htmlFor="ra-reason">{tr("Reason")}</Label>
        <Input id="ra-reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder={tr("e.g. needs cardiology opinion")} />
      </div>
      <FieldError>{err}</FieldError>
    </Modal>
  );
}

const OUTCOMES: { v: TreatmentOutcome; label: string }[] = [
  { v: "discharged", label: "Discharged home" },
  { v: "follow_up", label: "Discharged — follow-up visit" },
  { v: "observation", label: "Kept under observation" },
  { v: "admitted", label: "Admitted" },
];
const STABILITY: { v: Stability; label: string }[] = [
  { v: "stable", label: "Stable" },
  { v: "improving", label: "Improving" },
  { v: "unstable", label: "Unstable" },
  { v: "critical", label: "Critical" },
];

/** The doctor's record: start the consultation, then record diagnosis, treatment, outcome and stability. */
export function TreatmentCard({ enc, onChange }: { enc: Encounter; onChange: (e: Encounter) => void }) {
  const { tr } = usePrefs();
  const { user } = useSession();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const t = enc.treatment;
  const isDoctor = user?.role === "doctor" && enc.facility_id === user.facility_id;
  if (!t && !isDoctor) return null;
  return (
    <Card className="mt-4">
      <CardHeader
        icon={<Stethoscope className="size-4" />}
        title={tr("Consultation & treatment")}
        subtitle={t?.completed_at ? tr("Recorded by {d} · {m} min", { d: t.by ?? "", m: t.minutes ?? "—" }) : t?.started_at ? tr("Started {t}", { t: timeAgo(t.started_at) }) : tr("Not started")}
        action={
          isDoctor ? (
            <div className="flex gap-2">
              {!t?.started_at && (
                <Button
                  size="sm"
                  variant="secondary"
                  loading={busy}
                  icon={<PlayCircle className="size-4" />}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      onChange(await api.startConsultation(enc.id));
                      toast(tr("Consultation started"));
                    } catch (e) {
                      toast(e instanceof ApiError ? tr(e.message) : tr("Failed"), "error");
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  {tr("Start consultation")}
                </Button>
              )}
              <Button size="sm" variant="teal" icon={<ClipboardCheck className="size-4" />} onClick={() => setOpen(true)}>
                {t?.completed_at ? tr("Update record") : tr("Record treatment")}
              </Button>
            </div>
          ) : null
        }
      />
      {t?.completed_at && (
        <dl className="grid gap-3 px-4 pb-4 text-sm sm:grid-cols-2">
          {t.diagnosis && (
            <div>
              <dt className="text-muted">{tr("Diagnosis")}</dt>
              <dd className="text-ink">{t.diagnosis}</dd>
            </div>
          )}
          {t.treatment && (
            <div>
              <dt className="text-muted">{tr("Treatment")}</dt>
              <dd className="text-ink">{t.treatment}</dd>
            </div>
          )}
          <div>
            <dt className="text-muted">{tr("Outcome")}</dt>
            <dd className="font-semibold text-ink">{tr(OUTCOMES.find((o) => o.v === t.outcome)?.label ?? "")}{t.follow_up_on ? ` · ${t.follow_up_on}` : ""}</dd>
          </div>
          <div>
            <dt className="text-muted">{tr("Patient stability")}</dt>
            <dd className="font-semibold text-ink">{tr(STABILITY.find((o) => o.v === t.stability)?.label ?? "")}</dd>
          </div>
        </dl>
      )}
      {open && <TreatmentModal enc={enc} onClose={() => setOpen(false)} onDone={(e) => { onChange(e); setOpen(false); }} />}
    </Card>
  );
}

function TreatmentModal({ enc, onClose, onDone }: { enc: Encounter; onClose: () => void; onDone: (e: Encounter) => void }) {
  const { tr } = usePrefs();
  const t = enc.treatment ?? {};
  const [diagnosis, setDiagnosis] = useState(t.diagnosis ?? "");
  const [treatment, setTreatment] = useState(t.treatment ?? "");
  const [outcome, setOutcome] = useState<TreatmentOutcome>(t.outcome ?? "discharged");
  const [stability, setStability] = useState<Stability>(t.stability ?? "stable");
  const [followUp, setFollowUp] = useState(t.follow_up_on ?? "");
  const [notes, setNotes] = useState(t.notes ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title={tr("Record treatment")}
      subtitle={tr("Your clinical record for this visit. Saved under the same patient ID and written to the audit log.")}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>{tr("Cancel")}</Button>
          <Button
            variant="teal"
            loading={busy}
            onClick={async () => {
              setErr(null);
              setBusy(true);
              try {
                onDone(await api.recordTreatment(enc.id, { diagnosis: diagnosis || null, treatment: treatment || null, outcome, stability, follow_up_on: followUp || null, notes: notes || null }));
                toast(tr("Treatment recorded"));
              } catch (e) {
                setErr(e instanceof ApiError ? tr(e.message) : tr("Failed"));
              } finally {
                setBusy(false);
              }
            }}
          >
            {tr("Save")}
          </Button>
        </>
      }
    >
      <Label htmlFor="tr-dx">{tr("Diagnosis")}</Label>
      <Textarea id="tr-dx" rows={2} value={diagnosis} onChange={(e) => setDiagnosis(e.target.value)} />
      <div className="mt-3">
        <Label htmlFor="tr-rx">{tr("Treatment given / advised")}</Label>
        <Textarea id="tr-rx" rows={3} value={treatment} onChange={(e) => setTreatment(e.target.value)} />
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div>
          <Label htmlFor="tr-out">{tr("Outcome")}</Label>
          <Select id="tr-out" value={outcome} onChange={(e) => setOutcome(e.target.value as TreatmentOutcome)}>
            {OUTCOMES.map((o) => (
              <option key={o.v} value={o.v}>{tr(o.label)}</option>
            ))}
          </Select>
        </div>
        <div>
          <Label htmlFor="tr-st">{tr("Patient stability")}</Label>
          <Select id="tr-st" value={stability} onChange={(e) => setStability(e.target.value as Stability)}>
            {STABILITY.map((o) => (
              <option key={o.v} value={o.v}>{tr(o.label)}</option>
            ))}
          </Select>
        </div>
      </div>
      {outcome === "follow_up" && (
        <div className="mt-3">
          <Label htmlFor="tr-fu">{tr("Follow-up date")}</Label>
          <Input id="tr-fu" type="date" value={followUp} onChange={(e) => setFollowUp(e.target.value)} />
        </div>
      )}
      <div className="mt-3">
        <Label htmlFor="tr-notes" hint={tr("(optional)")}>{tr("Notes")}</Label>
        <Textarea id="tr-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </div>
      <p className="mt-2 text-xs text-muted">{tr("To refer the patient to another hospital use Referral; to another department here use Reassign.")}</p>
      <FieldError>{err}</FieldError>
    </Modal>
  );
}
