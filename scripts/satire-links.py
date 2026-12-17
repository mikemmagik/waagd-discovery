#!/usr/bin/env python3
"""Emit a local-only, explicitly labeled list of approved satire links."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

from waagd_discovery.collectors.rss import parse_feed
from waagd_discovery.editorial.trusted_publishers import sensitive_risks
from waagd_discovery.http import HttpClient
from waagd_discovery.models import DiscoveryError, HttpSettings, Source


@dataclass(frozen=True)
class SatireSource:
    name: str
    url: str
    host: str


SOURCES = (
    SatireSource("The Onion", "https://theonion.com/feed/", "theonion.com"),
    SatireSource("The Beaverton", "https://www.thebeaverton.com/feed/", "www.thebeaverton.com"),
    SatireSource("The Daily Mash", "https://www.thedailymash.co.uk/feed", "www.thedailymash.co.uk"),
)


def _article_url(value: str, expected_host: str) -> str | None:
    try:
        if len(value) > 4096 or not re.fullmatch(r"[!-~]+", value):
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.netloc.lower() not in (expected_host, expected_host + ":443")
            or not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?", parsed.path)
            or parsed.path.strip("/").lower().split("/")[0] in {"feed", "category", "tag", "author"}
        ):
            return None
        return urlunsplit(("https", expected_host, parsed.path, "", ""))
    except (ValueError, UnicodeError):
        return None


def generate(client: HttpClient, clock=lambda: datetime.now(UTC)) -> list[dict[str, str]]:
    """Fetch fixed sources and return up to five safe, distinct links."""
    now = clock()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("clock must return timezone-aware datetime")
    now = now.astimezone(UTC)
    cutoff = now - timedelta(hours=72)
    candidates: list[tuple[datetime, int, int, str, str]] = []
    for source_index, approved in enumerate(SOURCES):
        source = Source(id=f"satire-{source_index}", name=approved.name, url=approved.url)
        try:
            result = client.fetch(source)
            parsed = parse_feed(result.body, source, max_items=1000)
        except DiscoveryError:
            # Feed failures are isolated; no upstream body or error enters output.
            continue
        for item_index, item in enumerate(parsed.items):
            url = _article_url(item.original_url, approved.host)
            published = item.published_at
            if not url or published is None or published < cutoff or published > now:
                continue
            if sensitive_risks(item.title, item.description):
                continue
            candidates.append((published, source_index, item_index, approved.name, url))
    candidates.sort(key=lambda row: (-row[0].timestamp(), row[1], row[2], row[4]))
    output: list[dict[str, str]] = []
    seen: set[str] = set()
    for _, _, _, publisher, url in candidates:
        identity = url.rstrip("/")
        if identity in seen:
            continue
        seen.add(identity)
        output.append({"label": "SATIRE", "publisher": publisher, "url": url})
        if len(output) == 5:
            break
    return output


def main() -> int:
    settings = HttpSettings(max_redirects=0)
    with HttpClient(settings) as client:
        print(json.dumps(generate(client), ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
