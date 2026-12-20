"""Offline checks for the staging-only deployment wrapper."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from bridge.helpers import NOW, export_document

from waagd_discovery import staging, staging_cli
from waagd_discovery.models import DiscoveryError
from waagd_discovery.staging import _active, load_config, set_activation, snapshot


def _config(root: Path) -> Path:
    paths = {
        key: str(root / key)
        for key in (
            "active_export",
            "snapshot_dir",
            "bridge",
            "bridge_workspace",
            "bridge_state",
            "editorial",
            "editorial_config",
            "editorial_store",
            "gateway",
            "gateway_config",
            "gateway_state",
            "gateway_home",
            "trusted_publishers",
            "publication_policy",
            "publication_output",
            "autonomous_cycle",
            "staging",
            "site_node",
            "site_command",
            "site_environment_file",
            "site_working_directory",
            "ingress_token_file",
            "site_state_dir",
            "runtime_state_dir",
        )
    }
    paths["site_state_id"] = "waagd-staging-test-v1"
    value = {
        "schema_version": 1,
        "staging_origin": "https://waagd-staging.waagd.workers.dev",
        "paths": paths,
        "limits": {"gateway_max_candidates": 5, "gateway_max_cost_usd": 0.1},
        "timeouts": {
            "bridge_seconds": 900,
            "gateway_seconds": 600,
            "editorial_seconds": 10800,
            "cycle_seconds": 15600,
        },
    }
    root.mkdir(mode=0o700)
    path = root / "staging.json"
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return path


def test_staging_cli_holds_subprocess_entrypoints_without_containment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = _config(tmp_path.resolve() / "private")
    config = load_config(config_path)
    active_export = Path(config["paths"]["active_export"])
    active_export.write_text(json.dumps(export_document()))
    active_export.chmod(0o600)
    calls: list[list[str]] = []
    monkeypatch.setattr(staging, "_stage_result", lambda argv, *_: calls.append(argv) or {})

    for command in ("cycle", "bridge", "editorial"):
        args = ["--config", str(config_path), command]
        if command != "cycle":
            args.extend(("--export", str(tmp_path / "snapshot.json")))
        assert staging_cli.main(args) == 1
        captured = capsys.readouterr()
        assert captured.out or captured.err
        assert json.loads(captured.out or captured.err).get("status") == "operator_required"

    assert calls == []
    assert not Path(config["paths"]["snapshot_dir"]).exists()


def test_private_config_defaults_site_to_paused_and_requires_explicit_activation(
    tmp_path: Path,
) -> None:
    config = load_config(_config(tmp_path.resolve() / "private"))
    assert not _active(config)
    assert set_activation(config, active=True) == {"status": "completed", "site_active": True}
    assert _active(config)
    assert set_activation(config, active=False) == {"status": "completed", "site_active": False}
    assert not _active(config)


def test_config_rejects_production_origin_without_reading_any_secret(tmp_path: Path) -> None:
    path = _config(tmp_path.resolve() / "private")
    value = json.loads(path.read_text())
    value["staging_origin"] = "https://waagd.workers.dev"
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    with pytest.raises(DiscoveryError, match="staging_config_invalid"):
        load_config(path)


@pytest.mark.parametrize(
    "mutation",
    (
        {"gateway_seconds": 601},
        {"gateway_seconds": 4},
        {"editorial_seconds": 600},
        {"cycle_seconds": 10800},
    ),
)
def test_config_requires_nested_gateway_and_stage_deadlines(
    tmp_path: Path, mutation: dict[str, int]
) -> None:
    path = _config(tmp_path.resolve() / "private")
    value = json.loads(path.read_text())
    value["timeouts"].update(mutation)
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    with pytest.raises(DiscoveryError, match="staging_config_invalid"):
        load_config(path)


def test_direct_automatic_staging_calls_hold_before_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config(_config(tmp_path.resolve() / "private"))
    calls: list[str] = []
    monkeypatch.setattr(staging, "_stage_result", lambda *_: calls.append("child") or {})
    monkeypatch.setattr(staging, "snapshot", lambda *_: calls.append("snapshot"))

    assert staging.bridge_stage(config, tmp_path / "snapshot.json") == {
        "status": "operator_required"
    }
    assert staging.editorial_stage(config, tmp_path / "snapshot.json") == {
        "status": "operator_required"
    }
    assert staging.cycle(config, tmp_path / "config.json", None, None) == {
        "status": "operator_required"
    }
    assert calls == []


def test_snapshot_is_validated_stable_and_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config(_config(tmp_path.resolve() / "private"))
    source = Path(config["paths"]["active_export"])
    source.write_text(json.dumps(export_document()))
    source.chmod(0o600)

    class Clock:
        @staticmethod
        def now(_zone):
            return NOW

    monkeypatch.setattr(staging, "datetime", Clock)
    identifier = "11111111-1111-4111-8111-111111111111"
    first = snapshot(config, identifier, "2026-10-18")
    original = first.read_bytes()
    changed = export_document()
    changed["candidates"][0]["title"] = "Changed after the first snapshot"
    source.write_text(json.dumps(changed))
    source.chmod(0o600)
    with pytest.raises(DiscoveryError, match="staging_snapshot_invalid"):
        snapshot(config, identifier, "2026-10-18")
    assert first.read_bytes() == original
