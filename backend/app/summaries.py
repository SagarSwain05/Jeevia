"""Doctor-queue summaries, made in batches (diagrams: "Batch AI Summarization Flow").

1. Collect   — the open visits in a doctor's queue (or the whole facility) whose summary is missing or stale.
2. Batch     — split into groups of `summary_batch_size` (20 → 70 patients = 20 + 20 + 20 + 10).
3. Summarise — one request per batch. Provider "template" builds the brief deterministically on the server;
               provider "anthropic" asks Claude for a short brief per patient (structured JSON output).
4. Map       — every brief comes back keyed by encounter id; ids we did not send are discarded.
5. Store     — saved with the record version (`source_version`) it was made from. When the record changes
               (new vitals, edits, override, referral, treatment) the brief turns "stale" and is redone next run.

Summaries are documentation helpers only: they never set or change urgency, never diagnose, and the original
record is always shown beside them. No names or phone numbers are sent to a model.
"""

import json
import logging
import threading
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Encounter, Summary
from .routing import ACTIVE

log = logging.getLogger("jeevia.summaries")
_running: set[str] = set()
_lock = threading.Lock()

LABELS = ("Triage reason", "Key details", "Relevant history", "Referral", "Suggested review")
SYSTEM = (
    "You write short pre-consultation briefs for a doctor's triage queue in an Indian health facility. "
    "For each patient record, write: `short` — one line (max 120 characters) naming the main complaint and the "
    "most important finding; and `bullets` — up to five {label, text} items using exactly these labels where "
    "relevant: Triage reason, Key details, Relevant history, Referral, Suggested review. "
    "Rules: restate only what is in the record; never diagnose, never suggest medicines or doses, never change "
    "or comment on the urgency level (it is set by fixed clinical rules); if something important is missing, say "
    "it is not recorded. 'Suggested review' names the department or check the record points to, e.g. "
    "'General Medicine review' or 'Recheck BP'. Return one item per record, keyed by its encounter_id."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "summaries": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "encounter_id": {"type": "string"},
                    "short": {"type": "string"},
                    "bullets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"label": {"type": "string"}, "text": {"type": "string"}},
                            "required": ["label", "text"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["encounter_id", "short", "bullets"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["summaries"],
    "additionalProperties": False,
}


# ── status ────────────────────────────────────────────
def latest(db: Session, e: Encounter) -> Summary | None:
    return db.scalar(select(Summary).where(Summary.encounter_id == e.id, Summary.status == "ready").order_by(Summary.created_at.desc()).limit(1))


def status_of(e: Encounter, s: Summary | None) -> str:
    if s is None:
        return "pending"
    return "ready" if s.source_version >= (e.source_version or 1) else "stale"


def latest_out(db: Session, e: Encounter):
    from .schemas import SummaryOut

    s = latest(db, e)
    if not s:
        return None
    return SummaryOut(id=s.id, encounter_id=e.id, source_version=s.source_version, current=s.source_version >= (e.source_version or 1), short=s.short, bullets=s.bullets or [], model=s.model, created_at=s.created_at)


def latest_map(db: Session, ids: list[str]) -> dict[str, Summary]:
    out: dict[str, Summary] = {}
    if not ids:
        return out
    for s in db.scalars(select(Summary).where(Summary.encounter_id.in_(ids), Summary.status == "ready").order_by(Summary.created_at)):
        out[s.encounter_id] = s  # later rows win
    return out


def queue_scope(db: Session, facility_id: str, doctor_id: str | None) -> list[Encounter]:
    q = select(Encounter).where(Encounter.facility_id == facility_id, Encounter.status.in_(ACTIVE))
    if doctor_id:
        q = q.where(Encounter.assigned_doctor_id == doctor_id)
    return list(db.scalars(q))


def counts(db: Session, facility_id: str, doctor_id: str | None) -> dict:
    rows = queue_scope(db, facility_id, doctor_id)
    m = latest_map(db, [e.id for e in rows])
    c = {"ready": 0, "pending": 0, "stale": 0}
    for e in rows:
        c[status_of(e, m.get(e.id))] += 1
    return {**c, "running": _key(facility_id, doctor_id) in _running, "provider": provider_name()}


# ── records sent for summarising (no names, no phone numbers) ──
def record(e: Encounter) -> dict:
    n, i = e.note or {}, e.intake or {}
    return {
        "encounter_id": e.id,
        "age": e.patient.age,
        "sex": e.patient.sex,
        "visit_type": e.category,
        "urgency_from_rules": e.urgency,
        "chief_complaint": e.chief_complaint,
        "scenarios": i.get("scenarios") or [],
        "answers": [f"{a.get('question')}: {a.get('answer')}" for a in i.get("answers", [])],
        "duration": i.get("duration"),
        "severity": i.get("severity"),
        "vitals": [f"{v['label']} {v['value']}{' ' + v['unit'] if v.get('unit') else ''} ({v.get('status')})" for v in n.get("vitals", [])],
        "lab_values": [f"{v['label']} {v['value']} ({v.get('status')})" for v in n.get("labs", [])],
        "flags": [f["label"] for f in n.get("flags", [])],
        "missing": n.get("missing_info", []),
        "history": [t["event"] for t in n.get("timeline", []) if t.get("when") != "Today"],
        "observations": [o.get("note") for o in n.get("observations", []) if o.get("note")],
        "maternal": i.get("maternal"),
        "chronic": i.get("chronic"),
        "referral_in": bool(e.referral_in_id),
    }


# ── providers ─────────────────────────────────────────
def provider_name() -> str:
    s = get_settings()
    return "anthropic" if s.summary_provider == "anthropic" and s.anthropic_api_key else "template"


def template(records: list[dict]) -> list[dict]:
    from .triage.scenarios import departments_for
    from .departments import STANDARD

    out = []
    for r in records:
        abnormal = [v for v in r["vitals"] + r["lab_values"] if "(abnormal)" in v]
        key = ", ".join(abnormal[:2]) or (r["flags"][0] if r["flags"] else "no red flags recorded")
        short = f"{r['chief_complaint']}{' · ' + r['duration'] if r['duration'] else ''} — {key}"[:140]
        bullets = [{"label": "Triage reason", "text": "; ".join(r["flags"][:3]) or "Routine — no rule criteria met"}]
        details = [f"{r['age']}{r['sex']}", *(r["vitals"][:4]), *(r["answers"][:2])]
        bullets.append({"label": "Key details", "text": "; ".join(details)})
        bullets.append({"label": "Relevant history", "text": "; ".join(r["history"][:2]) or "Not recorded"})
        bullets.append({"label": "Referral", "text": "Referred in from another facility" if r["referral_in"] else "None"})
        dept = next(iter(departments_for(r["scenarios"])), "GEN")
        missing = f"; missing: {', '.join(r['missing'][:2])}" if r["missing"] else ""
        bullets.append({"label": "Suggested review", "text": f"{STANDARD.get(dept, ('General OPD',))[0]} review{missing}"})
        out.append({"encounter_id": r["encounter_id"], "short": short, "bullets": bullets})
    return out


def anthropic(records: list[dict]) -> list[dict]:
    import anthropic as sdk

    s = get_settings()
    client = sdk.Anthropic(api_key=s.anthropic_api_key, max_retries=2, timeout=120.0)
    response = client.beta.messages.create(
        model=s.summary_model,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        system=SYSTEM,
        messages=[{"role": "user", "content": "Patient records (JSON):\n" + json.dumps(records, ensure_ascii=False, default=str)}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("summary request declined")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("summary response truncated")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)["summaries"]


# ── batch run ─────────────────────────────────────────
def _key(facility_id: str, doctor_id: str | None) -> str:
    return f"{facility_id}:{doctor_id or '*'}"


def due(db: Session, facility_id: str, doctor_id: str | None) -> list[Encounter]:
    rows = queue_scope(db, facility_id, doctor_id)
    m = latest_map(db, [e.id for e in rows])
    return [e for e in rows if status_of(e, m.get(e.id)) != "ready"]


def run(db: Session, facility_id: str, doctor_id: str | None) -> dict:
    """Summarise everything due in this queue, batch by batch. Returns counts."""
    s = get_settings()
    todo = due(db, facility_id, doctor_id)
    size = max(1, s.summary_batch_size)
    made = 0
    for start in range(0, len(todo), size):
        batch = todo[start : start + size]
        versions = {e.id: e.source_version or 1 for e in batch}
        recs = [record(e) for e in batch]
        model = provider_name()
        try:
            items = anthropic(recs) if model == "anthropic" else template(recs)
            model = s.summary_model if model == "anthropic" else "template-v1"
        except Exception:
            log.exception("summary batch failed; using the template")
            items, model = template(recs), "template-v1 (AI unavailable)"
        batch_id = f"bat_{uuid.uuid4().hex[:10]}"
        for it in items:
            eid = it.get("encounter_id")
            if eid not in versions:  # mapping & validation: only ids we sent
                continue
            bullets = [{"label": str(b.get("label", ""))[:40], "text": str(b.get("text", ""))[:400]} for b in (it.get("bullets") or [])][:6]
            db.add(Summary(encounter_id=eid, source_version=versions[eid], status="ready", short=str(it.get("short", ""))[:300], bullets=bullets, model=model, batch_id=batch_id))
            made += 1
        db.commit()
    return {"summarised": made, "batches": -(-len(todo) // size) if todo else 0}


def run_in_background(session_factory, facility_id: str, doctor_id: str | None) -> bool:
    """Start a run unless one is already going for this queue. True when started."""
    key = _key(facility_id, doctor_id)
    with _lock:
        if key in _running:
            return False
        _running.add(key)

    def work():
        try:
            with session_factory() as db:
                run(db, facility_id, doctor_id)
        except Exception:
            log.exception("summary run failed")
        finally:
            with _lock:
                _running.discard(key)

    threading.Thread(target=work, name=f"summaries-{key}", daemon=True).start()
    return True
