"""Deterministic triage rules engine.

Loads YAML rule sets (ATP adult, maternal, IMCI paediatric) and evaluates intake data against
them. The final urgency is the maximum urgency across every rule that fires. No model is
involved; the same input always yields the same output, and every fired rule is returned so
the reviewer can see exactly why.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

RULES_DIR = Path(__file__).parent / "rules"
RANK = {"green": 0, "yellow": 1, "orange": 2, "red": 3}


@dataclass(frozen=True)
class Rule:
    id: str
    protocol: str
    description: str
    urgency: str
    when: dict


@dataclass
class Ctx:
    text: str
    age: int
    category: str
    vitals: dict
    severity: int | None
    duration: str | None
    scenarios: tuple = ()
    answers: dict | None = None


@lru_cache
def load_rules() -> tuple[Rule, ...]:
    out: list[Rule] = []
    for f in sorted(RULES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
        for r in doc["rules"]:
            if r["urgency"] not in RANK:
                raise ValueError(f"{r['id']}: bad urgency {r['urgency']}")
            out.append(Rule(r["id"], doc["protocol"], r["description"], r["urgency"], r["when"]))
    from .scenarios import rules as scenario_rules

    for r in scenario_rules():  # flagged answers in the pre-coded scenario questions
        out.append(Rule(r["id"], "SCENARIO", r["description"], r["urgency"], r["when"]))
    ids = [r.id for r in out]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate rule ids")
    return tuple(out)


def _vital(c: Ctx, field: str) -> float | None:
    v = c.vitals.get(field)
    return float(v) if v is not None else None


_DAYS = re.compile(r"(\d+)\s*(?:-\s*\d+\s*)?(?:day|din|दिन|ଦିନ)", re.I)
_WEEKS = re.compile(r"week|month|year|हफ्त|हफ़्त|सप्ताह|महीन|साल|ସପ୍ତାହ|ମାସ|ବର୍ଷ|hafta|mahin", re.I)


def _long_duration(d: str | None) -> bool:
    """Three days or more: "3-7 days", "10 days", "2 weeks", "एक हफ्ता", "ଗୋଟିଏ ମାସ"."""
    if not d:
        return False
    if _WEEKS.search(d):
        return True
    return any(int(n) >= 3 for n in re.findall(r"\d+", " ".join(m.group(0) for m in _DAYS.finditer(d))))


def _cond(c: Ctx, cond: dict[str, Any]) -> bool:
    ok = True
    for key, arg in cond.items():
        if key == "all":
            ok = all(_cond(c, x) for x in arg)
        elif key == "any":
            ok = any(_cond(c, x) for x in arg)
        elif key == "text_any":
            ok = any(w.lower() in c.text for w in arg)
        elif key == "age_gte":
            ok = c.age >= arg
        elif key == "age_lt":
            ok = c.age < arg
        elif key == "category":
            ok = c.category == arg
        elif key == "scenario":
            ok = arg in c.scenarios
        elif key == "answer":
            # Exact answer to a pre-coded scenario question: {qid: "...", in: ["option", ...]}
            ok = (c.answers or {}).get(arg["qid"]) in arg["in"]
        elif key == "severity_gte":
            ok = (c.severity or 0) >= arg
        elif key == "duration_long":
            ok = _long_duration(c.duration) == bool(arg)
        elif key in ("vital_lt", "vital_gte", "vital_between"):
            v = _vital(c, arg["field"])
            if v is None:
                ok = False
            elif key == "vital_lt":
                ok = v < arg["value"]
            elif key == "vital_gte":
                ok = v >= arg["value"]
            else:
                ok = arg["min"] <= v <= arg["max"]
        else:
            raise ValueError(f"Unknown rule condition: {key}")
        if not ok:
            return False
    return ok


def intake_text(intake: dict) -> str:
    parts = [intake.get("chief_complaint", "")]
    parts += [s.get("text", "") for s in intake.get("symptoms", [])]
    parts += intake.get("selected_symptoms", [])
    from .scenarios import labels

    parts += labels(intake.get("scenarios") or [])
    parts += [a.get("answer", "") for a in intake.get("answers", [])]
    return " ".join(parts).lower()


def evaluate(intake: dict, age: int) -> tuple[str, list[dict]]:
    ctx = Ctx(
        text=intake_text(intake),
        age=age,
        category=intake.get("category", "normal"),
        vitals={k: v for k, v in (intake.get("vitals") or {}).items() if v is not None},
        severity=intake.get("severity"),
        duration=intake.get("duration"),
        scenarios=tuple(intake.get("scenarios") or ()),
        answers={a.get("qid"): a.get("answer") for a in intake.get("answers", []) if a.get("qid")},
    )
    hits = [
        {"rule_id": r.id, "protocol": r.protocol, "description": r.description, "urgency": r.urgency}
        for r in load_rules()
        if _cond(ctx, r.when)
    ]
    if not hits:
        hits.append(
            {
                "rule_id": "ATP-ROUT-00",
                "protocol": "IMCI" if age < 5 else "ATP",
                "description": "No critical, urgent or semi-urgent criteria met — routine queue",
                "urgency": "green",
            }
        )
    urgency = max((h["urgency"] for h in hits), key=RANK.__getitem__)
    return urgency, hits
