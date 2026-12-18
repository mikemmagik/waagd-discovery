from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from waagd_discovery.feed_stage import collect, select
from waagd_discovery.models import DiscoveryError, FetchResult


class FakeHttpClient:
    def __init__(self, bodies: dict[str, bytes | Exception]) -> None:
        self.bodies = bodies
        self.calls: list[str] = []

    def fetch(self, source):
        self.calls.append(source.url)
        body = self.bodies[source.url]
        if isinstance(body, Exception):
            raise body
        return FetchResult(200, body)


def test_collect_fetches_only_approved_sources_and_replaces_files(tmp_path: Path) -> None:
    client = FakeHttpClient(
        {
            "https://theonion.com/feed/": b"onion feed",
            "https://www.thedailymash.co.uk/feed": b"mash feed",
        }
    )
    outcome = collect(tmp_path, client)
    assert client.calls == ["https://theonion.com/feed/", "https://www.thedailymash.co.uk/feed"]
    assert (tmp_path / "onion.xml").read_bytes() == b"onion feed"
    assert (tmp_path / "mash.xml").read_bytes() == b"mash feed"
    assert outcome == {"fetched": 2, "failed": 0}


@pytest.mark.parametrize("visible", [False, True])
def test_write_failure_only_skips_definitely_absent_feed(tmp_path, monkeypatch, visible):
    from waagd_discovery.bridge import io

    write = io.atomic_write

    def fail_first(directory, name, data):
        if name == "onion.xml":
            if visible:
                write(directory, name, data)
            raise OSError("write failed")
        write(directory, name, data)

    monkeypatch.setattr(io, "atomic_write", fail_first)
    client = FakeHttpClient(
        {"https://theonion.com/feed/": b"first", "https://www.thedailymash.co.uk/feed": b"other"}
    )
    if visible:
        with pytest.raises(OSError):
            collect(tmp_path, client)
    else:
        assert collect(tmp_path, client) == {"fetched": 1, "failed": 1}
        assert (tmp_path / "mash.xml").read_bytes() == b"other"


def test_collect_rejects_existing_files_without_discarding_them(tmp_path: Path) -> None:
    prior = tmp_path / "onion.xml"
    prior.write_text("previous run")
    client = FakeHttpClient({})
    with pytest.raises(DiscoveryError, match="feed_directory_not_empty"):
        collect(tmp_path, client)
    assert prior.read_text() == "previous run"
    assert client.calls == []


def test_outage_on_fresh_directory_never_leaves_stale_feed(tmp_path: Path) -> None:
    client = FakeHttpClient(
        {
            "https://theonion.com/feed/": httpx.ConnectError("secret upstream detail"),
            "https://www.thedailymash.co.uk/feed": b"fresh",
        }
    )
    outcome = collect(tmp_path, client)
    assert not (tmp_path / "onion.xml").exists()
    assert (tmp_path / "mash.xml").read_bytes() == b"fresh"
    assert outcome == {"fetched": 1, "failed": 1}


def test_select_uses_guarded_selector_and_idempotent_private_spool(
    tmp_path: Path, monkeypatch
) -> None:
    import waagd_discovery.feed_stage as stage

    feeds, out = tmp_path / "feeds", tmp_path / "out"
    feeds.mkdir()
    out.mkdir(mode=0o700)
    expected = {
        "kind": "satire.v1",
        "publisher": "The Onion",
        "title": "A title",
        "url": "https://theonion.com/a-story",
        "summary": "A short summary.",
        "image_url": "https://theonion.com/image.jpg",
        "published_at": "2026-12-18T00:00:00Z",
        "intent_id": hashlib.sha256(b"https://theonion.com/a-story").hexdigest(),
    }

    class Selector:
        editor = type("Editor", (), {"required_model_route": "openrouter/openrouter/free"})()

    selector = Selector()
    monkeypatch.setattr(stage, "choose_with_gateway", lambda *_: [expected, expected])
    result = select(feeds, out, selector, now=datetime(2026, 12, 18, tzinfo=UTC))
    saved = list(out.glob("*.json"))
    assert result == {"selected": 1, "written": 1}
    assert len(saved) == 1
    assert json.loads(saved[0].read_text()) == expected
    again = select(feeds, out, selector, now=datetime(2026, 12, 18, tzinfo=UTC))
    assert again == {"selected": 1, "written": 0}


def test_select_rejects_wrong_model_route_before_spooling(tmp_path: Path, monkeypatch) -> None:
    import waagd_discovery.feed_stage as stage

    feeds, out = tmp_path / "feeds", tmp_path / "out"
    feeds.mkdir()
    out.mkdir(mode=0o700)

    class WrongRoute:
        editor = type("Editor", (), {"required_model_route": "paid/model"})()

    monkeypatch.setattr(stage, "choose_with_gateway", lambda *_: [])
    with pytest.raises(ValueError):
        select(feeds, out, WrongRoute(), now=datetime(2026, 12, 18, tzinfo=UTC))
    assert list(out.iterdir()) == []


def test_strict_free_policy() -> None:
    from waagd_discovery.editorial.gateway_adapter import GatewayBudgetPolicy

    assert GatewayBudgetPolicy(max_reported_cost_usd=0).max_reported_cost_usd == 0
