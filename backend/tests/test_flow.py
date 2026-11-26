"""Smart routing, departments, referrals between facilities, treatment, queue summaries, offline batch sync,
scenarios, reusable documents and atomic tokens."""

import uuid
from concurrent.futures import ThreadPoolExecutor

from conftest import API
from test_orgs import auth, new_facility_with_supervisor, register


def _facility(client, name="CHC Flow", doctors=2, nurses=1):
    fid, sup = new_facility_with_supervisor(client, name)
    docs = [auth(register(client, "doctor", f"Dr {name} {i}", approve_with=sup, registration_no=f"ODMC-{1000 + i}", facility_id=fid)[0]) for i in range(doctors)]
    nrs = [auth(register(client, "nurse", f"Nurse {name} {i}", approve_with=sup, registration_no=f"ODNC-{1000 + i}", facility_id=fid)[0]) for i in range(nurses)]
    return fid, sup, docs, nrs


def _kiosk(client, sup):
    link = client.post(f"{API}/kiosk-links", json={"label": "Flow kiosk"}, headers=sup).json()
    t = client.post(f"{API}/kiosk/{link['code']}/session", json={"device_id": f"dev_{uuid.uuid4().hex[:8]}"}).json()["tokens"]
    return {"Authorization": f"Bearer {t['access_token']}"}


def _checkin(client, kiosk, fid, complaint="Cough", phone=None, scenarios=None, answers=None, age=40, sex="M", **intake):
    p = client.post(f"{API}/patients", json={"name": f"Flow {uuid.uuid4().hex[:5]}", "age": age, "sex": sex, "language": "en", **({"phone": phone} if phone else {})}, headers=kiosk).json()
    c = client.post(f"{API}/consents", json={"patient_id": p["id"], "mode": "self", "privacy_context": "private", "language": "en", "scopes": ["triage"]}, headers=kiosk).json()
    body = {"patient_id": p["id"], "facility_id": fid, "category": "normal", "language": "en", "chief_complaint": complaint, "consent_id": c["id"], "client_ref": f"f_{uuid.uuid4().hex}", "scenarios": scenarios or [], "answers": answers or [], **intake}
    r = client.post(f"{API}/encounters", json=body, headers=kiosk)
    assert r.status_code == 200, r.text
    return p, r.json()


def test_scenarios_are_served_and_valid(client):
    sc = client.get(f"{API}/scenarios").json()
    assert len(sc) >= 15 and {s["key"] for s in sc} >= {"fever", "chest_pain", "pregnancy", "child", "diabetes", "serious_illness"}
    assert all({"en", "hi", "or"} <= set(s["label"]) for s in sc)


def test_departments_and_routing_balance_load(client):
    fid, sup, docs, nurses = _facility(client, "CHC Route")
    deps = client.get(f"{API}/departments", headers=sup).json()
    assert {d["code"] for d in deps} >= {"EMER", "GEN"}  # a CHC starts with Emergency + General OPD
    kiosk = _kiosk(client, sup)
    a = [_checkin(client, kiosk, fid, "Mild cold")[1] for _ in range(4)]
    mine = [client.get(f"{API}/queue", params={"facility_id": fid, "mine": True}, headers=h).json() for h in docs]
    assert sorted(len(m) for m in mine) == [2, 2]  # least-loaded doctor first, round robin on ties
    assert all(i["department_code"] == "GEN" and i["assigned_nurse_name"] for m in mine for i in m)
    # a critical case goes to Emergency
    _, red = _checkin(client, kiosk, fid, "Unconscious after a fall")
    full = client.get(f"{API}/encounters/{red['id']}", headers=docs[0]).json()
    assert full["urgency"] == "red" and full["department"]["code"] == "EMER" and full["assigned_doctor_name"]
    hist = client.get(f"{API}/encounters/{red['id']}/assignments", headers=sup).json()
    assert hist and hist[0]["auto"] and "Emergency" in hist[0]["reason"]
    assert a


def test_off_duty_hands_patients_over_and_reassign(client):
    fid, sup, docs, _ = _facility(client, "CHC Duty")
    kiosk = _kiosk(client, sup)
    for _ in range(2):
        _checkin(client, kiosk, fid, "Body ache")
    staff = {u["name"]: u for u in client.get(f"{API}/users", headers=sup).json()}
    d0 = next(u for n, u in staff.items() if n.endswith("Duty 0"))
    d1 = next(u for n, u in staff.items() if n.endswith("Duty 1"))
    assert client.patch(f"{API}/users/{d0['id']}/duty", json={"on_duty": False}, headers=sup).status_code == 200
    q = client.get(f"{API}/queue", params={"facility_id": fid}, headers=docs[1]).json()
    assert q and all(i["assigned_doctor_id"] == d1["id"] for i in q)
    # internal referral: move a patient to another department with a reason
    card = client.post(f"{API}/departments", json={"code": "CARD"}, headers=sup).json()
    r = client.post(f"{API}/encounters/{q[0]['encounter_id']}/assign", json={"department_id": card["id"], "reason": "Needs cardiology opinion"}, headers=docs[1])
    assert r.status_code == 200 and r.json()["department"]["code"] == "CARD"
    load = client.get(f"{API}/departments/load", headers=sup).json()
    assert any(row["department"] and row["department"]["code"] == "CARD" and sum(row["waiting"].values()) == 1 for row in load)
    # the general section cannot be closed
    gen = next(d for d in client.get(f"{API}/departments", headers=sup).json() if d["code"] == "GEN")
    assert client.patch(f"{API}/departments/{gen['id']}", json={"active": False}, headers=sup).status_code == 422


def test_referral_between_facilities(client):
    a_fid, a_sup, a_docs, _ = _facility(client, "PHC RefA", doctors=1)
    b_fid, b_sup, b_docs, b_nurses = _facility(client, "DH RefB", doctors=1)
    kiosk = _kiosk(client, a_sup)
    p, enc = _checkin(client, kiosk, a_fid, "Chest pain on exertion", phone="9123400011")
    ref = client.post(
        f"{API}/encounters/{enc['id']}/referrals",
        json={"to_facility_id": b_fid, "to_department_code": "GEN", "destination": "District Hospital", "specialty": "Cardiology", "reason": "ECG changes", "transport": "ambulance_108", "note_text": "Please evaluate chest pain"},
        headers=a_docs[0],
    )
    assert ref.status_code == 200, ref.text
    code = ref.json()["code"]
    assert code.startswith("REF-") and ref.json()["to_facility_name"]
    incoming = client.get(f"{API}/referrals", params={"direction": "incoming"}, headers=b_nurses[0]).json()
    assert any(r["code"] == code and r["status"] == "sent" for r in incoming)
    # before accepting, the receiving doctor cannot read the referring note
    assert client.get(f"{API}/encounters/{enc['id']}", headers=b_docs[0]).status_code == 403
    acc = client.post(f"{API}/referrals/{code}/accept", json={}, headers=b_nurses[0])
    assert acc.status_code == 200, acc.text
    new = acc.json()
    assert new["patient"]["id"] == p["id"] and new["channel"] == "referral" and new["referral_in"]["code"] == code
    q = client.get(f"{API}/queue", params={"facility_id": b_fid}, headers=b_docs[0]).json()
    assert q[0]["encounter_id"] == new["id"] and q[0]["is_referral"]
    # now the referring note is readable (read-only), and history shows both visits
    assert client.get(f"{API}/encounters/{enc['id']}", headers=b_docs[0]).status_code == 200
    assert client.post(f"{API}/encounters/{enc['id']}/confirm", headers=b_docs[0]).status_code == 403
    hist = client.get(f"{API}/patients/{p['id']}/encounters", headers=b_docs[0]).json()
    assert {h["id"] for h in hist} == {enc["id"], new["id"]}
    # accepting twice returns the same visit; another facility cannot take it
    assert client.post(f"{API}/referrals/{code}/accept", json={}, headers=b_docs[0]).json()["id"] == new["id"]
    assert client.post(f"{API}/referrals/{code}/accept", json={}, headers=a_docs[0]).status_code in (403, 409, 422)


def test_consultation_treatment_and_summaries(client):
    fid, sup, docs, _ = _facility(client, "CHC Treat", doctors=1)
    kiosk = _kiosk(client, sup)
    _, enc = _checkin(client, kiosk, fid, "Fever", scenarios=["fever"], answers=[{"qid": "fever_bleed", "question": "q", "answer": "Bleeding gums or black stools"}], duration="3-7 days")
    d = docs[0]
    full = client.get(f"{API}/encounters/{enc['id']}", headers=d).json()
    assert full["urgency"] == "orange" and any(r["rule_id"].startswith("SC-fever-fever_bleed") for r in full["note"]["rules_fired"])
    # summaries: queue load triggers a background batch; run it synchronously here
    from app import summaries
    from app.db import SessionLocal

    with SessionLocal() as db:
        assert summaries.run(db, fid, None)["summarised"] >= 1
    st = client.get(f"{API}/summaries/status", params={"scope": "facility"}, headers=d).json()
    assert st["ready"] >= 1 and st["pending"] == 0 and st["provider"] == "template"
    full = client.get(f"{API}/encounters/{enc['id']}", headers=d).json()
    assert full["ai_summary"]["current"] and full["ai_summary"]["bullets"][0]["label"] == "Triage reason"
    # new vitals change the record → summary becomes stale
    client.post(f"{API}/encounters/{enc['id']}/observations", json={"vitals": {"pulse": 112}}, headers=d)
    q = client.get(f"{API}/queue", params={"facility_id": fid}, headers=d).json()
    assert next(i for i in q if i["encounter_id"] == enc["id"])["summary_status"] in ("stale", "ready")
    full = client.get(f"{API}/encounters/{enc['id']}", headers=d).json()
    assert full["ai_summary"] is None or full["source_version"] >= 2
    # consultation → treatment → completed with timing
    assert client.post(f"{API}/encounters/{enc['id']}/start", headers=d).json()["status"] == "in_consultation"
    t = client.post(f"{API}/encounters/{enc['id']}/treatment", json={"diagnosis": "Viral fever", "treatment": "Fluids, paracetamol", "outcome": "discharged", "stability": "stable"}, headers=d)
    assert t.status_code == 200 and t.json()["status"] == "completed" and t.json()["treatment"]["minutes"] is not None
    assert all(i["encounter_id"] != enc["id"] for i in client.get(f"{API}/queue", params={"facility_id": fid}, headers=d).json())


def test_template_summary_never_mentions_names(client):
    from app import summaries

    rec = {"encounter_id": "e1", "age": 30, "sex": "F", "visit_type": "normal", "urgency_from_rules": "green", "chief_complaint": "Cough", "scenarios": ["cough_cold"], "answers": [], "duration": None, "severity": None, "vitals": [], "lab_values": [], "flags": [], "missing": ["Blood pressure not recorded"], "history": [], "observations": [], "maternal": None, "chronic": None, "referral_in": False}
    out = summaries.template([rec])
    assert out[0]["encounter_id"] == "e1" and "General OPD" in out[0]["bullets"][-1]["text"]
    assert "name" not in rec and "phone" not in rec


def test_offline_batch_sync_dedups(client):
    fid, sup, docs, _ = _facility(client, "Camp Sync", doctors=1)
    kiosk = _kiosk(client, sup)
    phone = "9" + str(uuid.uuid4().int)[:9]
    np_ = {"name": "Camp Person", "age": 50, "sex": "F", "phone": phone, "language": "or"}
    consent = {"mode": "self", "privacy_context": "shared_space", "language": "or", "scopes": ["triage"]}

    def item(ref, minutes, complaint="Fever"):
        from datetime import datetime, timedelta, timezone

        at = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        return {"client_ref": ref, "new_patient": np_, "consent": consent, "intake": {"facility_id": fid, "category": "normal", "language": "or", "chief_complaint": complaint, "captured_at": at}}

    items = [item("off_1", 50), item("off_2", 40), item("off_3", 45, "Cough")]
    r = client.post(f"{API}/sync/intakes", json={"items": items}, headers=kiosk).json()
    st = {x["client_ref"]: x for x in r}
    assert st["off_1"]["status"] == "created" and st["off_3"]["status"] == "created", r
    assert st["off_2"]["status"] == "duplicate"  # same patient + complaint within 30 min
    assert st["off_1"]["patient_id"] == st["off_3"]["patient_id"]  # one patient, not two
    again = client.post(f"{API}/sync/intakes", json={"items": items[:1]}, headers=kiosk).json()
    assert again[0]["status"] == "duplicate" and again[0]["encounter_id"] == st["off_1"]["encounter_id"]


def test_reuse_recent_documents(client, nurse, doctor):
    from conftest import DEVICE

    q = client.get(f"{API}/queue?facility_id=fac_phc_manikpur", headers=doctor).json()
    radha_enc = next(i for i in q if i["patient_name"] == "Radha Kumari")
    radha = client.get(f"{API}/encounters/{radha_enc['encounter_id']}", headers=doctor).json()
    pid = radha["patient"]["id"]
    docs = client.get(f"{API}/patients/{pid}/documents", headers=nurse).json()
    assert docs and all(d["kind"] != "audio" for d in docs)
    con = client.post(f"{API}/consents", json={"patient_id": pid, "mode": "self", "privacy_context": "private", "language": "hi", "scopes": ["triage"]}, headers=nurse).json()
    body = {"patient_id": pid, "facility_id": "fac_phc_manikpur", "category": "normal", "language": "hi", "chief_complaint": "Follow-up", "consent_id": con["id"], "client_ref": f"re_{uuid.uuid4().hex}", "reuse_file_ids": [docs[0]["id"]]}
    enc = client.post(f"{API}/encounters", json=body, headers={**nurse, "X-Device-Id": DEVICE})
    assert enc.status_code == 200, enc.text
    files = client.get(f"{API}/patients/{pid}/documents", headers=nurse).json()
    assert sum(1 for f in files if f["encounter_id"] == enc.json()["id"]) == 1
    # someone else's document cannot be reused
    other = client.post(f"{API}/patients", json={"name": "Not Radha", "age": 20, "sex": "F"}, headers=nurse).json()
    con2 = client.post(f"{API}/consents", json={"patient_id": other["id"], "mode": "self", "privacy_context": "private", "language": "en", "scopes": ["triage"]}, headers=nurse).json()
    bad = {**body, "patient_id": other["id"], "consent_id": con2["id"], "client_ref": f"re_{uuid.uuid4().hex}"}
    assert client.post(f"{API}/encounters", json=bad, headers={**nurse, "X-Device-Id": DEVICE}).status_code == 422


def test_patient_books_only_in_home_district(client):
    fid, sup, _, _ = _facility(client, "CHC Home", doctors=1, nurses=0)
    choices = client.get(f"{API}/facilities/choose", params={"district": "Khordha", "state": "Odisha"}).json()
    assert any(c["id"] == fid and c["in_home_district"] for c in choices)
    assert all(c["in_home_district"] for c in choices)
    assert not any(c["id"] == fid for c in client.get(f"{API}/facilities/choose", params={"district": "Puri"}).json())


def test_tokens_are_unique_under_concurrency(client):
    fid, sup, _, _ = _facility(client, "CHC Tokens", doctors=1, nurses=0)
    kiosk = _kiosk(client, sup)
    with ThreadPoolExecutor(max_workers=6) as pool:
        encs = list(pool.map(lambda _: _checkin(client, kiosk, fid, "Cold")[1], range(8)))
    tokens = [e["token"] for e in encs]
    assert len(set(tokens)) == 8 and sorted(tokens) == [f"T-{i:03d}" for i in range(1, 9)]
