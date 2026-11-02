"""Polite page fetching: robots.txt, a per-host rate limit, a clear user agent,
an on-disk cache, and a hard block on sites whose terms forbid scraping."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

log = logging.getLogger(__name__)

# Sites whose terms of service forbid automated collection. The tool refuses
# them outright rather than leaving it to whoever fills in the input CSV.
BLOCKED_DOMAINS = (
    "linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com",
    "tiktok.com", "glassdoor.com", "indeed.com", "yelp.com", "crunchbase.com",
    "zoominfo.com", "apollo.io",
)
BLOCKED_LABELS = ("google",)  # google.com, google.co.uk, maps.google.* ...


class BlockedSite(Exception):
    pass


@dataclass
class FetchResult:
    url: str
    status: int
    html: str = ""
    final_url: str = ""
    from_cache: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and not self.error


def is_blocked(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        return True
    return any(label in BLOCKED_LABELS for label in host.split("."))


class PoliteFetcher:
    def __init__(
        self,
        user_agent: str,
        min_delay_s: float = 2.0,
        cache_dir: Optional[Path] = Path(".cache"),
        cache_ttl_s: float = 7 * 24 * 3600,
        timeout_s: float = 15,
        max_bytes: int = 2_000_000,
        max_crawl_delay_s: float = 30,
        session: Optional[requests.Session] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        if "http" not in user_agent and "@" not in user_agent:
            log.warning("User agent has no contact URL or email; site owners cannot reach you")
        self.user_agent = user_agent
        self.min_delay_s = min_delay_s
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_ttl_s = cache_ttl_s
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes
        self.max_crawl_delay_s = max_crawl_delay_s
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "text/html,*/*;q=0.5"})
        self.sleep = sleep
        self.clock = clock
        self._robots: dict[str, Optional[RobotFileParser]] = {}
        self._robots_failed: dict[str, str] = {}  # origin -> why robots.txt could not be read
        self._last_hit: dict[str, float] = {}
        self.stats = {"network": 0, "cache": 0, "robots_blocked": 0, "errors": 0}

    # --- robots.txt ------------------------------------------------------
    def _origin(self, url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}"

    def _robots_for(self, url: str) -> Optional[RobotFileParser]:
        """Parsed robots.txt for the URL's origin, or None meaning 'allow all'.

        Follows RFC 9309: a 4xx answer (no robots.txt) allows everything;
        a 5xx answer or no answer at all means stay away for now."""
        origin = self._origin(url)
        if origin in self._robots:
            return self._robots[origin]
        robots_url = origin + "/robots.txt"
        self._wait_turn(origin)
        try:
            resp = self.session.get(robots_url, timeout=self.timeout_s)
            self.stats["network"] += 1
            status = resp.status_code
        except requests.RequestException as exc:
            log.warning("robots.txt unreachable for %s (%s); treating site as off limits", origin, exc)
            status = 599
            resp = None
        if status >= 500:
            parser = RobotFileParser()
            parser.disallow_all = True
            self._robots_failed[origin] = "no answer" if status == 599 else f"HTTP {status}"
        elif status >= 400:
            parser = None
        else:
            parser = RobotFileParser()
            parser.parse(resp.text.splitlines())
        self._robots[origin] = parser
        return parser

    def allowed(self, url: str) -> bool:
        parser = self._robots_for(url)
        return True if parser is None else parser.can_fetch(self.user_agent, url)

    def _delay_for(self, origin: str) -> float:
        parser = self._robots.get(origin)
        crawl_delay = parser.crawl_delay(self.user_agent) if parser else None
        return max(self.min_delay_s, min(float(crawl_delay or 0), self.max_crawl_delay_s))

    def _wait_turn(self, origin: str) -> None:
        last = self._last_hit.get(origin)
        if last is not None:
            gap = self._delay_for(origin) - (self.clock() - last)
            if gap > 0:
                self.sleep(gap)
        self._last_hit[origin] = self.clock()

    # --- cache -----------------------------------------------------------
    def _cache_path(self, url: str) -> Optional[Path]:
        if not self.cache_dir:
            return None
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".json")

    def _from_cache(self, url: str) -> Optional[FetchResult]:
        path = self._cache_path(url)
        if not path or not path.exists():
            return None
        data = json.loads(path.read_text())
        if time.time() - data["fetched_at"] > self.cache_ttl_s:
            return None
        self.stats["cache"] += 1
        return FetchResult(url=url, status=data["status"], html=data["html"],
                           final_url=data["final_url"], from_cache=True)

    def _to_cache(self, res: FetchResult) -> None:
        path = self._cache_path(res.url)
        if not path or not res.ok:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fetched_at": time.time(), "status": res.status,
                                    "html": res.html, "final_url": res.final_url}))

    # --- fetch -----------------------------------------------------------
    def get(self, url: str) -> FetchResult:
        if urlsplit(url).scheme not in ("http", "https"):
            return FetchResult(url, 0, error="only http and https URLs are fetched")
        if is_blocked(url):
            raise BlockedSite(f"{urlsplit(url).hostname} forbids automated collection in its terms")
        cached = self._from_cache(url)
        if cached:
            return cached
        if not self.allowed(url):
            failed = self._robots_failed.get(self._origin(url))
            if failed:
                self.stats["errors"] += 1
                return FetchResult(url, 0, error=f"site unreachable (robots.txt: {failed})")
            self.stats["robots_blocked"] += 1
            return FetchResult(url, 0, error="disallowed by robots.txt")

        origin = self._origin(url)
        for attempt in range(3):
            self._wait_turn(origin)
            try:
                resp = self.session.get(url, timeout=self.timeout_s, stream=True)
                self.stats["network"] += 1
            except requests.RequestException as exc:
                self.stats["errors"] += 1
                return FetchResult(url, 0, error=f"{type(exc).__name__}: {exc}"[:200])
            if resp.status_code in (429, 503) and attempt < 2:
                wait = min(float(resp.headers.get("Retry-After", "5") or 5), 60)
                log.info("%s answered %d; backing off %.0fs", url, resp.status_code, wait)
                resp.close()
                self.sleep(wait)
                continue
            break
        ctype = resp.headers.get("Content-Type", "")
        if is_blocked(resp.url):
            resp.close()
            return FetchResult(url, resp.status_code, error=f"redirected to a blocked site: {resp.url}")
        if resp.status_code >= 400:
            resp.close()
            self.stats["errors"] += 1
            return FetchResult(url, resp.status_code, error=f"HTTP {resp.status_code}")
        if "html" not in ctype and "text/plain" not in ctype:
            resp.close()
            return FetchResult(url, resp.status_code, error=f"skipped content type {ctype or 'unknown'}")
        body = resp.raw.read(self.max_bytes + 1, decode_content=True)
        resp.close()
        if len(body) > self.max_bytes:
            body = body[: self.max_bytes]
        html = body.decode(resp.encoding or "utf-8", errors="replace")
        res = FetchResult(url=url, status=resp.status_code, html=html, final_url=resp.url)
        self._to_cache(res)
        return res
