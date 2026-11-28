"""Domain logic shared by routers and the seed script."""

import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .models import Consent, Encounter, Escalation, Facility, FileObject, Patient, User
from .schemas import ADMIN_ROLES, ConsentOut, EncounterOut, FitnessOut, PatientOut, WorkerInfo
from .triage.pipeline import build_note, infer_specialist
from .triage.rules import evaluate


def aware(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def now() -> datetime:
    return datetime.now(timezone.utc)


def escalate_after(urgency: str) -> int | None:
    s = get_settings()
    return {"red": s.escalate_red_min, "orange": s.escalate_orange_min, "yellow": s.escalate_yellow_min}.get(urgency)


def next_patient_code(db: Session) -> str:
    """JVA-P001, JVA-P002 … from an atomic counter (safe across API instances); skips codes already taken."""
    from .counters import next_value

    while True:
        n = next_value(db, "patient_code", lambda: db.scalar(select(func.count(Patient.id))) or 0)
        code = f"JVA-P{n:03d}"
        if not db.scalar(select(Patient.id).where(Patient.code == code)):
            return code


def visible_patients(facility_id: str):
    """SQL condition: patients a facility's staff may find — registered there, seen there, or on the roster of the
    organisation that runs it. Anyone else needs the patient ID *and* the phone number (see by-code look-up)."""
    from sqlalchemy import or_

    from .models import Facility as F

    org = select(F.organisation_id).where(F.id == facility_id, F.organisation_id.is_not(None)).scalar_subquery()
    return or_(
        Patient.registered_facility_id == facility_id,
        Patient.id.in_(select(Encounter.patient_id).where(Encounter.facility_id == facility_id)),
        Patient.organisation_id == org,
    )


def patient_visible(db: Session, user: User, p: Patient) -> bool:
    if not user.facility_id:
        return False
    return bool(db.scalar(select(Patient.id).where(Patient.id == p.id, visible_patients(user.facility_id))))


def own_patient(db: Session, user: User) -> Patient | None:
    """A patient account links to exactly one record (phone + name) even on a shared household phone."""
    return db.scalar(select(Patient).where(Patient.phone == user.phone, Patient.name == user.name))


_token_lock = threading.Lock()


def local_day(d: datetime) -> str:
    return d.astimezone(ZoneInfo(get_settings().timezone)).date().isoformat()


def next_token(db: Session, facility_id: str, day: str) -> str:
    """Daily running number per facility: T-001, T-002 … (resets at local midnight). Atomic across instances."""
    from .counters import next_value

    n = next_value(db, f"token:{facility_id}:{day}", lambda: db.scalar(select(func.count(Encounter.id)).where(Encounter.facility_id == facility_id, Encounter.token_date == day)) or 0)
    return f"T-{n:03d}"


def create_encounter(db: Session, intake: dict, patient: Patient, created: datetime | None = None, channel: str = "staff_kiosk") -> Encounter:
    with _token_lock:
        return _create_encounter(db, intake, patient, created, channel)


def _create_encounter(db: Session, intake: dict, patient: Patient, created: datetime | None, channel: str) -> Encounter:
    created = created or now()
    # Earlier visits at this facility only: another facility's notes are not shared without a referral.
    history = list(
        db.scalars(select(Encounter).where(Encounter.patient_id == patient.id, Encounter.facility_id == intake["facility_id"]).order_by(Encounter.created_at.desc()))
    )
    files = [f for f in (db.get(FileObject, fid) for fid in intake.get("file_ids", [])) if f]
    urgency, hits = evaluate(intake, patient.age)
    consent = db.get(Consent, intake["consent_id"]) if intake.get("consent_id") else None
    note = build_note(intake=intake, patient=patient, hits=hits, files=files, history=history, proxy=bool(consent and consent.mode == "proxy"))
    specialist = infer_specialist(intake, patient.age)
    facility = db.get(Facility, intake["facility_id"])
    on_site = any(s["key"] == specialist and s["available"] for s in (facility.specialists if facility else []))
    esc = escalate_after(urgency)
    enc = Encounter(
        patient_id=patient.id,
        facility_id=intake["facility_id"],
        category=intake["category"],
        status="queued",
        chief_complaint=intake["chief_complaint"],
        created_at=created,
        urgency=urgency,
        rules_urgency=urgency,
        urgency_source="rules",
        note=note,
        intake=intake,
        referral_needed=True if urgency == "red" and not on_site else None,
        specialist_required=specialist,
        escalation_due_at=created + timedelta(minutes=esc) if esc else None,
        consent_id=intake.get("consent_id"),
        client_ref=intake["client_ref"],
        channel=channel,
    )
    day = local_day(now())
    enc.token_date = day
    enc.token = next_token(db, intake["facility_id"], day)
    db.add(enc)
    db.flush()
    for f in files:
        f.encounter_id, f.facility_id = enc.id, enc.facility_id
    from .routing import route

    route(db, enc)
    return enc


def bump(e: Encounter) -> None:
    """The clinical record changed: AI summaries made from the older version become stale."""
    e.source_version = (e.source_version or 1) + 1


def record_observations(db: Session, e: Encounter, user: User, vitals: dict, note: str) -> None:
    """Bedside vitals / observations from a nurse or doctor. The note is rebuilt from the updated intake and the
    deterministic rules run again, so new vitals (e.g. SpO2 88%) can raise urgency. A doctor's override is kept."""
    intake = dict(e.intake or {})
    if vitals:
        intake["vitals"] = {**(intake.get("vitals") or {}), **vitals}
    e.intake = intake
    urgency, hits = evaluate(intake, e.patient.age)
    history = [x for x in db.scalars(select(Encounter).where(Encounter.patient_id == e.patient_id, Encounter.facility_id == e.facility_id).order_by(Encounter.created_at.desc())) if x.id != e.id]
    files = [f for f in (db.get(FileObject, fid) for fid in intake.get("file_ids", [])) if f]
    consent = db.get(Consent, intake["consent_id"]) if intake.get("consent_id") else None
    old = dict(e.note or {})
    new = build_note(intake=intake, patient=e.patient, hits=hits, files=files, history=history, proxy=bool(consent and consent.mode == "proxy"))
    if old.get("edited_by"):  # keep what a clinician wrote by hand
        new.update({k: old[k] for k in ("summary", "missing_info", "edited_by", "edited_at") if k in old})
    obs = list(old.get("observations") or [])
    obs.append({"by": user.name, "role": user.role, "at": now().isoformat(), "vitals": vitals, "note": note or None})
    new["observations"] = obs
    e.note = new
    bump(e)
    e.rules_urgency = urgency
    if e.urgency_source == "rules" and urgency != e.urgency:
        e.urgency = urgency
        esc = escalate_after(urgency)
        e.escalation_due_at = aware(e.created_at) + timedelta(minutes=esc) if esc else None


def encounter_out(e: Encounter, viewer: User) -> EncounterOut:
    out = EncounterOut(
        id=e.id,
        patient=PatientOut.model_validate(e.patient),
        facility_id=e.facility_id,
        category=e.category,
        status=e.status,
        chief_complaint=e.chief_complaint,
        created_at=aware(e.created_at),
        urgency=e.urgency,
        urgency_source=e.urgency_source,
        note=e.note,
        intake=e.intake,
        override=e.override,
        reviewed_by=e.reviewed_by,
        reviewed_at=aware(e.reviewed_at),
        referral_needed=e.referral_needed,
        specialist_required=e.specialist_required,
        escalation_due_at=aware(e.escalation_due_at),
        token=e.token,
        channel=e.channel,
        worker=_worker_info(e) if viewer.role not in ("patient", "kiosk") else None,
        consent=ConsentOut.model_validate(e.consent) if e.consent else None,
        source_version=e.source_version or 1,
        treatment=e.treatment,
        assigned_at=aware(e.assigned_at),
    )
    if viewer.role not in ("patient", "kiosk"):
        _attach_routing(e, out)
    try:
        out.patient_summary = patient_summary_for(e)
    except Exception:  # a summary must never break the record itself
        import logging

        logging.getLogger("jeevia").exception("patient summary failed")
    if viewer.role in ("patient", "kiosk"):
        # Health outputs stay reviewer-facing: no urgency, no AI note, no override.
        out.urgency = None
        out.note = None
        out.override = None
        out.escalation_due_at = None
        out.specialist_required = None
        out.referral_needed = None
    return out


def patient_summary_for(e: Encounter, lang: str | None = None) -> dict:
    from sqlalchemy import select as _select
    from sqlalchemy.orm import object_session

    from .clinical.brief import patient_summary
    from .models import Department, Referral

    db = object_session(e)
    dept = db.get(Department, e.department_id).name if db is not None and e.department_id and db.get(Department, e.department_id) else None
    ref = None
    if db is not None and e.status == "referred":
        ref = db.scalar(_select(Referral).where(Referral.encounter_id == e.id).order_by(Referral.created_at.desc()).limit(1))
    return patient_summary(e, lang, ref, dept)


def _attach_routing(e: Encounter, out: EncounterOut) -> None:
    """Department, assigned staff, incoming referral, AI summary — for staff views."""
    from sqlalchemy.orm import object_session

    from .models import Department, Referral
    from .schemas import DepartmentOut
    from .summaries import latest_out
    from .triage.scenarios import high_complexity

    db = object_session(e)
    if db is None:
        return
    if e.department_id:
        d = db.get(Department, e.department_id)
        out.department = DepartmentOut.model_validate(d) if d else None
    for attr in ("doctor", "nurse"):
        uid = getattr(e, f"assigned_{attr}_id")
        if uid:
            u = db.get(User, uid)
            setattr(out, f"assigned_{attr}_id", uid)
            setattr(out, f"assigned_{attr}_name", u.name if u else None)
    if e.referral_in_id:
        r = db.get(Referral, e.referral_in_id)
        if r:
            from .routers.referral_views import referral_out

            out.referral_in = referral_out(db, r)
    out.ai_summary = latest_out(db, e)
    out.high_complexity = high_complexity(e.intake or {})


def _worker_info(e: Encounter) -> WorkerInfo | None:
    p = e.patient
    if not p.organisation_id:
        return None
    from sqlalchemy.orm import object_session

    from .models import FitnessAssessment, Organisation

    db = object_session(e)
    org = db.get(Organisation, p.organisation_id) if db else None
    latest = db.scalar(select(FitnessAssessment).where(FitnessAssessment.patient_id == p.id).order_by(FitnessAssessment.assessed_at.desc()).limit(1)) if db else None
    return WorkerInfo(
        organisation_id=p.organisation_id, organisation_name=org.name if org else "", employee_code=p.employee_code, department=p.department,
        latest=FitnessOut.model_validate(latest) if latest else None,
    )


def referred_to(db: Session, e: Encounter, facility_id: str | None) -> bool:
    """True when this visit's referral was accepted by `facility_id` (its doctors may read the referring note)."""
    from .models import Referral

    if not facility_id:
        return False
    return bool(db.scalar(select(Referral.id).where(Referral.encounter_id == e.id, Referral.to_facility_id == facility_id, Referral.status == "accepted").limit(1)))


def load_encounter(db: Session, eid: str, user: User, *, clinical: bool = True, read_only: bool = False) -> Encounter:
    if clinical and (user.role in ADMIN_ROLES or user.role in ("employer", "kiosk")):
        raise HTTPException(403, "This role cannot read clinical notes")
    e = db.get(Encounter, eid)
    if not e:
        raise HTTPException(404, "Encounter not found")
    if user.role == "patient":
        mine = own_patient(db, user)
        if not mine or mine.id != e.patient_id:
            raise HTTPException(403, "Not your record")
    elif not user.facility_id or e.facility_id != user.facility_id:
        if not (read_only and referred_to(db, e, user.facility_id)):
            raise HTTPException(403, "Encounter belongs to another facility")
    return e


URGENCY_WORD = {"red": "critical", "orange": "urgent", "yellow": "semi-urgent", "green": "non-urgent"}
_escalation_lock = threading.Lock()


def auto_escalate(db: Session) -> None:
    """Critical/semi-urgent cases that wait past their window are escalated to the senior MO.

    Evaluated lazily on queue / escalation / stats reads; the lock stops two concurrent reads from
    raising the same escalation twice.
    """
    with _escalation_lock:
        _auto_escalate(db)


def _auto_escalate(db: Session) -> None:
    t = now()
    due = list(db.scalars(select(Encounter).where(Encounter.status == "queued", Encounter.escalation_due_at.is_not(None))))
    changed = False
    for e in due:
        if aware(e.escalation_due_at) > t:
            continue
        if db.scalar(select(Escalation.id).where(Escalation.encounter_id == e.id)):
            continue
        reason = f"Unreviewed {URGENCY_WORD.get(e.urgency, e.urgency)} case past {escalate_after(e.urgency)} min"
        db.add(Escalation(encounter_id=e.id, raised_by="Escalation timer", raised_at=aware(e.escalation_due_at), to_role="senior_mo", reason=reason, auto=True))
        e.status = "escalated"
        audit.record(db, None, "ESCALATE", "encounter", e.id, reason, e.patient.code, e.facility_id)
        changed = True
    if changed:
        db.commit()
