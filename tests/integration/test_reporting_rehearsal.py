"""Offline reporting-to-publication restart rehearsal with synthetic records.

The fixture exercises the editorial controller's selection and ACK contract,
then the real publication-intent state machine with fake Site transport. It does
not connect the satire RSS selector to the reporting registry or prove shared
operator pause/quota controls or a production Bridge receipt.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "editorial"))
from test_controller_store import NOW, rows, trusted_setup  # noqa: E402

from waagd_discovery.bridge import Bridge
from waagd_discovery.editorial.delivery import PublicationDelivery
from waagd_discovery.editorial.publication_policy import PublicationPolicy
from waagd_discovery.editorial.site_import import SiteImportOutcome
from waagd_discovery.editorial.store import EditorialStore

sys.path.insert(0, str(Path(__file__).parents[1]))
from bridge.conftest import sample_export  # noqa: E402


class FakeSite:
    """Record intent submissions without network or Site access."""

    def __init__(self, outcomes: list[str]) -> None:
        self.outcomes = outcomes
        self.intent_ids: list[str] = []

    def import_intent(self, intent_file: Path) -> SiteImportOutcome:
        value = json.loads(intent_file.read_text())
        self.intent_ids.append(value["intent_id"])
        return SiteImportOutcome(self.outcomes.pop(0))  # type: ignore[arg-type]


def _deliver(root: Path, site: FakeSite) -> PublicationDelivery:
    return PublicationDelivery(
        root / "private" / "editorial.sqlite3",
        root / "publication" / "publication-intent.json",
        PublicationPolicy(automatic_enabled=True, maximum_age=timedelta(days=31)),
        site,
    )


@pytest.fixture
def publication_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    from waagd_discovery.editorial import publication_policy

    original = publication_policy.utc
    monkeypatch.setattr(
        publication_policy,
        "utc",
        lambda now=None: original(now or datetime(2026, 10, 19, 12, tzinfo=UTC)),
    )


@pytest.mark.usefixtures("publication_clock")
def test_selected_reporting_reaches_ack_and_replay_does_not_resubmit(tmp_path: Path) -> None:
    controller, bridge, editor, selector, value = trusted_setup(
        tmp_path, count=8, selected=3, allow_ack=True
    )
    assert controller.process(NOW)["status"] == "acknowledged"
    assert selector.calls == 1
    assert len(editor.calls) == 3
    assert bridge.acks == 1
    assert sum(item["status"] == "selected" for item in rows(controller, "selection_items")) == 3

    with EditorialStore(controller.store_path, simulation=False) as store:
        for item in rows(controller, "selection_items"):
            if item["status"] == "selected":
                attempt = store.start_attempt(
                    value["delivery_id"], item["candidate_key"], "fidelity", NOW.isoformat()
                )
                store.finish_attempt(attempt, NOW.isoformat())
        store.acknowledged(value["delivery_id"], NOW.isoformat())

    site = FakeSite(["created", "duplicate", "created"])
    delivery = _deliver(tmp_path.resolve(), site)
    clock = datetime(2026, 10, 19, 12, tzinfo=UTC)
    assert delivery.run(clock)["status"] == "completed"
    first_ids = list(site.intent_ids)
    assert len(first_ids) == 3
    assert delivery.run(clock)["status"] == "completed"
    assert site.intent_ids == first_ids


def test_real_bridge_receipt_is_durable_and_ack_is_idempotent(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    export_dir, workspace = root / "export", root / "workspace"
    export_dir.mkdir()
    workspace.mkdir()
    now = datetime(2026, 10, 18, 12, tzinfo=UTC)
    export = export_dir / "candidates.json"
    export.write_text(json.dumps(sample_export(now, 1)))
    bridge = Bridge(export, workspace, root / "bridge-state", schema_version=2)
    bridge.migrate_state(now)
    assert bridge.sync(now)["delivered"] == 1
    envelope = json.loads((workspace / "waagd-discovery" / "inbox.json").read_text())
    pending = bridge.inspect_delivery(envelope["delivery_id"])
    assert pending["status"] == "pending"
    acknowledged = bridge.ack_if_current(envelope["delivery_id"], pending["payload_digest"], now)
    restarted = Bridge(export, workspace, root / "bridge-state", schema_version=2)
    assert restarted.inspect_delivery(envelope["delivery_id"]) == acknowledged
    assert (
        restarted.ack_if_current(envelope["delivery_id"], pending["payload_digest"], now)
        == acknowledged
    )


@pytest.mark.usefixtures("publication_clock")
def test_uncertain_site_receipt_pauses_after_restart_without_resubmission(tmp_path: Path) -> None:
    controller, _, editor, selector, value = trusted_setup(
        tmp_path, count=1, selected=1, allow_ack=True
    )
    assert controller.process(NOW)["status"] == "acknowledged"
    assert len(editor.calls) == selector.calls == 1
    with EditorialStore(controller.store_path, simulation=False) as store:
        attempt = store.start_attempt(
            value["delivery_id"],
            value["candidates"][0]["candidate_key"],
            "fidelity",
            NOW.isoformat(),
        )
        store.finish_attempt(attempt, NOW.isoformat())
        store.acknowledged(value["delivery_id"], NOW.isoformat())

    first = FakeSite(["uncertain"])
    clock = datetime(2026, 10, 19, 12, tzinfo=UTC)
    assert _deliver(tmp_path.resolve(), first).run(clock) == {
        "status": "operator_required",
        "code": "site_outcome_ambiguous",
    }
    restarted = FakeSite(["created"])
    assert _deliver(tmp_path.resolve(), restarted).run(clock) == {
        "status": "operator_required",
        "code": "site_outcome_ambiguous",
    }
    assert len(first.intent_ids) == 1
    assert restarted.intent_ids == []
