import pytest

from lead_enrich.fetcher import BlockedSite, PoliteFetcher, is_blocked

from .conftest import FakeResponse, FakeSession

UA = "test-bot/1.0 (+https://example.org/bot)"


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 2))
        self.t += s


def make(routes, tmp_path=None, delay=2.0):
    clock = Clock()
    f = PoliteFetcher(UA, min_delay_s=delay, cache_dir=tmp_path, session=FakeSession(routes),
                      sleep=clock.sleep, clock=clock.now)
    return f, clock


@pytest.mark.parametrize("url,blocked", [
    ("https://www.linkedin.com/company/x", True),
    ("https://uk.linkedin.com/in/someone", True),
    ("https://www.google.co.uk/maps", True),
    ("https://maps.google.com/?q=x", True),
    ("https://facebook.com/page", True),
    ("https://www.googleplex-plumbing.co.uk/", False),
    ("https://books.toscrape.com/", False),
])
def test_blocklist(url, blocked):
    assert is_blocked(url) is blocked


def test_blocked_site_is_never_requested():
    f, _ = make({})
    with pytest.raises(BlockedSite):
        f.get("https://www.linkedin.com/company/acme")
    assert f.session.calls == []


def test_robots_disallow_is_respected():
    f, _ = make({
        "https://a.example/robots.txt": FakeResponse("", 200, "User-agent: *\nDisallow: /private/\n"),
        "https://a.example/": FakeResponse("https://a.example/", 200, "<p>hi</p>"),
    })
    assert f.get("https://a.example/").ok
    res = f.get("https://a.example/private/page")
    assert not res.ok and "robots" in res.error
    assert "https://a.example/private/page" not in f.session.calls


def test_missing_robots_allows_but_server_error_blocks():
    f, _ = make({"https://ok.example/": FakeResponse("https://ok.example/", 200, "x"),
                 "https://down.example/robots.txt": FakeResponse("", 503, "")})
    assert f.get("https://ok.example/").ok  # robots.txt 404 -> allowed
    res = f.get("https://down.example/")  # robots.txt 5xx -> stay away
    assert not res.ok and "site unreachable (robots.txt: HTTP 503)" in res.error
    assert f.stats["robots_blocked"] == 0


def test_rate_limit_and_crawl_delay():
    f, clock = make({
        "https://a.example/robots.txt": FakeResponse("", 200, "User-agent: *\nCrawl-delay: 5\n"),
        "https://a.example/1": FakeResponse("https://a.example/1", 200, "1"),
        "https://a.example/2": FakeResponse("https://a.example/2", 200, "2"),
    })
    f.get("https://a.example/1")
    f.get("https://a.example/2")
    assert clock.slept == [5.0, 5.0]  # robots->page1, page1->page2, Crawl-delay beats the 2s default


def test_cache_avoids_second_request(tmp_path):
    routes = {"https://a.example/": FakeResponse("https://a.example/", 200, "<p>cached</p>")}
    f, _ = make(routes, tmp_path)
    assert not f.get("https://a.example/").from_cache
    f2, _ = make(routes, tmp_path)
    again = f2.get("https://a.example/")
    assert again.from_cache and "cached" in again.html
    assert f2.session.calls == []


def test_429_backs_off_then_succeeds():
    f, clock = make({"https://a.example/": [
        FakeResponse("https://a.example/", 429, "", {"Retry-After": "7"}),
        FakeResponse("https://a.example/", 200, "ok"),
    ]}, delay=0)
    assert f.get("https://a.example/").ok
    assert 7.0 in clock.slept


def test_non_html_is_skipped():
    f, _ = make({"https://a.example/file.pdf": FakeResponse("https://a.example/file.pdf", 200, "%PDF",
                                                            {"Content-Type": "application/pdf"})})
    assert "content type" in f.get("https://a.example/file.pdf").error
