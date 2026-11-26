"""Scenario catalog: pre-coded intake question trees (see scenarios.yaml).

* `catalog()` — the list served to kiosks and the patient app (`GET /api/v1/scenarios`).
* `rules()` — every flagged answer becomes a deterministic rule, merged into the rules engine.
* `departments_for(keys)` — routing hint for the chosen scenarios.
* `high_complexity(intake)` — serious conditions that go to doctor review with all recent reports.
"""

from functools import lru_cache
from pathlib import Path

import yaml

FILE = Path(__file__).parent / "scenarios.yaml"
LANGS = ("en", "hi", "or")
URGENCIES = ("red", "orange", "yellow")


@lru_cache
def catalog() -> list[dict]:
    doc = yaml.safe_load(FILE.read_text(encoding="utf-8"))
    out, keys, qids = [], set(), {}
    for sc in doc["scenarios"]:
        if sc["key"] in keys:
            raise ValueError(f"duplicate scenario {sc['key']}")
        keys.add(sc["key"])
        for lang in LANGS:
            if lang not in sc["label"]:
                raise ValueError(f"{sc['key']}: label missing {lang}")
        for q in sc.get("questions", []):
            if q["qid"] in qids and qids[q["qid"]] != sc["key"]:
                raise ValueError(f"question id {q['qid']} used by two scenarios")
            qids[q["qid"]] = sc["key"]
            for o in q["options"]:
                if o.get("flag") and o["flag"] not in URGENCIES:
                    raise ValueError(f"{q['qid']}: bad flag {o['flag']}")
                if o.get("flag") and not o.get("why"):
                    raise ValueError(f"{q['qid']}: flagged option needs 'why'")
        out.append(sc)
    return out


def by_key() -> dict[str, dict]:
    return {s["key"]: s for s in catalog()}


def rules() -> list[dict]:
    """Flagged answers as rule dicts (same shape as the YAML rule files)."""
    out = []
    for sc in catalog():
        for q in sc.get("questions", []):
            for i, o in enumerate(q["options"]):
                if o.get("flag"):
                    out.append({"id": f"SC-{sc['key']}-{q['qid']}-{i}", "description": o["why"], "urgency": o["flag"], "when": {"answer": {"qid": q["qid"], "in": [o["en"]]}}})
    return out


def departments_for(keys: list[str]) -> list[str]:
    table = by_key()
    out: list[str] = []
    for k in keys:
        for d in table.get(k, {}).get("departments", []):
            if d not in out:
                out.append(d)
    return out


def high_complexity(intake: dict) -> bool:
    table = by_key()
    if any(table.get(k, {}).get("high_complexity") for k in intake.get("scenarios") or []):
        return True
    complex_answers = {(q["qid"], o["en"]) for s in catalog() for q in s.get("questions", []) for o in q["options"] if o.get("complex")}
    return any((a.get("qid"), a.get("answer")) in complex_answers for a in intake.get("answers", []))


def labels(keys: list[str]) -> list[str]:
    table = by_key()
    return [table[k]["label"]["en"] for k in keys if k in table]
