"""Outputs: a lead sheet, a per-fact evidence sheet, a rejects sheet, and a
Google Sheets API body that can be posted to spreadsheets.values.update."""
from __future__ import annotations

import csv
import json
from pathlib import Path

LEAD_COLUMNS = [
    "company_name_input", "website", "site_key", "fit_score", "fit_tier", "fit_reasons",
    "company_name", "email", "phone", "contact_person", "address", "location",
    "industry", "services", "description", "founded_year", "employee_count",
    "facts_verified", "facts_rejected", "pages_fetched", "status", "notes",
]
FACT_COLUMNS = ["company_name_input", "field", "value", "confidence", "source_url", "source_snippet"]
REJECT_COLUMNS = FACT_COLUMNS + ["reject_reason"]


def safe_cell(value) -> str:
    """Stop spreadsheet formula injection: text from the web that starts with
    = + - @ would otherwise run as a formula in Excel or Google Sheets."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def lead_row(lead: dict) -> dict:
    by_field: dict[str, list[str]] = {}
    for f in lead["facts"]:
        if f["verified"]:
            by_field.setdefault(f["field"], []).append(f["value"])
    row = {
        "company_name_input": lead["company_name"],
        "website": lead["website"],
        "site_key": lead["site_key"],
        "fit_score": lead.get("score", ""),
        "fit_tier": lead.get("tier", ""),
        "fit_reasons": "; ".join(lead.get("score_reasons", [])),
        "facts_verified": sum(f["verified"] for f in lead["facts"]),
        "facts_rejected": sum(not f["verified"] for f in lead["facts"]),
        "pages_fetched": len(lead.get("pages", [])),
        "status": lead["status"],
        "notes": "; ".join(lead.get("notes", [])),
    }
    for col in LEAD_COLUMNS:
        if col not in row:
            row[col] = " | ".join(dict.fromkeys(by_field.get(col, [])))
    return row


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: safe_cell(r.get(k, "")) for k in columns})


def export_all(leads: list[dict], out_dir: Path, sheet_name: str = "Leads") -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    ranked = sorted(leads, key=lambda l: (-(l.get("score") or -1), l["company_name"].lower()))
    rows = [lead_row(l) for l in ranked]
    _write(out_dir / "leads.csv", LEAD_COLUMNS, rows)

    facts, rejects = [], []
    for l in ranked:
        for f in l["facts"]:
            rec = {"company_name_input": l["company_name"], **f}
            (facts if f["verified"] else rejects).append(rec)
    _write(out_dir / "facts.csv", FACT_COLUMNS, facts)
    _write(out_dir / "rejected_facts.csv", REJECT_COLUMNS, rejects)

    values = [LEAD_COLUMNS] + [[safe_cell(r[c]) for c in LEAD_COLUMNS] for r in rows]
    sheets_body = {"range": f"{sheet_name}!A1", "majorDimension": "ROWS", "values": values}
    (out_dir / "sheets_values.json").write_text(json.dumps(sheets_body, indent=2, ensure_ascii=False))
    (out_dir / "leads.json").write_text(json.dumps(ranked, indent=2, ensure_ascii=False))
    return {"leads": len(rows), "facts_verified": len(facts), "facts_rejected": len(rejects)}
