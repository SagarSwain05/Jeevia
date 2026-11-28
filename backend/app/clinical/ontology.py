"""Clinical ontology: maps what patients say (English, Hindi, Odia) to controlled concepts.

`extract(text)` finds every concept mentioned, and separates pertinent negatives ("no fever", "बुखार नहीं")
from positives. Used only to organise information for the doctor and the patient: urgency is never derived
from here (that is app/triage/rules, which deliberately treats "no urine" or "पी नहीं पा रहा" as positive
danger signs — negation-stripping there would hide them).
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

FILE = Path(__file__).parent / "ontology.yaml"
LANGS = ("en", "hi", "or")


@dataclass(frozen=True)
class Concept:
    id: str
    label: dict
    system: str
    dept: str
    icd10: str | None
    terms: tuple[str, ...]


@lru_cache
def _doc() -> dict:
    return yaml.safe_load(FILE.read_text(encoding="utf-8"))


@lru_cache
def concepts() -> tuple[Concept, ...]:
    return tuple(Concept(c["id"], c["label"], c["system"], c["dept"], c.get("icd10"), tuple(str(t).lower() for t in c["terms"])) for c in _doc()["concepts"])


def by_id() -> dict[str, Concept]:
    return {c.id: c for c in concepts()}


def systems() -> dict[str, dict]:
    return _doc()["systems"]


def safety_net() -> dict[str, dict]:
    return _doc()["safety_net"]


def _rx(term: str) -> re.Pattern:
    # ASCII terms must start at a word boundary ("itch" must not match "kitchen"); Indic scripts match as substrings.
    if term.isascii():
        return re.compile(r"(?<![a-z])" + re.escape(term))
    return re.compile(re.escape(term))


@lru_cache
def _index() -> tuple[tuple[Concept, str, re.Pattern], ...]:
    items = [(c, t, _rx(t)) for c in concepts() for t in c.terms]
    return tuple(sorted(items, key=lambda x: -len(x[1])))


_NEG_BEFORE = re.compile(r"(?:\b(?:no|not|without|denies|denied|never)\b(?:\s+\w+){0,2}\s*)$")
_NEG_AFTER = re.compile(r"^\s*(?:\S+\s+){0,2}?(?:नहीं|नही|ନାହିଁ|ନାହି)(?:\s|$|[।.,])")
# Phrases where the negative word *is* the complaint ("cannot pass urine", "पी नहीं पा रहा") are never negated.
_NEG_IS_COMPLAINT = re.compile(r"(?:नहीं\s*(?:पा|हो\s*रहा|हो\s*रही|रुक)|ପାରୁନି|ହେଉନି|cannot|can't|unable)")


_BOUNDARY = re.compile(r"[,.;:!?।\n]|\s(?:and|but|और|लेकिन|पर|ଓ|କିନ୍ତୁ)\s")


def _clause_before(s: str) -> str:
    parts = _BOUNDARY.split(s)
    return parts[-1] if parts else s


def _clause_after(s: str) -> str:
    return _BOUNDARY.split(s)[0]


def extract(text: str) -> dict:
    """{"present": [concept ids], "absent": [concept ids]} in order of first mention."""
    t = " " + (text or "").lower() + " "
    taken: list[tuple[int, int]] = []
    present: dict[str, int] = {}
    absent: dict[str, int] = {}
    for c, term, rx in _index():
        for m in rx.finditer(t):
            s, e = m.span()
            if any(s < b and e > a for a, b in taken):
                continue
            taken.append((s, e))
            before, after = _clause_before(t[max(0, s - 40) : s]), _clause_after(t[e : e + 40])
            negated = bool(_NEG_BEFORE.search(before)) or (bool(_NEG_AFTER.search(after)) and not _NEG_IS_COMPLAINT.search(after[:20]))
            (absent if negated else present).setdefault(c.id, s)
    for cid in list(absent):
        if cid in present:  # mentioned both ways: keep it as present
            del absent[cid]
    order = lambda d: [k for k, _ in sorted(d.items(), key=lambda x: x[1])]
    return {"present": order(present), "absent": order(absent)}


def label(cid: str, lang: str = "en") -> str:
    c = by_id().get(cid)
    if not c:
        return cid
    return c.label.get(lang) or c.label["en"]


def describe(ids: list[str]) -> list[dict]:
    table = by_id()
    return [{"id": i, "label": table[i].label["en"], "system": table[i].system, "icd10": table[i].icd10, "dept": table[i].dept} for i in ids if i in table]


def systems_of(ids: list[str]) -> list[str]:
    out: list[str] = []
    for i in ids:
        c = by_id().get(i)
        if c and c.system not in out:
            out.append(c.system)
    return out


def departments_of(ids: list[str]) -> list[str]:
    out: list[str] = []
    for i in ids:
        c = by_id().get(i)
        if c and c.dept not in out:
            out.append(c.dept)
    return out
