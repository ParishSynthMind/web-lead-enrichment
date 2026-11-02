import csv
import json

from lead_enrich.export import export_all, safe_cell
from lead_enrich.extract import Fact, facts_schema, parse_facts
from lead_enrich.scoring import score_lead, tier
from lead_enrich.verify import dedupe_facts, verify

PAGES = {
    "https://a.example/": "Acme Dental is a family dental practice in Bristol.\nFounded in 2009.",
    "https://a.example/contact": "Call us on 0117 946 0123 or email hello@acme.example",
}


def fact(field, value, snippet, url="https://a.example/", conf="high"):
    return Fact(field, value, url, snippet, conf)


def test_verified_and_rejected_facts():
    facts = verify([
        fact("description", "Acme Dental is a family dental practice in Bristol.",
             "Acme Dental is a family dental practice in Bristol."),
        fact("email", "hello@acme.example", "email hello@acme.example", url="https://a.example/contact"),
        fact("phone", "+44 117 946 0123", "Call us on 0117 946 0123", url="https://a.example/contact"),
        fact("email", "ceo@acme.example", "email ceo@acme.example"),          # invented
        fact("founded_year", "2011", "Founded in 2009."),                       # value not in snippet
        fact("location", "Bristol", ""),                                         # no snippet
        fact("employee_count", "12", "We have 12 staff"),                       # snippet not on page
    ], PAGES)
    ok = {f.field for f in facts if f.verified}
    assert ok == {"description", "email", "phone"}
    reasons = {f.value: f.reject_reason for f in facts if not f.verified}
    assert reasons == {
        "ceo@acme.example": "snippet not found in any fetched page",
        "2011": "value not found in its snippet",
        "Bristol": "no source snippet",
        "12": "snippet not found in any fetched page",
    }


def test_wrong_source_url_is_corrected_not_dropped():
    [f] = verify([fact("email", "hello@acme.example", "hello@acme.example", url="https://a.example/")], PAGES)
    assert f.verified and f.source_url == "https://a.example/contact"


def test_whitespace_and_quote_differences_are_tolerated():
    pages = {"u": "We’re open\n  Monday–Friday"}
    [f] = verify([Fact("description", "We're open Monday-Friday", "u", "We're open Monday-Friday", "high")], pages)
    assert f.verified


def test_dedupe_keeps_most_confident():
    out = dedupe_facts([
        fact("phone", "0117 946 0123", "x", conf="low"),
        fact("phone", "0117-946-0123", "y", conf="high"),
    ])
    assert len(out) == 1 and out[0].confidence == "high"


def test_schema_and_parser_are_strict():
    schema = facts_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["facts"]["items"]["additionalProperties"] is False
    parsed = parse_facts({"facts": [
        {"field": "email", "value": " a@b.example ", "source_url": "u", "source_snippet": "a@b.example", "confidence": "high"},
        {"field": "made_up", "value": "x", "source_url": "u", "source_snippet": "x", "confidence": "high"},
        {"field": "phone", "value": "", "source_url": "u", "source_snippet": "", "confidence": "high"},
    ]})
    assert [(f.field, f.value) for f in parsed] == [("email", "a@b.example")]


ICP = {
    "keywords": {"dental": 25, "franchise": -20},
    "locations": {"bristol": 15, "bath": 15},
    "has_field": {"email": 15, "phone": 5},
    "employees": {"min": 5, "max": 60, "points": 15, "outside_points": -10},
    "tiers": {"A": 60, "B": 35},
}


def test_score_uses_only_verified_facts_and_explains_itself():
    facts = [
        Fact("description", "family dental practice", "u", "s", "high", verified=True),
        Fact("address", "12 Harbour Lane, Bristol BS3 4QT", "u", "s", "high", verified=True),
        Fact("email", "hi@x.example", "u", "s", "high", verified=True),
        Fact("employee_count", "a team of 14", "u", "s", "high", verified=True),
        Fact("phone", "0800", "u", "s", "high", verified=False),  # rejected: no points
    ]
    score, reasons = score_lead(facts, ICP)
    assert score == 25 + 15 + 15 + 15
    assert tier(score, ICP) == "A"
    assert any("dental" in r for r in reasons) and not any("phone" in r for r in reasons)


def test_score_is_clamped_and_tiered():
    facts = [Fact("description", "a franchise", "u", "s", "high", verified=True)]
    score, _ = score_lead(facts, ICP)
    assert score == 0 and tier(score, ICP) == "C"


def test_safe_cell_blocks_formula_injection():
    assert safe_cell("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    assert safe_cell("+44 117") == "'+44 117" and safe_cell("@x") == "'@x"
    assert safe_cell("plain") == "plain" and safe_cell(None) == ""


def test_export_writes_csv_and_sheets_body(tmp_path):
    leads = [{
        "company_name": "Acme", "website": "https://a.example/", "site_key": "a.example/",
        "pages": ["https://a.example/"], "status": "ok", "notes": [], "score": 70, "tier": "A",
        "score_reasons": ["x (+70)"],
        "facts": [
            {**fact("email", "hello@acme.example", "s").to_dict(), "verified": True},
            {**fact("phone", "=1+1", "s").to_dict(), "verified": True},
            {**fact("email", "fake@acme.example", "s").to_dict(), "verified": False, "reject_reason": "nope"},
        ],
    }]
    counts = export_all(leads, tmp_path)
    assert counts == {"leads": 1, "facts_verified": 2, "facts_rejected": 1}
    row = next(csv.DictReader(open(tmp_path / "leads.csv")))
    assert row["email"] == "hello@acme.example" and row["phone"] == "'=1+1" and row["fit_tier"] == "A"
    body = json.loads((tmp_path / "sheets_values.json").read_text())
    assert body["range"] == "Leads!A1" and body["majorDimension"] == "ROWS"
    assert body["values"][0][0] == "company_name_input" and len(body["values"]) == 2
    rej = list(csv.DictReader(open(tmp_path / "rejected_facts.csv")))
    assert rej[0]["value"] == "fake@acme.example" and rej[0]["reject_reason"] == "nope"


def test_verifier_sees_the_same_text_as_the_model():
    """Regression: the model quoted the 'Title:' label the prompt adds, and the
    verifier, reading raw page text, rejected a true fact (live run, 2 Nov 2026)."""
    from lead_enrich.extract import render_page
    from lead_enrich.html_text import parse_html

    page = parse_html("https://q.example/", "<html><head><title>Quotes to Scrape</title></head><body><p>x</p></body></html>")
    [f] = verify([Fact("company_name", "Quotes to Scrape", page.url, "Title: Quotes to Scrape", "medium")],
                 {page.url: render_page(page)})
    assert f.verified
