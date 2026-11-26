"use client";

import { useEffect, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useSession, usePrefs } from "@/components/providers";
import type { Role } from "@/lib/types";
import { Button, Card, Spinner } from "@/components/ui";
import { Clock, LogOut, RefreshCw, ShieldX } from "lucide-react";

export const HOME_FOR_ROLE: Record<Role, string> = {
  doctor: "/reviewer",
  nurse: "/nurse",
  receptionist: "/desk",
  supervisor: "/admin",
  patient: "/patient",
  employer: "/employer",
  kiosk: "/kiosk",
};

/** Client-side role-based access. The API enforces the same rules server-side. */
export function RoleGate({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { tr } = usePrefs();
  const { user, loading } = useSession();
  const router = useRouter();
  const path = usePathname();

  useEffect(() => {
    if (loading) return;
    if (!user) router.replace(`/auth?next=${encodeURIComponent(path)}`);
    else if (!roles.includes(user.role)) router.replace(HOME_FOR_ROLE[user.role]);
  }, [user, loading, roles, router, path]);

  if (loading || !user || !roles.includes(user.role)) return <Spinner label={tr("Checking access…")} />;
  if (user.approval_status && user.approval_status !== "approved") return <AwaitingApproval />;
  return <>{children}</>;
}

/** Staff who joined an existing workplace see only this until its supervisor (or the employer) approves them. */
function AwaitingApproval() {
  const { tr } = usePrefs();
  const { user, signOut, refresh } = useSession();
  const router = useRouter();
  const declined = user?.approval_status === "rejected";
  return (
    <div className="grid min-h-dvh place-items-center bg-canvas px-4">
      <Card className="w-full max-w-md p-6 text-center">
        <span className={`mx-auto grid size-14 place-items-center rounded-2xl ${declined ? "bg-red-50 text-crit" : "bg-amber-50 text-amber-600"}`}>
          {declined ? <ShieldX className="size-7" /> : <Clock className="size-7" />}
        </span>
        <h1 className="mt-4 text-xl font-bold text-ink">{declined ? tr("Request declined") : tr("Waiting for approval")}</h1>
        <p className="mt-2 text-sm text-ink-2">
          {declined
            ? tr("The supervisor of this workplace declined your request to join. Contact them if this is a mistake.")
            : tr("Your account is registered. Your workplace supervisor (or, at a company workplace, the employer) must approve you before you can see patients. Ask them to open Staff and approve your request.")}
        </p>
        <p className="mt-3 text-sm text-muted">{user?.name} · {tr(user?.role ?? "")}</p>
        <div className="mt-5 flex justify-center gap-2">
          {!declined && (
            <Button variant="secondary" icon={<RefreshCw className="size-4" />} onClick={() => refresh()}>
              {tr("Check again")}
            </Button>
          )}
          <Button variant="ghost" icon={<LogOut className="size-4" />} onClick={async () => { await signOut(); router.replace("/auth"); }}>
            {tr("Sign out")}
          </Button>
        </div>
      </Card>
    </div>
  );
}
