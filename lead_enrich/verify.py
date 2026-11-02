"""Trust nothing the model says until it is found in the fetched text.

A fact is kept only if (1) its source snippet appears in the page it claims
to come from (or, failing that, any fetched page of that company), and
(2) its value appears in that snippet (a long value may instead appear
elsewhere on the same page). Everything else is rejected with a reason, so a
reviewer can see what was thrown away and why."""
from __future__ import annotations

import re
import unicodedata

from .extract import Fact

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                         "–": "-", "—": "-", " ": " "})


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).lower()
    return re.sub(r"\s+", " ", text).strip()


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def value_in(fact: Fact, haystack: str) -> bool:
    """Does the fact's value appear in this (already normalised) text?"""
    value = norm(fact.value)
    if fact.field == "phone":
        d = digits(fact.value)
        if len(d) < 7:
            return False
        hay_digits = digits(haystack)
        # +44 117 ... on the page may be written 0117 ... in the value, or the reverse
        return d in hay_digits or d.lstrip("0") in hay_digits or (d.startswith("44") and d[2:] in hay_digits)
    if value in haystack:
        return True
    # Multi-word values: accept if every meaningful word is present in order-free form,
    # which tolerates punctuation differences but not invented words.
    words = [w for w in re.findall(r"[a-z0-9@.'-]+", value) if len(w) > 2]
    return len(words) >= 3 and all(w in haystack for w in words)


def verify(facts: list[Fact], page_texts: dict[str, str]) -> list[Fact]:
    normalised = {url: norm(t) for url, t in page_texts.items()}
    for f in facts:
        f.verified, f.reject_reason = False, ""
        snippet = norm(f.source_snippet)
        if not snippet:
            f.reject_reason = "no source snippet"
            continue
        candidates = [normalised[f.source_url]] if f.source_url in normalised else []
        candidates += [t for u, t in normalised.items() if u != f.source_url]
        home = next((t for t in candidates if snippet in t), None)
        if home is None:
            f.reject_reason = "snippet not found in any fetched page"
            continue
        if f.source_url not in normalised or snippet not in normalised[f.source_url]:
            # Found, but on a different page than claimed: fix the URL rather than lose the fact.
            f.source_url = next(u for u, t in normalised.items() if snippet in t)
        in_snippet = value_in(f, snippet)
        # A long value (a description sentence) may run past the quoted snippet;
        # it still has to appear on that same page. Short values must sit inside
        # the snippet, because "14" or "2009" alone could match anything.
        if not in_snippet and not (len(f.value) >= 25 and value_in(f, normalised[f.source_url])):
            f.reject_reason = "value not found in its snippet"
            continue
        f.verified = True
    return facts


def dedupe_facts(facts: list[Fact]) -> list[Fact]:
    """One fact per (field, value); keep the most confident copy."""
    rank = {"high": 0, "medium": 1, "low": 2}
    best: dict[tuple[str, str], Fact] = {}
    for f in facts:
        key = (f.field, digits(f.value) if f.field == "phone" else norm(f.value))
        if key not in best or rank[f.confidence] < rank[best[key].confidence]:
            best[key] = f
    return list(best.values())
