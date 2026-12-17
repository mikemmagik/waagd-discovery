"""Daily UTC scheduler with a durable date marker and safe hold."""

import datetime as dt
import importlib.util
import os
import subprocess
import sys
import time
from email.utils import format_datetime
from pathlib import Path

FEEDS = Path("/feeds")
OUT = Path("/out")
STATE = Path("/state/last-run-date")
CLI = [
    sys.executable,
    "-m",
    "waagd_discovery.local_editorial",
    "--feeds",
    str(FEEDS),
    "--out",
    str(OUT),
    "--gateway",
    "http://gateway:8080/select",
]


def prepare_fixtures():
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    template = Path("/fixture-input/onion.xml.in").read_text(encoding="utf8")
    (FEEDS / "onion.xml").write_text(
        template.replace("__UTC_RFC2822__", format_datetime(now)), encoding="utf8"
    )
    empty = (
        "<?xml version='1.0'?><rss version='2.0'><channel>"
        "<title>Empty offline fixture</title></channel></rss>"
    )
    for name in ("beaverton", "mash"):
        (FEEDS / f"{name}.xml").write_text(empty, encoding="utf8")


def init_db():
    config = Path("/state/sources.yaml")
    config.write_text(
        "sources:\n"
        "  - id: fixture_news\n"
        "    name: Offline news fixture\n"
        "    type: rss\n"
        "    url: https://fixtures.invalid/news.xml\n"
        "    enabled: true\n",
        encoding="utf8",
    )
    subprocess.run(
        [
            "waagd-discovery",
            "--db",
            "/data/discovery.sqlite3",
            "--sources",
            str(config),
            "init-db",
        ],
        check=True,
    )


def run_cycle():
    if importlib.util.find_spec("waagd_discovery.local_editorial") is None:
        print("SAFE_HOLD: local_editorial integration module is absent", flush=True)
        return False
    stamp = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    tmp = STATE.with_suffix(".tmp")
    prepare_fixtures()
    subprocess.run(CLI, check=True, timeout=90)
    tmp.write_text(stamp + "\n", encoding="ascii")
    os.replace(tmp, STATE)
    return True


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    Path("/state").mkdir(exist_ok=True)
    FEEDS.mkdir(exist_ok=True)
    init_db()
    today = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    last = STATE.read_text().strip() if STATE.exists() else ""
    if last != today:
        run_cycle()
    while True:
        now = dt.datetime.now(dt.UTC)
        last = STATE.read_text().strip() if STATE.exists() else ""
        if now.hour == 0 and last != now.strftime("%Y-%m-%d"):
            run_cycle()
        time.sleep(60)
