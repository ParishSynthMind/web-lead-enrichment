"""Site keys and duplicate handling."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

COMPANY_SUFFIXES = r"\b(ltd|limited|llc|inc|incorporated|plc|gmbh|co|company|corp|corporation|llp|uk)\b\.?"


def normalise_url(url: str) -> str:
    url = url.strip()
    if url and "://" not in url:
        url = "https://" + url
    return url


def site_key(url: str) -> str:
    """'https://www.Acme.com/' and 'http://acme.com/index.html' -> 'acme.com/'.

    The path is kept so several sites hosted under one domain (directory
    listings, the local fixture site) are not merged by mistake."""
    parts = urlsplit(normalise_url(url))
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    path = re.sub(r"/(index|default)\.(html?|php|aspx?)$", "/", parts.path or "/")
    if not path.endswith("/"):
        path += "/"
    return host + path


def company_key(name: str) -> str:
    name = name.lower().replace("&", " and ")
    name = re.sub(COMPANY_SUFFIXES, " ", name)
    return re.sub(r"[^a-z0-9]+", " ", name).strip()


def dedupe_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Keep the first row per website (or per company name when there is no
    website). Returns (kept, duplicates); each duplicate notes what it matched."""
    kept, dupes, seen = [], [], {}
    for row in rows:
        website = row.get("website", "").strip()
        key = ("site", site_key(website)) if website else ("name", company_key(row.get("company_name", "")))
        if key in seen:
            dupes.append({**row, "duplicate_of": seen[key]})
            continue
        seen[key] = row.get("company_name", "")
        kept.append(row)
    return kept, dupes
