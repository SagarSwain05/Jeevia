"""Summaries without an AI model: built from the ontology, the rules that fired, vitals, report values and history.

* `doctor_brief(record)` — the short pre-consultation brief in the doctor's queue (same shape the optional AI
  providers return: {encounter_id, short, bullets[{label, text}]}).
* `patient_summary(encounter, lang)` — what the patient told us, where they go next and when to call for help,
  in their language (en / hi / or). Never shows the urgency level or any diagnosis.
"""

from ..departments import STANDARD
from . import ontology

SEX = {"F": "F", "M": "M"}


def _dept_name(code: str | None) -> str:
    return STANDARD.get(code or "GEN", ("General OPD",))[0]


def doctor_brief(r: dict) -> dict:
    found = ontology.extract(r.get("_text", ""))
    present, absent = found["present"], found["absent"]
    concepts = ontology.describe(present)
    abnormal = [x for x in r["vitals"] + r["lab_values"] if "(abnormal)" in x or "(critical)" in x]
    complaint = ", ".join(c["label"] for c in concepts[:3]) or r["chief_complaint"]
    dur = f" · {r['duration']}" if r.get("duration") else ""
    key = abnormal[0] if abnormal else (r["flags"][0] if r["flags"] else "no red flags")
    short = f"{r['age']}{SEX.get(r['sex'] or '', '')} · {complaint}{dur} — {key}"[:160]

    bullets = [{"label": "Triage reason", "text": "; ".join(r["flags"][:3]) or "Routine — no rule criteria met"}]
    pc = "; ".join(f"{c['label']}{' (' + c['icd10'] + ')' if c['icd10'] else ''}" for c in concepts[:5])
    if pc:
        systems = ", ".join(ontology.systems()[s]["en"] for s in ontology.systems_of(present)[:3])
        bullets.append({"label": "Presenting complaints", "text": f"{pc}{dur}" + (f" — {systems}" if systems else "")})
    negs = [ontology.label(i) for i in absent[:4]] + [a.split(": ", 1)[0] for a in r.get("_no_answers", [])[:3]]
    if negs:
        bullets.append({"label": "Pertinent negatives", "text": "Denies: " + "; ".join(negs)})
    details = [*abnormal[:4], *[v for v in r["vitals"] if v not in abnormal][:3], *[x for x in r["lab_values"] if x not in abnormal][:2]]
    sev = f"self-rated severity {r['severity']}/10" if r.get("severity") is not None else None
    bullets.append({"label": "Key details", "text": "; ".join([x for x in [*details, sev] if x]) or "No vitals or report values recorded"})
    hist = [*r["history"][:2]]
    if r.get("chronic"):
        c = r["chronic"]
        hist.append(f"Known {c.get('condition')}" + (f"; medicines: {c['current_medicines']}" if c.get("current_medicines") else ""))
    if r.get("maternal") and r["maternal"].get("gestation_weeks"):
        hist.append(f"Pregnant, {r['maternal']['gestation_weeks']} weeks")
    bullets.append({"label": "Relevant history", "text": "; ".join(hist) or "Not recorded"})
    if r["referral_in"]:
        bullets.append({"label": "Referral", "text": "Referred in from another facility — read the referring note"})
    from ..triage.scenarios import departments_for

    dept = next(iter(departments_for(r["scenarios"]) + ontology.departments_of(present)), "GEN")
    missing = f"; missing: {', '.join(r['missing'][:2])}" if r["missing"] else ""
    bullets.append({"label": "Suggested review", "text": f"{_dept_name(dept)} review{missing}"})
    return {"encounter_id": r["encounter_id"], "short": short, "bullets": bullets[:7]}


# ── patient summary ───────────────────────────────────
T = {
    "title": {"en": "Your visit summary", "hi": "आपकी जाँच का सारांश", "or": "ଆପଣଙ୍କ ପରିଦର୍ଶନ ସାରାଂଶ"},
    "told": {"en": "What you told us", "hi": "आपने हमें क्या बताया", "or": "ଆପଣ ଆମକୁ କ’ଣ କହିଲେ"},
    "since": {"en": "Since", "hi": "कब से", "or": "କେବେଠୁ"},
    "next": {"en": "What happens next", "hi": "आगे क्या होगा", "or": "ପରେ କ’ଣ ହେବ"},
    "watch": {"en": "When to tell the staff at once", "hi": "तुरंत स्टाफ़ को कब बताएँ", "or": "କେବେ ତୁରନ୍ତ କର୍ମଚାରୀଙ୍କୁ କହିବେ"},
    "doctor": {"en": "From your doctor", "hi": "आपके डॉक्टर की ओर से", "or": "ଆପଣଙ୍କ ଡାକ୍ତରଙ୍କଠାରୁ"},
    "token": {"en": "Your token: {t}", "hi": "आपका टोकन: {t}", "or": "ଆପଣଙ୍କ ଟୋକନ: {t}"},
    "dept": {"en": "You will be seen in: {d}", "hi": "आपको यहाँ देखा जाएगा: {d}", "or": "ଆପଣଙ୍କୁ ଏଠାରେ ଦେଖାଯିବ: {d}"},
    "waiting": {"en": "A nurse will check your vitals, then the doctor will see you. Please stay near the waiting area.", "hi": "नर्स आपकी जाँच करेंगी, फिर डॉक्टर आपको देखेंगे। कृपया प्रतीक्षा क्षेत्र के पास रहें।", "or": "ନର୍ସ ଆପଣଙ୍କ ଯାଞ୍ଚ କରିବେ, ତା’ପରେ ଡାକ୍ତର ଦେଖିବେ। ଦୟାକରି ଅପେକ୍ଷା ସ୍ଥାନ ପାଖରେ ରୁହନ୍ତୁ।"},
    "in_consultation": {"en": "The doctor is seeing you now.", "hi": "डॉक्टर अभी आपको देख रहे हैं।", "or": "ଡାକ୍ତର ଏବେ ଆପଣଙ୍କୁ ଦେଖୁଛନ୍ତି।"},
    "referred": {"en": "You have been referred to {d}. Take your referral ID {c} and this summary with you.", "hi": "आपको {d} भेजा गया है। अपना रेफ़रल आईडी {c} और यह सारांश साथ ले जाएँ।", "or": "ଆପଣଙ୍କୁ {d} କୁ ପଠାଯାଇଛି। ଆପଣଙ୍କ ରେଫରାଲ୍ ID {c} ଓ ଏହି ସାରାଂଶ ସାଙ୍ଗରେ ନିଅନ୍ତୁ।"},
    "done": {"en": "Your visit is complete.", "hi": "आपकी जाँच पूरी हो गई है।", "or": "ଆପଣଙ୍କ ପରିଦର୍ଶନ ସମ୍ପୂର୍ଣ୍ଣ ହେଲା।"},
    "reports": {"en": "Keep your reports — they can be reused at your next visit within 90 days.", "hi": "अपनी रिपोर्ट संभालकर रखें — 90 दिन के भीतर अगली जाँच में काम आएँगी।", "or": "ଆପଣଙ୍କ ରିପୋର୍ଟ ସାଇତି ରଖନ୍ତୁ — 90 ଦିନ ଭିତରେ ପରବର୍ତ୍ତୀ ପରିଦର୍ଶନରେ କାମରେ ଆସିବ।"},
    "note": {"en": "This summary only repeats what you told us. It is not a diagnosis.", "hi": "यह सारांश केवल वही दोहराता है जो आपने बताया। यह निदान नहीं है।", "or": "ଏହି ସାରାଂଶ କେବଳ ଆପଣ ଯାହା କହିଲେ ତାହା ଦୋହରାଏ। ଏହା ରୋଗ ନିର୍ଣ୍ଣୟ ନୁହେଁ।"},
}


def _t(key: str, lang: str, **kw) -> str:
    s = T[key].get(lang) or T[key]["en"]
    return s.format(**kw) if kw else s


def patient_summary(e, lang: str | None = None, referral=None, department: str | None = None) -> dict:
    from ..triage.rules import intake_text

    lang = lang if lang in ontology.LANGS else (e.intake.get("language") if e.intake.get("language") in ontology.LANGS else "en")
    found = ontology.extract(intake_text(e.intake) + " " + " ".join(s.get("original_text", "") for s in e.intake.get("symptoms", [])))
    present = found["present"]
    told = [ontology.label(i, lang) for i in present[:6]] or [e.chief_complaint]
    sections = [{"title": _t("told", lang), "items": told + ([f"{_t('since', lang)}: {e.intake['duration']}"] if e.intake.get("duration") else [])}]

    nxt = []
    waiting = ("queued", "in_review", "escalated")
    if e.token and e.status in waiting:
        nxt.append(_t("token", lang, t=e.token))
    if e.status in waiting:
        if department:
            nxt.append(_t("dept", lang, d=department))
        nxt.append(_t("waiting", lang))
    elif e.status == "in_consultation":
        nxt.append(_t("in_consultation", lang))
    elif e.status == "referred" and referral is not None:
        nxt.append(_t("referred", lang, d=referral.destination, c=referral.code or "—"))
    else:
        nxt.append(_t("done", lang))
    if any((x.get("source") or {}).get("file_id") for x in (e.note or {}).get("labs", [])):
        nxt.append(_t("reports", lang))
    sections.append({"title": _t("next", lang), "items": nxt})

    tr = e.treatment or {}
    doc = [x for x in (tr.get("diagnosis"), tr.get("treatment"), tr.get("notes")) if x]
    if tr.get("follow_up_on"):
        doc.append({"en": "Follow-up on {d}", "hi": "दोबारा जाँच: {d}", "or": "ପୁନର୍ବାର ଯାଞ୍ଚ: {d}"}.get(lang, "Follow-up on {d}").format(d=tr["follow_up_on"]))
    if doc:
        sections.append({"title": _t("doctor", lang), "items": doc})

    nets = safety_net()
    watch = [nets[s].get(lang) or nets[s]["en"] for s in ontology.systems_of(present) if s in nets][:2]
    watch.append(nets["general"].get(lang) or nets["general"]["en"])
    sections.append({"title": _t("watch", lang), "items": watch})
    return {"encounter_id": e.id, "language": lang, "title": _t("title", lang), "sections": sections, "note": _t("note", lang), "generated_by": "ontology-v1"}


def safety_net() -> dict:
    return ontology.safety_net()
