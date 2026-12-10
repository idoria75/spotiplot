"""SQL for fair shuffle: the pool of songs a context offers, and session/pick records."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from spotiplot.db.stats import _MEMBERS, _TRACK_COUNTS, _artists
from spotiplot.shuffle.engine import Candidate
from spotiplot.timeutil import to_db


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


def play_counts(conn: sqlite3.Connection, uris: list[str]) -> dict[str, int]:
    """Current all-time plays of each uri (0 if never played)."""
    if not uris:
        return {}
    marks = ",".join("?" * len(uris))
    rows = conn.execute(
        f"SELECT track_uri, COUNT(*) FROM plays WHERE outcome = 'play'"
        f" AND track_uri IN ({marks}) GROUP BY track_uri",
        uris,
    )
    counts = {uri: 0 for uri in uris}
    counts.update({r[0]: r[1] for r in rows})
    return counts


# -- writes (fair-shuffle sessions) ----------------------------------------------


def start_session(conn: sqlite3.Connection, context_uri: str, seed: int, at: datetime) -> int:
    cur = conn.execute(
        "INSERT INTO shuffle_sessions (context_uri, seed, started_at) VALUES (?, ?, ?)",
        (context_uri, seed, to_db(at)),
    )
    return int(cur.lastrowid)


def end_session(conn: sqlite3.Connection, session_id: int, at: datetime, reason: str) -> None:
    conn.execute(
        "UPDATE shuffle_sessions SET ended_at = ?, end_reason = ? WHERE id = ?",
        (to_db(at), reason, session_id),
    )


def end_open_sessions(conn: sqlite3.Connection, at: datetime) -> str | None:
    """Close sessions left open by a crash or restart. Returns their latest pick that was
    queued but not resolved (it may still be waiting in Spotify's queue), marked stale."""
    row = conn.execute(
        """
        SELECT p.id, p.track_uri FROM shuffle_picks p
        JOIN shuffle_sessions s ON s.id = p.session_id
        WHERE s.ended_at IS NULL AND p.outcome IS NULL
        ORDER BY p.id DESC LIMIT 1
        """
    ).fetchone()
    if row is not None:
        conn.execute("UPDATE shuffle_picks SET outcome = 'stale' WHERE id = ?", (row["id"],))
    conn.execute(
        "UPDATE shuffle_sessions SET ended_at = ?, end_reason = 'restart' WHERE ended_at IS NULL",
        (to_db(at),),
    )
    return row["track_uri"] if row is not None else None


def add_pick(conn: sqlite3.Connection, session_id: int, track_uri: str, at: datetime) -> int:
    cur = conn.execute(
        "INSERT INTO shuffle_picks (session_id, track_uri, queued_at) VALUES (?, ?, ?)",
        (session_id, track_uri, to_db(at)),
    )
    return int(cur.lastrowid)


def set_pick_outcome(
    conn: sqlite3.Connection, session_id: int, track_uri: str, outcome: str
) -> None:
    """Set the outcome of the session's latest unresolved pick of this song."""
    conn.execute(
        """
        UPDATE shuffle_picks SET outcome = ?
        WHERE id = (SELECT MAX(id) FROM shuffle_picks
                    WHERE session_id = ? AND track_uri = ? AND outcome IS NULL)
        """,
        (outcome, session_id, track_uri),
    )
