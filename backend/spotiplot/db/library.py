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
) -> None:
    """Replace a context's track list in one transaction."""
    with transaction(conn):
        for track in {t.uri: t for t in tracks}.values():
            upsert_track(conn, track, seen_at=synced_at)
        conn.execute(
            """
            INSERT INTO contexts (uri, type, name, snapshot_id, synced_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (uri) DO UPDATE SET
                type = excluded.type,
                name = excluded.name,
                snapshot_id = excluded.snapshot_id,
                synced_at = excluded.synced_at
            """,
            (uri, type, name, snapshot_id, to_db(synced_at)),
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
    rows = conn.execute("SELECT uri, snapshot_id FROM contexts WHERE type = ?", (type,))
    return {r["uri"]: r["snapshot_id"] for r in rows}


def delete_contexts_except(conn: sqlite3.Connection, type: str, keep: Iterable[str]) -> int:
    """Drop contexts of `type` that are no longer in the library (e.g. unfollowed playlists)."""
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
