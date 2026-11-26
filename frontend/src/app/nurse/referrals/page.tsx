"use client";

import { PageHeader } from "@/components/layout/app-shell";
import { usePrefs } from "@/components/providers";
import { IncomingReferrals } from "@/components/triage/incoming";

export default function IncomingReferralsPage() {
  const { tr } = usePrefs();
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title={tr("Incoming referrals")} subtitle={tr("Patients referred here by other facilities. Accept to give them a token and put them in the queue.")} />
      <IncomingReferrals />
    </div>
  );
}
