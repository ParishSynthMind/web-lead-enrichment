import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parent.parent / "fixtures" / "site"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def fixture_site():
    """Serve fixtures/site on a free local port for the whole test session."""
    handler = functools.partial(QuietHandler, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


class FakeResponse:
    def __init__(self, url, status=200, text="", headers=None):
        self.url = url
        self.status_code = status
        self.text = text
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}
        self.encoding = "utf-8"
        body = text.encode()

        class Raw:
            def read(self, n, decode_content=True):
                return body[:n]
        self.raw = Raw()

    def close(self):
        pass


class FakeSession:
    """requests.Session stand-in: maps URL -> list of responses (served in order)."""

    def __init__(self, routes):
        self.routes = {k: list(v) if isinstance(v, list) else [v] for k, v in routes.items()}
        self.headers = {}
        self.calls = []

    def get(self, url, timeout=None, stream=False):
        self.calls.append(url)
        queue = self.routes.get(url)
        if not queue:
            return FakeResponse(url, 404, "not found")
        return queue.pop(0) if len(queue) > 1 else queue[0]
