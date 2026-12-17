"""Untrusted parody feeds -> bounded ID selection -> private, local-only spool."""

import argparse
import hashlib
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx
from defusedxml import ElementTree

from waagd_discovery.bridge import io
from waagd_discovery.collectors.rss import parse_feed
from waagd_discovery.editorial.selection import SelectionResult, accept_selection
from waagd_discovery.editorial.selection_gateway import GatewaySelector
from waagd_discovery.editorial.topics import eligible
from waagd_discovery.models import DiscoveryError, Source

OUTLETS = {
    "onion": ("The Onion", "theonion.com"),
    "beaverton": ("The Beaverton", "www.thebeaverton.com"),
    "mash": ("The Daily Mash", "www.thedailymash.co.uk"),
}
LOCAL_GATEWAY = "http://gateway:8080/select"


def _excerpt(text: str) -> str:
    sentence = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    if len(sentence.encode("utf-16-le")) <= 320:
        return sentence
    prefix = sentence.encode("utf-16-le")[:318].decode("utf-16-le", errors="ignore")
    return prefix.rpartition(" ")[0] + "…" if " " in prefix else ""


class _Image(HTMLParser):
    src = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "img" and not self.src:
            self.src = dict(attrs).get("src") or ""


def _cards(raw: bytes, key: str, now: datetime) -> list[dict[str, str]]:
    publisher, host = OUTLETS[key]
    source = Source(key, publisher, f"https://{host}/feed/")
    parsed = parse_feed(raw, source, max_items=200)
    root = ElementTree.fromstring(raw, forbid_dtd=True)
    images: dict[str, str] = {}
    for entry in root.findall("channel/item"):
        link = (entry.findtext("link") or "").strip()
        for tag in ("enclosure", "{http://search.yahoo.com/mrss/}content"):
            image = entry.find(tag)
            if image is not None:
                images[link] = image.get("url", "") if link not in images else ""
                break
        else:
            parser = _Image()
            parser.feed(
                entry.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or entry.findtext("description")
                or ""
            )
            images[link] = parser.src if link not in images else ""
    cards = []
    for item in parsed.items:
        title, text, date = item.title, item.description, item.published_at
        url = re.split(r"[?#]", item.original_url, maxsplit=1)[0]
        image_url = images.get(item.original_url, "").partition("?")[0]
        domain = re.escape(host.removeprefix("www."))
        prefix = r"(?:(?:www|cdn)\.)?" if key == "mash" else r"(?:www\.)?"
        if (
            not date
            or not timedelta(0) <= now - date <= timedelta(hours=72)
            or not title
            or not text
            or not eligible(title, text)
            or len(title.encode("utf-16-le")) > 600
            or re.search(r"[<>\x00-\x1f\x7f]", title + text)
            or not re.fullmatch(
                rf"https://{re.escape(host)}/[A-Za-z0-9-]+(?:/[A-Za-z0-9-]+)*/?", url
            )
            or url.split("/")[3].lower() in {"tag", "category", "author", "feed"}
            or not re.fullmatch(
                rf"https://{prefix}{domain}/(?:[\w-]+/)*[\w-]+\.(?:jpg|jpeg|png|webp)",
                image_url,
                re.ASCII,
            )
            or max(len(url), len(image_url)) > 2048
        ):
            continue
        summary = _excerpt(text)
        if not summary or summary == title or not eligible(title, summary):
            continue
        cards.append(
            {
                "kind": "satire.v1",
                "publisher": publisher,
                "title": title,
                "url": url,
                "summary": summary,
                "image_url": image_url,
                "published_at": date.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "intent_id": hashlib.sha256(url.rstrip("/").encode()).hexdigest(),
            }
        )
    return cards


def choose_with_gateway(
    feeds: Path, now: datetime, selector: GatewaySelector
) -> list[dict[str, str]]:
    def select(payload: dict[str, Any]) -> object:
        choice = selector.select_satire(SelectionResult(payload["candidates"], [], {}))
        return {"schema_version": 1, "selected_candidate_keys": choice.selected}

    return choose(feeds, now, select)


def choose(
    feeds: Path, now: datetime, select: Callable[[dict[str, Any]], object]
) -> list[dict[str, str]]:
    directory = io.open_directory(feeds.resolve())
    cards: dict[str, dict[str, str]] = {}
    try:
        for key in OUTLETS:
            try:
                raw = io.read_file(directory, key + ".xml", 2097152)
                for card in _cards(raw, key, now):
                    cards.setdefault(card["intent_id"], card)
            except (DiscoveryError, ValueError, OSError):
                continue
    finally:
        os.close(directory)
    ranked = sorted(cards.values(), key=lambda c: c["published_at"], reverse=True)
    rows = [
        {"candidate_key": c["intent_id"], "title": c["title"], "description": c["summary"]}
        for c in ranked[:25]
    ]
    if not rows:
        return []
    try:
        raw_reply = select({"schema_version": 1, "candidates": rows})
        result = accept_selection(SelectionResult(rows, [], {}), raw_reply)
    except (httpx.HTTPError, ValueError, TimeoutError):
        return []
    return [cards[k] for k in result.selected]


def _local_select(payload: dict[str, Any]) -> object:
    with httpx.stream("POST", LOCAL_GATEWAY, json=payload, timeout=8, trust_env=False) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > 4096:
                raise ValueError("oversized selection")
            data.extend(chunk)
        return io.decode(bytes(data))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feeds", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--gateway", choices=[LOCAL_GATEWAY], required=True)
    args = parser.parse_args()
    selected = choose(args.feeds, datetime.now(UTC), _local_select)
    directory = io.open_directory(args.out)
    written = 0
    try:
        for card in selected:
            name = card["intent_id"] + ".json"
            if not (args.out / name).exists():
                io.atomic_write(directory, name, io.encode(card))
                written += 1
    finally:
        os.close(directory)
    print(f"local satire selected={len(selected)} written={written}")


if __name__ == "__main__":
    main()
