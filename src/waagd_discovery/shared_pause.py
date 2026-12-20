"""Local shared SQLite pause authority (v1); absent state never grants work."""

from __future__ import annotations

import argparse
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from waagd_discovery.filtering import FilterPolicy
    from waagd_discovery.storage import Repository

_SCHEMA = (
    "CREATE TABLE control (id INTEGER PRIMARY KEY CHECK(id=1), "
    "format TEXT NOT NULL CHECK(format='waagd-pause-v1'), "
    "paused INTEGER NOT NULL CHECK(paused IN (0,1))) STRICT"
)
_PENDING_SCHEMA = (
    "CREATE TABLE unresolved (id TEXT PRIMARY KEY, state TEXT NOT NULL "
    "CHECK(state='uncertain')) STRICT"
)


def initialize(path: Path) -> None:
    """Create a new authority exclusively and start paused."""
    fd = path.open("xb")
    fd.close()
    try:
        with sqlite3.connect(path) as db:
            db.execute(_SCHEMA)
            db.execute(_PENDING_SCHEMA)
            db.execute("INSERT INTO control VALUES (1,'waagd-pause-v1',1)")
    except Exception:
        # Deliberately retain partial state: initializer must never silently reset it.
        raise


def _open(path: Path) -> sqlite3.Connection:
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("control authority missing or not a regular file")
    db = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def _validate(db: sqlite3.Connection) -> int:
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("invalid control integrity")
    schema = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='control'"
    ).fetchone()
    if schema is None or schema[0] != _SCHEMA:
        raise RuntimeError("unsupported control schema")
    pending_schema = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='unresolved'"
    ).fetchone()
    if pending_schema is None or pending_schema[0] != _PENDING_SCHEMA:
        raise RuntimeError("unsupported uncertainty schema")
    rows = db.execute("SELECT id, format, paused FROM control").fetchall()
    if (
        len(rows) != 1
        or rows[0]["id"] != 1
        or rows[0]["format"] != "waagd-pause-v1"
        or rows[0]["paused"] not in (0, 1)
    ):
        raise RuntimeError("invalid control identity/state")
    return int(rows[0]["paused"])


def command(path: Path, action: str) -> str:
    db = _open(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        paused = _validate(db)
        unresolved = db.execute("SELECT count(*) FROM unresolved").fetchone()[0] > 0
        if action == "pause":
            db.execute("UPDATE control SET paused=1 WHERE id=1")
        elif action == "resume" and unresolved:
            db.rollback()
            return "not_quiesced"
        elif action == "resume":
            db.execute("UPDATE control SET paused=0 WHERE id=1")
        state = paused if action == "status" else int(action == "pause")
        db.commit()
        if unresolved:
            return "not_quiesced"
        return "paused" if state else "active"
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def record_unresolved(path: Path) -> str | None:
    """Durably latch uncertainty before spawning an effectful descendant.

    Records are intentionally never cleared by this API; recovery requires an
    independently authorized reconciliation procedure.
    """
    db = _open(path)
    operation_id = secrets.token_hex(16)
    try:
        db.execute("BEGIN IMMEDIATE")
        if _validate(db) or db.execute("SELECT 1 FROM unresolved LIMIT 1").fetchone():
            db.rollback()
            return None
        db.execute("INSERT INTO unresolved(id, state) VALUES (?, 'uncertain')", (operation_id,))
        db.commit()
        return operation_id
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def admission(path: Path) -> Iterator[bool]:
    """Durably mark an effect uncertain before it can run; retain gate ownership."""
    db = _open(path)
    pending_id = secrets.token_hex(16)
    try:
        db.execute("BEGIN IMMEDIATE")
        if _validate(db):
            db.rollback()
            yield False
            return
        if db.execute("SELECT 1 FROM unresolved LIMIT 1").fetchone() is not None:
            db.rollback()
            yield False
            return
        db.execute("INSERT INTO unresolved(id, state) VALUES (?, 'uncertain')", (pending_id,))
        db.commit()
        # If pause wins this gap, the durable pending row makes pause return not_quiesced.
        # Reacquiring here ensures no effect starts after pause commits.
        db.execute("BEGIN IMMEDIATE")
        if _validate(db):
            db.execute("DELETE FROM unresolved WHERE id=?", (pending_id,))
            db.commit()
            yield False
            return
        # A callback return cannot prove descendants or remote work have ended.
        # Keep the independently committed uncertainty record until evidence exists.
        yield True
    finally:
        db.close()


def export_local_handoff(
    path: Path,
    repository: Repository,
    destination: Path,
    limit: int,
    policy: FilterPolicy,
) -> int | None:
    """Run the fixed synchronous local export and settle only its own marker."""
    from waagd_discovery.export import export_candidates
    from waagd_discovery.filtering import FilterPolicy as _FilterPolicy
    from waagd_discovery.storage import Repository as _Repository

    if not isinstance(repository, _Repository) or not isinstance(policy, _FilterPolicy):
        raise TypeError("local handoff requires repository and filter policy")
    db = _open(path)
    pending_id = secrets.token_hex(16)
    try:
        db.execute("BEGIN IMMEDIATE")
        if _validate(db) or db.execute("SELECT 1 FROM unresolved LIMIT 1").fetchone():
            db.rollback()
            return None
        db.execute("INSERT INTO unresolved(id, state) VALUES (?, 'uncertain')", (pending_id,))
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        if _validate(db):
            db.execute("DELETE FROM unresolved WHERE id=?", (pending_id,))
            db.commit()
            return None
        # This fixed implementation performs a same-directory fsync+replace only;
        # do not accept a caller callback as terminal evidence.
        count = export_candidates(repository, destination, limit, policy=policy)
        db.execute("DELETE FROM unresolved WHERE id=?", (pending_id,))
        db.commit()
        return count
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "status", "pause", "resume"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.action == "init":
        initialize(args.path)
        print("paused")
    else:
        print(command(args.path, args.action))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
