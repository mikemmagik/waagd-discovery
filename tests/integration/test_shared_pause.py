"""The offline rehearsal must share one pause control, not private state."""

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from waagd_discovery.preflight import cycle

ROOT = Path(__file__).resolve().parents[2]


def test_preflight_and_importer_share_control_mount_with_writer_access():
    env = os.environ | {
        "WAAGD_LOCAL_SITE_IMAGE": "waagd-site:offline",
        "WAAGD_LOCAL_DISCOVERY_IMAGE": "waagd-discovery:offline",
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "-p",
            "waagd-pause-test",
            "-f",
            "compose.local.yaml",
            "-f",
            "compose.site.yaml",
            "-f",
            "compose.preflight.yaml",
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    services = json.loads(result.stdout)["services"]
    mounts = [
        next(v for v in services[name]["volumes"] if v["target"] == "/control")
        for name in ("daily", "site-import")
    ]
    assert mounts[0]["source"] == mounts[1]["source"]
    assert not mounts[0].get("read_only", False)
    assert not mounts[1].get("read_only", False)


def test_pause_at_shared_control_prevents_collection_and_resumes(tmp_path):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    (state / "PAUSE").touch()
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)

    now = datetime(2026, 12, 18, tzinfo=UTC)
    assert cycle(state, now, "preview", run) == "paused"
    assert not calls
    (state / "PAUSE").unlink()
    assert cycle(state, now, "preview", run) == "complete"
    assert len(calls) == 2


def test_preflight_respects_paused_sqlite_authority(tmp_path):
    from waagd_discovery.shared_pause import initialize

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    control = tmp_path / "control.sqlite"
    initialize(control)
    calls = []

    assert (
        cycle(
            state,
            datetime(2026, 12, 18, tzinfo=UTC),
            "preview",
            lambda *args, **kwargs: calls.append(args),
            control=control,
        )
        == "paused"
    )
    assert calls == []


def test_pause_during_collection_holds_uncertain_across_restart(tmp_path):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        (state / "PAUSE").touch()

    now = datetime(2026, 12, 18, tzinfo=UTC)
    assert cycle(state, now, "preview", run) == "uncertain"
    assert len(calls) == 1
    (state / "PAUSE").unlink()
    assert cycle(state, now, "preview", run) == "uncertain"
    assert len(calls) == 1


def test_preflight_entrypoint_uses_exact_shared_authority_file():
    import ast

    source = (ROOT / "src/waagd_discovery/preflight.py").read_text()
    module = ast.parse(source)
    main = next(
        node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    call = next(
        node
        for node in ast.walk(main)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "cycle"
    )
    control = next(keyword.value for keyword in call.keywords if keyword.arg == "control")
    assert ast.unparse(control) == "Path('/control/control.sqlite')"


def test_normal_callback_return_retains_unresolved_admission(tmp_path):
    from waagd_discovery.shared_pause import admission, command, initialize

    authority = tmp_path / "control.sqlite"
    initialize(authority)
    command(authority, "resume")
    with admission(authority) as allowed:
        assert allowed
    assert command(authority, "pause") == "not_quiesced"
    assert command(authority, "resume") == "not_quiesced"


def test_sqlite_control_holds_subprocess_preflight_instead_of_claiming_quiescence(tmp_path):
    """A parent gate cannot contain a subprocess that may outlive its owner."""
    from waagd_discovery.shared_pause import command, initialize

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    authority = tmp_path / "control.sqlite"
    initialize(authority)
    command(authority, "resume")
    invoked = []

    result = cycle(
        state,
        datetime(2026, 12, 18, tzinfo=UTC),
        "guarded",
        lambda *args, **kwargs: invoked.append(args),
        control=authority,
    )

    assert result == "uncertain"
    assert invoked == []
    assert command(authority, "status") == "not_quiesced"
    assert command(authority, "pause") == "not_quiesced"


def test_preview_runs_python_effects_inside_admission_owner(tmp_path, monkeypatch):
    from waagd_discovery import preflight
    from waagd_discovery.shared_pause import command, initialize

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    out = tmp_path / "out"
    out.mkdir(mode=0o700)
    authority = tmp_path / "control.sqlite"
    initialize(authority)
    command(authority, "resume")
    effects = []

    def collect(feeds, client):
        effects.append(("collect", os.getpid()))
        assert feeds.is_dir()
        return {"fetched": 0, "failed": 0}

    def select(feeds, now, selector):
        effects.append(("select", os.getpid()))
        return []

    monkeypatch.setattr(preflight, "collect_feeds", collect)
    monkeypatch.setattr(preflight, "choose", select)
    assert (
        preflight.cycle(
            state,
            datetime(2026, 12, 18, tzinfo=UTC),
            "preview",
            control=authority,
            out=out,
        )
        == "complete"
    )
    assert [name for name, _pid in effects] == ["collect", "select"]
    assert {pid for _name, pid in effects} == {os.getpid()}


def test_preview_admission_blocks_pause_process_until_effect_finishes(tmp_path):
    import sys
    import time

    from waagd_discovery.shared_pause import command, initialize

    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    out = tmp_path / "out"
    out.mkdir(mode=0o700)
    authority = tmp_path / "control.sqlite"
    initialize(authority)
    command(authority, "resume")
    ready = tmp_path / "effect-ready"
    release = tmp_path / "effect-release"
    script = "\n".join(
        [
            "import sys, time",
            "from pathlib import Path",
            "from datetime import UTC, datetime",
            "from waagd_discovery import preflight",
            "ready, release, state, control, out = map(Path, sys.argv[1:])",
            "def collect(feeds, client):",
            "    ready.write_text('ready')",
            "    while not release.exists(): time.sleep(0.01)",
            "preflight.collect_feeds = collect",
            "preflight.choose = lambda *args: []",
            "result = preflight.cycle(state, datetime(2026,12,18,tzinfo=UTC),",
            "                         'preview', control=control, out=out)",
            "raise SystemExit(0 if result == 'complete' else 1)",
        ]
    )
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            script,
            str(ready),
            str(release),
            str(state),
            str(authority),
            str(out),
        ],
        cwd=ROOT,
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        pause = subprocess.Popen(
            [sys.executable, "-m", "waagd_discovery.shared_pause", "pause", str(authority)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            text=True,
        )
        time.sleep(0.1)
        assert pause.poll() is None
        release.touch()
        assert child.wait(timeout=10) == 0
        assert pause.wait(timeout=10) == 0
        assert pause.stdout is not None
        assert pause.stdout.read().strip() == "not_quiesced"
        from waagd_discovery.shared_pause import command

        assert command(authority, "status") == "not_quiesced"
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_pause_after_crash_with_accepted_effect_is_not_quiesced(tmp_path):
    """A process death after acceptance must leave durable uncertainty visible."""
    import sys
    import time

    from waagd_discovery.shared_pause import command, initialize

    authority = tmp_path / "control.sqlite"
    initialize(authority)
    command(authority, "resume")
    accepted = tmp_path / "remote-accepted"
    ready = tmp_path / "effect-ready"
    script = "\n".join(
        [
            "import sys, time",
            "from pathlib import Path",
            "from waagd_discovery.shared_pause import admission",
            "authority, accepted, ready = map(Path, sys.argv[1:])",
            "with admission(authority) as allowed:",
            "    assert allowed",
            "    accepted.write_text('accepted')",
            "    ready.write_text('ready')",
            "    while True: time.sleep(1)",
        ]
    )
    owner = subprocess.Popen(
        [sys.executable, "-c", script, str(authority), str(accepted), str(ready)],
        cwd=ROOT,
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and owner.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists() and accepted.exists()
        owner.kill()
        owner.wait(timeout=10)
        assert command(authority, "pause") == "not_quiesced"
        assert accepted.read_text() == "accepted"
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait()


def test_preflight_fails_closed_for_missing_sqlite_authority(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    calls = []
    assert (
        cycle(
            state,
            datetime(2026, 12, 18, tzinfo=UTC),
            "preview",
            lambda *a, **k: calls.append(a),
            control=tmp_path / "missing.sqlite",
        )
        == "uncertain"
    )
    assert calls == []


def test_preflight_fails_closed_for_directory_sqlite_authority(tmp_path):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    authority = tmp_path / "control.sqlite"
    authority.mkdir()
    calls = []
    assert (
        cycle(
            state,
            datetime(2026, 12, 18, tzinfo=UTC),
            "preview",
            lambda *a, **k: calls.append(a),
            control=authority,
        )
        == "uncertain"
    )
    assert calls == []


def test_preflight_fails_closed_for_symlink_sqlite_authority(tmp_path):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    target = tmp_path / "control-target.sqlite"
    from waagd_discovery.shared_pause import initialize

    initialize(target)
    authority = tmp_path / "control.sqlite"
    authority.symlink_to(target)
    calls = []
    assert (
        cycle(
            state,
            datetime(2026, 12, 18, tzinfo=UTC),
            "preview",
            lambda *a, **k: calls.append(a),
            control=authority,
        )
        == "uncertain"
    )
    assert calls == []


def test_preflight_fails_closed_for_corrupt_sqlite_authority(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    authority = tmp_path / "control.sqlite"
    authority.write_bytes(b"not sqlite")
    calls = []
    assert (
        cycle(
            state,
            datetime(2026, 12, 18, tzinfo=UTC),
            "preview",
            lambda *a, **k: calls.append(a),
            control=authority,
        )
        == "uncertain"
    )
    assert calls == []
