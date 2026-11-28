"""Patient flow: departments, smart routing / reassignment, treatment record, doctor-queue summaries,
choosing a facility (patient app), offline batch sync, scenario catalog and reusable documents."""

import math
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, or_, select

from .. import audit, departments, routing, summaries
from ..db import SessionLocal
from ..models import Assignment, Consent, Department, Encounter, Facility, FileObject, Patient, User
from ..schemas import (
    STAFF_ROLES,
    AssignIn,
    AssignmentOut,
    DepartmentIn,
    DepartmentLoad,
    DepartmentOut,
    DepartmentPatch,
    EncounterOut,
    FacilityChoice,
    FileOut,
    PatientOut,
    PatientProfileIn,
    StaffLoad,
    SummaryRunIn,
    SummaryStatus,
    SyncIn,
    SyncResult,
    TreatmentIn,
)
from ..security import DB, CurrentUser, bearer, require
from ..services import bump, encounter_out, load_encounter, now, own_patient, patient_visible

router = APIRouter(tags=["flow"])
Staff = Annotated[User, Depends(require(*STAFF_ROLES))]
Supervisor = Annotated[User, Depends(require("supervisor"))]
Doctor = Annotated[User, Depends(require("doctor"))]
Clinician = Annotated[User, Depends(require("doctor", "nurse"))]


# ── Scenario catalog (public: kiosks and the patient app cache it for offline use) ──
@router.get("/scenarios")
def scenarios():
    from ..triage.scenarios import catalog

    return [{k: v for k, v in s.items()} for s in catalog()]


# ── Departments ───────────────────────────────────────
@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(user: Staff, db: DB):
    fac = db.get(Facility, user.facility_id)
    if fac:
        departments.ensure_defaults(db, fac)
        db.commit()
    return list(db.scalars(select(Department).where(Department.facility_id == user.facility_id).order_by(Department.kind, Department.name)))


@router.get("/departments/catalog")
def department_catalog(user: Staff):
    return [{"code": c, "name": n, "kind": k} for c, (n, k) in departments.STANDARD.items()]


@router.post("/departments", response_model=DepartmentOut)
def add_department(body: DepartmentIn, user: Supervisor, db: DB):
    if db.scalar(select(Department).where(Department.facility_id == user.facility_id, Department.code == body.code)):
        raise HTTPException(409, "This department already exists — reactivate it instead")
    std = departments.STANDARD.get(body.code)
    name = body.name or (std[0] if std else None)
    if not name:
        raise HTTPException(422, "Give the new department a name")
    d = Department(facility_id=user.facility_id, code=body.code, name=name.strip(), kind=std[1] if std else "specialty")
    db.add(d)
    db.flush()
    audit.record(db, user, "CONFIG", "department", d.id, f"Department added: {d.name} ({d.code})")
    db.refresh(d)
    return d


@router.patch("/departments/{did}", response_model=DepartmentOut)
def update_department(did: str, body: DepartmentPatch, user: Supervisor, db: DB):
    d = db.get(Department, did)
    if not d or d.facility_id != user.facility_id:
        raise HTTPException(404, "Department not found")
    if body.active is False and d.kind == "general":
        raise HTTPException(422, "The General OPD receives every patient no other department can take — it cannot be closed")
    changed = []
    for k in ("name", "active"):
        v = getattr(body, k)
        if v is not None and getattr(d, k) != v:
            setattr(d, k, v)
            changed.append(k)
    audit.record(db, user, "CONFIG", "department", d.id, f"Department {d.code} updated: {', '.join(changed) or 'no changes'}")
    db.refresh(d)
    return d


@router.get("/departments/load", response_model=list[DepartmentLoad])
def department_load(user: Staff, db: DB):
    """Live view for supervisors and the front desk: who is waiting where, and each doctor's / nurse's load."""
    fid = user.facility_id
    deps = list(db.scalars(select(Department).where(Department.facility_id == fid, Department.active.is_(True)).order_by(Department.kind, Department.name)))
    waiting: dict[str | None, dict[str, int]] = {}
    for dep_id, urg, n in db.execute(
        select(Encounter.department_id, Encounter.urgency, func.count(Encounter.id)).where(Encounter.facility_id == fid, Encounter.status.in_(routing.ACTIVE)).group_by(Encounter.department_id, Encounter.urgency)
    ):
        waiting.setdefault(dep_id, {"red": 0, "orange": 0, "yellow": 0, "green": 0})[urg] = n
    staff = list(db.scalars(select(User).where(User.facility_id == fid, User.role.in_(("doctor", "nurse")), User.is_active.is_(True), User.approval_status == "approved")))
    loads = {"doctor": routing.loads(db, fid, "doctor"), "nurse": routing.loads(db, fid, "nurse")}

    def sl(u: User) -> StaffLoad:
        w, c = loads[u.role].get(u.id, (0, 0))
        return StaffLoad(id=u.id, name=u.name, role=u.role, on_duty=u.on_duty, in_shift=routing.in_shift(u), open_patients=c, weighted_load=w)

    general = {d.id for d in deps if d.kind == "general"}
    out = []
    for d in deps:
        members = [u for u in staff if u.department_id == d.id or (d.id in general and u.department_id is None)]
        out.append(DepartmentLoad(department=DepartmentOut.model_validate(d), waiting=waiting.get(d.id, {"red": 0, "orange": 0, "yellow": 0, "green": 0}), doctors=[sl(u) for u in members if u.role == "doctor"], nurses=[sl(u) for u in members if u.role == "nurse"]))
    if None in waiting:
        out.append(DepartmentLoad(department=None, waiting=waiting[None], doctors=[], nurses=[]))
    return out


# ── Assignment ────────────────────────────────────────
@router.post("/encounters/{eid}/assign", response_model=EncounterOut)
def reassign(eid: str, body: AssignIn, user: Staff, db: DB):
    """Move a patient to another department (internal referral) and/or a named doctor / nurse. Front desk can do
    this too — it changes the queue, not the clinical record."""
    e = load_encounter(db, eid, user, clinical=False)
    if e.facility_id != user.facility_id:
        raise HTTPException(403, "Encounter belongs to another facility")
    dept = None
    if body.department_id:
        dept = db.get(Department, body.department_id)
        if not dept or dept.facility_id != e.facility_id or not dept.active:
            raise HTTPException(422, "Unknown department")

    def staff(uid: str | None, role: str) -> User | None:
        if not uid:
            return None
        u = db.get(User, uid)
        if not u or u.facility_id != e.facility_id or u.role != role or u.approval_status != "approved" or not u.is_active:
            raise HTTPException(422, f"Unknown {role}")
        return u

    doc, nur = staff(body.doctor_id, "doctor"), staff(body.nurse_id, "nurse")
    if dept and dept.id != e.department_id:
        routing.route(db, e, by=user, reason=body.reason, department=dept, doctor=doc, nurse=nur)
    else:
        routing.route(db, e, by=user, reason=body.reason, keep_department=True, doctor=doc or (db.get(User, e.assigned_doctor_id) if e.assigned_doctor_id and not body.doctor_id else None), nurse=nur or (db.get(User, e.assigned_nurse_id) if e.assigned_nurse_id and not body.nurse_id else None))
    where = db.get(Department, e.department_id).name if e.department_id else "facility queue"
    audit.record(db, user, "UPDATE", "encounter", e.id, f"Reassigned to {where}: {body.reason}", e.patient.code, e.facility_id)
    db.commit()
    if user.role in ("doctor", "nurse"):
        return encounter_out(e, user)
    out = encounter_out(e, user)
    out.note, out.intake, out.ai_summary = None, None, None  # front desk / supervisor: routing only
    return out


@router.get("/encounters/{eid}/assignments", response_model=list[AssignmentOut])
def assignment_history(eid: str, user: Staff, db: DB):
    e = load_encounter(db, eid, user, clinical=False)
    if e.facility_id != user.facility_id:
        raise HTTPException(403, "Encounter belongs to another facility")
    return list(db.scalars(select(Assignment).where(Assignment.encounter_id == eid).order_by(Assignment.created_at)))


# ── Consultation & treatment ──────────────────────────
@router.post("/encounters/{eid}/start", response_model=EncounterOut)
def start_consultation(eid: str, user: Doctor, db: DB):
    e = load_encounter(db, eid, user)
    t = dict(e.treatment or {})
    t.setdefault("started_at", now().isoformat())
    t.setdefault("started_by", user.name)
    e.treatment, e.status = t, "in_consultation"
    if not e.assigned_doctor_id:
        e.assigned_doctor_id = user.id
    audit.record(db, user, "UPDATE", "encounter", e.id, "Consultation started", e.patient.code, e.facility_id)
    return encounter_out(e, user)


OUTCOME_STATUS = {"discharged": "completed", "follow_up": "completed", "admitted": "admitted", "observation": "observation"}


@router.post("/encounters/{eid}/treatment", response_model=EncounterOut)
def record_treatment(eid: str, body: TreatmentIn, user: Doctor, db: DB):
    """The doctor's record: diagnosis, treatment, outcome, stability; consultation time is measured."""
    e = load_encounter(db, eid, user)
    t = dict(e.treatment or {})
    started = t.get("started_at") or (e.reviewed_at.isoformat() if e.reviewed_at else now().isoformat())
    t.update({k: v for k, v in body.model_dump().items() if v is not None})
    t.update({"started_at": started, "completed_at": now().isoformat(), "by": user.name, "by_id": user.id})
    from datetime import datetime

    try:
        t["minutes"] = max(0, round((now() - datetime.fromisoformat(started)).total_seconds() / 60))
    except ValueError:
        t["minutes"] = None
    e.treatment = t
    e.status = OUTCOME_STATUS[body.outcome]
    e.reviewed_by, e.reviewed_at = e.reviewed_by or user.name, e.reviewed_at or now()
    bump(e)
    audit.record(db, user, "UPDATE", "encounter", e.id, f"Treatment recorded: outcome {body.outcome}, patient {body.stability}", e.patient.code, e.facility_id)
    return encounter_out(e, user)


# ── Doctor-queue summaries ────────────────────────────
@router.get("/summaries/status", response_model=SummaryStatus)
def summary_status(user: Clinician, db: DB, scope: str = Query("mine", pattern="^(mine|facility)$")):
    return summaries.counts(db, user.facility_id, user.id if scope == "mine" and user.role == "doctor" else None)


@router.post("/summaries/run", response_model=SummaryStatus)
def summary_run(body: SummaryRunIn, user: Doctor, db: DB):
    """Summarise the queue in batches (in the background). Only missing or stale summaries are made."""
    doctor_id = user.id if body.scope == "mine" else None
    started = summaries.run_in_background(SessionLocal, user.facility_id, doctor_id)
    if started:
        audit.record(db, user, "VIEW", "summaries", None, f"Queue summaries requested ({body.scope}, provider {summaries.provider_name()})")
    return summaries.counts(db, user.facility_id, doctor_id)


# ── Choosing a facility (patient app) ─────────────────
def _km(a_lat, a_lon, b_lat, b_lon) -> float | None:
    if None in (a_lat, a_lon, b_lat, b_lon):
        return None
    r = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(h)), 1)


def _optional_patient(db, creds) -> Patient | None:
    from ..security import decode

    if not creds:
        return None
    try:
        u = db.get(User, decode(creds.credentials, "access")["sub"])
    except HTTPException:
        return None
    return own_patient(db, u) if u and u.role == "patient" else None


@router.get("/facilities/choose", response_model=list[FacilityChoice])
def choose_facility(
    db: DB,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    district: str | None = None,
    state: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    limit: int = Query(20, ge=1, le=50),
):
    """Facilities a patient can book: operational ones (an approved doctor works there) in their own district,
    nearest first when a location is given. Facilities outside the district need a referral. A signed-in patient
    also always sees the facility that registered them."""
    docs = select(User.facility_id).where(User.role == "doctor", User.approval_status == "approved", User.is_active.is_(True))
    me = _optional_patient(db, creds)
    own_fac = me.registered_facility_id if me else None
    q = select(Facility).where(Facility.id.in_(docs), or_(Facility.source != "sample", Facility.id == own_fac))
    if state:
        q = q.where(func.lower(Facility.state) == state.strip().lower())
    rows = list(db.scalars(q))
    home = (district or "").strip().lower()
    on_duty = dict(db.execute(select(User.facility_id, func.count(User.id)).where(User.role == "doctor", User.on_duty.is_(True), User.approval_status == "approved", User.is_active.is_(True)).group_by(User.facility_id)).all())
    waiting = dict(db.execute(select(Encounter.facility_id, func.count(Encounter.id)).where(Encounter.status.in_(routing.ACTIVE)).group_by(Encounter.facility_id)).all())
    out = [
        FacilityChoice(id=f.id, name=f.name, type=f.type, district=f.district, state=f.state, distance_km=_km(lat, lon, f.lat, f.lon), doctors_on_duty=on_duty.get(f.id, 0), waiting=waiting.get(f.id, 0), in_home_district=bool(home) and f.district.strip().lower() == home)
        for f in rows
    ]
    out = [c for c in out if c.in_home_district or c.id == own_fac] if home else out
    # "Nearest suitable" (diagrams, scenario B): a doctor on duty first, then distance in 5 km bands, then the
    # queue per doctor on duty — so a slightly farther centre with free doctors beats an overloaded nearer one.
    out.sort(key=lambda c: (c.doctors_on_duty == 0, c.distance_km is None, round((c.distance_km or 0) / 5), c.waiting / max(1, c.doctors_on_duty), c.name))
    if out and out[0].doctors_on_duty:
        out[0].recommended = True
    return out[:limit]


@router.patch("/me/profile", response_model=PatientOut)
def update_profile(body: PatientProfileIn, user: Annotated[User, Depends(require("patient"))], db: DB):
    """Patient: home district / state / PIN code (decides which facilities they can book), age and sex."""
    p = own_patient(db, user)
    if not p:
        raise HTTPException(404, "No patient record linked to this phone yet")
    changed = [k for k, v in body.model_dump(exclude_unset=True).items() if v is not None and getattr(p, k) != v]
    for k in changed:
        setattr(p, k, getattr(body, k))
    audit.record(db, user, "UPDATE", "patient", p.id, f"Own profile updated: {', '.join(changed) or 'no changes'}", p.code)
    return p


# ── Reusable documents (last 90 days) ─────────────────
@router.get("/patients/{pid}/documents", response_model=list[FileOut])
def recent_documents(pid: str, request: Request, user: CurrentUser, db: DB, days: int = Query(90, ge=1, le=90)):
    """Reports and photos from this patient's recent visits that can be attached to today's visit instead of
    re-uploading. Staff see documents from visits at their facility; the patient sees their own."""
    from .files import file_out

    p = db.get(Patient, pid)
    if not p:
        raise HTTPException(404, "Patient not found")
    since = now() - timedelta(days=days)
    q = select(FileObject).join(Encounter, FileObject.encounter_id == Encounter.id).where(Encounter.patient_id == pid, FileObject.kind != "audio", FileObject.purged_at.is_(None), FileObject.expires_at > now(), FileObject.uploaded_at > since)
    if user.role == "patient":
        mine = own_patient(db, user)
        if not mine or mine.id != pid:
            raise HTTPException(403, "Not your record")
    elif user.role in ("doctor", "nurse"):
        if not patient_visible(db, user, p):
            raise HTTPException(403, "Patient is not registered at this facility")
        q = q.where(Encounter.facility_id == user.facility_id)
    else:
        raise HTTPException(403, "This role cannot open clinical files")
    rows = list(db.scalars(q.order_by(FileObject.uploaded_at.desc()).limit(30)))
    audit.record(db, user, "VIEW", "patient", pid, f"Recent documents listed ({len(rows)})", p.code)
    return [file_out(f, request, user) for f in rows]


def attach_reused(db, user: User, enc: Encounter, file_ids: list[str]) -> int:
    """Copy references to earlier documents of the same patient onto this visit (same stored bytes, same expiry)."""
    n = 0
    since = now() - timedelta(days=90)
    for fid in file_ids:
        f = db.get(FileObject, fid)
        src = db.get(Encounter, f.encounter_id) if f and f.encounter_id else None
        if not f or not src or src.patient_id != enc.patient_id or f.purged_at or f.expires_at <= now() or f.uploaded_at <= since or f.kind == "audio":
            raise HTTPException(422, "One of the earlier documents cannot be reused — it has expired or belongs to someone else")
        if user.role != "patient" and src.facility_id != user.facility_id:
            raise HTTPException(422, "Documents from another facility cannot be reused here")
        db.add(FileObject(filename=f.filename, content_type=f.content_type, size=f.size, kind=f.kind, encounter_id=enc.id, facility_id=enc.facility_id, storage_key=f.storage_key, uploaded_by=f.uploaded_by, uploaded_at=f.uploaded_at, expires_at=f.expires_at, sample_key=f.sample_key, boxes=f.boxes))
        n += 1
    db.flush()
    return n


# ── Offline batch sync ────────────────────────────────
@router.post("/sync/intakes", response_model=list[SyncResult])
def sync_intakes(body: SyncIn, user: CurrentUser, db: DB, request: Request):
    """Tickets created offline, uploaded together when the connection returns. In capture order, each item is
    checked: already synced (same client_ref) → returned as is; a new patient who already exists here (same phone,
    name and age ±1) → linked, not duplicated; the same patient with the same complaint within 30 minutes →
    duplicate; otherwise consent + visit are created and the next token in today's queue is allotted."""
    from .encounters import submit_intake
    from ..schemas import ConsentIn, IntakeIn, PatientIn

    if user.role not in ("nurse", "doctor", "receptionist", "supervisor", "kiosk"):
        raise HTTPException(403, "Not allowed")
    device = request.headers.get("x-device-id")
    items = sorted(body.items, key=lambda i: str((i.intake or {}).get("captured_at") or ""))
    out: list[SyncResult] = []
    for it in items:
        try:
            dup = db.scalar(select(Encounter).where(Encounter.client_ref == it.client_ref))
            if dup:
                out.append(SyncResult(client_ref=it.client_ref, status="duplicate", encounter_id=dup.id, token=dup.token, patient_id=dup.patient_id, patient_code=dup.patient.code, detail="Already synced"))
                continue
            p = db.get(Patient, it.patient_id) if it.patient_id else None
            if p is None and it.new_patient:
                np = it.new_patient
                cand = None
                if np.phone:
                    for c in db.scalars(select(Patient).where(Patient.phone == np.phone, func.lower(Patient.name) == np.name.strip().lower())):
                        if abs(c.age - np.age) <= 1 and patient_visible(db, user, c):
                            cand = c
                            break
                if cand is None:
                    from .patients import create_patient

                    cand = create_patient(PatientIn(**np.model_dump()), user, db)
                    cand = db.get(Patient, cand.id)
                p = cand
            if p is None:
                raise HTTPException(422, "Patient missing")
            captured = (it.intake or {}).get("captured_at")
            window_from = now() - timedelta(hours=12)
            recent = db.scalars(select(Encounter).where(Encounter.patient_id == p.id, Encounter.facility_id == user.facility_id, Encounter.created_at > window_from))
            complaint = str((it.intake or {}).get("chief_complaint", "")).strip().lower()
            same = None
            for r in recent:
                if r.chief_complaint.strip().lower() == complaint and captured:
                    from datetime import datetime

                    try:
                        if abs((r.created_at - datetime.fromisoformat(str(captured).replace("Z", "+00:00"))).total_seconds()) < 1800:
                            same = r
                            break
                    except ValueError:
                        pass
            if same:
                out.append(SyncResult(client_ref=it.client_ref, status="duplicate", encounter_id=same.id, token=same.token, patient_id=p.id, patient_code=p.code, detail="Same patient and complaint already in today's queue"))
                continue
            con = Consent(**ConsentIn(**{**it.consent, "patient_id": p.id}).model_dump(), captured_by=user.name)
            db.add(con)
            db.flush()
            intake = IntakeIn(**{**it.intake, "patient_id": p.id, "consent_id": con.id, "client_ref": it.client_ref, "captured_offline": True, "file_ids": []})
            enc = submit_intake(intake, user, db, device)
            out.append(SyncResult(client_ref=it.client_ref, status="created", encounter_id=enc.id, token=enc.token, patient_id=p.id, patient_code=p.code))
        except HTTPException as e:
            db.rollback()
            out.append(SyncResult(client_ref=it.client_ref, status="error", detail=str(e.detail)))
        except Exception as e:  # keep going: one bad ticket must not block the rest
            from pydantic import ValidationError

            db.rollback()
            if isinstance(e, ValidationError):
                err = e.errors()[0]
                detail = f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
            else:
                detail = type(e).__name__
            out.append(SyncResult(client_ref=it.client_ref, status="error", detail=detail))
    audit.record(db, user, "CREATE", "sync", None, f"Offline batch synced: {sum(r.status == 'created' for r in out)} created, {sum(r.status == 'duplicate' for r in out)} duplicates, {sum(r.status == 'error' for r in out)} errors")
    return out


__all__ = ["router", "attach_reused", "or_"]


@router.get("/encounters/{eid}/patient-summary")
def get_patient_summary(eid: str, user: CurrentUser, db: DB, lang: str | None = None):
    """The patient's own summary in a chosen language (en / hi / or) — for printing or reading aloud."""
    from ..services import load_encounter, own_patient, patient_summary_for
    from ..models import Encounter as _E

    if user.role == "patient":
        e = db.get(_E, eid)
        mine = own_patient(db, user)
        if not e or not mine or e.patient_id != mine.id:
            raise HTTPException(404, "Visit not found")
    else:
        e = load_encounter(db, eid, user, read_only=True)
    return patient_summary_for(e, lang)
