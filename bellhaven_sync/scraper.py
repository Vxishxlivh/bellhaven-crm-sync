"""Scrape every Bellhaven community from the public website.

Crawl strategy (learned from the real site):
  * The directory (/communities) is paginated via ?page=N; follow "Next" links
    until there are none rather than trusting the stated page count.
  * Not every community is in the directory: the home page announces new
    acquisitions (e.g. Bellhaven Meadows of Findlay) that link straight to a
    detail page. So community links are harvested from the home page too.
  * Detail pages carry the full address, offerings, administrator and phone.
"""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Callable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

Fetch = Callable[[str], str]  # absolute URL -> HTML

_CITY_LINE = re.compile(r"^\s*(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)\s*$")


@dataclass
class Location:
    slug: str
    name: str
    street: str
    city: str
    state: str
    zip: str
    offerings: list[str] = field(default_factory=list)
    administrator: str = ""
    phone: str = ""
    url: str = ""
    found_on: list[str] = field(default_factory=list)  # pages that linked to it

    def to_dict(self) -> dict:
        return asdict(self)


class ScrapeError(RuntimeError):
    pass


def _community_links(html: str, base: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.select("a[href]"):
        path = urlparse(urljoin(base, a["href"])).path.rstrip("/")
        if re.fullmatch(r"/communities/[a-z0-9-]+", path):
            out.append(path.rsplit("/", 1)[1])
    return out


def _next_page(html: str, base: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select(".pager a[href], a[rel=next]"):
        if "next" in a.get_text(" ", strip=True).lower() or a.get("rel") == ["next"]:
            return urljoin(base, a["href"])
    return None


def _stated_total(html: str) -> int | None:
    m = re.search(r"(\d+)\s+communities\s+listed", html)
    return int(m.group(1)) if m else None


def parse_detail(html: str, slug: str, url: str) -> Location:
    soup = BeautifulSoup(html, "html.parser")
    name = soup.select_one("h1").get_text(strip=True)
    fields: dict[str, object] = {}
    for dt in soup.select("dl.detail dt"):
        dd = dt.find_next_sibling("dd")
        label = dt.get_text(strip=True).lower()
        if label == "care offerings":
            fields[label] = [b.get_text(strip=True) for b in dd.select(".badge")]
        elif label == "address":
            fields[label] = [s.strip() for s in dd.get_text("\n").split("\n") if s.strip()]
        else:
            fields[label] = dd.get_text(" ", strip=True)

    addr = fields.get("address") or []
    if len(addr) < 2:
        raise ScrapeError(f"{slug}: unparseable address {addr!r}")
    m = _CITY_LINE.match(addr[-1])
    if not m:
        raise ScrapeError(f"{slug}: unparseable city line {addr[-1]!r}")
    return Location(
        slug=slug,
        name=name,
        street=" ".join(addr[:-1]),
        city=m["city"],
        state=m["state"],
        zip=m["zip"][:5],
        offerings=list(fields.get("care offerings") or []),
        administrator=str(fields.get("administrator") or ""),
        phone=str(fields.get("phone") or ""),
        url=url,
    )


def scrape(base_url: str, fetch: Fetch) -> tuple[list[Location], dict]:
    """Return (locations, stats). Raises ScrapeError on structural problems."""
    base = base_url.rstrip("/") + "/"
    seen_from: dict[str, list[str]] = {}

    home = fetch(base)
    for s in _community_links(home, base):
        seen_from.setdefault(s, []).append("home")

    url, pages, stated = urljoin(base, "communities"), 0, None
    visited = set()
    while url and url not in visited and pages < 50:
        visited.add(url)
        html = fetch(url)
        pages += 1
        stated = stated or _stated_total(html)
        for s in _community_links(html, url):
            seen_from.setdefault(s, []).append(f"directory p{pages}")
        url = _next_page(html, url)

    locations = []
    for slug, src in seen_from.items():
        durl = urljoin(base, f"communities/{slug}")
        loc = parse_detail(fetch(durl), slug, durl)
        loc.found_on = sorted(set(src))
        locations.append(loc)

    in_dir = sum(1 for l in locations if any(p.startswith("directory") for p in l.found_on))
    stats = {
        "directory_pages": pages,
        "directory_stated_total": stated,
        "directory_found": in_dir,
        "total_found": len(locations),
        "home_only": [l.slug for l in locations if l.found_on == ["home"]],
    }
    if stated is not None and in_dir < stated:
        raise ScrapeError(f"directory says {stated} communities but only {in_dir} were found")
    if not locations:
        raise ScrapeError("no communities found; site layout may have changed")
    log.info("scraped %s", stats)
    return locations, stats


def http_fetcher(session=None, timeout: int = 20) -> Fetch:
    import requests

    s = session or requests.Session()
    s.headers.setdefault("User-Agent", "bellhaven-sync/1.0 (+CRM hygiene bot)")

    def fetch(url: str) -> str:
        for attempt in range(3):
            r = s.get(url, timeout=timeout)
            if r.status_code < 500:
                r.raise_for_status()
                return r.text
        r.raise_for_status()
        return r.text

    return fetch
