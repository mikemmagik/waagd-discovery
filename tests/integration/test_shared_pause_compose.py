"""The opt-in pause rehearsal shares one explicit control volume."""

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_rehearsal_compose_shares_control_and_has_explicit_initializer():
    env = {
        **os.environ,
        "WAAGD_LOCAL_DISCOVERY_IMAGE": "discovery:test-only",
        "WAAGD_LOCAL_SITE_IMAGE": "site:test-only",
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            "waagd-pause-config-test",
            "--profile",
            "provision",
            "--profile",
            "scheduler",
            "-f",
            "compose.yaml",
            "-f",
            "compose.local.yaml",
            "-f",
            "compose.site.yaml",
            "-f",
            "compose.preflight.yaml",
            "-f",
            "compose.shared-pause.yaml",
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    config = json.loads(result.stdout)
    control = config["volumes"]["automation-control"]["name"]
    assert config["services"]["daily"]["user"] == "10001:10001"
    assert config["services"]["site-import"]["user"] == "10001:10001"
    assert config["services"]["scheduler"]["user"] == "10001:10001"
    for service in ("daily", "site-import", "control-init", "scheduler"):
        mounts = config["services"][service]["volumes"]
        assert any(
            mount["type"] == "volume"
            and mount["source"] == "automation-control"
            and mount["target"] == "/control"
            and mount.get("read_only") is not True
            for mount in mounts
        )
    assert config["services"]["scheduler"]["command"] == ["scheduler"]
    assert config["services"]["scheduler"]["profiles"] == ["scheduler"]
    assert config["services"]["control-init"]["profiles"] == ["provision"]
    assert config["services"]["control-init"]["command"] == [
        "-m",
        "waagd_discovery.shared_pause",
        "init",
        "/control/control.sqlite",
    ]
    assert config["services"]["control-init"]["restart"] == "no"
    assert config["services"]["preview"].get("volumes", []) == []
    assert control == "waagd-pause-config-test_automation-control"
