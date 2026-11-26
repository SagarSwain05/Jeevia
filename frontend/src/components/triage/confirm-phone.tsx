"use client";

import { useState } from "react";
import { ShieldCheck } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { usePrefs } from "@/components/providers";
import { Button, Card, Input } from "@/components/ui";
import type { Patient } from "@/lib/types";

/** True when the API says the patient ID belongs to another facility and needs the mobile number too. */
export function needsPhone(e: unknown): boolean {
  return e instanceof ApiError && e.status === 403 && /mobile number/i.test(e.message);
}

/** A patient registered elsewhere: open their identity only with the patient ID *and* their mobile number. */
export function ConfirmPhone({ code, onFound, onCancel }: { code: string; onFound: (p: Patient) => void; onCancel?: () => void }) {
  const { tr } = usePrefs();
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function go() {
    setErr(null);
    setBusy(true);
    try {
      onFound(await api.getPatientByCode(code, phone));
    } catch (e) {
      setErr(e instanceof ApiError ? tr(e.message) : tr("Search failed"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card className="mt-4 border-amber-200 p-4">
      <p className="flex items-center gap-2 font-semibold text-ink">
        <ShieldCheck className="size-4 text-amber-600" /> {tr("Patient {c} is registered at another facility", { c: code.toUpperCase() })}
      </p>
      <p className="mt-1 text-sm text-ink-2">{tr("To protect their privacy, enter the mobile number they registered with. Their earlier visits at other facilities stay private.")}</p>
      <form
        className="mt-3 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          go();
        }}
      >
        <Input value={phone} onChange={(e) => setPhone(e.target.value.replace(/\D/g, "").slice(0, 10))} inputMode="numeric" placeholder={tr("10-digit mobile number")} aria-label={tr("Mobile number")} className="w-56" />
        <Button type="submit" loading={busy} disabled={phone.length !== 10}>
          {tr("Confirm")}
        </Button>
        {onCancel && (
          <Button type="button" variant="ghost" onClick={onCancel}>
            {tr("Cancel")}
          </Button>
        )}
      </form>
      {err && <p className="mt-2 text-sm text-crit">{err}</p>}
    </Card>
  );
}
