import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

from waagd_discovery.models import DiscoveryError

SPEC = importlib.util.spec_from_file_location(
    "satire_links", Path(__file__).parents[2] / "scripts" / "satire-links.py"
)
assert SPEC and SPEC.loader
satire = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = satire
SPEC.loader.exec_module(satire)

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


def feed(*items: tuple[str, str, str]) -> bytes:
    return (
        "<rss version='2.0'><channel><title>Impersonating Publisher</title>"
        + "".join(
            f"<item><title>{title}</title><description>{description}</description>"
            f"<link>{url}</link><pubDate>{date}</pubDate><source>Fake News</source></item>"
            for url, date, title in items
            for description in ["ordinary description"]
        )
        + "</channel></rss>"
    ).encode()


class FakeClient:
    def __init__(self, bodies: dict[str, bytes | Exception]) -> None:
        self.bodies = bodies
        self.calls: list[str] = []

    def fetch(self, source):
        self.calls.append(source.url)
        result = self.bodies[source.url]
        if isinstance(result, Exception):
            raise result
        return type("Result", (), {"body": result})()


def test_outputs_only_fixed_label_and_static_source_newest_first() -> None:
    onion, beaverton, mash = satire.SOURCES
    client = FakeClient(
        {
            onion.url: feed(
                (
                    "https://theonion.com/older/?utm_source=x#frag",
                    "Wed, 16 Dec 2026 12:00:00 GMT",
                    "claim",
                ),
                ("https://theonion.com/new/", "Thu, 17 Dec 2026 11:00:00 GMT", "hostile news"),
            ),
            beaverton.url: feed(
                ("https://www.thebeaverton.com/story/", "Thu, 17 Dec 2026 10:00:00 GMT", "x")
            ),
            mash.url: feed(
                ("https://www.thedailymash.co.uk/article/", "Thu, 17 Dec 2026 09:00:00 GMT", "x")
            ),
        }
    )
    actual = satire.generate(client, lambda: NOW)
    assert actual == [
        {"label": "SATIRE", "publisher": "The Onion", "url": "https://theonion.com/new/"},
        {
            "label": "SATIRE",
            "publisher": "The Beaverton",
            "url": "https://www.thebeaverton.com/story/",
        },
        {
            "label": "SATIRE",
            "publisher": "The Daily Mash",
            "url": "https://www.thedailymash.co.uk/article/",
        },
        {"label": "SATIRE", "publisher": "The Onion", "url": "https://theonion.com/older/"},
    ]


def test_rejects_malformed_offhost_insecure_future_stale_duplicate_and_sensitive() -> None:
    onion, _, _ = satire.SOURCES
    recent = "Thu, 17 Dec 2026 11:00:00 GMT"
    client = FakeClient(
        {
            onion.url: feed(
                ("http://theonion.com/insecure", recent, "x"),
                ("https://theonion.com.evil.test/offhost", recent, "x"),
                ("https://user@theonion.com/credential", recent, "x"),
                ("https://theonion.com/future", "Fri, 18 Dec 2026 11:00:00 GMT", "x"),
                ("https://theonion.com/stale", "Mon, 14 Dec 2026 11:59:00 GMT", "x"),
                ("https://theonion.com/sensitive", recent, "Murdered"),
                ("https://theonion.com/dup?tracking=1#top", recent, "x"),
                ("https://theonion.com/dup?other=2", recent, "x"),
            ),
            satire.SOURCES[1].url: b"not xml",
            satire.SOURCES[2].url: DiscoveryError("offline"),
        }
    )
    assert satire.generate(client, lambda: NOW) == [
        {"label": "SATIRE", "publisher": "The Onion", "url": "https://theonion.com/dup"}
    ]


def test_only_article_paths_and_one_identity_per_slug() -> None:
    onion, second, third = satire.SOURCES
    date = "Mon, 14 Dec 2026 12:00:00 GMT"
    rejected = ["/", "/feed/", "/../story", "/bad path", "/%00", "//other", ":/story", "/a\\b"]
    client = FakeClient(
        {
            onion.url: feed(
                *(("https://theonion.com" + path, date, "x") for path in rejected),
                ("https://theonion.com/story/", date, "x"),
                ("https://theonion.com/story", date, "x"),
            ),
            second.url: feed(),
            third.url: feed(),
        }
    )
    assert satire.generate(client, lambda: NOW) == [
        {"label": "SATIRE", "publisher": "The Onion", "url": "https://theonion.com/story/"}
    ]
    assert client.calls == [source.url for source in satire.SOURCES]


def test_caps_at_five_and_handles_empty_or_failed_feeds() -> None:
    onion, beaverton, mash = satire.SOURCES
    date = "Thu, 17 Dec 2026 11:00:00 GMT"
    many = feed(*[(f"https://theonion.com/{i}", date, str(i)) for i in range(8)])
    client = FakeClient(
        {onion.url: many, beaverton.url: DiscoveryError("offline"), mash.url: feed()}
    )
    result = satire.generate(client, lambda: NOW)
    assert len(result) == 5
    assert [item["url"] for item in result] == [f"https://theonion.com/{i}" for i in range(5)]
    assert (
        satire.generate(
            FakeClient({s.url: DiscoveryError("offline") for s in satire.SOURCES}), lambda: NOW
        )
        == []
    )
