# Clinical review of the triage rules — November 2026

> **Who did this review.** An AI engineering assistant compared Jeevia's urgency rules with the published
> guidelines below, then fixed the gaps it found and added tests for each fix. That is a technical check,
> **not a clinical sign-off**. Before Jeevia is used to triage real patients, a licensed medical officer must
> read this document, test the listed cases, and sign the sheet at the end.

## What was reviewed

| File | What it holds |
|---|---|
| `backend/app/triage/rules/atp.yaml` | Adult rules, AIIMS Triage Protocol style: Red / Orange / Yellow / Green |
| `backend/app/triage/rules/imci.yaml` | Children under 5 (WHO IMCI general danger signs) |
| `backend/app/triage/rules/maternal.yaml` | Pregnancy danger signs |
| `backend/app/triage/scenarios.yaml` | Pre-coded intake questions; each flagged answer becomes a fixed rule |
| `backend/app/triage/rules.py` | The engine. The highest level among the rules that fire wins. No model ever sets or lowers urgency. |

**References used:**
- AIIMS Triage Protocol (ATP), 2016
- WHO IMCI Chart Booklet, 2014
- WHO / MoHFW antenatal danger signs and the hypertension-in-pregnancy thresholds (≥ 140/90; severe range ≥ 160/110)
- NEWS2 (Royal College of Physicians, 2017) thresholds for adult vital signs
- Sepsis-3 / qSOFA warning signs
- Paediatric (PALS) age-banded vital-sign limits
- National Snakebite Management Protocol (India)
- National Rabies Control Programme
- Tele-MANAS (14416) for the mental-health safety advice

## Findings and changes

| # | Finding | Risk | Change (rule ID) |
|---|---|---|---|
| 1 | No rule for **snake bite** — common in rural India; anti-snake venom is time-critical | Under-triage | `ATP-TOX-01` red |
| 2 | No rule for **poison / pesticide / overdose** ingestion | Under-triage | `ATP-TOX-02` red |
| 3 | No rule for **scorpion sting** or **dog / animal bite** (same-day rabies vaccine) | Under-triage | `ATP-TOX-03` orange, `ATP-TOX-04` yellow, and a new intake scenario *Bite, sting or poison* |
| 4 | No rule for **thoughts of suicide / self-harm** | Under-triage | `ATP-PSY-01` orange; new scenario *Feeling low, anxious or stressed* (already harmed → red); Tele-MANAS advice in the patient summary |
| 5 | **Face / lip / throat swelling** (possible anaphylaxis) only caught through the skin scenario | Under-triage | `ATP-ALLERGY-01` red |
| 6 | **Fever with sepsis warning signs** (systolic ≤ 100, breathing ≥ 22/min, pulse ≥ 120, confusion) graded only on temperature | Under-triage | `ATP-SEPSIS-01` orange |
| 7 | **Hypothermia** (< 95 °F) not graded | Under-triage | `ATP-VITAL-06` orange |
| 8 | Breathing rate 25–29 or < 10 /min (adult) not graded | Under-triage | `ATP-RESP-05` orange |
| 9 | Pulse 111–130 (adult) not graded | Under-triage | `ATP-VITAL-05` yellow |
| 10 | Adult pulse and BP limits applied to **infants and children**: a normal infant pulse of 150, or a normal BP of 85 systolic at age 3, became **red** | Over-triage that swamps the red queue | Adult limits now apply from age 12 (pulse) and age 10 (BP). Age-banded child limits added: `ATP-VITAL-03C`, `ATP-VITAL-04C` |
| 11 | **"burn"** matched "burning urine" and "heartburn", grading them as injuries | Over-triage | Now only burn-injury words ("burnt", "burns", "scald" …) |
| 12 | **Infant (< 1 year) with fever** only yellow; IMCI treats fever in young infants as a danger sign | Under-triage | `IMCI-INFANT-01` orange; `IMCI-FEVER-02` (≥ 104 °F under 5) orange; `IMCI-DANGER-02` stiff neck / bulging fontanelle red |
| 13 | Pregnancy: **severe-range BP (≥ 160/110) without symptoms** was only orange | Under-triage | `MAT-06` red |
| 14 | Pregnancy: **fever, abdominal pain, breathlessness or face / hand swelling** not graded | Under-triage | `MAT-07`, `MAT-08`, `MAT-09` orange |
| 15 | **Black or bloody stool** and **electric shock** only caught through scenarios; **sudden "worst ever" headache** only through the headache scenario | Under-triage | `ATP-GI-01`, `ATP-TRAUMA-03`, `ATP-NEURO-02` orange |

Every change has a test in `backend/tests/test_clinical.py`. All 86 tests pass.

## Choices made on purpose (please confirm)

1. **Negative wording is not removed before the rules run.** Many danger signs are written as negatives: "पी नहीं
   पा रहा" (cannot drink), "no urine", "baby not moving", "ପରିସ୍ରା ହେଉନି". Removing "no / नहीं" before matching would
   hide them. The cost is that "no bleeding" written as free text can over-grade a visit. A nurse sees which rule
   fired and why, and the doctor can override with a reason. The **summary** ontology does handle negation, to list
   pertinent negatives for the doctor, but it never affects urgency.
2. **Choosing the "Chest pain" or "Breathing difficulty" tile is enough for Orange**, before any questions are
   answered. This follows ATP, where any chest pain or breathlessness is at least urgent until assessed.
3. **Over-triage is preferred to under-triage** wherever the wording is unclear.
4. **Orange (urgent) is seen within about 15–30 minutes.** Unreviewed visits escalate automatically: red after 15
   minutes, orange after 30, yellow after 60.

## What still needs a clinician

- [ ] Confirm the four urgency levels and their target times fit this facility.
- [ ] Confirm the child limits (`ATP-VITAL-03C/04C`). Age is recorded in whole years, so infants under 2 months
      cannot be told apart; IMCI treats them more strictly.
- [ ] Review the Hindi and Odia keyword lists with local staff. Add the words patients in this district actually use.
- [ ] Decide whether Yellow is right for dog bites (Category III exposures may need same-hour rabies immunoglobulin).
- [ ] Re-test 20 recent real visits (de-identified) with the rules and compare the grades with the clinician's own.

### Sign-off

| Name | Registration no. | Facility | Date | Signature |
|---|---|---|---|---|
| | | | | |
