"""The run: read the CSV, dedupe, fetch a few pages per site, extract facts,
verify them against the fetched text, score, export."""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from urllib.parse import urlsplit

from .dedupe import dedupe_rows, normalise_url, site_key
from .extract import Extractor, render_page
from .fetcher import BlockedSite, PoliteFetcher
from .html_text import PageText, parse_html
from .scoring import score_lead, tier
from .verify import dedupe_facts, verify

log = logging.getLogger(__name__)

PAGE_HINTS = ("contact", "about", "team", "who-we-are", "our-story", "company", "services", "people")


def read_input(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        cols = {c.strip().lower() for c in reader.fieldnames or []}
        if not {"company_name", "website"} <= cols:
            raise ValueError(f"{path} needs columns company_name and website")
        return [{k.strip().lower(): (v or "").strip() for k, v in r.items() if k} for r in reader]


def pick_pages(home: PageText, base_url: str, max_pages: int) -> list[str]:
    """Same-site links whose URL suggests contact/about/team pages, best first."""
    base = urlsplit(base_url)
    base_path = base.path if base.path.endswith("/") else base.path.rsplit("/", 1)[0] + "/"
    scored = []
    for link in home.links:
        parts = urlsplit(link)
        if parts.netloc != base.netloc or not parts.path.startswith(base_path):
            continue
        if site_key(link) == site_key(base_url):
            continue
        path = parts.path.lower()
        rank = next((i for i, h in enumerate(PAGE_HINTS) if h in path), None)
        if rank is not None:
            scored.append((rank, link))
    seen, out = set(), []
    for _, link in sorted(scored):
        if link not in seen:
            seen.add(link)
            out.append(link)
    return out[: max(0, max_pages - 1)]


def enrich_one(row: dict, fetcher: PoliteFetcher, extractor: Extractor, icp: dict, max_pages: int) -> dict:
    website = normalise_url(row["website"])
    lead = {"company_name": row["company_name"], "website": website, "site_key": site_key(website),
            "pages": [], "facts": [], "notes": [], "status": "ok"}
    try:
        home_res = fetcher.get(website)
    except BlockedSite as exc:
        lead.update(status="skipped", notes=[str(exc)])
        return lead
    if not home_res.ok:
        status = "blocked_by_robots" if home_res.error.startswith("disallowed") else "unreachable"
        lead.update(status=status, notes=[f"{website}: {home_res.error or home_res.status}"])
        return lead
    home = parse_html(home_res.final_url or website, home_res.html)
    pages = [home]
    for url in pick_pages(home, home_res.final_url or website, max_pages):
        res = fetcher.get(url)
        if res.ok:
            pages.append(parse_html(url, res.html))
        else:
            lead["notes"].append(f"{url}: {res.error or res.status}")
    lead["pages"] = [p.url for p in pages]

    try:
        extraction = extractor.extract(row["company_name"], pages)
    except Exception as exc:  # one failed call must not stop the batch
        log.error("extraction failed for %s: %s", row["company_name"], exc)
        lead.update(status="extract_failed")
        lead["notes"].append(f"extraction failed: {type(exc).__name__}: {exc}"[:300])
        return lead
    page_texts = {p.url: render_page(p) for p in pages}
    facts = dedupe_facts(verify(extraction.facts, page_texts))
    lead["facts"] = [f.to_dict() for f in facts]
    lead["usage"] = {"model": extraction.model, "input_tokens": extraction.input_tokens,
                     "output_tokens": extraction.output_tokens}
    lead["score"], lead["score_reasons"] = score_lead(facts, icp)
    lead["tier"] = tier(lead["score"], icp)
    return lead


def enrich(rows: list[dict], fetcher: PoliteFetcher, extractor: Extractor, icp: dict,
           max_pages: int = 4) -> tuple[list[dict], list[dict]]:
    kept, dupes = dedupe_rows([r for r in rows if r.get("company_name") or r.get("website")])
    for d in dupes:
        log.info("duplicate input row skipped: %s (same site as %s)", d["company_name"], d["duplicate_of"])
    leads = []
    for i, row in enumerate(kept, 1):
        log.info("[%d/%d] %s", i, len(kept), row["company_name"])
        if not row.get("website"):
            leads.append({"company_name": row["company_name"], "website": "", "site_key": "",
                          "pages": [], "facts": [], "notes": ["no website given"], "status": "skipped"})
            continue
        leads.append(enrich_one(row, fetcher, extractor, icp, max_pages))
    return leads, dupes
