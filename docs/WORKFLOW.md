# How Jeevia works — roles, dashboards and the patient journey

Written for the Jeevia team and for facility staff learning the system.

## 1. The big picture

```
 PATIENT CHECKS IN                    SYSTEM                              CLINICIANS REVIEW
 ─────────────────                    ──────                              ─────────────────
 Kiosk link /k/CODE  ─┐                                                  Doctor / Nurse
 (tablet or own phone)│   consent → symptoms → reports →   ┌──────────►  /reviewer  queue ordered by
 Staff kiosk /kiosk  ─┼─► follow-up questions → submit ────┤             urgency → case → confirm /
 Patient app /patient ┘            │                       │             override / escalate / refer
                                   ▼                       │
                     Rules engine sets urgency (red /      │             Receptionist / Supervisor
                     yellow / green) from fixed AIIMS      ├──────────►  /admin  tokens board, kiosk
                     ATP + IMCI rules; note is built;      │             links, facility setup, audit
                     daily token T-001… is issued          │
                                   │                       │             Patient
                                   └─► every action is ────┴──────────►  /patient  own visits and
                                       written to the audit log          reminders (no urgency shown)
```

One idea runs through everything: **the system organises and prioritises; a qualified person decides.**

## 2. Who does what

| Role | Signs in at | Main screen | What they do | What they can never see |
|---|---|---|---|---|
| **Supervisor** | `/auth` | `/admin` *(Facility supervisor)* | Picks the facility from the national directory (or adds a missing public one), sets facility type and specialists on duty, **approves staff who ask to join**, manages **departments** and puts doctors / nurses in them with optional shifts, creates kiosk links / QR posters, manages staff (role, deactivate, **reset PIN**, on/off duty), staff devices, audit log and data retention | Symptoms, triage notes, reports, patient documents |
| **Receptionist** | `/auth` | `/desk` *(Front desk)* | Today's patients and waiting times, department load, finds and registers patients, corrects registration mistakes, marks doctors and nurses on/off duty (their waiting patients are handed over automatically), **accepts incoming referrals**, runs the check-in kiosk | Symptoms, urgency, notes, documents; facility setup, kiosk links, devices, audit, staff accounts |
| **Nurse / ANM** | `/auth` | `/nurse` *(Nursing station)* and `/kiosk` | Patients **assigned to them** (or the whole facility), **records vitals and bedside observations**, reassigns a patient, accepts incoming referrals, works the "Do now" checklist and questions, alerts the doctor, runs assisted intake | Referrals, QR summaries, exports, overrides, sign-off, fitness |
| **Doctor / MO** | `/auth` | `/reviewer` *(Medical officer)* | Works **their own queue** top-down with a pre-consultation brief per patient, starts the consultation and records diagnosis, treatment, outcome and stability, reviews the note with its sources and the nurses' observations, confirms or edits, overrides urgency with a written reason, acknowledges escalations, sends referrals, exports, shares QR summaries | — |
| **Patient** | `/auth` | `/patient` | Books a facility **in their own district** (nearest first) and adds a new problem before arriving, sees own visits, tokens and check-up reminders | Urgency, triage notes, other family members' records |
| **Employer / organisation** | `/auth` | `/employer` | Registers the organisation and its workplaces (company clinic, industrial unit, campus, health camp), **approves staff who ask to work there**, keeps the worker roster, sees each worker's fitness outcome (fit / restricted / unfit / pending) | Symptoms, notes, documents — any clinical record |
| **Kiosk link** (no login) | opens `/k/CODE` | intake only | Registers a patient, records consent, takes symptoms and reports, issues a token | Everything else — it cannot read any data |

## 3. Setting up a facility (once)

### 3.1 Government and private health facilities
Jeevia ships with a **directory of India's health facilities** — sub-centres, PHCs, CHCs, district and sub-district hospitals, medical colleges, ESI dispensaries, AYUSH centres, private hospitals and clinics in all 36 states and UTs (from OpenStreetMap, © OpenStreetMap contributors, ODbL). Staff search it by name, district or PIN code when they register.

1. **Supervisor registers** at `/auth → Register`: role *Supervisor* → name → **Workplace**: search the directory and pick the facility. If a public facility is missing, the supervisor adds it (name, type, state, district, PIN code); it is marked *self-registered* until verified → phone → OTP → **create PIN** → accept terms. The facility becomes active on Jeevia the moment its first staff member joins.

### 3.2 Company clinics, industrial units, campuses and health camps
These are **not** in the public list. They appear only after their organisation registers:

1. **Employer registers** at `/auth → Register`: role *Employer / Organisation* → name → organisation (name, type, CIN, state, district) and its **first workplace health centre** → phone → OTP → create PIN → terms.
2. The workplace is now searchable. The organisation's doctors, nurses, receptionists and supervisor register and pick it.
3. In `/employer` the employer adds more workplaces, keeps the **worker roster** (one by one or CSV import: `employee_code, name, age, sex, department, phone`) and edits the organisation profile.
4. When a worker checks in at that workplace, the kiosk asks for the **employee / student ID**; the visit is linked to the roster entry (same name or phone), and the doctor records the fitness outcome on the case.

### 3.3 Then, for every facility
2. **Facility setup** (`/admin/facility`): pick the facility type, answer the "what is available here" questions (lab, ECG, X-ray, oxygen…), switch specialists on/off as they arrive or leave, set the default referral hospital and kiosk languages. Referral notes use this automatically.
3. **Kiosk links** (`/admin/kiosk-links`): create one link per place patients check in ("OPD waiting area", "Camp tablet 2"). Each link has a URL like `https://jeevia-triage.vercel.app/k/7QX4MPA2`, a short code and a printable QR poster. Revoking a link stops every device using it immediately.
4. **Staff join and are approved**: doctors, nurses and receptionists register themselves at `/auth`, searching for this facility (doctors and nurses give their council registration number) and creating their PIN. Until approved they see only a *Waiting for approval* screen — no patients, no queue. The supervisor approves or declines them under **Staff → Requests to join** (at a company clinic, campus or camp the **employer** can approve under *Workplace staff*). The first supervisor of a public facility is approved at once (they claim it); every later supervisor needs approval. Under **Staff** the supervisor also changes a role, deactivates or reactivates an account, resets a forgotten PIN, and sets each doctor's / nurse's **department** and optional **shift**.
5. **Departments** (`/admin/departments`): every facility starts with a *General OPD* (plus *Emergency* for hospitals and CHCs, and one per specialist already configured). Add Cardiology, Paediatrics, Obstetrics, ENT … as the facility has them, or close one. The General OPD cannot be closed — it takes every patient no other department can.

## 4. A patient's journey, step by step

### 4.1 Check-in — three ways in
| Channel | Where | Who operates it | Notes |
|---|---|---|---|
| **Kiosk link** | `/k/CODE` on a waiting-room tablet, or scanned QR on the patient's own phone | The patient (or family member) | No login. Works in any tab or device. |
| **Staff kiosk** | `/kiosk` on a bound tablet | Nurse / ANM sitting with the patient | Can search existing patients and add vitals. The tablet must be bound to the facility once. |
| **Patient app** | `/patient/new` | The patient, from home | For registered patients. They give their home district once, then choose a facility in that district (*Nearest to me* sorts by distance). A hospital in another district needs a referral from their local facility. |

### 4.2 Intake (all channels)
1. **Consent** — "I am the patient" or "I am helping" (proxy name + relationship), and where it is being filled (private / shared space / assisted). Nothing is saved without consent.
2. **Who** — new patient (name, age, sex, phone) or returning. At a kiosk link, returning patients type the ID on their old token **and** their phone; there is no search, so nobody can browse other patients.
3. **What brings you today?** — big tiles for 17 common problems (*scenarios*): fever, cough or cold, breathing difficulty, chest pain, stomach / digestion, skin, injury or burn, headache or dizziness, weakness, diabetes, blood pressure, pregnancy, child under 5, ear-nose-throat-eye, urine, serious long-term illness, general check-up. More than one can be chosen. Pregnancy makes it a maternal visit; diabetes, BP and serious illness a chronic one (their own questions follow: weeks pregnant, reminder channel; condition, medicines, better/same/worse). Tiles not suited to the patient (pregnancy for men, child-under-5 for adults) are hidden.
4. **Symptoms** — tap the mic and speak in their language (the kiosk reads it back and asks "Is this what you said?"), tap picture tiles, or type.
5. **Since when / how bad** — big buttons.
6. **Reports or photos** — photograph a lab slip or the affected area. A returning patient's reports from the **last 90 days** at this facility are listed — tick to attach them again instead of re-photographing. For serious / complex conditions the screen asks for every recent report.
7. **A few more questions** — the pre-coded questions of each chosen scenario, merged (a shared question is asked once), in the patient's language (e.g. "Does the pain spread to the arm?"). No AI is used at intake. Answers that are red flags (e.g. *Yes — spreads to arm / jaw*) fire a fixed rule.
8. **Vitals** — staff kiosk only.
9. **Submit → token**. The patient sees a large token (e.g. **T-014**) and a QR with their patient ID. They never see urgency. Shared tablets return to the start screen after a minute.

If the network is down, the intake is saved on the device (**encrypted** with a key that never leaves the device) and uploaded **as one batch** when the connection returns; the token then shows as `OFF-xxxx` and the real wait time is kept. Before each queued ticket is accepted the server checks for duplicates: the same ticket sent twice, the same new patient registered twice (same phone, name and age) and the same patient with the same complaint within 30 minutes. Tokens are then allotted in capture order.

### 4.3 What the system does on submit
1. **Rules engine** assigns one of four levels from fixed rules — **Red / Critical** (immediate), **Orange / Urgent** (within 15–30 min), **Yellow / Semi-urgent** (within 30–60 min), **Green / Non-urgent** (routine, over 60 min). E.g. chest pain spreading to the arm → *Critical* (ATP-CARD-01); chest pain alone → *Urgent*; fever ≥ 3 days → *Semi-urgent*. Keywords are checked in English, Hindi (and romanised Hindi) and Odia; when a patient's own words are in another language a *Patient's own words need reading* flag tells the doctor to read them. No AI model can set or lower urgency.
2. **Triage note** is built: summary, flags, vitals and report values (each shown beside the cropped image or transcript it came from), disagreements between sources ("needs checking"), timeline, missing information, follow-up questions, and trends against earlier visits.
3. **Token** — the facility's next number for the day (T-001, T-002 …, restarting at midnight).
4. **Smart routing** — the visit goes to a **department**: Emergency for critical cases, Paediatrics for children, Obstetrics for pregnancy, otherwise the department the chosen problem points to (chest pain → Cardiology …) — but only if a doctor there is on duty right now; if not, to the **General OPD** (the general section reviews and refers on). Within the department the **doctor** and **nurse** with the lowest severity-weighted load who are on duty and inside their shift get the patient (ties: whoever has waited longest since their last patient). Every assignment is kept in the visit's routing history. If the needed specialist is not on duty at all, the case is also pre-marked "Referral needed".
5. **Audit** — the intake, consent and any source disagreement are written to the audit log.

### 4.4 Front desk (receptionist)
`/desk` → **Today's patients**: waiting now, with doctor, seen today, average and longest wait, doctors on duty. **Today's tokens** updates every 10 seconds: token, name, patient ID, how they checked in, waiting time and status (*Waiting → With doctor → Seen / Referred / Escalated*). Staff call patients by token. The pencil on each row corrects a registration mistake (name, age, sex, phone, language, village); the audit log records which fields changed.
- **Find & register** (`/desk/patients`): search by phone, patient ID or name; edit details; register new patients through the check-in kiosk.
- **Doctors & nurses** (`/desk/staff`): switch each doctor or nurse on/off duty as they arrive or leave (time management). Going off duty hands their waiting patients to colleagues automatically; coming on duty picks up patients still waiting without a doctor or nurse. A warning shows when no doctor is on duty.
- **Department load** (on `/desk` and `/admin`): patients waiting in each department by urgency, and each doctor's and nurse's open patients.
- **Incoming referrals** (`/desk/referrals`): referrals sent here by other facilities, or open any referral by the **ID on the patient's letter** (`REF-XXXXXX`). *Accept & add to queue* gives the patient today's token under the same patient ID.
- The front desk never sees symptoms, urgency or documents, and has no facility setup, kiosk-link, device, audit or staff-account tools — those are the supervisor's (`/admin`), and the API refuses them to receptionists.

### 4.5 Nurse (`/nurse`)
- **Patients to attend** lists the patients **assigned to them** (switch to *Whole facility* for everyone), with *Vitals needed* first, urgency colour and waiting time. A **Routing** card shows the department, doctor and nurse; *Reassign* moves the patient to another department or person with a reason.
- Opening a patient (`/nurse/patient/…`) shows **Record vitals & observations** (BP, pulse, SpO₂, temperature, respiratory rate, glucose and a free-text nursing observation), the nurse checklist (*Do now*, questions to ask, still missing), the visit's reports and photos, and **Alert doctor**.
- Saved observations go on the patient's record with the nurse's name. The fixed rules run again on the new vitals, so a low SpO₂ raises urgency automatically; the doctor sees every observation on the case.
- Nurses have no referral, QR summary, export, override, sign-off or fitness tools — the API enforces this too.

### 4.6 Doctor
1. **Queue** (`/reviewer`) — **My patients** by default (or *Whole facility*), ordered by urgency, then referral patients first, then waiting time. Each row shows the token, department, flags, "needs checking" counts, an auto-escalation timer and a one-line **pre-consultation brief**. Briefs are prepared in batches of 20 for everything in the queue; a bar shows how many are *ready*, *pending* and *stale* (the record changed after the brief was made — it is redone on the next run). Briefs never set urgency and are shown beside the original record.
2. **Case** — patient card (token, consent, proxy), referral yes/no, summary, flags, rules trace, source disagreements, vitals and report values with their image crops, trends, timeline, missing info, follow-ups. A timer shows the 4-minute review target.
3. **Decide**
   - **Confirm note** — marks it reviewed and signed.
   - **Edit** — change the summary or missing-information list (attributed to them).
   - **Override urgency** — choose the new level, a category and a written reason (≥ 15 characters). The original rules output is kept for audit.
   - **Escalate** to a senior MO / specialist; the receiver must **acknowledge** it in *Escalations*.
   - **Referral** — to a **facility on Jeevia** (search by name or district, optionally a department there) or to another facility by name; choose transport (108 / facility vehicle / self), edit, send, print. Every referral gets a **referral ID** (`REF-XXXXXX`) to write on the letter. The receiving facility sees it under *Incoming referrals*, accepts it, and the patient goes straight into their queue under the same patient ID — ahead of others at the same urgency. After accepting, their doctors can read the referring note (read-only) and see both visits in the patient's history.
   - **Start consultation → Record treatment** — diagnosis, treatment given or advised, outcome (*discharged*, *follow-up*, *observation*, *admitted*) and patient stability; the consultation time is measured. Discharged patients leave the queue.
   - **Reassign** — to another department here (internal referral) or a named colleague.
   - **Export** — PDF, print, JSON, CSV or FHIR R4.
   - **Edit details** — correct the patient's registration details.
   - **Record fitness** — for workers on an organisation's roster: fit / fit with restrictions / temporarily unfit / pending, restrictions and a validity date. The employer sees only this outcome.
4. **Safety nets** — unreviewed *Critical* cases auto-escalate after 15 minutes (*Urgent* after 30, *Semi-urgent* after 60).

### 4.7 Referral hand-off with a QR summary
1. On the case, the doctor presses **Share QR** (or keeps **Attach QR summary** ticked when sending a referral).
2. Jeevia creates a link valid for 24 hours to 30 days and shows a **QR code** plus a **6-digit access code** (shown once). **Print slip** gives a one-page slip with both.
3. The receiving clinician scans the QR (`/s/…`), enters the code and sees: patient details, token, urgency and any override, the reviewed summary, flags, vitals and report values, the referral, and the **uploaded documents** (prescriptions, lab slips, photos) to view or print.
4. Eight wrong codes lock the link; the doctor can revoke it any time from the same dialog; every opening is in the audit log.

### 4.8 Who can open a patient's documents and photos
Reports, prescriptions and photos a patient uploads open only for:
- the **doctors and nurses at the facility treating that visit**,
- the **patient** (their own files),
- whoever holds a **QR summary link and its access code** (§4.7).

Receptionists, supervisors, employers and staff at other facilities get *"Only the doctors and nurses treating this patient can open their documents"*. Every opening is written to the audit log.

### 4.9 After the visit
- The patient sees the visit as *Reviewed by a doctor* or *Referred* in `/patient`, plus any check-up reminders (SMS or voice).
- Raw voice recordings are deleted after 24 hours, photos after 3 days and reports after **90 days** (`/admin/retention`), so recent reports can be reused at the next visit; the structured note stays.
- **Patient records stay with their facility.** Staff find patients registered or seen at their own facility. A patient from another facility opens only with their **patient ID and mobile number**, and that facility's visit notes stay private unless the patient was referred here.
- Every view, edit, override, referral and export is in the hash-chained audit log (`/admin/audit` → *Verify chain*).

## 5. System status

The landing page shows live status (checked every 20 seconds) for the website, API server, database, SMS codes and document storage, and the header shows a coloured dot. On the free Render plan the API sleeps after 15 idle minutes; **Wake server** brings it back in 30–60 seconds, and a scheduled GitHub workflow pings it every 10 minutes to keep it awake. Signed-in supervisors also get **Restart server** once a Render API key is configured.

## 6. Signing in (two-factor for staff and employers)

- **Patients:** phone → one-time code by SMS. That is all.
- **Email instead of SMS (optional):** when the server has email codes on, the sign-in and registration screens offer *Mobile (SMS)* or *Email*. Registering by email still records the mobile number. Anyone signed in can add or change a verified email from the envelope icon in the header.
- **Doctors, nurses, receptionists, supervisors and employers:** two factors every time —
  1. phone → one-time code (proves the phone), then
  2. their **account PIN** (4–6 digits, chosen at registration; proves the person).
- **PIN rules:** easy PINs (1234, 0000, 1111, 2580, birthdays-style repeats, straight sequences) are refused. Five wrong PINs lock the account for 15 minutes.
- **Change PIN:** the key icon in the dashboard header (needs the current PIN).
- **Forgot PIN:** supervisors and employers reset it themselves after the OTP (*Forgot PIN?*). Doctors, nurses and receptionists ask their supervisor (**Admin → Staff → Reset PIN**); they then create a new PIN after their next OTP.
- **Rate limits:** 3 codes per phone per 10 minutes, 10 per day, 30 per network address per hour; the message says how long to wait. Sample numbers are exempt (they never send an SMS).
- **Sample walkthrough accounts** (code `123456`, staff PIN `4826`): doctor 9000000001, nurse 9000000002, receptionist 9000000003, supervisor 9000000004, employer 9000000005, patient 9876543210. They belong to the sample facility *PHC Manikpur* (kiosk link `/k/MANIKPUR`) and the sample organisation *Kalinga Steel Works*.
- **New accounts start empty:** a number that already has an account cannot be used to register again (sign in instead), the sample numbers are reserved, and the sample facility cannot be joined — so a newly registered doctor, nurse or employer always gets their own fresh dashboard.

## 7. Language

- The language picker (globe) in every header switches **every screen** — website, sign-in, all dashboards and both kiosks — between English, हिन्दी and ଓଡ଼ିଆ at any time.
- Each person's choice is saved to their account: when they sign in on any device, their dashboard opens in their language. (The sample nurse, receptionist and patient prefer Hindi.)
- On a kiosk the patient picks their own language; it applies to every question and answer, the microphone listens in that language, and questions are read aloud in it. Changing language on a shared kiosk never changes the unlocking staff member's own preference.
- Read-aloud needs a voice for that language on the device (Android: Settings → Text-to-speech → install Odia/Hindi). If it is missing the kiosk says so instead of reading Odia text with an English voice.
- Clinical notes stay in the working language (English) for the reviewing clinician; the patient's original words are kept beside them.

## 8. Kiosk links offline

Open a kiosk link once with internet and it keeps working without it: the page, the facility details and the kiosk session stay on the device. Intakes made offline get an `OFF-xxxx` slip, wait in that link's own queue on the device, and are sent automatically — with that kiosk's session — as soon as the connection returns.

## 9. Where things run

| Part | Where |
|---|---|
| Website, dashboards, kiosk | Vercel — `https://jeevia-triage.vercel.app` |
| API | Render web service `jeevia-api` |
| Database | Neon serverless PostgreSQL, project `jeevia`, Singapore (locally: Homebrew Postgres 15, database `jeevia`) |
| SMS one-time codes | Twilio Verify |
| Uploaded reports and photos | Cloudinary (private, `jeevia/<facility>/<yyyy-mm>/<kind>/`), served only through the API with signed downloads |
