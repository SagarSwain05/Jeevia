"""One-time data tasks, run at start-up on production, each exactly once (marker row in `counters`).

2026-11-28 clear-test-data (approved by the project owner): the sample facility held patients created by
automated release checks (Kiran Das, Walk-in Tablet / Phone, Offline Walk-in, E2E Routing …). They are removed
with everything attached to them; the sample patients' old visits are replaced by two fresh showcase visits.
Patients typed in by people (not by the release scripts) are kept. The audit log is append-only and is kept;
the removal itself is recorded in it.
"""

import logging
from datetime import timedelta

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from . import audit, storage
from .models import (
    Assignment, Consent, Counter, Encounter, Escalation, FileObject, FitnessAssessment, Patient, Referral, Reminder, ShareLink, Summary,
)

log = logging.getLogger("jeevia.maintenance")
LOCK = 7274425

# Created by automated release checks at PHC Manikpur (survey of production, 2026-11-28).
TEST_PATIENTS = (
    "pat_e48b3f437dda", "pat_c02c8f45c5ef", "pat_8ba15e3ff245", "pat_a3d3544b8d8a", "pat_99a0c40ef6dc", "pat_fcd302790442",
    "pat_52c1b6a95d5d", "pat_e3cb392288d0", "pat_e118eafca117", "pat_98829bfec63c", "pat_2d1a1a33c166", "pat_0ff1869be7ac",
    "pat_cd4ff669ff97", "pat_3993394898ad", "pat_5308fcce612d", "pat_16b3fd05a74b",
)
SAMPLE_PATIENTS = ("pat_001", "pat_002", "pat_003")


def remove_encounters(db: Session, ids: list[str]) -> int:
    if not ids:
        return 0
    refs = list(db.scalars(select(Referral.id).where(Referral.encounter_id.in_(ids))))
    if refs:
        db.execute(update(Encounter).where(Encounter.referral_in_id.in_(refs)).values(referral_in_id=None))
    db.execute(update(Referral).where(Referral.accepted_encounter_id.in_(ids)).values(accepted_encounter_id=None))
    for model in (Summary, Assignment, Escalation, ShareLink, Referral):
        db.execute(delete(model).where(model.encounter_id.in_(ids)))
    db.execute(update(FitnessAssessment).where(FitnessAssessment.encounter_id.in_(ids)).values(encounter_id=None))
    for fid, key in db.execute(select(FileObject.id, FileObject.storage_key).where(FileObject.encounter_id.in_(ids))).all():
        if key:
            try:
                storage.delete(key)
            except Exception:
                log.warning("could not delete stored file %s", fid)
    db.execute(delete(FileObject).where(FileObject.encounter_id.in_(ids)))
    db.execute(delete(Encounter).where(Encounter.id.in_(ids)))
    return len(ids)


def clear_test_data(db: Session, patients: tuple[str, ...] = TEST_PATIENTS, showcase: bool = True) -> dict:
    present = list(db.scalars(select(Patient.id).where(Patient.id.in_(patients))))
    targets = present + (list(SAMPLE_PATIENTS) if showcase else [])
    enc_ids = list(db.scalars(select(Encounter.id).where(Encounter.patient_id.in_(targets))))
    n_enc = remove_encounters(db, enc_ids)
    for model in (Consent, Reminder, FitnessAssessment):
        db.execute(delete(model).where(model.patient_id.in_(present)))
    db.execute(delete(Patient).where(Patient.id.in_(present)))
    db.flush()
    made = 0
    if showcase and db.get(Patient, "pat_001") and db.get(Patient, "pat_002"):
        made = _showcase(db)
    db.commit()
    audit.record(db, None, "DELETE", "system", None, f"Removed release-check test data: {len(present)} test patients, {n_enc} visits; {made} showcase visits created")
    return {"patients": len(present), "encounters": n_enc, "showcase": made}


def _showcase(db: Session) -> int:
    """Two sample visits: a critical cardiac case (staff view) and the sample patient login's antenatal visit
    (patient app: own visit, summary and reminder)."""
    from .seed import TODAY, sample_visit
    from .services import now

    t = now()
    sample_visit(db, {**TODAY[0], "ago": timedelta(minutes=8), "scenarios": ["chest_pain"]}, ref="showcase_1", now=t)
    sample_visit(db, {**TODAY[2], "ago": timedelta(minutes=30), "scenarios": ["pregnancy"]}, ref="showcase_2", now=t)
    return 2


def showcase_patient_app(db: Session) -> dict:
    """The first showcase used Lakshmi Devi's visits; the sample patient login (Priya Sharma) needs her own."""
    from .seed import TODAY, sample_visit
    from .services import now

    old = list(db.scalars(select(Encounter.id).where(Encounter.patient_id == "pat_002", Encounter.client_ref.like("showcase_%"))))
    removed = remove_encounters(db, old)
    made = 0
    if db.get(Patient, "pat_003") and not db.scalar(select(Encounter.id).where(Encounter.patient_id == "pat_003", Encounter.client_ref.like("showcase_%")).limit(1)):
        sample_visit(db, {**TODAY[2], "ago": timedelta(minutes=30), "scenarios": ["pregnancy"]}, ref="showcase_2", now=now())
        made = 1
    db.commit()
    if removed or made:
        audit.record(db, None, "UPDATE", "system", None, f"Showcase visits: {removed} replaced, {made} created for the sample patient login")
    return {"removed": removed, "created": made}


TASKS = (("2026-11-28-clear-test-data", clear_test_data), ("2026-11-29-showcase-patient-app", showcase_patient_app))


def run_pending(session_factory) -> None:
    with session_factory() as db:
        pg = db.get_bind().dialect.name == "postgresql"
        if pg and not db.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK}).scalar():
            return
        try:
            for key, fn in TASKS:
                scope = f"maint:{key}"
                if db.get(Counter, scope):
                    continue
                result = fn(db)
                db.add(Counter(scope=scope, value=1))
                db.commit()
                log.info("maintenance task done", extra={"path": f"{key} {result}"})
        except Exception:
            db.rollback()
            log.exception("maintenance task failed")
        finally:
            if pg:
                db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK})
                db.commit()
