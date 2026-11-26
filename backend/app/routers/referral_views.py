"""Shared referral serialisation (used by encounters, services and the referral router)."""

from ..models import Facility, Referral
from ..schemas import ReferralOut


def referral_out(db, r: Referral) -> ReferralOut:
    frm = db.get(Facility, r.from_facility_id) if r.from_facility_id else None
    to = db.get(Facility, r.to_facility_id) if r.to_facility_id else None
    e = r.encounter
    return ReferralOut(
        id=r.id, encounter_id=r.encounter_id, patient_name=e.patient.name, destination=r.destination, specialty=r.specialty,
        reason=r.reason, note_text=r.note_text, transport=r.transport, created_by=r.created_by, created_at=r.created_at, status=r.status,
        code=r.code, from_facility_id=r.from_facility_id, from_facility_name=frm.name if frm else None, to_facility_id=r.to_facility_id,
        to_facility_name=to.name if to else None, to_department_code=r.to_department_code, patient_code=e.patient.code, urgency=e.urgency,
        accepted_encounter_id=r.accepted_encounter_id, accepted_by=r.accepted_by, accepted_at=r.accepted_at,
    )
