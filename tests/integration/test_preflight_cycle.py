"""A model outage must not switch to a deterministic selector or replay a job."""

from datetime import UTC, datetime

import pytest

from waagd_discovery.preflight import cycle

NOW = datetime(2026, 12, 18, tzinfo=UTC)


def test_daily_collection_then_selection_with_fresh_inputs(tmp_path):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        assert kwargs["check"] and 0 < kwargs["timeout"] <= 600

    assert cycle(tmp_path, NOW, "preview", run) == "complete"
    assert [cmd[2] for cmd in calls] == [
        "waagd_discovery.feed_stage",
        "waagd_discovery.local_editorial",
    ]
    assert calls[0][3] == "collect"
    assert calls[0][calls[0].index("--feeds") + 1] == calls[1][calls[1].index("--feeds") + 1]
    assert cycle(tmp_path, NOW, "preview", run) == "complete"
    assert len(calls) == 2


def test_pause_timeout_and_no_paid_or_fixture_fallback(tmp_path):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 2:
            assert cmd[2:4] == ["waagd_discovery.feed_stage", "select"]
            assert "--openclaw" in cmd and "--gateway" not in cmd
            raise TimeoutError

    pause = tmp_path / "PAUSE"
    pause.touch()
    assert cycle(tmp_path, NOW, "guarded", run) == "paused"
    assert not calls
    pause.rename(tmp_path / "pause-ended")
    with pytest.raises(TimeoutError):
        cycle(tmp_path, NOW, "guarded", run)
    assert cycle(tmp_path, NOW, "guarded", run) == "uncertain"
    assert cycle(tmp_path, NOW, "preview", run) == "uncertain"
    assert cycle(tmp_path, NOW.replace(day=19), "guarded", run) == "uncertain"
    assert len(calls) == 2


def test_preview_cannot_be_reused_as_guarded_run(tmp_path):
    assert cycle(tmp_path, NOW, "preview", lambda *args, **kwargs: None) == "complete"
    assert cycle(tmp_path, NOW, "guarded", pytest.fail) == "uncertain"


def test_unrecognized_mode_never_runs(tmp_path):
    with pytest.raises(ValueError):
        cycle(tmp_path, NOW, "unknown", pytest.fail)


@pytest.mark.parametrize("available", [0, 1])
def test_source_outage_does_not_poison_next_day(tmp_path, monkeypatch, available):
    from waagd_discovery import feed_stage
    from waagd_discovery.local_editorial import choose

    metrics = {"fetched": available, "failed": 2 - available}
    monkeypatch.setattr(feed_stage, "collect", lambda *_: metrics)
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[3] == "collect":
            assert feed_stage.main(cmd[3:]) == 0
            assert cycle(tmp_path, NOW, "preview", pytest.fail) == "uncertain"
        else:
            feeds = tmp_path / cmd[cmd.index("--feeds") + 1]
            assert choose(feeds, NOW, lambda _: pytest.fail("unexpected call")) == []

    assert cycle(tmp_path, NOW, "preview", run) == "complete"
    assert cycle(tmp_path, NOW.replace(day=19), "preview", run) == "complete"
    assert len(calls) == 4
