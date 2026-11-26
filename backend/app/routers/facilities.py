"""Facilities, facility admin (F1), kiosk devices, staff list."""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from .. import audit
from ..models import Device, Encounter, Escalation, Facility, Referral, User
from ..schemas import ADMIN_ROLES, STAFF_ROLES, ApprovalIn, DeviceIn, DutyIn, DeviceOut, FacilityOut, FacilityPatch, FacilityStats, UserOut, UserPatch
from ..security import DB, CurrentUser, require
from ..services import auto_escalate, aware, now
from .auth import user_out

router = APIRouter(tags=["facilities"])
Admin = Annotated[User, Depends(require(*ADMIN_ROLES))]  # front desk + supervisor
Supervisor = Annotated[User, Depends(require("supervisor"))]
Staff = Annotated[User, Depends(require(*STAFF_ROLES))]


@router.get("/facilities", response_model=list[FacilityOut])
def list_facilities(db: DB):
    # Public: needed on the registration screen before an account exists. No clinical data.
    return list(db.scalars(select(Facility).order_by(Facility.name)))


@router.get("/facilities/{fid}", response_model=FacilityOut)
def get_facility(fid: str, db: DB):
    f = db.get(Facility, fid)
    if not f:
        raise HTTPException(404, "Facility not found")
    return f


@router.patch("/facilities/{fid}", response_model=FacilityOut)
def update_facility(fid: str, body: FacilityPatch, user: Supervisor, db: DB):
    if user.facility_id != fid:
        raise HTTPException(403, "You can only configure your own facility")
    f = db.get(Facility, fid)
    if not f:
        raise HTTPException(404, "Facility not found")
    patch = body.model_dump(exclude_unset=True)
    changed = []
    for k, v in patch.items():
        if k == "specialists" and v is not None:
            v = [dict(s) for s in v]
        if getattr(f, k) != v:
            setattr(f, k, v)
            changed.append(k)
    audit.record(db, user, "CONFIG", "facility", fid, f"Facility configuration updated: {', '.join(changed) or 'no changes'}")
    db.refresh(f)
    return f


@router.get("/facilities/{fid}/stats", response_model=FacilityStats)
def facility_stats(fid: str, user: CurrentUser, db: DB):
    """Today's counts (local day), computed in the database so it stays fast as records grow."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from sqlalchemy import func

    from ..config import get_settings
    from ..routing import ACTIVE

    if user.role not in STAFF_ROLES or user.facility_id != fid:
        raise HTTPException(403, "Not allowed")
    auto_escalate(db)
    tz = ZoneInfo(get_settings().timezone)
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    today = (Encounter.facility_id == fid) & (Encounter.created_at >= start)
    by = dict(db.execute(select(Encounter.urgency, func.count(Encounter.id)).where(today).group_by(Encounter.urgency)).all())
    waiting = list(db.scalars(select(Encounter.created_at).where(Encounter.facility_id == fid, Encounter.status.in_(("queued", "escalated", "in_review")))))
    t = now()
    offline = sum(1 for i in db.scalars(select(Encounter.intake).where(today)) if (i or {}).get("captured_offline"))
    return FacilityStats(
        facility_id=fid,
        today_total=sum(by.values()),
        by_urgency={u: by.get(u, 0) for u in ("red", "orange", "yellow", "green")},
        avg_wait_minutes=round(sum((t - aware(c)).total_seconds() / 60 for c in waiting) / len(waiting)) if waiting else 0,
        open_escalations=db.scalar(select(func.count(Escalation.id)).join(Encounter).where(Encounter.facility_id == fid, Escalation.status == "open")) or 0,
        referrals_today=db.scalar(select(func.count(Referral.id)).join(Encounter).where(today)) or 0,
        offline_synced_today=offline,
    )


@router.get("/devices", response_model=list[DeviceOut])
def list_devices(user: Staff, db: DB):
    return list(db.scalars(select(Device).where(Device.facility_id == user.facility_id).order_by(Device.bound_at.desc())))


@router.post("/devices", response_model=DeviceOut)
def bind_device(body: DeviceIn, user: Staff, db: DB):
    d = db.get(Device, body.device_id)
    if d and d.facility_id != user.facility_id:
        raise HTTPException(409, "Device is bound to another facility")
    if d:
        d.revoked, d.label, d.last_seen_at = False, body.label, now()
        msg = f"Kiosk device '{body.label}' re-bound"
    else:
        d = Device(id=body.device_id, label=body.label, facility_id=user.facility_id, bound_by=user.name, bound_by_id=user.id, last_seen_at=now())
        db.add(d)
        msg = f"Kiosk device '{body.label}' bound to facility"
    audit.record(db, user, "DEVICE", "device", body.device_id, msg)
    return d


@router.delete("/devices/{device_id}", status_code=204)
def revoke_device(device_id: str, user: Supervisor, db: DB):
    d = db.get(Device, device_id)
    if not d or d.facility_id != user.facility_id:
        raise HTTPException(404, "Device not found")
    d.revoked = True
    audit.record(db, user, "DEVICE", "device", device_id, f"Kiosk device '{d.label}' revoked")


@router.patch("/users/{uid}", response_model=UserOut)
def update_user(uid: str, body: UserPatch, user: Annotated[User, Depends(require("supervisor"))], db: DB):
    """Supervisor: change a staff member's role or deactivate them (sessions end immediately)."""
    u = db.get(User, uid)
    if not u or u.facility_id != user.facility_id or u.role not in STAFF_ROLES:
        raise HTTPException(404, "Staff member not found")
    if u.id == user.id:
        raise HTTPException(422, "You cannot change your own role or access")
    changes = []
    if body.role and body.role != u.role:
        changes.append(f"role {u.role} → {body.role}")
        u.role = body.role
    if body.is_active is not None and body.is_active != u.is_active:
        changes.append("reactivated" if body.is_active else "deactivated")
        u.is_active = body.is_active
        if not body.is_active and u.role in ("doctor", "nurse"):
            from .. import routing

            db.flush()
            routing.reroute_from(db, u, "Account deactivated")
    patch = body.model_dump(exclude_unset=True)
    if "department_id" in patch:
        from ..models import Department

        dep = db.get(Department, body.department_id) if body.department_id else None
        if body.department_id and (not dep or dep.facility_id != user.facility_id):
            raise HTTPException(422, "Unknown department")
        if u.department_id != body.department_id:
            u.department_id = body.department_id
            changes.append(f"department → {dep.name if dep else 'none'}")
    for k in ("shift_start", "shift_end"):
        if k in patch:
            v = patch[k] or None
            if getattr(u, k) != v:
                setattr(u, k, v)
                changes.append(f"{k.replace('_', ' ')} {v or 'cleared'}")
    audit.record(db, user, "UPDATE", "user", u.id, f"Staff {u.name}: {', '.join(changes) or 'no changes'}")
    return user_out(db, u)


@router.post("/users/{uid}/reset-pin", status_code=204)
def reset_staff_pin(uid: str, user: Annotated[User, Depends(require("supervisor"))], db: DB):
    """Forgotten PIN: the staff member sets a new one at their next sign-in (after phone OTP)."""
    u = db.get(User, uid)
    if not u or u.facility_id != user.facility_id or u.role not in STAFF_ROLES or u.id == user.id:
        raise HTTPException(404, "Staff member not found")
    u.pin_hash, u.pin_failed_attempts, u.pin_locked_until = None, 0, None
    audit.record(db, user, "UPDATE", "user", u.id, f"PIN reset for {u.name}; a new PIN is required at next sign-in")


def decide_approval(db, approver: User, u: User, approve: bool) -> UserOut:
    """Approve or decline a staff member's request to join a workplace."""
    if u.approval_status == "approved" and approve:
        return user_out(db, u)
    u.approval_status = "approved" if approve else "rejected"
    u.approved_by, u.approved_at = approver.name, now()
    fac = db.get(Facility, u.facility_id) if u.facility_id else None
    where = fac.name if fac else "the workplace"
    audit.record(db, approver, "UPDATE", "user", u.id, f"{u.name} ({u.role}) {'approved to work at' if approve else 'declined at'} {where}", facility_id=u.facility_id)
    return user_out(db, u)


@router.post("/users/{uid}/approval", response_model=UserOut)
def approve_staff(uid: str, body: ApprovalIn, user: Annotated[User, Depends(require("supervisor"))], db: DB):
    """Supervisor: let a new doctor, nurse, receptionist or supervisor start work here (or decline them)."""
    u = db.get(User, uid)
    if not u or u.facility_id != user.facility_id or u.role not in STAFF_ROLES or u.id == user.id:
        raise HTTPException(404, "Staff member not found")
    return decide_approval(db, user, u, body.approve)


@router.get("/users", response_model=list[UserOut])
def list_users(user: Admin, db: DB):
    """Supervisor: every staff account. Front desk: the doctors and nurses (for duty and time management)."""
    q = select(User).where(User.facility_id == user.facility_id, User.role.in_(STAFF_ROLES)).order_by(User.name)
    if user.role != "supervisor":
        q = q.where(User.role.in_(("doctor", "nurse")), User.approval_status == "approved")
    return [user_out(db, u) for u in list(db.scalars(q))]


@router.patch("/users/{uid}/duty", response_model=UserOut)
def set_duty(uid: str, body: DutyIn, user: Admin, db: DB):
    """Front desk / supervisor: mark a doctor or nurse on or off duty."""
    u = db.get(User, uid)
    if not u or u.facility_id != user.facility_id or u.role not in ("doctor", "nurse") or u.approval_status != "approved":
        raise HTTPException(404, "Doctor or nurse not found")
    if u.on_duty != body.on_duty:
        from .. import routing

        u.on_duty, u.duty_changed_at = body.on_duty, now()
        db.flush()
        moved = routing.reroute_from(db, u, "Went off duty") if not body.on_duty else routing.fill_unassigned(db, u.facility_id)
        audit.record(db, user, "UPDATE", "user", u.id, f"{u.name} marked {'on' if body.on_duty else 'off'} duty; {moved} patient(s) {'handed over' if not body.on_duty else 'assigned'}")
    return user_out(db, u)
