"""Turn HTML into the plain text a person would read, plus links."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urldefrag

from bs4 import BeautifulSoup

DROP_TAGS = ("script", "style", "noscript", "template", "svg", "iframe")
INVISIBLE_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])", re.I)


@dataclass
class PageText:
    url: str
    title: str = ""
    meta_description: str = ""
    text: str = ""
    links: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)   # from mailto: links
    phones: list[str] = field(default_factory=list)   # from tel: links


def parse_html(url: str, html: str) -> PageText:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(DROP_TAGS):
        tag.decompose()
    for tag in soup.select("[hidden], [aria-hidden=true]"):
        tag.decompose()
    # Text a visitor cannot see is a common place to hide instructions aimed at AI tools.
    for tag in soup.find_all(style=INVISIBLE_STYLE):
        tag.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    meta = soup.find("meta", attrs={"name": "description"})
    meta_desc = (meta.get("content") or "").strip() if meta else ""
    links, emails, phones = [], [], []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("mailto:"):
            emails.append(href[7:].split("?")[0])
        elif href.startswith("tel:"):
            phones.append(href[4:])
        elif not href.startswith(("javascript:", "#")):
            links.append(urldefrag(urljoin(url, href))[0])
    body = soup.body or soup
    text = re.sub(r"[ \t\r\f\v]+", " ", body.get_text("\n", strip=True))
    text = re.sub(r"\n\s*\n+", "\n", text)
    return PageText(url, title, meta_desc, text, list(dict.fromkeys(links)), emails, phones)
