"""Smart routing: visit → department → doctor → nurse.

1. Department. Critical (red) cases go to Emergency when the facility has one; children to Paediatrics, pregnancy
   to Obstetrics; otherwise the department the chosen scenarios point to (chest pain → Cardiology …) or the
   specialist the note suggests. A department is used only if a doctor there is on duty right now; if none is,
   the visit goes to the General OPD ("general section reviews, then refers"), else waits in the first match.
2. Doctor / nurse. Among approved, active staff who are on duty and inside their shift: those in that
   department first, then General OPD / unassigned staff, then anyone on duty. The one with the lowest
   severity-weighted load wins (red 4 · orange 3 · yellow 2 · green 1 per open patient); ties go to whoever
   has waited longest since their last patient (first come, first served).

Every decision is written to `assignments` (history) and the audit log. Routing never changes urgency.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import departments
from .config import get_settings
from .models import Assignment, Department, Encounter, Facility, User

ACTIVE = ("queued", "in_review", "escalated", "in_consultation")
WEIGHT = {"red": 4, "orange": 3, "yellow": 2, "green": 1}
SPECIALIST_DEPT = {"paeds": "PAED", "obgyn": "OBGY", "cardio": "CARD", "pulmo": "PULM", "endo": "ENDO", "burns": "BURN", "ortho": "ORTH"}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def in_shift(u: User, at: datetime | None = None) -> bool:
    """No shift set means available whenever on duty. Overnight shifts (22:00–06:00) are supported."""
    if not (u.shift_start and u.shift_end):
        return True
    t = (at or _now()).astimezone(ZoneInfo(get_settings().timezone)).strftime("%H:%M")
    if u.shift_start <= u.shift_end:
        return u.shift_start <= t < u.shift_end
    return t >= u.shift_start or t < u.shift_end


def available(db: Session, facility_id: str, role: str) -> list[User]:
    rows = db.scalars(
        select(User).where(
            User.facility_id == facility_id, User.role == role, User.is_active.is_(True), User.approval_status == "approved", User.on_duty.is_(True)
        )
    )
    return [u for u in rows if in_shift(u)]


def loads(db: Session, facility_id: str, role: str) -> dict[str, tuple[int, int]]:
    """user id → (severity-weighted open load, number of open patients)."""
    col = Encounter.assigned_doctor_id if role == "doctor" else Encounter.assigned_nurse_id
    out: dict[str, tuple[int, int]] = {}
    for uid, urgency, n in db.execute(
        select(col, Encounter.urgency, func.count(Encounter.id)).where(Encounter.facility_id == facility_id, Encounter.status.in_(ACTIVE), col.is_not(None)).group_by(col, Encounter.urgency)
    ):
        w, c = out.get(uid, (0, 0))
        out[uid] = (w + WEIGHT.get(urgency, 1) * n, c + n)
    return out


def pick(db: Session, facility_id: str, dept: Department | None, role: str, exclude: set[str] = frozenset()) -> User | None:
    staff = [u for u in available(db, facility_id, role) if u.id not in exclude]
    if not staff:
        return None
    general = {d.id for d in db.scalars(select(Department).where(Department.facility_id == facility_id, Department.kind == "general"))}
    tiers = [
        [u for u in staff if dept and u.department_id == dept.id],
        [u for u in staff if u.department_id is None or u.department_id in general],
        staff,
    ]
    pool = next((t for t in tiers if t), [])
    load = loads(db, facility_id, role)
    return min(pool, key=lambda u: (load.get(u.id, (0, 0))[0], load.get(u.id, (0, 0))[1], u.last_assigned_at or EPOCH, u.name))


def department_order(enc: Encounter, preferred: str | None = None) -> list[str]:
    from .triage.scenarios import departments_for

    intake = enc.intake or {}
    order = [preferred] if preferred else []
    if enc.urgency == "red":
        order.append("EMER")
    if enc.patient and enc.patient.age < 12:
        order.append("PAED")
    if enc.category == "maternal":
        order.append("OBGY")
    order += departments_for(intake.get("scenarios") or [])
    if enc.specialist_required in SPECIALIST_DEPT:
        order.append(SPECIALIST_DEPT[enc.specialist_required])
    order += ["GEN", "MED"]
    seen: list[str] = []
    return [c for c in order if c and not (c in seen or seen.append(c))]


def choose_department(db: Session, enc: Encounter, preferred: str | None = None) -> Department | None:
    fac = db.get(Facility, enc.facility_id)
    if fac:
        departments.ensure_defaults(db, fac)
    deps = {d.code: d for d in db.scalars(select(Department).where(Department.facility_id == enc.facility_id, Department.active.is_(True)))}
    order = department_order(enc, preferred)
    doctors = available(db, enc.facility_id, "doctor")
    general = {d.id for d in deps.values() if d.kind == "general"}
    for code in order:
        d = deps.get(code)
        if not d:
            continue
        if d.kind == "emergency":
            staffed = bool(doctors)  # any doctor on duty covers an emergency
        else:
            staffed = any(u.department_id == d.id or (d.kind == "general" and (u.department_id is None or u.department_id in general)) for u in doctors)
        if staffed:
            return d
    return next((deps[c] for c in order if c in deps), None)


def route(
    db: Session,
    enc: Encounter,
    *,
    by: User | None = None,
    reason: str | None = None,
    preferred_department: str | None = None,
    department: Department | None = None,
    doctor: User | None = None,
    nurse: User | None = None,
    keep_department: bool = False,
) -> Assignment:
    """Assign the visit (automatic unless `by` is given). Does not commit."""
    if keep_department and enc.department_id:
        dept = db.get(Department, enc.department_id)
    else:
        dept = department or choose_department(db, enc, preferred_department)
    doc = doctor or pick(db, enc.facility_id, dept, "doctor")
    nur = nurse or pick(db, enc.facility_id, dept, "nurse")
    t = _now()
    enc.department_id = dept.id if dept else None
    enc.assigned_doctor_id = doc.id if doc else None
    enc.assigned_nurse_id = nur.id if nur else None
    enc.assigned_at = t
    for u in (doc, nur):
        if u:
            u.last_assigned_at = t
    why = reason or _auto_reason(enc, dept, doc)
    a = Assignment(encounter_id=enc.id, department_id=enc.department_id, doctor_id=enc.assigned_doctor_id, nurse_id=enc.assigned_nurse_id, reason=why, by_name=by.name if by else "Routing engine", auto=by is None, created_at=t)
    db.add(a)
    db.flush()
    return a


def _auto_reason(enc: Encounter, dept: Department | None, doc: User | None) -> str:
    where = dept.name if dept else "facility queue"
    who = f"; doctor {doc.name}" if doc else "; no doctor on duty — waiting for the next available"
    return f"{enc.urgency} case → {where}{who}"


def reroute_from(db: Session, user: User, why: str) -> int:
    """Hand a doctor's / nurse's open, not-yet-started patients to someone else (off duty, deactivated, moved)."""
    col = Encounter.assigned_doctor_id if user.role == "doctor" else Encounter.assigned_nurse_id
    moved = 0
    for e in db.scalars(select(Encounter).where(col == user.id, Encounter.status.in_(("queued", "in_review", "escalated")))):
        dept = db.get(Department, e.department_id) if e.department_id else None
        new = pick(db, e.facility_id, dept, user.role, exclude={user.id})
        if user.role == "doctor":
            e.assigned_doctor_id = new.id if new else None
        else:
            e.assigned_nurse_id = new.id if new else None
        if new:
            new.last_assigned_at = _now()
        db.add(Assignment(encounter_id=e.id, department_id=e.department_id, doctor_id=e.assigned_doctor_id, nurse_id=e.assigned_nurse_id, reason=f"{why}: {user.name} → {new.name if new else 'unassigned'}", by_name="Routing engine", auto=True))
        moved += 1
    db.flush()
    return moved


def fill_unassigned(db: Session, facility_id: str) -> int:
    """When someone comes on duty, give them open visits that have no doctor / nurse yet (oldest, most urgent first)."""
    rank = {"red": 0, "orange": 1, "yellow": 2, "green": 3}
    rows = list(db.scalars(select(Encounter).where(Encounter.facility_id == facility_id, Encounter.status.in_(("queued", "in_review", "escalated")))))
    rows = [e for e in rows if not e.assigned_doctor_id or not e.assigned_nurse_id]
    rows.sort(key=lambda e: (rank.get(e.urgency, 9), e.created_at))
    n = 0
    for e in rows:
        dept = db.get(Department, e.department_id) if e.department_id else choose_department(db, e)
        if dept and not e.department_id:
            e.department_id = dept.id
        doc = None if e.assigned_doctor_id else pick(db, facility_id, dept, "doctor")
        nur = None if e.assigned_nurse_id else pick(db, facility_id, dept, "nurse")
        if not doc and not nur:
            continue
        if doc:
            e.assigned_doctor_id, doc.last_assigned_at = doc.id, _now()
        if nur:
            e.assigned_nurse_id, nur.last_assigned_at = nur.id, _now()
        db.add(Assignment(encounter_id=e.id, department_id=e.department_id, doctor_id=e.assigned_doctor_id, nurse_id=e.assigned_nurse_id, reason="Staff came on duty — waiting patient assigned", by_name="Routing engine", auto=True))
        db.flush()
        n += 1
    return n
