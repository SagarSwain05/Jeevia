"""Lab-report reader: turns report text (from a PDF text layer or on-device OCR) into lab values.

Each analyte has the names labs print for it, a canonical unit and adult reference limits. A line such as
"Haemoglobin   9.4 g/dL   12.0-15.0" becomes {label: Haemoglobin, value: 9.4, unit: g/dL, status: abnormal}.
Values are only ever *read*; nothing here infers a diagnosis. Limits are typical adult ranges used to mark a
value for the doctor's attention — the printed reference range on the slip, when found, takes precedence.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Analyte:
    key: str
    label: str
    names: tuple[str, ...]
    unit: str
    low: float | None = None
    high: float | None = None
    crit_low: float | None = None
    crit_high: float | None = None
    low_f: float | None = None  # female lower limit when it differs
    scale: str | None = None  # "cells" → reports in lakh / thousands are normalised to /µL


ANALYTES: tuple[Analyte, ...] = (
    Analyte("hb", "Haemoglobin", ("haemoglobin", "hemoglobin", "hb", "hgb"), "g/dL", 13.0, 17.0, 7.0, None, low_f=12.0),
    Analyte("hba1c", "HbA1c", ("hba1c", "glycated", "glycosylated", "a1c"), "%", None, 6.4, None, None),
    Analyte("fbs", "Fasting blood sugar", ("fasting blood sugar", "fasting glucose", "fbs", "fpg", "glucose fasting", "blood sugar fasting", "blood sugar (f)"), "mg/dL", 70, 110, 54, 400),
    Analyte("ppbs", "Post-meal blood sugar", ("post prandial", "postprandial", "ppbs", "pp blood sugar", "glucose pp", "2 hr"), "mg/dL", 70, 140, 54, 400),
    Analyte("rbs", "Random blood sugar", ("random blood sugar", "random glucose", "rbs", "blood sugar random", "blood glucose"), "mg/dL", 70, 140, 54, 400),
    Analyte("creat", "Serum creatinine", ("creatinine", "s. creatinine", "sr. creatinine"), "mg/dL", 0.6, 1.2, None, 4.0),
    Analyte("urea", "Blood urea", ("blood urea", "urea", "bun"), "mg/dL", 15, 45, None, 150),
    Analyte("egfr", "eGFR", ("egfr",), "mL/min", 60, None, 15, None),
    Analyte("wbc", "Total WBC", ("total wbc", "wbc", "tlc", "total leucocyte", "total leukocyte", "white blood"), "/µL", 4000, 11000, 2000, 30000, scale="cells"),
    Analyte("plt", "Platelets", ("platelet", "plt"), "/µL", 150000, 450000, 20000, None, scale="cells"),
    Analyte("pcv", "PCV / Haematocrit", ("pcv", "haematocrit", "hematocrit", "hct"), "%", 36, 50, None, None),
    Analyte("esr", "ESR", ("esr",), "mm/hr", None, 20, None, None),
    Analyte("crp", "CRP", ("crp", "c-reactive", "c reactive"), "mg/L", None, 6, None, None),
    Analyte("bili", "Total bilirubin", ("total bilirubin", "bilirubin total", "s. bilirubin", "bilirubin"), "mg/dL", None, 1.2, None, 15),
    Analyte("alt", "SGPT / ALT", ("sgpt", "alt"), "U/L", None, 45, None, 1000),
    Analyte("ast", "SGOT / AST", ("sgot", "ast"), "U/L", None, 40, None, 1000),
    Analyte("na", "Sodium", ("sodium", "na+"), "mmol/L", 135, 145, 120, 160),
    Analyte("k", "Potassium", ("potassium", "k+"), "mmol/L", 3.5, 5.1, 2.5, 6.5),
    Analyte("tsh", "TSH", ("tsh", "thyroid stimulating"), "µIU/mL", 0.4, 4.5, None, None),
    Analyte("chol", "Total cholesterol", ("total cholesterol", "cholesterol total", "s. cholesterol", "cholesterol"), "mg/dL", None, 200, None, None),
    Analyte("ldl", "LDL cholesterol", ("ldl",), "mg/dL", None, 100, None, None),
    Analyte("hdl", "HDL cholesterol", ("hdl",), "mg/dL", 40, None, None, None),
    Analyte("tg", "Triglycerides", ("triglyceride", "tg"), "mg/dL", None, 150, None, 1000),
    Analyte("uric", "Uric acid", ("uric acid",), "mg/dL", 3.5, 7.2, None, None),
    Analyte("malaria", "Malaria test", ("malaria", "mp ", "rdt"), "", None, None),
    Analyte("dengue", "Dengue NS1 / IgM", ("ns1", "dengue"), "", None, None),
)

_NUM = r"(\d{1,3}(?:,\d{2,3})+|\d+(?:\.\d+)?)"
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*[-–to]+\s*(\d+(?:\.\d+)?)")
_QUAL = re.compile(r"\b(positive|negative|reactive|non[- ]reactive|detected|not detected)\b", re.I)


def _name_rx(name: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(name) + (r"(?![a-z])" if len(name) <= 4 else ""), re.I)


_INDEX = sorted(((a, n, _name_rx(n)) for a in ANALYTES for n in a.names), key=lambda x: -len(x[1]))


def _to_float(s: str) -> float:
    return float(s.replace(",", ""))


def _normalise(a: Analyte, v: float, line: str) -> float:
    if a.scale != "cells":
        return v
    low = line.lower()
    if "lakh" in low or "lac" in low:
        return v * 100_000
    if v < 1000 and re.search(r"10\^?3|10³|thou|k/|x\s*10", low):
        return v * 1000
    if v < 1000:  # "96" platelets or "11.8" WBC are printed in thousands
        return v * 1000
    return v


def _status(a: Analyte, v: float, sex: str | None, printed: tuple[float, float] | None) -> str:
    low = a.low_f if sex == "F" and a.low_f is not None else a.low
    high = a.high
    if printed and a.scale is None:
        low, high = printed
    if (a.crit_low is not None and v < a.crit_low) or (a.crit_high is not None and v > a.crit_high):
        return "critical"
    if (low is not None and v < low) or (high is not None and v > high):
        span = (high or low or 1) * 0.1
        if (low is not None and v < low - span) or (high is not None and v > high + span):
            return "abnormal"
        return "borderline"
    return "normal"


def parse(text: str, sex: str | None = None) -> list[dict]:
    """Every recognised lab value in the text, first occurrence of each analyte wins."""
    out: dict[str, dict] = {}
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if len(line) < 3:
            continue
        for a, name, rx in _INDEX:
            if a.key in out:
                continue
            m = rx.search(line)
            if not m:
                continue
            rest = line[m.end():]
            if a.unit == "":  # qualitative test
                q = _QUAL.search(rest)
                if q:
                    word = q.group(1).lower()
                    pos = word in ("positive", "reactive", "detected")
                    out[a.key] = {"key": a.key, "label": a.label, "value": q.group(1).capitalize(), "unit": None, "status": "abnormal" if pos else "normal", "reference": None, "line": line[:160]}
                break
            n = re.search(_NUM, rest)
            if not n:
                break
            v = _normalise(a, _to_float(n.group(1)), rest)
            r = _RANGE.search(rest[n.end():])
            printed = (float(r.group(1)), float(r.group(2))) if r else None
            out[a.key] = {
                "key": a.key,
                "label": a.label,
                "value": f"{v:,.0f}" if a.scale == "cells" else n.group(1),
                "unit": a.unit,
                "status": _status(a, v, sex, printed),
                "reference": r.group(0) if r else None,
                "line": line[:160],
            }
            break
    return list(out.values())
