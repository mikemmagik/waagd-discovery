"""Check the deployed registry through the same loaders as the collector and verifier."""

from pathlib import Path

from waagd_discovery.config import load_sources
from waagd_discovery.editorial.trusted_publishers import load_trusted_publishers


def test_reporting_registry_separates_collection_from_automatic_trust() -> None:
    sources = load_sources(Path("config/sources.yaml"))
    enabled = {s.id: s for s in sources if s.enabled}
    expected = {
        "bbc_world": "www.bbc.co.uk",
        "bbc_technology": "www.bbc.co.uk",
        "al_jazeera": "www.aljazeera.com",
        "wired": "www.wired.com",
        "the_verge": "www.theverge.com",
        "sciencedaily_technology": "www.sciencedaily.com",
    }
    assert expected.keys() <= enabled.keys()
    assert len({s.url for s in sources}) == len(sources)
    default = load_trusted_publishers(Path("config/trusted_publishers.yaml"))
    expanded = load_trusted_publishers(Path("config/trusted_publishers.expanded.yaml"))
    assert set(default.publishers) <= set(expanded.publishers)
    for key, host in expected.items():
        source = enabled[key]
        candidate = {"sources": [{"id": key, "url": source.url}]}
        article = f"https://{host}/story"
        assert default.match(candidate, article) is None
        assert expanded.match(candidate, article) is not None
        assert expanded.match(candidate, f"https://{host}.example.org/story") is None
        assert expanded.match(candidate, "https://theonion.com/story") is None
    for domain in ("theonion.com", "thebeaverton.com", "thedailymash.co.uk"):
        assert all(domain not in source.url for source in sources)
        assert all(domain not in url for p in expanded.publishers for url in p.rss_urls)
