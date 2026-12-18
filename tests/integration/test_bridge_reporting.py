"""Join a real v2 bridge and reporting controller in a private offline workspace."""

import json
from datetime import timedelta

from test_reporting_rehearsal import (
    NOW,
    Bridge,
    FakeSite,
    _deliver,
    _pass_fidelity,
    sample_export,
    trusted_setup,
)


def test_one_reporting_delivery_across_bridge_and_restart(tmp_path, monkeypatch):
    from waagd_discovery.editorial import publication_policy

    root = tmp_path.resolve()
    controller, _, _, _, fixture = trusted_setup(root, count=1, selected=1, allow_ack=True)
    data = sample_export(NOW, 1)
    row = dict(fixture["candidates"][0])
    row.pop("candidate_key")
    data["candidates"][0].update(row)
    source = root / "export" / "candidates.json"
    source.parent.mkdir()
    source.write_text(json.dumps(data))
    workspace = root / "isolated"
    workspace.mkdir()
    bridge = Bridge(source, workspace, root / "state", schema_version=2)
    bridge.migrate_state(NOW)
    assert bridge.sync(NOW)["delivered"] == 1
    controller.inbox = workspace / "waagd-discovery" / "inbox.json"
    identity = json.loads(controller.inbox.read_text())["delivery_id"]
    controller.bridge = bridge
    ack = bridge.ack_if_current
    monkeypatch.setattr(bridge, "ack_if_current", lambda key, digest: ack(key, digest, NOW))
    _pass_fidelity(controller, root)
    assert controller.process(NOW)["status"] == "acknowledged"
    recovered = Bridge(source, workspace, root / "state", schema_version=2)
    assert recovered.inspect_delivery(identity)["status"] == "acknowledged"
    clock = NOW + timedelta(days=1)
    utc = publication_policy.utc
    monkeypatch.setattr(publication_policy, "utc", lambda now=None: utc(now or clock))
    site = FakeSite(["created"])
    assert _deliver(root, site).run(clock)["status"] == "completed"
    assert len(site.intent_ids) == 1
    assert _deliver(root, site).run(clock)["status"] == "completed"
    assert len(site.intent_ids) == 1
