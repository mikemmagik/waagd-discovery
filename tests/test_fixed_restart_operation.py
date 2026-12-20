from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

MODULE = Path(__file__).parents[1] / "operations" / "waagd-restart-scheduler.py"
spec = importlib.util.spec_from_file_location("fixed_restart", MODULE)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
ID = "a" * 64


def fake_docker(tmp_path: Path, monkeypatch, behavior: str = "success") -> Path:
    exe = tmp_path / "docker-fake"
    calls = tmp_path / "calls.jsonl"
    count_file = tmp_path / "inspect-count"
    source = f"""#!{sys.executable}
import json, pathlib, sys, time
args = sys.argv[1:]
with open({str(calls)!r}, "a") as f: f.write(json.dumps(args) + "\\n")
cmd = args[args.index("--host") + 2]
if cmd == "ps":
    result = {ID!r}
    if {behavior!r} == "ambiguous": result += "\\n" + {ID!r}
    if {behavior!r} == "zero": result = ""
    print(result)
elif cmd == "inspect":
    p = pathlib.Path({str(count_file)!r})
    n = int(p.read_text()) + 1 if p.exists() else 1
    p.write_text(str(n))
    labels = {{"com.docker.compose.project": "waagd-discovery",
              "com.docker.compose.service": "scheduler"}}
    if {behavior!r} == "wrong-label":
        labels["com.docker.compose.service"] = "other"
    state = {{"Running": True}}
    if {behavior!r} == "stopped": state["Running"] = False
    if {behavior!r} == "missing-running": state = {{}}
    full = {{"Id": {ID!r}, "Config": {{"Labels": labels}}, "State": state,
            "Irrelevant": "x" * 5200}}
    fmt = args[args.index("--format") + 1]
    if fmt == "{{json .}}":
        print(json.dumps(full))
    else:
        print(json.dumps(full["Id"]), json.dumps(labels), json.dumps(state["Running"]))
elif cmd == "restart":
    if {behavior!r} == "restart-fail": sys.exit(9)
    if {behavior!r} == "overflow": sys.stdout.write("x" * 1000000); sys.stdout.flush()
    if {behavior!r} == "timeout": time.sleep(5)
"""
    exe.write_text(source)
    exe.chmod(0o700)
    monkeypatch.setattr(mod, "DOCKER", str(exe))
    monkeypatch.setattr(mod, "_validate_docker_binary", lambda: None)
    monkeypatch.setattr(mod, "_socket_for_current_user", lambda: Path("/fixture/docker.sock"))
    return calls


def calls_from(path: Path) -> list[list[str]]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_fixed_target_success_uses_exactly_one_restart(tmp_path, monkeypatch) -> None:
    calls_file = fake_docker(tmp_path, monkeypatch)
    mod.restart()
    calls = calls_from(calls_file)
    actions = [c[c.index("--host") + 2] for c in calls]
    assert actions == ["ps", "inspect", "restart"]
    assert calls[1][calls[1].index("--format") + 1] == (
        "{{json .Id}} {{json .Config.Labels}} {{json .State.Running}}"
    )
    assert calls[-1][-1] == ID
    assert calls[-1][calls[-1].index("--time") + 1] == "10"
    assert calls[0][0:2] == ["--host", "unix:///fixture/docker.sock"]
    assert "label=com.docker.compose.project=waagd-discovery" in calls[0]
    assert "label=com.docker.compose.service=scheduler" in calls[0]


@pytest.mark.parametrize(
    "behavior", ["ambiguous", "zero", "wrong-label", "stopped", "missing-running"]
)
def test_ambiguous_or_wrong_identity_never_restarts(tmp_path, monkeypatch, behavior) -> None:
    calls_file = fake_docker(tmp_path, monkeypatch, behavior)
    with pytest.raises(mod.RestartError):
        mod.restart()
    assert all(c[c.index("--host") + 2] != "restart" for c in calls_from(calls_file))


@pytest.mark.parametrize("value", ["a", "a" * 63, "a" * 65, "A" * 64, "g" * 64])
def test_full_container_id_validation(value: str) -> None:
    assert not mod._valid_full_id(value)


def test_restart_failure_does_not_claim_success(tmp_path, monkeypatch) -> None:
    calls_file = fake_docker(tmp_path, monkeypatch, "restart-fail")
    with pytest.raises(mod.RestartError, match="command failed"):
        mod.restart()
    assert calls_from(calls_file)[-1][-1] == ID


def test_output_limit_is_enforced_during_subprocess(tmp_path, monkeypatch) -> None:
    fake_docker(tmp_path, monkeypatch, "overflow")
    with pytest.raises(mod.RestartError, match="output exceeded"):
        mod.restart()


def test_timeout_is_unknown_not_success(tmp_path, monkeypatch) -> None:
    fake_docker(tmp_path, monkeypatch, "timeout")
    monkeypatch.setattr(mod, "TIMEOUT_SECONDS", 0.25)
    with pytest.raises(mod.RestartError, match="outcome unknown"):
        mod.restart()


def test_main_rejects_arbitrary_arguments(monkeypatch, capsys) -> None:
    monkeypatch.setattr(mod.sys, "argv", [str(MODULE), "anything"])
    assert mod.main() == 2
    assert "accepts no arguments" in capsys.readouterr().err


def test_trusted_path_rejects_symlink_and_shared_writable_directory(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    link = private / "link"
    link.symlink_to(private, target_is_directory=True)
    assert not mod._trusted_path(link, mod.os.getuid())

    shared = private / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    assert not mod._trusted_path(shared, mod.os.getuid())


def test_missing_socket_and_unsafe_socket_parent_fail_closed(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    home.chmod(0o700)
    (home / ".docker").mkdir(mode=0o700)
    (home / ".docker").chmod(0o700)
    run = home / ".docker" / "run"
    run.mkdir(mode=0o700)
    run.chmod(0o700)
    monkeypatch.setattr(mod.pwd, "getpwuid", lambda uid: type("PW", (), {"pw_dir": str(home)})())
    monkeypatch.setattr(mod.os, "getuid", lambda: 12345)
    monkeypatch.setattr(mod, "_trusted_path", lambda path, uid: True)
    with pytest.raises(mod.RestartError, match="socket unavailable"):
        mod._socket_for_current_user()

    monkeypatch.setattr(mod, "_trusted_path", lambda path, uid: False)
    with pytest.raises(mod.RestartError, match="path is not trusted"):
        mod._socket_for_current_user()


@pytest.mark.parametrize("unsafe_component", ["symlink", "shared-writable"])
def test_socket_path_real_trust_policy_rejects_unsafe_component(
    tmp_path: Path, monkeypatch, unsafe_component: str
) -> None:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    home.chmod(0o700)
    docker = home / ".docker"
    if unsafe_component == "symlink":
        actual = home / "actual"
        actual.mkdir(mode=0o700)
        actual.chmod(0o700)
        docker.symlink_to(actual, target_is_directory=True)
    else:
        docker.mkdir(mode=0o777)
        docker.chmod(0o777)
    monkeypatch.setattr(mod.pwd, "getpwuid", lambda uid: type("PW", (), {"pw_dir": str(home)})())
    monkeypatch.setattr(mod.os, "getuid", lambda: home.stat().st_uid)
    with pytest.raises(mod.RestartError, match="path is not trusted"):
        mod._socket_for_current_user()


def test_fixed_docker_executable_missing_or_unsafe_fails_closed(
    tmp_path: Path, monkeypatch
) -> None:
    exe = tmp_path / "docker"
    monkeypatch.setattr(mod, "DOCKER", str(exe))
    monkeypatch.setattr(mod.os, "getuid", lambda: mod.os.stat(tmp_path).st_uid)
    with pytest.raises(mod.RestartError, match="executable unavailable"):
        mod._validate_docker_binary()

    exe.write_text("not executed")
    exe.chmod(0o700)
    tmp_path.chmod(0o777)
    with pytest.raises(mod.RestartError, match="not trusted"):
        mod._validate_docker_binary()
