from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from spotiplot.db.database import transaction
from spotiplot.spotify.models import EpisodeInfo, ShuffleState, TrackInfo
from spotiplot.timeutil import from_db, to_db


def upsert_track(conn: sqlite3.Connection, track: TrackInfo, seen_at: datetime) -> None:
    conn.execute(
        """
        INSERT INTO tracks (uri, title, artists, album, album_uri, duration_ms, first_seen_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (uri) DO UPDATE SET
            title = excluded.title,
            artists = excluded.artists,
            album = excluded.album,
            album_uri = excluded.album_uri,
            duration_ms = excluded.duration_ms
        """,
        (
            track.uri,
            track.title,
            json.dumps([{"name": a.name, "uri": a.uri} for a in track.artists]),
            track.album,
            track.album_uri,
            track.duration_ms,
            to_db(seen_at),
        ),
    )


def record_play(
    conn: sqlite3.Connection,
    *,
    track: TrackInfo,
    started_at: datetime,
    ended_at: datetime | None,
    played_ms: int | None,
    outcome: str,
    context_uri: str | None,
    context_type: str | None,
    shuffle_state: ShuffleState | None,
    source: str = "organic",
    session_id: int | None = None,
) -> int:
    with transaction(conn):
        upsert_track(conn, track, seen_at=started_at)
        cur = conn.execute(
            """
            INSERT INTO plays (track_uri, started_at, ended_at, played_ms, outcome,
                               context_uri, context_type, shuffle_state, source, session_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                track.uri,
                to_db(started_at),
                to_db(ended_at) if ended_at else None,
                played_ms,
                outcome,
                context_uri,
                context_type,
                shuffle_state,
                source,
                session_id,
            ),
        )
        return int(cur.lastrowid)


def record_episode_listen(
    conn: sqlite3.Connection,
    *,
    episode: EpisodeInfo,
    started_at: datetime,
    ended_at: datetime,
    listened_ms: int,
) -> int:
    seen = to_db(started_at)
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO shows (uri, name, publisher, first_seen_at) VALUES (?, ?, ?, ?)
            ON CONFLICT (uri) DO UPDATE SET name = excluded.name, publisher = excluded.publisher
            """,
            (episode.show_uri, episode.show_name, episode.publisher, seen),
        )
        conn.execute(
            """
            INSERT INTO episodes (uri, show_uri, title, duration_ms, first_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (uri) DO UPDATE SET
                show_uri = excluded.show_uri,
                title = excluded.title,
                duration_ms = excluded.duration_ms
            """,
            (episode.uri, episode.show_uri, episode.title, episode.duration_ms, seen),
        )
        cur = conn.execute(
            "INSERT INTO episode_listens (episode_uri, started_at, ended_at, listened_ms)"
            " VALUES (?, ?, ?, ?)",
            (episode.uri, seen, to_db(ended_at), listened_ms),
        )
        return int(cur.lastrowid)


def latest_play_started_at(conn: sqlite3.Connection) -> datetime | None:
    row = conn.execute("SELECT MAX(started_at) FROM plays").fetchone()
    return from_db(row[0]) if row and row[0] else None


def play_exists_between(
    conn: sqlite3.Connection, track_uri: str, start: datetime, end: datetime
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM plays WHERE track_uri = ? AND started_at BETWEEN ? AND ? LIMIT 1",
        (track_uri, to_db(start), to_db(end)),
    ).fetchone()
    return row is not None


def play_counts(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE outcome = 'play') AS plays,
            COUNT(*) FILTER (WHERE outcome = 'skip') AS skips,
            COUNT(DISTINCT track_uri) AS tracks,
            MIN(started_at) AS first_play_at,
            MAX(started_at) AS last_play_at
        FROM plays
        """
    ).fetchone()
    return dict(row)


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
