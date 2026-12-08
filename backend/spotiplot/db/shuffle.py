"""Read-only SQL for fair shuffle: the pool of songs a context offers."""

from __future__ import annotations

import sqlite3
from typing import Any

from spotiplot.db.stats import _MEMBERS, _TRACK_COUNTS, _artists
from spotiplot.shuffle.engine import Candidate


def pool(conn: sqlite3.Connection, context_uri: str) -> list[Candidate]:
    """The context's songs with their global play counts (all time, from anywhere).

    For complete contexts that's the stored track list; for observed ones (other people's
    playlists) the songs heard in them so far. Unknown context: empty.
    """
    rows = conn.execute(
        f"""
        WITH {_TRACK_COUNTS}, {_MEMBERS}
        SELECT m.track_uri, COALESCE(n.plays, 0) AS plays
        FROM members m
        JOIN contexts c ON c.uri = m.context_uri
        LEFT JOIN counts n ON n.track_uri = m.track_uri
        WHERE m.context_uri = ?
        ORDER BY m.track_uri
        """,
        (context_uri,),
    )
    return [Candidate(uri=r["track_uri"], plays=r["plays"]) for r in rows]


def context(conn: sqlite3.Connection, uri: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT uri, type, name, complete FROM contexts WHERE uri = ?", (uri,)
    ).fetchone()
    if row is None:
        return None
    return {**dict(row), "complete": bool(row["complete"])}


def track_details(conn: sqlite3.Connection, uris: list[str]) -> dict[str, dict[str, Any]]:
    """Title, artists and album for each uri."""
    if not uris:
        return {}
    marks = ",".join("?" * len(uris))
    rows = conn.execute(
        f"SELECT uri, title, artists, album FROM tracks WHERE uri IN ({marks})", uris
    )
    return {
        r["uri"]: {"name": r["title"], "artists": _artists(r["artists"]), "album": r["album"]}
        for r in rows
    }
