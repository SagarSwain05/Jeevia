"""Facility departments (branches) and the defaults every facility starts with."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Department, Facility

# code → (name, kind)
STANDARD: dict[str, tuple[str, str]] = {
    "EMER": ("Emergency / Casualty", "emergency"),
    "GEN": ("General OPD", "general"),
    "MED": ("General Medicine", "specialty"),
    "CARD": ("Cardiology", "specialty"),
    "NEUR": ("Neurology", "specialty"),
    "ORTH": ("Orthopaedics", "specialty"),
    "ENT": ("ENT (Ear, Nose, Throat)", "specialty"),
    "OPHT": ("Eye (Ophthalmology)", "specialty"),
    "PAED": ("Paediatrics", "specialty"),
    "OBGY": ("Obstetrics & Gynaecology", "specialty"),
    "DERM": ("Skin (Dermatology)", "specialty"),
    "PULM": ("Chest (Pulmonology)", "specialty"),
    "ENDO": ("Diabetes & Endocrinology", "specialty"),
    "SURG": ("General Surgery", "specialty"),
    "BURN": ("Burns & Plastic Surgery", "specialty"),
    "OCC": ("Occupational Health", "specialty"),
}

# Facility "specialists" keys (older configuration) → department codes.
SPECIALIST_TO_DEPT = {"genmed": "MED", "obgyn": "OBGY", "cardio": "CARD", "pulmo": "PULM", "paeds": "PAED", "endo": "ENDO", "ortho": "ORTH", "burns": "BURN"}
WITH_EMERGENCY = {"district_hospital", "hospital", "chc"}


def default_codes(fac: Facility) -> list[str]:
    codes = ["GEN"]
    if fac.type in WITH_EMERGENCY:
        codes.insert(0, "EMER")
    for s in fac.specialists or []:
        c = SPECIALIST_TO_DEPT.get(s.get("key", ""))
        if c and c not in codes and c != "MED":
            codes.append(c)
    return codes


def ensure_defaults(db: Session, fac: Facility) -> None:
    """Create the facility's default departments if it has none yet (idempotent)."""
    if db.scalar(select(Department.id).where(Department.facility_id == fac.id).limit(1)):
        return
    for code in default_codes(fac):
        name, kind = STANDARD[code]
        db.add(Department(facility_id=fac.id, code=code, name=name, kind=kind))
    db.flush()


def by_code(db: Session, facility_id: str, code: str | None) -> Department | None:
    if not code:
        return None
    return db.scalar(select(Department).where(Department.facility_id == facility_id, Department.code == code, Department.active.is_(True)))
