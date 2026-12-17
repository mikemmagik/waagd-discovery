"""Opt-in clock for stores built from the October 2026 publication fixtures."""

from datetime import UTC, datetime

import pytest

from waagd_discovery.editorial import publication_policy


@pytest.fixture
def publication_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    original = publication_policy.utc

    def fixture_utc(now: datetime | None = None) -> datetime:
        return original(now if now is not None else datetime(2026, 10, 19, 12, tzinfo=UTC))

    monkeypatch.setattr(publication_policy, "utc", fixture_utc)
