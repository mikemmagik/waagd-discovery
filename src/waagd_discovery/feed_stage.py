"""Collect two approved satire feeds and privately spool guarded selections."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from waagd_discovery.bridge import io
from waagd_discovery.editorial.gateway_adapter import GatewayBudgetPolicy, GatewayEditor
from waagd_discovery.editorial.selection_gateway import GatewaySelector
from waagd_discovery.http import HttpClient
from waagd_discovery.local_editorial import choose_with_gateway
from waagd_discovery.models import DiscoveryError, HttpSettings, Source

_SOURCES = (
    Source("satire-onion", "The Onion", "https://theonion.com/feed/"),
    Source("satire-mash", "The Daily Mash", "https://www.thedailymash.co.uk/feed"),
)


def collect(feeds: Path, client: Any) -> dict[str, int]:
    """Write each successful fixed feed atomically in an empty directory."""
    directory = io.open_directory(feeds.absolute(), create=True)
    fetched = failed = 0
    try:
        if os.listdir(directory):
            raise DiscoveryError("feed_directory_not_empty")
        for source, name in zip(_SOURCES, ("onion.xml", "mash.xml"), strict=True):
            try:
                result = client.fetch(source)
                if result.status_code != 200 or not result.body:
                    raise DiscoveryError("feed_unavailable")
            except (DiscoveryError, httpx.HTTPError, OSError, ValueError):
                failed += 1
                continue
            try:
                io.atomic_write(directory, name, result.body)
            except OSError:
                # A post-rename fsync failure leaves uncertain data; never select it.
                if name in os.listdir(directory):
                    raise
                failed += 1
                continue
            fetched += 1
    finally:
        os.close(directory)
    return {"fetched": fetched, "failed": failed}


def select(feeds: Path, out: Path, selector: GatewaySelector, *, now: datetime) -> dict[str, int]:
    if selector.editor.required_model_route != "openrouter/openrouter/free":
        raise ValueError("selection_attestation_missing")
    cards = choose_with_gateway(feeds, now, selector)
    directory = io.open_directory(out.absolute(), private=True)
    written = 0
    try:
        unique: dict[str, dict[str, str]] = {}
        for card in cards:
            intent_id = card.get("intent_id", "")
            if len(intent_id) != 64 or any(c not in "0123456789abcdef" for c in intent_id):
                continue
            if (
                card.get("kind") != "satire.v1"
                or set(card)
                != {
                    "kind",
                    "publisher",
                    "title",
                    "url",
                    "summary",
                    "image_url",
                    "published_at",
                    "intent_id",
                }
                or intent_id != hashlib.sha256(card.get("url", "").rstrip("/").encode()).hexdigest()
                or intent_id in unique
            ):
                continue
            unique[intent_id] = card
        for intent_id, card in unique.items():
            name = intent_id + ".json"
            encoded = io.encode(card)
            try:
                existing = io.read_file(directory, name, 16_384, private=True)
                if existing != encoded:
                    raise ValueError("spool_intent_conflict")
                continue
            except FileNotFoundError:
                pass
            io.atomic_write(directory, name, encoded)
            written += 1
    finally:
        os.close(directory)
    return {"selected": len(unique), "written": written}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    collect_parser = subparsers.add_parser("collect")
    collect_parser.add_argument("--feeds", type=Path, required=True)
    collect_parser.add_argument("--allow-source-outage", action="store_true")
    select_parser = subparsers.add_parser("select")
    select_parser.add_argument("--feeds", type=Path, required=True)
    select_parser.add_argument("--out", type=Path, required=True)
    select_parser.add_argument("--openclaw", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "collect":
            with HttpClient(HttpSettings(max_redirects=0, retries=0)) as client:
                metrics = collect(args.feeds, client)
        else:
            editor = GatewayEditor(
                args.openclaw,
                required_model_route="openrouter/openrouter/free",
                retry_format_once=False,
                budget_policy=GatewayBudgetPolicy(max_reported_cost_usd=0),
            )
            metrics = select(
                args.feeds,
                args.out,
                GatewaySelector(editor),
                now=datetime.now(UTC),
            )
    except (DiscoveryError, OSError, ValueError):
        print("feed-stage failed", file=sys.stderr)
        return 1
    print("feed-stage " + " ".join(f"{key}={value}" for key, value in metrics.items()))
    return 1 if metrics.get("failed", 0) and not args.allow_source_outage else 0


if __name__ == "__main__":
    raise SystemExit(main())
