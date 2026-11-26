"""Facility scoping, staff approval, session revocation and intake validation."""

import uuid

from conftest import API, DEVICE, login
from test_orgs import auth, new_facility_with_supervisor, register


def _patient_at(client, headers, name="Scoped Person", phone=None):
    body = {"name": name, "age": 33, "sex": "F", "language": "en", **({"phone": phone} if phone else {})}
    return client.post(f"{API}/patients", json=body, headers=headers).json()


# ── Staff approval ────────────────────────────────────
def test_staff_joining_a_workplace_wait_for_approval(client):
    fid, sup = new_facility_with_supervisor(client, "CHC Approve")
    r, _ = register(client, "doctor", "Dr Waiting", registration_no="ODMC-7070", facility_id=fid)
    assert r.status_code == 200 and r.json()["user"]["approval_status"] == "pending"
    h = auth(r)
    assert client.get(f"{API}/auth/me", headers=h).status_code == 200  # own profile works
    blocked = client.get(f"{API}/queue", params={"facility_id": fid}, headers=h)
    assert blocked.status_code == 403 and "waiting for approval" in blocked.json()["detail"]
    staff = client.get(f"{API}/users", headers=sup).json()
    assert any(u["id"] == r.json()["user"]["id"] and u["approval_status"] == "pending" for u in staff)
    ok = client.post(f"{API}/users/{r.json()['user']['id']}/approval", json={"approve": True}, headers=sup).json()
    assert ok["approval_status"] == "approved" and ok["approved_by"].startswith("Sup")
    assert client.get(f"{API}/queue", params={"facility_id": fid}, headers=h).status_code == 200


def test_declined_and_second_supervisor(client):
    fid, sup = new_facility_with_supervisor(client, "CHC Decline")
    r, _ = register(client, "supervisor", "Second Sup", facility_id=fid)
    assert r.json()["user"]["approval_status"] == "pending"  # a facility's first supervisor approves the next
    client.post(f"{API}/users/{r.json()['user']['id']}/approval", json={"approve": False}, headers=sup)
    d = client.get(f"{API}/kiosk-links", headers=auth(r))
    assert d.status_code == 403 and "declined" in d.json()["detail"]
    # a nurse cannot approve anyone
    n, _ = register(client, "nurse", "Nurse Peer", approve_with=sup, registration_no="ODNC-5050", facility_id=fid)
    assert client.post(f"{API}/users/{r.json()['user']['id']}/approval", json={"approve": True}, headers=auth(n)).status_code == 403


def test_first_supervisor_of_a_directory_facility_claims_it(client):
    from test_orgs import loaded_directory  # noqa: F401  (fixture module import)

    from app.db import SessionLocal
    from app.models import DirectoryFacility

    ref = f"osm:t{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        db.add(DirectoryFacility(ref=ref, name=f"PHC Claim {ref}", kind="phc", ownership="public", state="Odisha", district="Puri"))
        db.commit()
    s1, _ = register(client, "supervisor", "First Sup", directory_ref=ref)
    assert s1.json()["user"]["approval_status"] == "approved"
    s2, _ = register(client, "supervisor", "Later Sup", directory_ref=ref)
    assert s2.json()["user"]["approval_status"] == "pending"
    d, _ = register(client, "doctor", "Dr Claim", registration_no="ODMC-1919", directory_ref=ref)
    assert d.json()["user"]["approval_status"] == "pending"


# ── Facility scoping ──────────────────────────────────
def test_patients_from_other_facilities_need_id_and_phone(client, doctor):
    fid, sup = new_facility_with_supervisor(client, "CHC Scope")
    other, _ = register(client, "doctor", "Dr Other", approve_with=sup, registration_no="ODMC-6060", facility_id=fid)
    oh = auth(other)
    # Radha (JVA-P001) was registered and seen at PHC Manikpur only
    assert client.get(f"{API}/patients", params={"q": "Radha"}, headers=oh).json() == []
    assert client.get(f"{API}/patients", params={"q": "Radha"}, headers=doctor).json()
    denied = client.get(f"{API}/patients/by-code/JVA-P001", headers=oh)
    assert denied.status_code == 403 and "mobile number" in denied.json()["detail"]
    assert client.get(f"{API}/patients/by-code/JVA-P001", params={"phone": "9000099999"}, headers=oh).status_code == 404
    ok = client.get(f"{API}/patients/by-code/JVA-P001", params={"phone": "9876543210"}, headers=oh)
    assert ok.status_code == 200 and ok.json()["name"] == "Radha Kumari"
    pid = ok.json()["id"]
    # identity confirmed, but another facility's visit notes stay private
    assert client.get(f"{API}/patients/{pid}/encounters", headers=oh).status_code == 403
    assert client.get(f"{API}/patients/{pid}/encounters", headers=doctor).json()


def test_unmatched_by_code_lookups_are_limited(client):
    fid, sup = new_facility_with_supervisor(client, "CHC Limit")
    d, _ = register(client, "doctor", "Dr Limit", approve_with=sup, registration_no="ODMC-4040", facility_id=fid)
    h = auth(d)
    codes = [client.get(f"{API}/patients/by-code/JVA-P001", params={"phone": f"90000{i:05d}"}, headers=h).status_code for i in range(11)]
    assert codes[:10] == [404] * 10 and codes[10] == 429


def test_audit_and_retention_are_facility_only(client, supervisor, patient):
    client.get(f"{API}/me/record", headers=patient)  # a patient event (no facility)
    log = client.get(f"{API}/audit", headers=supervisor).json()
    assert log and all(a["actor_role"] != "patient" for a in log)
    fid, other_sup = new_facility_with_supervisor(client, "CHC Files")
    assert client.get(f"{API}/retention", headers=other_sup).json()["files"] == []


# ── Sessions ──────────────────────────────────────────
def test_logout_also_ends_the_refresh_token(client):
    ch = client.post(f"{API}/auth/otp/request", json={"phone": "9000000003"}).json()
    step = client.post(f"{API}/auth/otp/verify", json={"challenge_id": ch["challenge_id"], "code": ch["dev_code"]}).json()
    t = client.post(f"{API}/auth/pin/verify", json={"pin_token": step["pin_token"], "pin": "4826"}).json()["tokens"]
    h = {"Authorization": f"Bearer {t['access_token']}"}
    assert client.post(f"{API}/auth/logout", json={"refresh_token": t["refresh_token"]}, headers=h).status_code == 204
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


def test_client_address_ignores_forged_forwarding(client, monkeypatch):
    from app.config import get_settings

    # Render: the caller wrote 1.2.3.4; Cloudflare saw 203.0.113.9 and added itself (104.22.0.1); Render added 10.x
    r = client.get(f"{API}/auth/ip", headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.9, 104.22.0.1, 10.0.0.5"}).json()
    assert r["ip"] == "203.0.113.9" and r["forwarded_for"][-1] == "10.0.0.5"
    monkeypatch.setattr(get_settings(), "client_ip_strategy", "last")
    assert client.get(f"{API}/auth/ip", headers={"X-Forwarded-For": "1.2.3.4, 10.0.0.5"}).json()["ip"] == "10.0.0.5"
    monkeypatch.setattr(get_settings(), "client_ip_strategy", "cf-connecting-ip")
    assert client.get(f"{API}/auth/ip", headers={"CF-Connecting-IP": "198.51.100.7"}).json()["ip"] == "198.51.100.7"


# ── Intake validation ─────────────────────────────────
def test_intake_rejects_foreign_consent_and_files(client, nurse):
    h = {**nurse, "X-Device-Id": DEVICE}
    a = _patient_at(client, nurse, "Consent A")
    b = _patient_at(client, nurse, "Consent B")
    con_b = client.post(f"{API}/consents", json={"patient_id": b["id"], "mode": "self", "privacy_context": "private", "language": "en", "scopes": ["triage"]}, headers=nurse).json()
    body = {"patient_id": a["id"], "facility_id": "fac_phc_manikpur", "category": "normal", "language": "en", "chief_complaint": "Cough", "client_ref": f"c_{uuid.uuid4().hex}"}
    assert client.post(f"{API}/encounters", json={**body, "consent_id": con_b["id"]}, headers=h).status_code == 422
    assert client.post(f"{API}/encounters", json={**body, "consent_id": "con_doesnotexist"}, headers=h).status_code == 422
    con_a = client.post(f"{API}/consents", json={"patient_id": a["id"], "mode": "self", "privacy_context": "private", "language": "en", "scopes": ["triage"]}, headers=nurse).json()
    # a file uploaded by someone else cannot be attached
    doc = login(client, "9000000001")
    f = client.post(f"{API}/files", data={"kind": "image"}, files={"file": ("x.png", b"\x89PNG", "image/png")}, headers=doc).json()
    assert client.post(f"{API}/encounters", json={**body, "consent_id": con_a["id"], "file_ids": [f["id"]]}, headers=h).status_code == 422
    assert client.post(f"{API}/encounters", json={**body, "consent_id": con_a["id"]}, headers=h).status_code == 200


def test_upload_to_another_facilitys_visit_is_refused(client, doctor):
    fid, sup = new_facility_with_supervisor(client, "CHC Upload")
    d, _ = register(client, "doctor", "Dr Upload", approve_with=sup, registration_no="ODMC-2020", facility_id=fid)
    eid = client.get(f"{API}/queue?facility_id=fac_phc_manikpur", headers=doctor).json()[0]["encounter_id"]
    r = client.post(f"{API}/files", data={"kind": "image", "encounter_id": eid}, files={"file": ("x.png", b"\x89PNG", "image/png")}, headers=auth(d))
    assert r.status_code == 403


def test_kiosk_identify_is_rate_limited(client):
    t = client.post(f"{API}/kiosk/MANIKPUR/session", json={"device_id": f"dev_{uuid.uuid4().hex[:8]}"}).json()["tokens"]
    h = {"Authorization": f"Bearer {t['access_token']}"}
    codes = [client.post(f"{API}/kiosk/identify", json={"patient_code": f"JVA-P{900 + i}", "phone": "9123456780"}, headers=h).status_code for i in range(6)]
    assert codes[:5] == [404] * 5 and codes[5] == 429
