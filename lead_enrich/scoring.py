"""Score each lead against a configurable ideal customer profile (ICP).

Only verified facts count. Every point awarded comes with a reason, so a
salesperson can see why a lead scored what it did."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .extract import Fact

TEXT_FIELDS = ("company_name", "description", "industry", "services")


def load_icp(path: Path) -> dict:
    icp = json.loads(Path(path).read_text())
    for key in ("keywords", "locations"):
        if key in icp and not isinstance(icp[key], dict):
            raise ValueError(f"ICP '{key}' must map phrase -> points")
    return icp


def _first_int(text: str) -> int | None:
    m = re.search(r"\d[\d,]*", text)
    return int(m.group().replace(",", "")) if m else None


def score_lead(facts: list[Fact], icp: dict) -> tuple[int, list[str]]:
    ok = [f for f in facts if f.verified]
    by_field: dict[str, list[str]] = {}
    for f in ok:
        by_field.setdefault(f.field, []).append(f.value)
    business_text = " ".join(v for k in TEXT_FIELDS for v in by_field.get(k, [])).lower()
    place_text = " ".join(by_field.get("location", []) + by_field.get("address", [])).lower()

    score, reasons = 0, []

    def add(points: int, why: str):
        nonlocal score
        score += points
        reasons.append(f"{why} ({points:+d})")

    for phrase, pts in icp.get("keywords", {}).items():
        if re.search(r"\b" + re.escape(phrase.lower()), business_text):
            add(int(pts), f"business mentions '{phrase}'")
    best_place = max(((p, pts) for p, pts in icp.get("locations", {}).items()
                      if re.search(r"\b" + re.escape(p.lower()) + r"\b", place_text)),
                     key=lambda x: x[1], default=None)
    if best_place:
        add(int(best_place[1]), f"located in '{best_place[0]}'")
    for fld, pts in icp.get("has_field", {}).items():
        if by_field.get(fld):
            add(int(pts), f"has a verified {fld}")
    size = icp.get("employees")
    if size and by_field.get("employee_count"):
        n = _first_int(by_field["employee_count"][0])
        if n is not None:
            if size.get("min", 0) <= n <= size.get("max", 10**9):
                add(int(size.get("points", 0)), f"{n} staff is inside {size.get('min', 0)}-{size.get('max', 'any')}")
            else:
                add(int(size.get("outside_points", 0)), f"{n} staff is outside the target size")
    return max(0, min(100, score)), reasons


def tier(score: int, icp: dict) -> str:
    tiers = icp.get("tiers", {"A": 60, "B": 35})
    for name, cutoff in sorted(tiers.items(), key=lambda kv: -kv[1]):
        if score >= cutoff:
            return name
    return "C"
