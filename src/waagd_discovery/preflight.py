"""Local-only feed rehearsal. Never a replacement for the operator calendar."""

import argparse
import os
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from waagd_discovery.bridge import io
from waagd_discovery.feed_stage import collect as collect_feeds
from waagd_discovery.http import HttpClient
from waagd_discovery.local_editorial import LOCAL_GATEWAY, _local_select, choose
from waagd_discovery.models import HttpSettings
from waagd_discovery.shared_pause import admission


def _cycle_unlocked(
    state: Path,
    now: datetime,
    mode: str,
    run: Callable[..., object] | None,
    *,
    control: Path,
    out: Path,
) -> str:
    if mode not in {"preview", "guarded"}:
        raise ValueError("invalid selector")
    if not control.is_dir() and not control.is_file():
        return "uncertain"
    # A parent-held SQLite transaction cannot contain a child that survives its owner.
    if control.is_file() and (mode == "guarded" or run is not None):
        return "uncertain"
    day = now.astimezone(UTC).date().isoformat()
    if control.is_dir() and (control / "PAUSE").exists():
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
    # Preview effects stay in this admission-owning process; the daily claim survives a crash.
    if mode == "preview" and run is None:
        with HttpClient(HttpSettings(max_redirects=0, retries=0)) as client:
            collect_feeds(feeds, client)
        selected = choose(feeds, now, _local_select)
        output = io.open_directory(out.absolute(), private=True)
        try:
            for card in selected:
                name = card["intent_id"] + ".json"
                try:
                    io.read_file(output, name, 16_384, private=True)
                except FileNotFoundError:
                    io.atomic_write(output, name, io.encode(card))
        finally:
            os.close(output)
    else:
        runner = run or subprocess.run
        # Only fresh successful files are eligible. Empty inputs never invoke the model.
        runner([*stage, "collect", *inputs, "--allow-source-outage"], check=True, timeout=120)
        if control.is_dir() and (control / "PAUSE").exists():
            return "uncertain"
        if mode == "guarded":
            select = [*stage, "select", "--openclaw", "/usr/local/bin/openclaw"]
        else:
            select = [
                sys.executable,
                "-m",
                "waagd_discovery.local_editorial",
                "--gateway",
                LOCAL_GATEWAY,
            ]
        runner([*select, *inputs, "--out", "/out"], check=True, timeout=360)
    directory = io.open_directory(claim.resolve(), private=True)
    try:
        io.atomic_write(directory, "complete", mode.encode("ascii"))
    finally:
        os.close(directory)
    return "complete"


def cycle(
    state: Path,
    now: datetime,
    mode: str,
    run: Callable[..., object] | None = None,
    *,
    control: Path | None = None,
    out: Path = Path("/out"),
) -> str:
    authority = control if control is not None else state
    if control is not None:
        try:
            info = authority.lstat()
        except OSError:
            return "uncertain"
        if not stat.S_ISREG(info.st_mode):
            return "uncertain"
        try:
            with admission(authority) as allowed:
                if not allowed:
                    return "paused"
                return _cycle_unlocked(state, now, mode, run, control=authority, out=out)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            return "uncertain"
    if authority.is_file():
        try:
            with admission(authority) as allowed:
                if not allowed:
                    return "paused"
                return _cycle_unlocked(state, now, mode, run, control=authority, out=out)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            return "uncertain"
    return _cycle_unlocked(state, now, mode, run, control=authority, out=out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preview", "guarded"])
    args = parser.parse_args()
    os.umask(0o077)
    state = Path("/state")
    while True:
        outcome = cycle(
            state,
            datetime.now(UTC),
            args.mode,
            control=Path("/control/control.sqlite"),
        )
        print(f"local preflight {args.mode}: {outcome}", flush=True)
        if outcome == "uncertain":
            raise SystemExit(2)
        time.sleep(300)


if __name__ == "__main__":
    main()
