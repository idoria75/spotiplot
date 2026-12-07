"""SQL for synced contexts (playlists, Liked Songs, albums) and their track lists."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime

from spotiplot.db.database import transaction
from spotiplot.db.repo import upsert_track
from spotiplot.spotify.models import TrackInfo
from spotiplot.timeutil import to_db


def save_context(
    conn: sqlite3.Connection,
    *,
    uri: str,
    type: str,
    name: str,
    snapshot_id: str | None,
    tracks: Sequence[TrackInfo],
    synced_at: datetime,
    complete: bool = True,
    track_total: int | None = None,
    owner_name: str | None = None,
) -> None:
    """Replace a context's track list in one transaction.

    complete=False stores an "observed" context: metadata only, no track list (its songs
    are then known only from plays made in it).
    """
    if complete and track_total is None:
        track_total = len(tracks)
    with transaction(conn):
        for track in {t.uri: t for t in tracks}.values():
            upsert_track(conn, track, seen_at=synced_at)
        conn.execute(
            """
            INSERT INTO contexts
                (uri, type, name, snapshot_id, synced_at, complete, track_total, owner_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (uri) DO UPDATE SET
                type = excluded.type,
                name = excluded.name,
                snapshot_id = excluded.snapshot_id,
                synced_at = excluded.synced_at,
                complete = excluded.complete,
                track_total = excluded.track_total,
                owner_name = excluded.owner_name
            """,
            (
                uri,
                type,
                name,
                snapshot_id,
                to_db(synced_at),
                int(complete),
                track_total,
                owner_name,
            ),
        )
        conn.execute("DELETE FROM context_tracks WHERE context_uri = ?", (uri,))
        conn.executemany(
            "INSERT INTO context_tracks (context_uri, position, track_uri) VALUES (?, ?, ?)",
            [(uri, pos, t.uri) for pos, t in enumerate(tracks)],
        )


def rename_context(conn: sqlite3.Connection, uri: str, name: str, synced_at: datetime) -> None:
    conn.execute(
        "UPDATE contexts SET name = ?, synced_at = ? WHERE uri = ?",
        (name, to_db(synced_at), uri),
    )


def context_snapshots(conn: sqlite3.Connection, type: str) -> dict[str, str | None]:
    """Change markers of the fully synced contexts of one type (observed ones excluded)."""
    rows = conn.execute(
        "SELECT uri, snapshot_id FROM contexts WHERE type = ? AND complete = 1", (type,)
    )
    return {r["uri"]: r["snapshot_id"] for r in rows}


def delete_contexts_except(conn: sqlite3.Connection, type: str, keep: Iterable[str]) -> int:
    """Drop fully synced contexts of `type` no longer in the library (e.g. unfollowed
    playlists). Observed contexts stay: they came from listening, not from the library."""
    keep = set(keep)
    stale = [uri for uri in context_snapshots(conn, type) if uri not in keep]
    with transaction(conn):
        for uri in stale:
            conn.execute("DELETE FROM contexts WHERE uri = ?", (uri,))
    return len(stale)


def unsynced_album_contexts(conn: sqlite3.Connection, limit: int) -> list[str]:
    """Albums that were played as a context but whose track list isn't stored yet."""
    rows = conn.execute(
        """
        SELECT p.context_uri
        FROM plays p
        WHERE p.context_type = 'album' AND p.context_uri LIKE 'spotify:album:%'
          AND NOT EXISTS (SELECT 1 FROM contexts c WHERE c.uri = p.context_uri)
        GROUP BY p.context_uri
        ORDER BY MAX(p.started_at) DESC
        LIMIT ?
        """,
        (limit,),
    )
    return [r[0] for r in rows]


def observed_playlist_candidates(
    conn: sqlite3.Connection, *, stale_before: datetime, limit: int
) -> list[str]:
    """Playlists played as a context that need (re)fetching: never stored, or observed
    ones last refreshed before `stale_before`. Most recently played first."""
    rows = conn.execute(
        """
        SELECT p.context_uri
        FROM plays p
        LEFT JOIN contexts c ON c.uri = p.context_uri
        WHERE p.context_type = 'playlist' AND p.context_uri LIKE 'spotify:playlist:%'
          AND (c.uri IS NULL OR (c.complete = 0 AND c.synced_at < ?))
        GROUP BY p.context_uri
        ORDER BY MAX(p.started_at) DESC
        LIMIT ?
        """,
        (to_db(stale_before), limit),
    )
    return [r[0] for r in rows]


def is_known_context(conn: sqlite3.Connection, uri: str) -> bool:
    return conn.execute("SELECT 1 FROM contexts WHERE uri = ?", (uri,)).fetchone() is not None
