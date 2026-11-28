"""Ontology, lab reader, report text, patient summary, clinical-review rules and the one-time cleanup."""

from app.clinical import labs, ontology
from app.triage.rules import evaluate

from conftest import API, DEVICE, login


def ev(text, age=30, vitals=None, cat="normal"):
    return evaluate({"chief_complaint": text, "vitals": vitals or {}, "category": cat}, age)[0]


def test_clinical_review_rules():
    assert ev("saanp ne kaata") == "red"
    assert ev("swallowed pesticide") == "red"
    assert ev("kutte ne kaat liya") == "yellow"
    assert ev("burning urine since 2 days") == "green"  # not an injury
    assert ev("fever", 0, {"pulse": 150}) == "orange"  # infant fever, normal infant pulse
    assert ev("cough", 3, {"bp_systolic": 85}) == "green"  # normal for a 3-year-old
    assert ev("fever", 30, {"pulse": 125}) == "orange"  # sepsis warning sign
    assert ev("cold", 40, {"temp_f": 94}) == "orange"  # hypothermia
    assert ev("routine check", 26, {"bp_systolic": 162, "bp_diastolic": 100}, "maternal") == "red"
    assert ev("मुझे आत्महत्या के विचार आते हैं") == "orange"
    assert ev("lips swelling after injection") == "red"
    assert ev("बच्चा पी नहीं पा रहा, दौरा", 2) == "red"  # negative phrasing is the danger sign


def test_ontology_negation_and_languages():
    assert ontology.extract("fever for 3 days, no cough") == {"present": ["fever"], "absent": ["cough"]}
    assert ontology.extract("बुखार है, खांसी नहीं है") == {"present": ["fever"], "absent": ["cough"]}
    assert ontology.extract("ଜ୍ୱର ଅଛି, କାଶ ନାହିଁ") == {"present": ["fever"], "absent": ["cough"]}
    assert ontology.extract("पेशाब नहीं हो रहा")["present"] == ["retention"]
    assert "itching" not in ontology.extract("works in a kitchen")["present"]


def test_lab_reader():
    rows = {r["key"]: r for r in labs.parse("Haemoglobin 9.4 g/dL 12.0 - 15.0\nPlatelet count 0.96 lakh/cumm\nFasting Blood Sugar 310 mg/dl\nMalaria antigen: Negative", "F")}
    assert rows["hb"]["status"] == "abnormal" and rows["plt"]["value"] == "96,000" and rows["fbs"]["status"] == "abnormal"
    assert rows["malaria"]["value"] == "Negative" and rows["malaria"]["status"] == "normal"


def _visit(client, text="Fever and body ache, no cough", lang="hi"):
    rec = login(client, "9000000003")
    k = {**rec, "X-Device-Id": DEVICE}
    p = client.post(f"{API}/patients", json={"name": "Clinical Test", "age": 34, "sex": "F", "language": lang}, headers=k).json()
    con = client.post(f"{API}/consents", json={"patient_id": p["id"], "mode": "self", "privacy_context": "private", "language": lang, "scopes": ["triage"]}, headers=k).json()
    r = client.post(f"{API}/encounters", json={"patient_id": p["id"], "facility_id": "fac_phc_manikpur", "category": "normal", "language": lang,
                                               "chief_complaint": text, "duration": "3 days", "consent_id": con["id"], "client_ref": f"clin_{text[:8]}_{p['id']}"}, headers=k)
    assert r.status_code == 200, r.text
    return r.json(), k


def test_report_text_and_summaries(client):
    e, k = _visit(client)
    ps = e["patient_summary"]
    assert ps["language"] == "hi" and ps["sections"][0]["items"][0] == "बुखार"
    assert all("urgency" not in str(s).lower() for s in ps["sections"])
    doc = login(client, "9000000001")
    en = client.get(f"{API}/encounters/{e['id']}/patient-summary", params={"lang": "or"}, headers=doc).json()
    assert en["language"] == "or"
    # a photographed report, read on the doctor's device and posted as text
    up = client.post(f"{API}/files", data={"kind": "report", "encounter_id": e["id"]}, files={"file": ("cbc.jpg", b"\xff\xd8fakejpeg", "image/jpeg")}, headers=doc).json()
    v0 = client.get(f"{API}/encounters/{e['id']}", headers=doc).json()["source_version"]
    r = client.post(f"{API}/files/{up['id']}/text", json={"text": "Haemoglobin 8.1 g/dL 12-15\nPlatelets 45,000 /uL", "engine": "device-ocr"}, headers=doc)
    assert r.status_code == 200 and r.json()["text_source"] == "device-ocr"
    after = client.get(f"{API}/encounters/{e['id']}", headers=doc).json()
    assert after["source_version"] == v0 + 1
    got = {x["label"]: x for x in after["note"]["labs"]}
    assert got["Haemoglobin"]["status"] == "abnormal" and got["Platelets"]["source"]["engine"].startswith("OCR")
    # the kiosk / front desk cannot add report text
    assert client.post(f"{API}/files/{up['id']}/text", json={"text": "x"}, headers=k).status_code == 403
    # ontology brief in the doctor's queue
    client.post(f"{API}/summaries/run", json={"scope": "facility"}, headers=doc)
    import time

    for _ in range(40):
        s = client.get(f"{API}/encounters/{e['id']}", headers=doc).json()["ai_summary"]
        if s and s["current"]:
            break
        time.sleep(0.1)
    assert s and s["model"].startswith("ontology")
    labels = [b["label"] for b in s["bullets"]]
    assert "Presenting complaints" in labels and "Pertinent negatives" in labels
    assert "R50.9" in next(b["text"] for b in s["bullets"] if b["label"] == "Presenting complaints")


def test_one_time_cleanup_removes_only_listed_patients(client):
    from app.db import SessionLocal
    from app.maintenance import clear_test_data
    from app.models import Encounter, Patient

    keep, _ = _visit(client, "Headache since morning")
    gone, _ = _visit(client, "Cough for a week")
    with SessionLocal() as db:
        out = clear_test_data(db, (gone["patient"]["id"],), showcase=False)
        assert out == {"patients": 1, "encounters": 1, "showcase": 0}
        assert db.get(Patient, gone["patient"]["id"]) is None and db.get(Encounter, gone["id"]) is None
        assert db.get(Encounter, keep["id"]) is not None
