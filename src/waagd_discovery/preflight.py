"""Local-only feed rehearsal. Never a replacement for the operator calendar."""

import argparse
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from waagd_discovery.bridge import io


def cycle(state: Path, now: datetime, mode: str, run: Callable[..., object]) -> str:
    if mode not in {"preview", "guarded"}:
        raise ValueError("invalid selector")
    day = now.astimezone(UTC).date().isoformat()
    if (state / "PAUSE").exists():
        return "paused"
    for previous in state.glob("????-??-??"):
        marker = previous / "complete"
        if (
            previous.is_symlink()
            or marker.is_symlink()
            or not marker.is_file()
            or marker.read_bytes() != mode.encode("ascii")
            or previous.name > day
        ):
            return "uncertain"
    # Stable, exclusive claim before either network step; never rerun an uncertain day.
    claim = state / day
    try:
        claim.mkdir(mode=0o700)
    except FileExistsError:
        marker = claim / "complete"
        return (
            "complete"
            if marker.is_file() and marker.read_bytes() == mode.encode("ascii")
            else "uncertain"
        )
    directory = io.open_directory(state.resolve(), private=True)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    feeds = claim / "feeds"
    feeds.mkdir(mode=0o700)
    stage = [sys.executable, "-m", "waagd_discovery.feed_stage"]
    inputs = ["--feeds", str(feeds)]
    # Only fresh successful files are eligible. Empty inputs never invoke the model.
    run([*stage, "collect", *inputs, "--allow-source-outage"], check=True, timeout=120)
    if (state / "PAUSE").exists():
        return "uncertain"
    if mode == "guarded":
        select = [*stage, "select", "--openclaw", "/usr/local/bin/openclaw"]
    else:
        select = [
            sys.executable,
            "-m",
            "waagd_discovery.local_editorial",
            "--gateway",
            "http://gateway:8080/select",
        ]
    run([*select, *inputs, "--out", "/out"], check=True, timeout=360)
    directory = io.open_directory(claim.resolve(), private=True)
    try:
        io.atomic_write(directory, "complete", mode.encode("ascii"))
    finally:
        os.close(directory)
    return "complete"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preview", "guarded"])
    args = parser.parse_args()
    os.umask(0o077)
    state = Path("/state")
    while True:
        outcome = cycle(state, datetime.now(UTC), args.mode, subprocess.run)
        print(f"local preflight {args.mode}: {outcome}", flush=True)
        if outcome == "uncertain":
            raise SystemExit(2)
        time.sleep(300)


if __name__ == "__main__":
    main()
