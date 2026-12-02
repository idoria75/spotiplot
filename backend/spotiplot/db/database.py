from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from importlib import resources
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the database, enable WAL, and apply pending migrations."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: autocommit; multi-statement writes use transaction().
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.create_function("local_ts", 2, local_ts, deterministic=True)
    migrate(conn)
    return conn


@lru_cache(maxsize=16)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def local_ts(ts: str | None, tz: str) -> str | None:
    """SQL function local_ts(utc_text, 'Europe/Madrid') -> 'YYYY-MM-DD HH:MM:SS' local time.

    SQLite only knows UTC and fixed offsets; this one follows DST, so day and hour
    buckets are right all year. The result works with SQLite's date functions.
    """
    if ts is None:
        return None
    return datetime.fromisoformat(ts).astimezone(_zone(tz)).strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Apply every migrations/NNN_*.sql not yet recorded, in name order."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    folder = resources.files("spotiplot.db") / "migrations"
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    done = []
    for f in files:
        version = f.name.removesuffix(".sql")
        if version in applied:
            continue
        script = (
            "BEGIN;\n"
            + f.read_text(encoding="utf-8")
            + "\nINSERT INTO schema_migrations (version, applied_at)"
            + f" VALUES ('{version}', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        log.info("Applied migration %s", version)
        done.append(version)
    return done
