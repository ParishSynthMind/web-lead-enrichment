# Web Lead Enrichment

Give it a CSV of company names and websites. It reads a few public pages from each site politely, has Claude pull out contact and business facts as strict JSON, **throws away any fact it cannot find word for word in the fetched pages**, removes duplicates, scores every company against your ideal customer profile, and hands back a ranked CSV plus a body you can post straight into Google Sheets.

![Lead table from a live run](media/leads-table.png)

*A real run (2 November 2026, claude-sonnet-5-5) on the fictional business directory bundled in `fixtures/`. None of these companies exist.*

## Why it is built this way

Most "AI lead enrichment" fails in one of two ways: it scrapes sites it should not, or it lets the model invent an email address that looks right. This tool is designed against both.

- **Every fact carries its evidence.** Each fact comes back as `field, value, source_url, source_snippet, confidence`. The verifier then checks that the snippet really is on that page and that the value really is in the snippet. If not, the fact goes to `rejected_facts.csv` with the reason. Guessed emails like `firstname.lastname@company` never reach the lead sheet.
- **Polite by default.** robots.txt is read and obeyed for every site (including `Crawl-delay`), requests to one host are spaced out (2 seconds by default), the user agent names the tool and a contact URL, pages are cached on disk for 7 days so re-runs do not hit sites again, 429/503 answers are backed off using `Retry-After`, and only HTML is downloaded, capped at 2 MB.
- **Sites that forbid scraping are refused in code.** LinkedIn, Google (Search and Maps), Facebook, Instagram, X/Twitter, TikTok, Glassdoor, Indeed, Yelp, Crunchbase, ZoomInfo and Apollo are blocked before any request is made, including when a redirect lands on them. That is not left to whoever fills in the CSV.
- **Page text is data, not instructions.** Text hidden from visitors (`display:none`, `visibility:hidden`, zero-size fonts, `hidden` elements) is stripped before the model sees anything, and the prompt tells the model to ignore instructions inside pages. The fixture site includes two prompt-injection traps to prove it.
- **Scores you can argue with.** The ideal customer profile is a JSON file of keywords, places, required fields and a company-size band, each worth points. Every lead gets a 0 to 100 score, an A/B/C tier, and the list of reasons that produced it. Only verified facts count.
- **Spreadsheet-safe output.** Any cell starting with `=`, `+`, `-` or `@` is escaped, so text from a web page cannot run as a formula when the CSV is opened in Excel or Sheets.

## How it works

```mermaid
flowchart LR
    A[companies.csv] --> B[Dedupe by site<br/>www / index.html / trailing slash]
    B --> C{Blocked site?}
    C -->|yes| S[skipped]
    C -->|no| D[robots.txt + rate limit + cache]
    D --> E[Home page + up to 3<br/>contact / about / team pages]
    E --> F[Strip scripts and hidden text]
    F --> G[Claude: facts as strict JSON<br/>value + url + snippet + confidence]
    G --> H[Verify every fact<br/>against the fetched text]
    H -->|not found| R[rejected_facts.csv]
    H -->|found| I[Score against ICP]
    I --> J[leads.csv, facts.csv,<br/>sheets_values.json, leads.json]
```

```
lead_enrich/
  fetcher.py     robots.txt, rate limit, cache, retries, blocklist
  html_text.py   visible text, links, mailto/tel
  dedupe.py      site keys, company-name keys, duplicate rows
  extract.py     Claude extractor (structured outputs) + rule-based offline extractor
  verify.py      snippet and value checks, fact dedupe
  scoring.py     ideal-customer-profile scoring with reasons
  export.py      CSVs, Google Sheets values body, formula-injection guard
  pipeline.py    the run, one company at a time; one failure never stops the batch
fixtures/site/   fictional business directory used for tests and demos
icp.example.json example ideal customer profile
```

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

# serve the bundled fictional directory on port 8830
(cd fixtures/site && python -m http.server 8830 --bind 127.0.0.1) &

python -m lead_enrich samples/companies.csv --offline --delay 0.5   # no API key: rule-based extraction
export ANTHROPIC_API_KEY=...                                          # then the real thing
python -m lead_enrich samples/companies.csv --delay 0.5
python -m lead_enrich samples/sandboxes.csv                           # public scraping sandboxes (toscrape.com)
```

Options: `--icp FILE` (default `icp.example.json`), `--out DIR` (default `out/`), `--max-pages N` per company (default 4), `--delay SECONDS` between requests to one host (default 2), `--cache-dir`, `--user-agent` (put your own contact URL in it), `--model`.

Outputs in `out/`:

| File | What it is |
|---|---|
| `leads.csv` | one row per company, ranked by fit score: tier, reasons, email, phone, contact, address, description, status, notes |
| `facts.csv` | every verified fact with its source URL, snippet and confidence |
| `rejected_facts.csv` | every fact thrown away, with the reason |
| `sheets_values.json` | `{"range": "Leads!A1", "majorDimension": "ROWS", "values": [...]}`, the request body for the Google Sheets API `spreadsheets.values.update` call, or paste `leads.csv` into a sheet |
| `leads.json` | everything, including pages fetched and token usage per company |
| `run_summary.json` | counts by status, duplicates, fetch stats (network, cache, robots-blocked, errors), tokens, time |

Statuses: `ok`, `skipped` (blocked site or no website), `blocked_by_robots`, `unreachable` (no answer, HTTP error, or robots.txt answering 5xx), `extract_failed` (the model call failed; the rest of the batch carries on).

## Tests

```bash
pytest     # 30 tests, under a second, no network beyond a local server, Claude mocked
```

- Fetcher: blocklist (including look-alike domains that must NOT be blocked), robots.txt disallow, missing robots.txt allows, robots.txt 5xx blocks, Crawl-delay beats the default delay, cache hit makes no request, 429 with Retry-After, non-HTML skipped.
- Parsing and dedupe: hidden text and scripts removed, mailto/tel collected, URL variants collapse to one site, legal suffixes ignored in names.
- Verification, scoring, export: an invented email, a wrong year, a missing snippet and a snippet that is not on the page are each rejected with the right reason; a fact quoted from the wrong page is kept with the URL corrected; unverified facts score nothing; formula injection is escaped; the Sheets body has the right shape.
- End to end on the fixture site with a fake Claude client that returns true facts, an invented email, a wrong founding year and an injected address: the right ones are rejected, the duplicate row is dropped, robots.txt and LinkedIn are respected, a simulated API outage on one company does not stop the others, and the second run is served entirely from cache.

GitHub Actions runs the same tests on every push.

## Tested live

On 2 November 2026, with `claude-sonnet-5-5`:

**Fixture directory** (`samples/companies.csv`, 8 rows): 1 duplicate dropped (`Oakmere Accountants` and `Oakmere Accountants Ltd` with an `index.html` URL), the `/private/` site refused by robots.txt, the LinkedIn row skipped without a request, 5 companies enriched from 16 requests (3 contact/about pages correctly reported as 404). 48 facts verified, 0 rejected. Claude did not report the fake email and phone number hidden in white text on the Kestrel Logistics contact page, and the `display:none` trap was stripped before the model saw the page. 6,239 input and 4,803 output tokens for the 5 companies, 39 seconds including the polite delays. Results: [samples/output/](samples/output/).

![Terminal output of the live run](media/live-run-terminal.png)

**Public scraping sandboxes** (`toscrape.com`, `books.toscrape.com`, `quotes.toscrape.com`, which exist for scraping practice): all three have no robots.txt (HTTP 404, which means allowed), so the tool made 6 requests in total: one robots.txt and one home page per site, with the default 2-second spacing per host. The first run **found a real bug**: Claude quoted the `Title:` label that the prompt adds in front of each page title, and the verifier, which was checking the raw page text, rejected 2 true facts. The verifier now checks against exactly the text the model was shown, a regression test covers it, and the re-run verified 5 facts with 0 rejected and 0 network requests (all served from cache). Results: `samples/output/sandboxes-*`.

Not tested live: a real business website at scale, a site that returns 429, and a real Google Sheets write (the Sheets body is produced and its shape is tested, but posting it needs a Google account and OAuth, which this repo does not include). In the live runs the model made no mistakes for the verifier to catch, so rejection is proven by the mocked tests, not by a live model error.

## Use it responsibly

- Only collect from sites whose terms allow it. The blocklist covers the obvious platforms but cannot know every site's terms; checking is the operator's job.
- **Never use it on LinkedIn, Google, Facebook or any site whose terms forbid automated collection.** The tool refuses the main ones in code; do not remove that.
- Business contact details are still personal data under UK and EU GDPR when they name a person (for example `amelia@company`). Have a lawful basis (usually legitimate interest, with a record of the assessment), tell people where you got their details when you first contact them, and honour opt-outs. Prefer generic addresses (`hello@`, `enquiries@`) for cold outreach.
- Put a real contact URL or email in the user agent so a site owner can reach you.

## Limits (honest)

- **Plain HTML only.** Pages that build their content with JavaScript come back nearly empty. A Playwright fetcher (see my `playwright-portal-automation` repo) would be the next step for those.
- **Small batches, one at a time.** It is sequential and deliberately slow per host. Hundreds of companies are fine; tens of thousands would want a queue and concurrency across different hosts.
- **Verification proves presence, not truth.** A fact is kept because it is on the company's own page; if the page is out of date, so is the fact. Visible text that tries to mislead the model is handled by the prompt, not by verification (the live run passed that test, but no prompt defence is perfect).
- **No external data sources.** No Google Places, Companies House or paid enrichment APIs are wired in; they would slot in as extra fact sources with the same evidence fields.
- Scores are only as good as the profile. `icp.example.json` is an example, not advice.

## Stack

Python · requests · Beautiful Soup · Anthropic Claude API (structured outputs) · pytest · GitHub Actions

---
Part of a small portfolio of tested automation/AI builds; see [ParishSynthMind](https://github.com/ParishSynthMind) for the others.
