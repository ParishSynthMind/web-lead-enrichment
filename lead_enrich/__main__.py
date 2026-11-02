"""python -m lead_enrich INPUT.csv --icp icp.example.json --out out/ [--offline]"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from .export import export_all
from .extract import ClaudeExtractor, RuleExtractor
from .fetcher import PoliteFetcher
from .pipeline import enrich, read_input
from .scoring import load_icp

DEFAULT_UA = "web-lead-enrichment/1.0 (+https://github.com/ParishSynthMind/web-lead-enrichment)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Enrich a CSV of companies from their public websites")
    ap.add_argument("input", type=Path, help="CSV with company_name and website columns")
    ap.add_argument("--icp", type=Path, default=Path("icp.example.json"))
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--offline", action="store_true", help="rule-based extraction, no API key needed")
    ap.add_argument("--model", default=os.environ.get("LEAD_MODEL", "claude-sonnet-5-5"))
    ap.add_argument("--max-pages", type=int, default=4, help="pages per company, home page included")
    ap.add_argument("--delay", type=float, default=2.0, help="minimum seconds between requests to one host")
    ap.add_argument("--cache-dir", type=Path, default=Path(".cache"))
    ap.add_argument("--user-agent", default=os.environ.get("LEAD_USER_AGENT", DEFAULT_UA))
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")

    try:
        rows = read_input(args.input)
        icp = load_icp(args.icp)
    except (OSError, ValueError) as exc:
        logging.error("%s", exc)
        return 2
    if not args.offline and not os.environ.get("ANTHROPIC_API_KEY"):
        logging.error("ANTHROPIC_API_KEY is not set (or use --offline)")
        return 2
    extractor = RuleExtractor() if args.offline else ClaudeExtractor(model=args.model)
    fetcher = PoliteFetcher(args.user_agent, min_delay_s=args.delay, cache_dir=args.cache_dir)

    t0 = time.monotonic()
    leads, dupes = enrich(rows, fetcher, extractor, icp, args.max_pages)
    counts = export_all(leads, args.out)
    summary = {
        "input_rows": len(rows), "duplicates_skipped": len(dupes),
        "duplicates": [{"company_name": d["company_name"], "duplicate_of": d["duplicate_of"]} for d in dupes],
        "by_status": {s: sum(l["status"] == s for l in leads) for s in sorted({l["status"] for l in leads})},
        **counts, "fetch": fetcher.stats,
        "tokens": {k: sum(l.get("usage", {}).get(k, 0) for l in leads) for k in ("input_tokens", "output_tokens")},
        "extractor": "rules" if args.offline else args.model,
        "seconds": round(time.monotonic() - t0, 1),
    }
    (args.out / "run_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"\nTop leads ({args.out / 'leads.csv'}):")
    for l in sorted(leads, key=lambda l: -(l.get("score") or -1))[:10]:
        print(f"  {l.get('score', '-'):>3}  {l.get('tier', '-')}  {l['company_name']:<28} {l['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
