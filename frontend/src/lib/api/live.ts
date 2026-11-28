import type { JeeviaApi, ExportResult } from "./contract";
import { ApiError } from "./contract";
import { getDeviceId, getTokens, setTokens } from "./tokens";
import type { Tokens } from "@/lib/types";

export const API_ORIGIN = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
const BASE = API_ORIGIN + "/api/v1";

let refreshing: Promise<boolean> | null = null;

/**
 * Refresh tokens are single-use, so parallel 401s must share one refresh call. Another tab may also have
 * rotated the token already: if ours is refused but storage now holds a different session, use that.
 */
function refresh(): Promise<boolean> {
  refreshing ??= doRefresh().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

async function doRefresh(): Promise<boolean> {
  const t = getTokens();
  if (!t?.refresh_token) return false;
  let res: Response;
  try {
    res = await fetch(`${BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: t.refresh_token }),
    });
  } catch {
    return false; // offline: keep the session for when the network returns
  }
  if (!res.ok) {
    const now = getTokens(true);
    if (now && now.refresh_token !== t.refresh_token) return true; // another tab refreshed first
    setTokens(null);
    return false;
  }
  setTokens((await res.json()) as Tokens);
  return true;
}

async function raw(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const headers = new Headers(init.headers);
  const t = getTokens();
  if (t) headers.set("Authorization", `Bearer ${t.access_token}`);
  headers.set("X-Device-Id", getDeviceId());
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Network unavailable");
  }
  if (res.status === 401 && retry && (await refresh())) return raw(path, init, false);
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, msg);
  }
  return res;
}

async function json<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await raw(path, init);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const post = <T>(path: string, body?: unknown) =>
  json<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) => json<T>(path, { method: "PATCH", body: JSON.stringify(body) });

async function download(path: string, fallbackName: string): Promise<ExportResult> {
  const res = await raw(path);
  const cd = res.headers.get("Content-Disposition") || "";
  const name = /filename="?([^"]+)"?/.exec(cd)?.[1] ?? fallbackName;
  const blob = await res.blob();
  return { filename: name, mime: blob.type, blob };
}

export const liveApi: JeeviaApi = {
  mode: "live",

  requestOtp: (target, purpose = "signin") => post("/auth/otp/request", { ...(typeof target === "string" ? { phone: target } : target), purpose }),
  authOptions: () => json("/auth/options"),
  emailStart: (email, language) => post("/auth/email/start", { email, language }),
  emailConfirm: (challenge_id, code) => post("/auth/email/confirm", { challenge_id, code }),
  emailRemove: () => json("/auth/email", { method: "DELETE" }),
  verifyOtp: (challenge_id, code, purpose = "signin") => post("/auth/otp/verify", { challenge_id, code, purpose }),
  register: (input) => post("/auth/register", input),
  verifyPin: (pin_token, pin) => post("/auth/pin/verify", { pin_token, pin }),
  setupPin: (pin_token, pin) => post("/auth/pin/setup", { pin_token, pin }),
  forgotPin: (pin_token) => post("/auth/pin/forgot", { pin_token }),
  changePin: (current_pin, new_pin) => post("/auth/pin/change", { current_pin, new_pin }),
  resetStaffPin: (id) => post(`/users/${id}/reset-pin`),
  me: () => json("/auth/me"),
  approveStaff: (id, approve) => post(`/users/${id}/approval`, { approve }),
  listOrgStaff: () => json("/organisations/me/staff"),
  approveOrgStaff: (id, approve) => post(`/organisations/me/staff/${id}/approval`, { approve }),
  updateMe: (p) => patch("/auth/me", p),
  logout: async () => {
    try {
      await post("/auth/logout", { refresh_token: getTokens()?.refresh_token ?? null });
    } finally {
      setTokens(null);
    }
  },

  listDevices: () => json("/devices"),
  bindDevice: (label, device_id) => post("/devices", { label, device_id }),
  revokeDevice: (id) => json(`/devices/${id}`, { method: "DELETE" }),

  listFacilities: () => json("/facilities"),
  getFacility: (id) => json(`/facilities/${id}`),
  updateFacility: (id, p) => patch(`/facilities/${id}`, p),
  facilityStats: (id) => json(`/facilities/${id}/stats`),

  facilityTokens: (id) => json(`/facilities/${id}/tokens`),

  listKioskLinks: () => json("/kiosk-links"),
  createKioskLink: (label) => post("/kiosk-links", { label }),
  revokeKioskLink: (id) => json(`/kiosk-links/${id}`, { method: "DELETE" }),
  kioskInfo: (code) => json(`/kiosk/${encodeURIComponent(code)}`),
  kioskSession: async (code, device_id) => {
    const r = await post<{ tokens: Tokens; user: import("@/lib/types").User }>(`/kiosk/${encodeURIComponent(code)}/session`, { device_id });
    setTokens(r.tokens);
    return r;
  },
  kioskIdentify: (patient_code, phone) => post("/kiosk/identify", { patient_code, phone }),

  createShare: (id, hours, purpose = "referral") => post(`/encounters/${id}/shares`, { hours, purpose }),
  listShares: (id) => json(`/encounters/${id}/shares`),
  revokeShare: (id) => json(`/shares/${id}`, { method: "DELETE" }),
  shareMeta: (token) => json(`/share/${encodeURIComponent(token)}`),
  openShare: (token, access_code) => post(`/share/${encodeURIComponent(token)}/open`, { access_code }),

  searchDirectory: (q, state) => json(`/directory/search?q=${encodeURIComponent(q)}${state ? `&state=${encodeURIComponent(state)}` : ""}`),
  directoryStates: () => json("/directory/states"),

  myOrganisation: () => json("/organisations/me"),
  updateOrganisation: (p) => patch("/organisations/me", p),
  addOrganisationFacility: (input) => post("/organisations/me/facilities", input),
  listWorkers: () => json("/organisations/me/workers"),
  addWorker: (input) => post("/organisations/me/workers", input),
  importWorkers: (csv) => post("/organisations/me/workers/import", { csv }),
  removeWorker: async (code) => {
    await patch(`/organisations/me/workers/${encodeURIComponent(code)}`, { active: false });
  },

  recordFitness: (id, input) => post(`/encounters/${id}/fitness`, input),

  updateUser: (id, p) => patch(`/users/${id}`, p),
  correctPatient: (id, p) => patch(`/patients/${id}`, p),

  listUsers: () => json("/users"),
  setDuty: (id, on_duty) => patch(`/users/${id}/duty`, { on_duty }),
  addObservations: (eid, input) => post(`/encounters/${eid}/observations`, input),

  searchPatients: (q) => json(`/patients?q=${encodeURIComponent(q)}`),
  getPatient: (id) => json(`/patients/${id}`),
  getPatientByCode: (code, phone) => json(`/patients/by-code/${encodeURIComponent(code)}${phone ? `?phone=${encodeURIComponent(phone)}` : ""}`),
  createPatient: (input) => post("/patients", input),
  patientEncounters: (id) => json(`/patients/${id}/encounters`),

  captureConsent: (input) => post("/consents", input),

  submitIntake: (payload) => post("/encounters", payload),
  queue: (facilityId, opts) =>
    json(`/queue?facility_id=${encodeURIComponent(facilityId)}${opts?.mine ? "&mine=true" : ""}${opts?.departmentId ? `&department_id=${encodeURIComponent(opts.departmentId)}` : ""}`),
  getEncounter: (id) => json(`/encounters/${id}`),
  confirmEncounter: (id) => post(`/encounters/${id}/confirm`),
  editNote: (id, note) => patch(`/encounters/${id}/note`, note),
  overrideUrgency: (id, to_urgency, category, reason) =>
    post(`/encounters/${id}/override`, { to_urgency, category, reason }),
  setReferralNeeded: (id, needed) => patch(`/encounters/${id}`, { referral_needed: needed }),
  exportEncounter: (id, format) => download(`/encounters/${id}/export?format=${format}`, `triage-note.${format}`),

  escalate: (encounterId, to_role, reason) => post(`/encounters/${encounterId}/escalations`, { to_role, reason }),
  listEscalations: (status) => json(`/escalations${status ? `?status=${status}` : ""}`),
  acknowledgeEscalation: (id, note) => post(`/escalations/${id}/acknowledge`, { note }),

  createReferral: (encounterId, input) => post(`/encounters/${encounterId}/referrals`, input),
  listReferrals: (direction = "outgoing") => json(`/referrals?direction=${direction}`),
  referralByCode: (code) => json(`/referrals/by-code/${encodeURIComponent(code.trim().toUpperCase())}`),
  acceptReferral: (code, departmentCode) => post(`/referrals/${encodeURIComponent(code.trim().toUpperCase())}/accept`, { department_code: departmentCode ?? null }),

  listDepartments: () => json("/departments"),
  departmentCatalog: () => json("/departments/catalog"),
  addDepartment: (code, name) => post("/departments", { code, ...(name ? { name } : {}) }),
  updateDepartment: (id, p) => patch(`/departments/${id}`, p),
  departmentLoad: () => json("/departments/load"),
  assignEncounter: (id, input) => post(`/encounters/${id}/assign`, input),
  assignmentHistory: (id) => json(`/encounters/${id}/assignments`),
  startConsultation: (id) => post(`/encounters/${id}/start`),
  recordTreatment: (id, input) => post(`/encounters/${id}/treatment`, input),
  summaryStatus: (scope = "mine") => json(`/summaries/status?scope=${scope}`),
  runSummaries: (scope = "mine") => post("/summaries/run", { scope }),
  scenarios: () => json("/scenarios"),
  chooseFacilities: (q) => {
    const p = new URLSearchParams();
    Object.entries(q).forEach(([k, v]) => v != null && v !== "" && p.set(k, String(v)));
    return json(`/facilities/choose?${p}`);
  },
  updateMyProfile: (p) => patch("/me/profile", p),
  recentDocuments: (pid) => json(`/patients/${pid}/documents`),
  syncIntakes: (items) => post("/sync/intakes", { items }),

  uploadFile: (file, kind, encounterId, sampleKey) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("kind", kind);
    if (encounterId) fd.append("encounter_id", encounterId);
    if (sampleKey) fd.append("sample_key", sampleKey);
    return json("/files", { method: "POST", body: fd });
  },
  getFile: (id) => json(`/files/${id}`),
  saveReportText: (id, text, engine) => post(`/files/${id}/text`, { text, engine }),
  patientSummary: (eid, lang) => json(`/encounters/${eid}/patient-summary${lang ? `?lang=${lang}` : ""}`),

  listAudit: (f) => {
    const qs = new URLSearchParams();
    if (f?.action) qs.set("action", f.action);
    if (f?.q) qs.set("q", f.q);
    return json(`/audit?${qs}`);
  },
  verifyAudit: () => json("/audit/verify"),
  exportAuditCsv: () => download("/audit/export", "audit-log.csv"),

  retentionStatus: () => json("/retention"),

  myRecord: () => json("/me/record"),

  listCohorts: () => json("/employer/cohorts"),
};

export const API_BASE = BASE;
