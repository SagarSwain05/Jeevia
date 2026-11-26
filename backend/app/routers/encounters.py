"""Intake submission, triage queue, review actions (confirm / edit / override), escalation,
referral and export (E1–E7)."""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import audit, exports
from ..config import get_settings
from ..models import Consent, Device, Encounter, FileObject, Escalation, Facility, FitnessAssessment, Patient, Referral, Reminder, User
from ..schemas import (
    REVIEWER_ROLES,
    AckIn,
    EncounterOut,
    EncounterPatch,
    EscalationIn,
    EscalationOut,
    ExportFormat,
    FitnessIn,
    FitnessOut,
    IntakeIn,
    NotePatch,
    ObservationIn,
    OverrideIn,
    QueueItem,
    ReferralIn,
    ReferralOut,
    ReferralAcceptIn,
)
from ..security import DB, CurrentUser, DeviceHeader, require
from ..services import auto_escalate, create_encounter, encounter_out, escalate_after, load_encounter, now, own_patient, record_observations
from .facilities import get_facility

router = APIRouter(tags=["encounters"])
Reviewer = Annotated[User, Depends(require(*REVIEWER_ROLES))]
Doctor = Annotated[User, Depends(require("doctor"))]
RANK = {"red": 0, "orange": 1, "yellow": 2, "green": 3}


@router.post("/encounters", response_model=EncounterOut)
def submit_intake(body: IntakeIn, user: CurrentUser, db: DB, device_id: DeviceHeader = None):
    if user.role not in ("nurse", "doctor", "receptionist", "supervisor", "patient", "kiosk"):
        raise HTTPException(403, "Not allowed")
    dup = db.scalar(select(Encounter).where(Encounter.client_ref == body.client_ref))
    if dup:
        return encounter_out(dup, user)  # idempotent offline replay
    p = db.get(Patient, body.patient_id)
    if not p:
        raise HTTPException(404, "Patient not found")
    if not db.get(Facility, body.facility_id):
        raise HTTPException(422, "Unknown facility")
    if user.role == "patient":
        mine = own_patient(db, user)
        if not mine or mine.id != p.id:
            raise HTTPException(403, "Patients can only submit their own intake")
        fac = db.get(Facility, body.facility_id)
        # Booking is limited to the patient's own district; elsewhere they need a referral from their facility.
        if p.district and fac.id != p.registered_facility_id and fac.district.strip().lower() != p.district.strip().lower():
            raise HTTPException(403, f"{fac.name} is outside your district ({p.district}). Book a facility in your district — they can refer you if needed.")
    else:
        if body.facility_id != user.facility_id:
            raise HTTPException(403, "Intakes can only be submitted for your own facility")
        if user.role != "kiosk" and get_settings().require_bound_device:
            dev = db.get(Device, device_id) if device_id else None
            if not dev or dev.revoked or dev.facility_id != user.facility_id:
                raise HTTPException(403, "This device is not bound to your facility — bind it from the kiosk screen")
            dev.last_seen_at = now()
    if not body.consent_id:
        raise HTTPException(422, "Consent must be captured before intake")
    consent = db.get(Consent, body.consent_id)
    if not consent or consent.patient_id != p.id:
        raise HTTPException(422, "Consent record does not belong to this patient — capture consent again")
    for fid in body.file_ids:
        f = db.get(FileObject, fid)
        if not f or f.encounter_id is not None or f.uploaded_by != user.id:
            raise HTTPException(422, "One of the attached documents is not available to this check-in — upload it again")
    intake = body.model_dump(mode="json")
    captured = body.captured_at if body.captured_at and body.captured_at < now() else None
    try:
        channel = {"kiosk": "kiosk_link", "patient": "patient_app"}.get(user.role, "staff_kiosk")
        enc = create_encounter(db, intake, p, captured, channel)
    except IntegrityError:
        db.rollback()
        dup = db.scalar(select(Encounter).where(Encounter.client_ref == body.client_ref))
        if dup is None:
            raise HTTPException(409, "The check-in could not be saved — please submit it again")
        return encounter_out(dup, user)
    if body.reuse_file_ids:
        from .flow import attach_reused

        attach_reused(db, user, enc, body.reuse_file_ids)
    m = body.maternal
    if m and m.next_checkup and m.reminder_channel != "none":
        try:
            from datetime import datetime, timezone

            due = datetime.fromisoformat(m.next_checkup).replace(tzinfo=timezone.utc)
            db.add(Reminder(patient_id=p.id, kind="anc_checkup", due_at=due, channel=m.reminder_channel or "sms", message=f"ANC check-up reminder for {p.name}"))
        except ValueError:
            pass
    audit.record(db, user, "CREATE", "encounter", enc.id, f"Intake submitted{' (offline, synced)' if body.captured_offline else ''}; rules engine: {enc.urgency}", p.code, enc.facility_id)
    if enc.note and enc.note["disagreements"]:
        detail = "; ".join(f"{d['field']}: " + " vs ".join(v["value"] for v in d["values"]) for d in enc.note["disagreements"])
        audit.record(db, None, "DISAGREEMENT", "encounter", enc.id, detail, p.code, enc.facility_id)
    db.commit()
    return encounter_out(enc, user)


@router.get("/queue", response_model=list[QueueItem])
def queue(user: Reviewer, db: DB, facility_id: str = Query(...), mine: bool = False, department_id: str | None = None):
    """Open visits, most urgent first; within a level, referral patients first, then the longest wait.
    `mine`: only the patients assigned to me. Doctors' summaries are refreshed in the background."""
    from .. import summaries
    from ..db import SessionLocal
    from ..models import Department
    from ..routing import ACTIVE
    from ..triage.scenarios import high_complexity

    if facility_id != user.facility_id:
        raise HTTPException(403, "You can only view your own facility's queue")
    auto_escalate(db)
    from ..routing import fill_unassigned

    if db.scalar(select(Encounter.id).where(Encounter.facility_id == facility_id, Encounter.status.in_(("queued", "in_review", "escalated")), (Encounter.assigned_doctor_id.is_(None)) | (Encounter.assigned_nurse_id.is_(None))).limit(1)):
        if fill_unassigned(db, facility_id):  # visits from before routing, or that waited for staff to come on duty
            db.commit()
    q = select(Encounter).where(Encounter.facility_id == facility_id, Encounter.status.in_(ACTIVE + ("observation",)))
    if mine:
        q = q.where((Encounter.assigned_doctor_id if user.role == "doctor" else Encounter.assigned_nurse_id) == user.id)
    if department_id:
        q = q.where(Encounter.department_id == department_id)
    rows = list(db.scalars(q))
    deps = {d.id: d for d in db.scalars(select(Department).where(Department.facility_id == facility_id))}
    people = {u.id: u.name for u in db.scalars(select(User).where(User.facility_id == facility_id, User.role.in_(("doctor", "nurse"))))}
    sums = summaries.latest_map(db, [e.id for e in rows])
    t = now()
    items = []
    for e in rows:
        n = e.note or {}
        d = deps.get(e.department_id)
        sm = sums.get(e.id)
        items.append(
            QueueItem(
                encounter_id=e.id,
                token=e.token,
                channel=e.channel,
                patient_code=e.patient.code,
                patient_name=e.patient.name,
                age=e.patient.age,
                sex=e.patient.sex,
                category=e.category,
                chief_complaint=e.chief_complaint,
                urgency=e.urgency,
                status=e.status,
                created_at=e.created_at,
                wait_minutes=max(0, round((t - e.created_at).total_seconds() / 60)),
                flag_count=sum(1 for f in n.get("flags", []) if f["severity"] != "info"),
                needs_check_count=sum(1 for v in [*n.get("vitals", []), *n.get("labs", [])] if v.get("needs_check")),
                language=e.patient.language,
                escalation_due_at=e.escalation_due_at,
                vitals_recorded=bool(n.get("vitals")),
                observation_count=len(n.get("observations") or []),
                department_code=d.code if d else None,
                department_name=d.name if d else None,
                assigned_doctor_id=e.assigned_doctor_id,
                assigned_doctor_name=people.get(e.assigned_doctor_id),
                assigned_nurse_id=e.assigned_nurse_id,
                assigned_nurse_name=people.get(e.assigned_nurse_id),
                is_referral=bool(e.referral_in_id),
                high_complexity=high_complexity(e.intake or {}),
                summary_status=summaries.status_of(e, sm),
                summary_short=sm.short if sm else None,
            )
        )
    if user.role == "doctor" and any(i.summary_status != "ready" for i in items):
        summaries.run_in_background(SessionLocal, facility_id, user.id if mine else None)
    return sorted(items, key=lambda i: (RANK[i.urgency], not i.is_referral, -i.wait_minutes))


@router.get("/encounters/{eid}", response_model=EncounterOut)
def get_encounter(eid: str, user: CurrentUser, db: DB):
    e = load_encounter(db, eid, user, read_only=True)
    if e.status == "queued" and user.role in REVIEWER_ROLES and e.facility_id == user.facility_id:
        e.status = "in_review"
    audit.record(db, user, "VIEW", "encounter", eid, "Triage note viewed", e.patient.code, e.facility_id)
    return encounter_out(e, user)


@router.patch("/encounters/{eid}", response_model=EncounterOut)
def patch_encounter(eid: str, body: EncounterPatch, user: Doctor, db: DB):
    e = load_encounter(db, eid, user)
    if body.referral_needed is not None:
        e.referral_needed = body.referral_needed
        audit.record(db, user, "UPDATE", "encounter", eid, f"Referral needed: {'yes' if body.referral_needed else 'no'}", e.patient.code, e.facility_id)
    return encounter_out(e, user)


@router.post("/encounters/{eid}/observations", response_model=EncounterOut)
def add_observations(eid: str, body: ObservationIn, user: Reviewer, db: DB):
    """Nurse (or doctor) records vitals and bedside observations. Rules are re-run on the new vitals."""
    e = load_encounter(db, eid, user)
    vitals = {k: v for k, v in (body.vitals.model_dump() if body.vitals else {}).items() if v is not None}
    note = (body.note or "").strip()
    if not vitals and not note:
        raise HTTPException(422, "Enter at least one vital sign or an observation")
    before = e.urgency
    record_observations(db, e, user, vitals, note)
    parts = [f"{k}={v}" for k, v in vitals.items()] + ([f"note: {note[:120]}"] if note else [])
    change = f"; urgency {before} → {e.urgency} (rules)" if e.urgency != before else ""
    audit.record(db, user, "UPDATE", "encounter", e.id, f"Observations recorded by {user.role}: {', '.join(parts)}{change}", e.patient.code, e.facility_id)
    return encounter_out(e, user)


@router.post("/encounters/{eid}/confirm", response_model=EncounterOut)
def confirm(eid: str, user: Doctor, db: DB):
    e = load_encounter(db, eid, user)
    e.status, e.reviewed_by, e.reviewed_at = "confirmed", user.name, now()
    audit.record(db, user, "CONFIRM", "encounter", eid, "Triage note reviewed and confirmed", e.patient.code, e.facility_id)
    return encounter_out(e, user)


@router.patch("/encounters/{eid}/note", response_model=EncounterOut)
def edit_note(eid: str, body: NotePatch, user: Reviewer, db: DB):
    e = load_encounter(db, eid, user)
    if not e.note:
        raise HTTPException(404, "No note")
    patch = body.model_dump(exclude_none=True)
    e.note = {**e.note, **patch, "edited_by": user.name, "edited_at": now().isoformat()}
    from ..services import bump

    bump(e)
    audit.record(db, user, "UPDATE", "encounter", eid, f"Note edited: {', '.join(patch) or 'nothing'}", e.patient.code, e.facility_id)
    return encounter_out(e, user)


@router.post("/encounters/{eid}/override", response_model=EncounterOut)
def override(eid: str, body: OverrideIn, user: Doctor, db: DB):
    """Human-in-the-loop override. The rules-engine output stays in `rules_urgency`; a written reason is mandatory."""
    e = load_encounter(db, eid, user)
    frm = e.urgency
    e.override = {"from_urgency": frm, "to_urgency": body.to_urgency, "category": body.category, "reason": body.reason, "by": user.name, "at": now().isoformat()}
    e.urgency = body.to_urgency
    e.urgency_source = "override"
    from ..services import bump

    bump(e)
    esc = escalate_after(body.to_urgency)
    e.escalation_due_at = e.created_at + timedelta(minutes=esc) if esc else None
    audit.record(db, user, "OVERRIDE", "encounter", eid, f'Urgency {frm} → {body.to_urgency} ({body.category}). Reason: "{body.reason}". Rules-engine output ({e.rules_urgency}) retained.', e.patient.code, e.facility_id)
    return encounter_out(e, user)


@router.get("/encounters/{eid}/export")
def export(eid: str, user: Doctor, db: DB, format: ExportFormat = "pdf"):
    e = load_encounter(db, eid, user)
    data = encounter_out(e, user).model_dump(mode="json")
    fac = get_facility(e.facility_id, db)
    body, mime, name = exports.build(data, format, {"name": fac.name, "district": fac.district, "state": fac.state})
    audit.record(db, user, "EXPORT", "encounter", eid, f"Triage note exported as {format.upper()}", e.patient.code, e.facility_id)
    disp = "inline" if format == "print" else "attachment"
    return Response(body, media_type=mime, headers={"Content-Disposition": f'{disp}; filename="{name}"'})


@router.post("/encounters/{eid}/fitness", response_model=FitnessOut)
def record_fitness(eid: str, body: FitnessIn, user: Doctor, db: DB):
    """Occupational fitness outcome for a worker. The employer sees this outcome only."""
    e = load_encounter(db, eid, user)
    if not e.patient.organisation_id:
        raise HTTPException(422, "This patient is not on an employer's roster")
    a = FitnessAssessment(
        patient_id=e.patient_id, organisation_id=e.patient.organisation_id, encounter_id=e.id, status=body.status,
        restrictions=(body.restrictions or "").strip() or None, valid_until=body.valid_until, assessed_by=user.name, assessed_by_id=user.id,
    )
    db.add(a)
    db.flush()
    audit.record(db, user, "UPDATE", "fitness", a.id, f"Fitness recorded: {body.status}{' until ' + body.valid_until if body.valid_until else ''}", e.patient.code, e.facility_id)
    db.refresh(a)
    return a


# ── Escalations ───────────────────────────────────────
def esc_out(x: Escalation) -> EscalationOut:
    return EscalationOut(
        id=x.id, encounter_id=x.encounter_id, patient_name=x.encounter.patient.name, urgency=x.encounter.urgency,
        raised_by=x.raised_by, raised_at=x.raised_at, to_role=x.to_role, reason=x.reason, auto=x.auto, status=x.status,
        acknowledged_by=x.acknowledged_by, acknowledged_at=x.acknowledged_at, ack_note=x.ack_note,
    )


@router.post("/encounters/{eid}/escalations", response_model=EscalationOut)
def escalate(eid: str, body: EscalationIn, user: Reviewer, db: DB):
    e = load_encounter(db, eid, user)
    x = Escalation(encounter_id=e.id, raised_by=user.name, to_role=body.to_role, reason=body.reason.strip())
    db.add(x)
    e.status = "escalated"
    db.flush()
    audit.record(db, user, "ESCALATE", "encounter", e.id, f"Escalated to {body.to_role}: {body.reason.strip()}", e.patient.code, e.facility_id)
    db.refresh(x)
    return esc_out(x)


@router.get("/escalations", response_model=list[EscalationOut])
def list_escalations(user: Reviewer, db: DB, status: str | None = None):
    auto_escalate(db)
    q = select(Escalation).join(Encounter).where(Encounter.facility_id == user.facility_id).order_by(Escalation.raised_at.desc())
    if status:
        q = q.where(Escalation.status == status)
    return [esc_out(x) for x in db.scalars(q).unique()]


@router.post("/escalations/{xid}/acknowledge", response_model=EscalationOut)
def acknowledge(xid: str, body: AckIn, user: Doctor, db: DB):
    x = db.get(Escalation, xid)
    if not x or x.encounter.facility_id != user.facility_id:
        raise HTTPException(404, "Escalation not found")
    x.status, x.acknowledged_by, x.acknowledged_at, x.ack_note = "acknowledged", user.name, now(), body.note or None
    if x.encounter.status == "escalated":
        x.encounter.status = "in_review"
    audit.record(db, user, "ACKNOWLEDGE", "escalation", xid, f"Escalation acknowledged{': ' + body.note if body.note else ''}", x.encounter.patient.code, user.facility_id)
    return esc_out(x)


# ── Referrals ─────────────────────────────────────────
REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def ref_out(r: Referral, db=None) -> ReferralOut:
    from sqlalchemy.orm import object_session

    from .referral_views import referral_out

    return referral_out(db or object_session(r), r)


@router.post("/encounters/{eid}/referrals", response_model=ReferralOut)
def create_referral(eid: str, body: ReferralIn, user: Doctor, db: DB):
    """Refer the patient. A facility on Jeevia receives it by referral ID (REF-XXXXXX); others get the letter / QR."""
    import secrets

    from ..services import bump

    e = load_encounter(db, eid, user)
    data = body.model_dump()
    if body.to_facility_id:
        to = db.get(Facility, body.to_facility_id)
        if not to:
            raise HTTPException(422, "Unknown destination facility")
        if to.id == e.facility_id:
            raise HTTPException(422, "To send the patient to another department here, use Reassign")
        data["destination"] = to.name
    code = "REF-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(6))
    r = Referral(encounter_id=e.id, created_by=user.name, code=code, from_facility_id=e.facility_id, **data)
    db.add(r)
    e.status, e.referral_needed = "referred", True
    e.reviewed_by = e.reviewed_by or user.name
    e.reviewed_at = e.reviewed_at or now()
    bump(e)
    db.flush()
    audit.record(db, user, "REFERRAL", "encounter", e.id, f"Referral {code} to {r.destination} ({body.specialty}); transport: {body.transport}", e.patient.code, e.facility_id)
    db.refresh(r)
    return ref_out(r, db)


@router.get("/referrals", response_model=list[ReferralOut])
def list_referrals(user: Annotated[User, Depends(require("doctor", "nurse", "receptionist"))], db: DB, direction: str = Query("outgoing", pattern="^(outgoing|incoming)$")):
    """Outgoing: referrals this facility sent (doctors). Incoming: referrals sent to this facility (clinical staff + front desk)."""
    if direction == "incoming":
        q = select(Referral).where(Referral.to_facility_id == user.facility_id).order_by(Referral.created_at.desc())
    else:
        if user.role != "doctor":
            raise HTTPException(403, "Only doctors see outgoing referrals")
        q = select(Referral).join(Encounter).where(Encounter.facility_id == user.facility_id).order_by(Referral.created_at.desc())
    return [ref_out(r, db) for r in db.scalars(q).unique()]


@router.get("/referrals/by-code/{code}", response_model=ReferralOut)
def referral_by_code(code: str, user: Annotated[User, Depends(require("doctor", "nurse", "receptionist"))], db: DB):
    """Open a referral from the ID printed on the patient's letter (any facility on Jeevia; every opening audited)."""
    r = db.scalar(select(Referral).where(Referral.code == code.strip().upper()))
    if not r:
        raise HTTPException(404, "No referral with that ID")
    audit.record(db, user, "VIEW", "referral", r.id, f"Referral {r.code} opened by ID", r.encounter.patient.code)
    return ref_out(r, db)


@router.post("/referrals/{code}/accept", response_model=EncounterOut)
def accept_referral(code: str, body: ReferralAcceptIn, user: Annotated[User, Depends(require("doctor", "nurse", "receptionist"))], db: DB):
    """Receiving facility: open a new visit for the referred patient (same patient ID), re-run triage and put them
    straight into the queue — referral patients go first within their urgency level."""
    import uuid

    from ..routing import route
    from ..services import create_encounter

    r = db.scalar(select(Referral).where(Referral.code == code.strip().upper()))
    if not r:
        raise HTTPException(404, "No referral with that ID")
    if r.accepted_encounter_id:
        existing = db.get(Encounter, r.accepted_encounter_id)
        if existing and existing.facility_id == user.facility_id:
            return encounter_out(existing, user)
        raise HTTPException(409, "This referral was already accepted by another facility")
    if r.to_facility_id and r.to_facility_id != user.facility_id:
        raise HTTPException(403, "This referral was sent to another facility")
    src = r.encounter
    if src.facility_id == user.facility_id:
        raise HTTPException(422, "A facility cannot accept its own referral")
    si = dict(src.intake or {})
    intake = {
        **{k: si.get(k) for k in ("category", "language", "symptoms", "selected_symptoms", "duration", "severity", "answers", "vitals", "maternal", "chronic", "scenarios")},
        "patient_id": src.patient_id, "facility_id": user.facility_id, "file_ids": [], "consent_id": src.consent_id,
        "chief_complaint": f"Referred: {src.chief_complaint}"[:500], "client_ref": f"ref_{r.id}_{uuid.uuid4().hex[:6]}",
        "captured_offline": False, "captured_at": None, "symptoms": si.get("symptoms") or [], "answers": si.get("answers") or [],
        "selected_symptoms": si.get("selected_symptoms") or [], "category": si.get("category") or "normal", "language": si.get("language") or "en",
    }
    enc = create_encounter(db, intake, src.patient, None, "referral")
    enc.referral_in_id = r.id
    dept = body.department_code or r.to_department_code
    if dept:
        route(db, enc, by=user, reason=f"Referral {r.code}: requested department {dept}", preferred_department=dept)
    r.status, r.accepted_encounter_id, r.accepted_by, r.accepted_at = "accepted", enc.id, user.name, now()
    if not r.to_facility_id:
        r.to_facility_id = user.facility_id
    db.flush()
    audit.record(db, user, "REFERRAL", "encounter", enc.id, f"Referral {r.code} accepted from {r.from_facility_id}; token {enc.token}; rules engine: {enc.urgency}", src.patient.code, user.facility_id)
    db.commit()
    return encounter_out(enc, user)
