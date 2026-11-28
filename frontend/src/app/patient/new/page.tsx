"use client";

import { useState } from "react";
import { LocateFixed, MapPin } from "lucide-react";
import { usePrefs } from "@/components/providers";
import { api, ApiError } from "@/lib/api";
import { useAsync, useOnline } from "@/lib/hooks";
import { Badge, Button, Card, CardHeader, ErrorNote, Input, Label, Select, Spinner, cx } from "@/components/ui";
import { INDIAN_STATES } from "@/lib/india";
import { IntakeFlow } from "@/components/intake/intake-flow";
import type { Patient } from "@/lib/types";

/**
 * Patient app: add a problem before visiting. The patient books a facility in their own district (nearest first
 * when they share their location); facilities elsewhere need a referral from their local facility.
 */
export default function NewProblem() {
  const { tr } = usePrefs();
  const online = useOnline();
  const rec = useAsync(() => api.myRecord(), []);
  const [patient, setPatient] = useState<Patient | null>(null);
  const [where, setWhere] = useState<{ lat: number; lon: number } | null>(null);
  const [fid, setFid] = useState<string | null>(null);
  const [locErr, setLocErr] = useState<string | null>(null);
  const me = patient ?? rec.data?.patient ?? null;
  const choices = useAsync(
    () => (me?.district ? api.chooseFacilities({ district: me.district, state: me.state, lat: where?.lat, lon: where?.lon }) : Promise.resolve([])),
    [me?.district, me?.state, where?.lat, where?.lon],
  );

  if (rec.error) return <ErrorNote error={rec.error} />;
  if (!me) return <Spinner />;
  if (!me.district) return <HomeArea patient={me} onSaved={setPatient} />;

  const list = choices.data ?? [];
  const chosen = fid ?? list[0]?.id ?? null;

  function locate() {
    setLocErr(null);
    if (!navigator.geolocation) return setLocErr(tr("This device cannot share its location"));
    navigator.geolocation.getCurrentPosition(
      (p) => setWhere({ lat: p.coords.latitude, lon: p.coords.longitude }),
      () => setLocErr(tr("Location permission denied — choose from the list instead")),
      { timeout: 10_000 },
    );
  }

  return (
    <div className="space-y-4">
      <Card className="mx-auto max-w-3xl">
        <CardHeader
          icon={<MapPin className="size-4" />}
          title={tr("Health centre you will visit")}
          subtitle={tr("Facilities in {d} district. For a hospital elsewhere, your local facility refers you.", { d: me.district })}
          action={
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" icon={<LocateFixed className="size-4" />} onClick={locate}>
                {tr("Nearest to me")}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setPatient({ ...me, district: null })}>
                {tr("Change district")}
              </Button>
            </div>
          }
        />
        <div className="px-4 pb-4">
          {locErr && <p className="mb-2 text-sm text-semi">{locErr}</p>}
          {choices.loading && !choices.data ? (
            <Spinner />
          ) : !list.length ? (
            <p className="text-sm text-muted">{tr("No facility in your district uses Jeevia yet. Visit your nearest health centre; staff can register you there.")}</p>
          ) : (
            <ul className="grid gap-2 sm:grid-cols-2">
              {list.map((f) => (
                <li key={f.id}>
                  <button
                    type="button"
                    onClick={() => setFid(f.id)}
                    aria-pressed={chosen === f.id}
                    className={cx("w-full rounded-xl border-2 p-3 text-left", chosen === f.id ? "border-teal-600 bg-teal-50" : "border-line hover:border-teal-200")}
                  >
                    <span className="block font-semibold text-ink">{f.name}</span>
                    <span className="mt-1 flex flex-wrap gap-1.5 text-xs">
                      {f.recommended && <Badge tone="teal">{tr("Recommended")}</Badge>}
                      {f.distance_km != null && <Badge>{tr("{k} km", { k: f.distance_km })}</Badge>}
                      <Badge tone={f.doctors_on_duty ? "rout" : "neutral"}>{tr("{n} doctors on duty", { n: f.doctors_on_duty })}</Badge>
                      <Badge>{tr("{n} waiting", { n: f.waiting })}</Badge>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Card>
      {chosen && <IntakeFlow key={chosen} mode="patient" facilityId={chosen} fixedPatient={me} offline={!online} />}
    </div>
  );
}

function HomeArea({ patient, onSaved }: { patient: Patient; onSaved: (p: Patient) => void }) {
  const { tr } = usePrefs();
  const [state, setState] = useState(patient.state ?? "");
  const [district, setDistrict] = useState("");
  const [pincode, setPincode] = useState(patient.pincode ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <Card className="mx-auto max-w-xl p-5">
      <h2 className="text-xl font-bold text-ink">{tr("Where do you live?")}</h2>
      <p className="mt-1 text-sm text-muted">{tr("You can book health centres in your own district. This is saved to your profile.")}</p>
      <div className="mt-4 space-y-3">
        <div>
          <Label htmlFor="st">{tr("State")}</Label>
          <Select id="st" value={state} onChange={(e) => setState(e.target.value)}>
            <option value="">{tr("Choose state")}</option>
            {INDIAN_STATES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </Select>
        </div>
        <div>
          <Label htmlFor="di">{tr("District")}</Label>
          <Input id="di" value={district} onChange={(e) => setDistrict(e.target.value)} placeholder={tr("e.g. Khordha")} />
        </div>
        <div>
          <Label htmlFor="pc" hint={tr("(optional)")}>{tr("PIN code")}</Label>
          <Input id="pc" inputMode="numeric" value={pincode} onChange={(e) => setPincode(e.target.value.replace(/\D/g, "").slice(0, 6))} />
        </div>
      </div>
      {err && <p className="mt-2 text-sm text-crit">{err}</p>}
      <Button
        className="mt-4 w-full"
        loading={busy}
        disabled={!state || district.trim().length < 2}
        onClick={async () => {
          setErr(null);
          setBusy(true);
          try {
            onSaved(await api.updateMyProfile({ state, district: district.trim(), pincode: pincode.length === 6 ? pincode : null }));
          } catch (e) {
            setErr(e instanceof ApiError ? tr(e.message) : tr("Failed"));
          } finally {
            setBusy(false);
          }
        }}
      >
        {tr("Continue")}
      </Button>
    </Card>
  );
}
