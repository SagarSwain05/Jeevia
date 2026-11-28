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
    """Two sample visits that show the whole flow: a critical cardiac case and a diabetic follow-up with history."""
    from .seed import HISTORY, TODAY, sample_visit
    from .services import now

    t = now()
    sample_visit(db, {**HISTORY[0], "ago": timedelta(days=90)}, closed=True, ref="showcase_h", now=t)
    sample_visit(db, {**TODAY[0], "ago": timedelta(minutes=8), "scenarios": ["chest_pain"]}, ref="showcase_1", now=t)
    sample_visit(db, {**TODAY[1], "ago": timedelta(minutes=38), "scenarios": ["diabetes"]}, ref="showcase_2", now=t)
    return 2


TASKS = (("2026-11-28-clear-test-data", clear_test_data),)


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
