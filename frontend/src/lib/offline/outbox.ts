/**
 * Offline intake outbox. When the kiosk is offline (rural camps), completed intakes are queued in
 * IndexedDB and replayed when the connection returns. `client_ref` makes replays idempotent.
 */
import { get, set } from "idb-keyval";
import type { IntakePayload, ConsentInput, Patient } from "@/lib/types";
import { api } from "@/lib/api";
import { scopeKey } from "@/lib/api/tokens";

/** One outbox per session scope, so a kiosk link's queue is replayed with that kiosk's own session. */
function outboxKey(): string {
  const scope = scopeKey();
  return scope === "jeevia.tokens" ? "jeevia.outbox.v1" : `jeevia.outbox.v1.${scope.slice("jeevia.tokens.".length)}`;
}

export interface OutboxItem {
  client_ref: string;
  queued_at: string;
  /** Present when the patient was registered offline and must be created first. */
  new_patient?: Omit<Patient, "id" | "code" | "created_at"> | null;
  consent: Omit<ConsentInput, "patient_id">;
  intake: Omit<IntakePayload, "consent_id" | "patient_id"> & { patient_id: string | null };
  attempts: number;
  last_error?: string | null;
}

type Listener = (items: OutboxItem[]) => void;
const listeners = new Set<Listener>();

/*
 * Encrypted at rest: queued tickets hold patient details, so they are stored AES-GCM encrypted with a key that is
 * generated on this device and kept as a non-extractable CryptoKey (scripts can use it but never read it out).
 * Browsers without WebCrypto fall back to plain storage.
 */
const KEY_ID = "jeevia.outbox.key.v1";
type Sealed = { v: 1; iv: number[]; data: ArrayBuffer };

async function deviceKey(): Promise<CryptoKey | null> {
  if (typeof crypto === "undefined" || !crypto.subtle) return null;
  const have = (await get(KEY_ID)) as CryptoKey | undefined;
  if (have) return have;
  const k = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  await set(KEY_ID, k);
  return k;
}

async function seal(items: OutboxItem[]): Promise<Sealed | OutboxItem[]> {
  const key = await deviceKey().catch(() => null);
  if (!key) return items;
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, new TextEncoder().encode(JSON.stringify(items)));
  return { v: 1, iv: Array.from(iv), data };
}

async function open(raw: unknown): Promise<OutboxItem[]> {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw as OutboxItem[]; // stored before encryption existed
  const sealed = raw as Sealed;
  const key = await deviceKey();
  if (!key) return [];
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: new Uint8Array(sealed.iv) }, key, sealed.data);
  return JSON.parse(new TextDecoder().decode(plain)) as OutboxItem[];
}

export async function readOutbox(): Promise<OutboxItem[]> {
  try {
    return await open(await get(outboxKey()));
  } catch {
    return [];
  }
}

async function write(items: OutboxItem[]) {
  await set(outboxKey(), await seal(items));
  listeners.forEach((l) => l(items));
}

export function subscribeOutbox(l: Listener) {
  listeners.add(l);
  readOutbox().then(l);
  return () => {
    listeners.delete(l);
  };
}

export async function enqueue(item: Omit<OutboxItem, "attempts" | "queued_at">) {
  const items = await readOutbox();
  items.push({ ...item, attempts: 0, queued_at: new Date().toISOString() });
  await write(items);
  if ("serviceWorker" in navigator) {
    try {
      const reg = await navigator.serviceWorker.ready;
      (reg as ServiceWorkerRegistration & { sync?: { register(tag: string): Promise<void> } }).sync?.register("jeevia-outbox");
    } catch {
      /* Background Sync unsupported — the online listener below flushes instead */
    }
  }
}

const SIM_KEY = "jeevia.simulate_offline";

/** Demo switch for rural-camp mode: behaves as offline even when the network is up. */
export function isSimulatedOffline(): boolean {
  try {
    return sessionStorage.getItem(SIM_KEY) === "1";
  } catch {
    return false;
  }
}

export function setSimulatedOffline(on: boolean) {
  try {
    if (on) sessionStorage.setItem(SIM_KEY, "1");
    else sessionStorage.removeItem(SIM_KEY);
  } catch {
    /* ignore */
  }
}

let flushing = false;

/** Replays queued intakes in order. Stops at the first network failure. One tab at a time (Web Locks). */
export async function flushOutbox(): Promise<{ sent: number; remaining: number }> {
  if (flushing || isSimulatedOffline()) return { sent: 0, remaining: (await readOutbox()).length };
  const locks = (navigator as Navigator & { locks?: { request<T>(name: string, opts: { ifAvailable: boolean }, cb: (lock: unknown) => Promise<T>): Promise<T> } }).locks;
  if (!locks) return flushLocked();
  return locks.request(`jeevia-outbox:${outboxKey()}`, { ifAvailable: true }, async (lock) => (lock ? flushLocked() : { sent: 0, remaining: (await readOutbox()).length }));
}

/** Saves progress on one item (e.g. the patient created on the server) so a retry never repeats that step. */
async function saveProgress(clientRef: string, patch: Partial<OutboxItem>) {
  const items = await readOutbox();
  const i = items.findIndex((x) => x.client_ref === clientRef);
  if (i >= 0) {
    items[i] = { ...items[i], ...patch, intake: { ...items[i].intake, ...(patch.intake ?? {}) } };
    await write(items);
  }
}

/**
 * Preferred path: upload every queued ticket in one batch. The server checks each one (already synced, same
 * patient registered twice, same complaint twice) and allots queue tokens in capture order.
 */
async function flushBatch(items: OutboxItem[]): Promise<{ done: Set<string>; failed: Map<string, OutboxItem> } | null> {
  try {
    const results = await api.syncIntakes(
      items.slice(0, 50).map((it) => ({ client_ref: it.client_ref, new_patient: it.intake.patient_id ? null : it.new_patient ?? null, patient_id: it.intake.patient_id, consent: it.consent, intake: { ...it.intake, patient_id: undefined, captured_offline: true } })),
    );
    const done = new Set<string>();
    const failed = new Map<string, OutboxItem>();
    for (const r of results) {
      const it = items.find((x) => x.client_ref === r.client_ref);
      if (!it) continue;
      if (r.status === "error") failed.set(r.client_ref, { ...it, attempts: it.attempts + 1, last_error: r.detail ?? "error" });
      else done.add(r.client_ref);
    }
    return { done, failed };
  } catch (e) {
    const err = e as { status?: number };
    if (err.status === 404 || err.status === 405 || err.status === 501) return null; // older server: one by one
    throw e;
  }
}

async function flushLocked(): Promise<{ sent: number; remaining: number }> {
  flushing = true;
  try {
    const queued = await readOutbox();
    if (!queued.length) return { sent: 0, remaining: 0 };
    const batch = await flushBatch(queued).catch(() => ({ done: new Set<string>(), failed: new Map<string, OutboxItem>(), offline: true }));
    if (batch) {
      const now = await readOutbox();
      const rest = now.filter((x) => !batch.done.has(x.client_ref)).map((x) => batch.failed.get(x.client_ref) ?? x);
      await write(rest);
      return { sent: batch.done.size, remaining: rest.length };
    }
  } finally {
    flushing = false;
  }
  return flushOneByOne();
}

async function flushOneByOne(): Promise<{ sent: number; remaining: number }> {
  flushing = true;
  let sent = 0;
  try {
    const items = await readOutbox();
    const done = new Set<string>();
    const failed = new Map<string, OutboxItem>();
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      let patientId = it.intake.patient_id;
      try {
        if (!patientId && it.new_patient) {
          patientId = (await api.createPatient(it.new_patient)).id;
          await saveProgress(it.client_ref, { new_patient: null, intake: { ...it.intake, patient_id: patientId } });
        }
        const consent = await api.captureConsent({ ...it.consent, patient_id: patientId! });
        await api.submitIntake({ ...it.intake, patient_id: patientId!, consent_id: consent.id, captured_offline: true });
        done.add(it.client_ref);
        sent++;
      } catch (e) {
        const err = e as { status?: number; message?: string };
        const latest = { ...it, new_patient: patientId ? null : it.new_patient, intake: { ...it.intake, patient_id: patientId }, attempts: it.attempts + 1 };
        if (!err.status) {
          // Network still down: keep this and everything after it.
          failed.set(it.client_ref, { ...latest, last_error: "offline" });
          break;
        }
        failed.set(it.client_ref, { ...latest, last_error: err.message ?? "error" });
      }
    }
    // Re-read: items queued while we were sending must not be lost.
    const now = await readOutbox();
    const rest = now.filter((x) => !done.has(x.client_ref)).map((x) => failed.get(x.client_ref) ?? x);
    await write(rest);
    return { sent, remaining: rest.length };
  } finally {
    flushing = false;
  }
}

export function installOutboxAutoFlush() {
  const run = () => navigator.onLine && flushOutbox();
  window.addEventListener("online", run);
  navigator.serviceWorker?.addEventListener("message", (e) => {
    if (e.data?.type === "flush-outbox") run();
  });
  run();
  return () => window.removeEventListener("online", run);
}
