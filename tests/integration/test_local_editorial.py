from datetime import UTC, datetime
from pathlib import Path

import pytest

from waagd_discovery.editorial.selection import shortlist

NOW = datetime(2026, 12, 18, tzinfo=UTC)


@pytest.mark.parametrize(
    ("title", "allowed"),
    [
        ("AI chatbot hires a human to pass a CAPTCHA", True),
        ("World War III simulation predicts the end of humanity", True),
        ("Scientists simulate an asteroid apocalypse", True),
        ("Celebrity wins a prize", False),
        ("WWIII looms as AI drone strikes hit Kyiv", False),
        ("Autonomous weapons in the ongoing conflict", False),
        ("World war fears after new airstrikes", False),
    ],
)
def test_news_filter(title: str, allowed: bool) -> None:
    item = {"candidate_key": "a", "title": title, "verification_status": "TRUSTED_PUBLISHER"}
    assert bool(shortlist([item]).shortlist) == allowed


def test_satire_selection(tmp_path: Path) -> None:
    from waagd_discovery.local_editorial import choose

    feed = b"""<rss version="2.0"><channel><item><title>AI robot demands weekends</title>
    <description>A robot lampoons office life.</description><link>https://theonion.com/robot/</link>
    <enclosure url="https://theonion.com/img/robot.jpg" type="image/jpeg"/>
    <pubDate>Thu, 17 Dec 2026 18:00:00 GMT</pubDate></item></channel></rss>"""
    (tmp_path / "onion.xml").write_bytes(feed)

    def first(payload):
        key = payload["candidates"][0]["candidate_key"]
        return {"schema_version": 1, "selected_candidate_keys": [key]}

    result = choose(tmp_path, NOW, first)
    assert len(result) == 1
    assert result[0]["summary"] == "A robot lampoons office life."
    assert result[0]["publisher"] == "The Onion"
    assert result[0]["image_url"] == "https://theonion.com/img/robot.jpg"
    embedded = feed.replace(
        b'<enclosure url="https://theonion.com/img/robot.jpg" type="image/jpeg"/>',
        b'<content:encoded xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        b'<![CDATA[<img src="https://theonion.com/img/robot.jpg?w=640">]]></content:encoded>',
    )
    (tmp_path / "onion.xml").write_bytes(embedded)
    assert choose(tmp_path, NOW, first) == result
    for keys in ([], ["foreign"], [[]]):
        reply = {"schema_version": 1, "selected_candidate_keys": keys}
        assert not choose(tmp_path, NOW, lambda _, response=reply: response)
    for old, new in [(b"robot.jpg", b"bad.svg"), (b"office life", b"Gaza airstrikes")]:
        (tmp_path / "onion.xml").write_bytes(feed.replace(old, new))
        assert not choose(tmp_path, NOW, first)
