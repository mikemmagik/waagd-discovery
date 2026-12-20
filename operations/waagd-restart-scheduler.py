#!/usr/bin/env python3
"""Fixed, bounded restart for the future local WAAGD scheduler.

Install only after host-specific Docker Desktop and Python requirements are
verified. The executable accepts no arguments and never uses a shell.
"""

from __future__ import annotations

import json
import os
import pwd
import selectors
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

DOCKER = "/usr/local/bin/docker"
PROJECT = "waagd-discovery"
SERVICE = "scheduler"
TIMEOUT_SECONDS = 15
OPERATION_BUDGET_SECONDS = 45
MAX_STREAM_BYTES = 4096
FULL_CONTAINER_ID_LENGTH = 64


class RestartError(Exception):
    """Safe operator-facing failure without Docker output leakage."""


def _trusted_path(path: Path, uid: int) -> bool:
    """Require a non-symlink path chain owned by root/uid, not shared-writable."""
    try:
        current = Path(path.anchor)
        for part in path.parts[1:]:
            current /= part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid not in (0, uid):
                return False
            if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                return False
        return True
    except OSError:
        return False


def _socket_for_current_user() -> Path:
    try:
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (KeyError, OSError) as exc:
        raise RestartError("Service account home unavailable; refusing") from exc
    sock = home / ".docker" / "run" / "docker.sock"
    uid = os.getuid()
    if not _trusted_path(sock.parent, uid):
        raise RestartError("Docker socket path is not trusted; refusing")
    try:
        info = sock.lstat()
    except OSError as exc:
        raise RestartError("Host-local Docker Desktop socket unavailable; refusing") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISSOCK(info.st_mode):
        raise RestartError("Docker endpoint is not the expected local Unix socket")
    if info.st_uid not in (0, uid):
        raise RestartError("Docker socket owner is unexpected; refusing")
    return sock


def _validate_docker_binary() -> None:
    path = Path(DOCKER)
    uid = os.getuid()
    try:
        info = path.lstat()
    except OSError as exc:
        raise RestartError("Fixed Docker executable unavailable; refusing") from exc
    if (
        not _trusted_path(path, uid)
        or not stat.S_ISREG(info.st_mode)
        or not info.st_mode & stat.S_IXUSR
    ):
        raise RestartError("Fixed Docker executable path is not trusted; refusing")


def _run(argv: list[str], timeout_seconds: float = TIMEOUT_SECONDS) -> bytes:
    """Run fixed argv while enforcing time and per-stream byte caps in-flight."""
    _validate_docker_binary()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            start_new_session=True,
            env={"PATH": "/usr/bin:/bin", "HOME": pwd.getpwuid(os.getuid()).pw_dir},
        )
    except OSError as exc:
        raise RestartError("Docker command unavailable; no restart confirmation") from exc

    assert proc.stdout is not None and proc.stderr is not None
    selector = selectors.DefaultSelector()
    out_fd, err_fd = proc.stdout.fileno(), proc.stderr.fileno()
    chunks: dict[int, bytearray] = {out_fd: bytearray(), err_fd: bytearray()}
    streams = {out_fd: proc.stdout, err_fd: proc.stderr}
    for fd, stream in streams.items():
        os.set_blocking(fd, False)
        selector.register(stream, selectors.EVENT_READ, fd)
    deadline = time.monotonic() + timeout_seconds
    overflow = timed_out = False
    try:
        while selector.get_map() or proc.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            for key, _ in selector.select(min(remaining, 0.2)):
                fd = key.data
                try:
                    data = os.read(fd, 1024)
                except BlockingIOError:
                    continue
                if not data:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                chunks[fd].extend(data)
                if len(chunks[fd]) > MAX_STREAM_BYTES:
                    overflow = True
                    break
            if overflow:
                break
    finally:
        selector.close()
    if timed_out or overflow:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        if timed_out:
            raise RestartError("Docker timed out; outcome unknown; do not retry automatically")
        raise RestartError("Docker output exceeded safety limit; refusing")
    code = proc.wait()
    if code != 0:
        raise RestartError("Docker command failed; no restart confirmation")
    if chunks[err_fd]:
        # Do not expose arbitrary stderr. Treat stderr as an error even with zero exit.
        raise RestartError("Docker returned unexpected stderr; refusing")
    return bytes(chunks[out_fd])


def _valid_full_id(value: str) -> bool:
    return len(value) == FULL_CONTAINER_ID_LENGTH and all(ch in "0123456789abcdef" for ch in value)


def _labels() -> list[str]:
    return [
        "--filter",
        f"label=com.docker.compose.project={PROJECT}",
        "--filter",
        f"label=com.docker.compose.service={SERVICE}",
    ]


def _inspect(endpoint: str, target: str, timeout_seconds: float) -> dict[str, object]:
    raw = _run(
        [
            DOCKER,
            "--host",
            endpoint,
            "inspect",
            "--type",
            "container",
            "--format",
            "{{json .Id}} {{json .Config.Labels}} {{json .State.Running}}",
            target,
        ],
        timeout_seconds,
    )
    try:
        text = raw.decode("utf-8")
        decoder = json.JSONDecoder()
        values: list[object] = []
        offset = 0
        for _ in range(3):
            while offset < len(text) and text[offset].isspace():
                offset += 1
            value, offset = decoder.raw_decode(text, offset)
            values.append(value)
        if text[offset:].strip() or not isinstance(values[0], str):
            raise ValueError
        return {
            "Id": values[0],
            "Config": {"Labels": values[1]},
            "State": {"Running": values[2]},
        }
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RestartError("Docker identity response invalid; refusing") from exc


def _matching_ids(endpoint: str, timeout_seconds: float) -> list[str]:
    raw = _run(
        [DOCKER, "--host", endpoint, "ps", "--no-trunc", "--quiet", *_labels()],
        timeout_seconds,
    )
    try:
        ids = raw.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise RestartError("Docker identity response invalid; refusing") from exc
    if any(not _valid_full_id(item) for item in ids):
        raise RestartError("Docker returned malformed container identity; refusing")
    return ids


def _has_target_labels(data: dict[str, object]) -> bool:
    config = data.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    return (
        isinstance(labels, dict)
        and labels.get("com.docker.compose.project") == PROJECT
        and labels.get("com.docker.compose.service") == SERVICE
    )


def restart() -> None:
    """Use at most three bounded Docker stages for one fixed target."""
    started = time.monotonic()

    def remaining_stage_budget() -> float:
        remaining = OPERATION_BUDGET_SECONDS - (time.monotonic() - started)
        if remaining <= 0:
            raise RestartError("Operation budget exhausted; no automatic retry")
        return min(TIMEOUT_SECONDS, remaining)

    sock = _socket_for_current_user()
    endpoint = "unix://" + str(sock)
    ids = _matching_ids(endpoint, remaining_stage_budget())
    if len(ids) != 1:
        raise RestartError("Expected exactly one running target; refusing")
    target = ids[0]
    # This inspection is the final identity check immediately before restart.
    # Docker offers no atomic label-check-and-restart primitive; replacement after
    # this check remains an operator-managed race under the trusted-daemon model.
    checked = _inspect(endpoint, target, remaining_stage_budget())
    state = checked.get("State")
    if (
        checked.get("Id") != target
        or not _has_target_labels(checked)
        or not isinstance(state, dict)
        or state.get("Running") is not True
    ):
        raise RestartError("Container identity or labels mismatch; refusing")
    _run(
        [DOCKER, "--host", endpoint, "restart", "--time", "10", target],
        remaining_stage_budget(),
    )


def main() -> int:
    if len(sys.argv) != 1:
        print("Refusing: this operation accepts no arguments", file=sys.stderr)
        return 2
    try:
        restart()
    except RestartError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("Restart command completed; application health is not verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
