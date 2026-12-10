"""Read-only SQL behind /api/stats and /api/contexts.

Conventions:
- A "play" is a row with outcome = 'play' (more than half heard); skips are counted apart.
- Listening time is played_ms, or the track's duration for backfilled plays (NULL played_ms).
- Every query takes a Range: a half-open UTC interval on started_at plus the time zone
  that day/hour buckets use (through the local_ts() SQL function, see database.py).
- Play counts in contexts are global per song: a play anywhere counts.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

LISTENED = "COALESCE(p.played_ms, t.duration_ms)"
IN_RANGE = "p.started_at >= :start AND p.started_at < :end"


@dataclass(frozen=True)
class Range:
    start: str | None = None  # UTC text, inclusive
    end: str | None = None  # UTC text, exclusive
    tz: str = "UTC"

    @property
    def params(self) -> dict[str, str]:
        # '~' sorts after every timestamp, '' before: an open end matches everything.
        return {"start": self.start or "", "end": self.end or "~", "tz": self.tz}


def _rate(skips: int, plays: int) -> float | None:
    total = skips + plays
    return round(skips / total, 4) if total else None


def overview(conn: sqlite3.Connection, r: Range) -> dict[str, Any]:
    row = conn.execute(
        f"""
        SELECT
            COUNT(*) FILTER (WHERE p.outcome = 'play') AS plays,
            COUNT(*) FILTER (WHERE p.outcome = 'skip') AS skips,
            COALESCE(SUM({LISTENED}), 0) AS listening_ms,
            COUNT(DISTINCT p.track_uri) AS tracks,
            COUNT(DISTINCT t.album_uri) AS albums,
            MIN(p.started_at) AS first_play_at,
            MAX(p.started_at) AS last_play_at
        FROM plays p JOIN tracks t ON t.uri = p.track_uri
        WHERE {IN_RANGE}
        """,
        r.params,
    ).fetchone()
    artists = conn.execute(
        f"""
        SELECT COUNT(DISTINCT COALESCE(a.value ->> 'uri', a.value ->> 'name'))
        FROM plays p JOIN tracks t ON t.uri = p.track_uri, json_each(t.artists) a
        WHERE {IN_RANGE}
        """,
        r.params,
    ).fetchone()[0]
    since = conn.execute("SELECT MIN(started_at) FROM plays").fetchone()[0]
    out = dict(row)
    out["artists"] = artists
    out["skip_rate"] = _rate(out["skips"], out["plays"])
    out["tracking_since"] = since
    return out


TopBy = Literal["track", "artist", "album"]


def top(conn: sqlite3.Connection, r: Range, by: TopBy, limit: int) -> list[dict[str, Any]]:
    counts = f"""
        COUNT(*) FILTER (WHERE p.outcome = 'play') AS plays,
        COUNT(*) FILTER (WHERE p.outcome = 'skip') AS skips,
        COALESCE(SUM({LISTENED}), 0) AS listening_ms
    """
    if by == "track":
        sql = f"""
            SELECT t.uri, t.title AS name, t.artists, t.album, t.album_uri, {counts}
            FROM plays p JOIN tracks t ON t.uri = p.track_uri
            WHERE {IN_RANGE}
            GROUP BY t.uri
        """
    elif by == "artist":
        sql = f"""
            SELECT a.value ->> 'uri' AS uri, a.value ->> 'name' AS name, {counts}
            FROM plays p JOIN tracks t ON t.uri = p.track_uri, json_each(t.artists) a
            WHERE {IN_RANGE}
            GROUP BY COALESCE(a.value ->> 'uri', a.value ->> 'name')
        """
    else:
        # The album's artists aren't stored; one of its tracks' artist lists stands in.
        sql = f"""
            SELECT t.album_uri AS uri, t.album AS name, MAX(t.artists) AS artists, {counts}
            FROM plays p JOIN tracks t ON t.uri = p.track_uri
            WHERE {IN_RANGE} AND t.album <> ''
            GROUP BY COALESCE(t.album_uri, t.album)
        """
    sql += " HAVING plays > 0 ORDER BY plays DESC, listening_ms DESC, name LIMIT :limit"
    rows = conn.execute(sql, {**r.params, "limit": limit})
    out = []
    for row in rows:
        item = dict(row)
        if "artists" in item:
            item["artists"] = _artists(item["artists"])
        out.append(item)
    return out


Bucket = Literal["day", "week"]


def timeline(
    conn: sqlite3.Connection,
    r: Range,
    bucket: Bucket,
    first_day: date | None = None,
    last_day: date | None = None,
) -> list[dict[str, Any]]:
    """One point per local day or week (weeks start on Monday), with empty buckets filled.

    first_day/last_day (local dates) set the span; open ends fall back to the data.
    """
    local_day = "date(local_ts(p.started_at, :tz))"
    key = local_day if bucket == "day" else f"date({local_day}, '-6 days', 'weekday 1')"
    rows = conn.execute(
        f"""
        SELECT {key} AS bucket,
               COUNT(*) FILTER (WHERE p.outcome = 'play') AS plays,
               COUNT(*) FILTER (WHERE p.outcome = 'skip') AS skips,
               COALESCE(SUM({LISTENED}), 0) AS listening_ms
        FROM plays p JOIN tracks t ON t.uri = p.track_uri
        WHERE {IN_RANGE}
        GROUP BY bucket ORDER BY bucket
        """,
        r.params,
    ).fetchall()
    found = {row["bucket"]: dict(row) for row in rows}
    if not found and (first_day is None or last_day is None):
        return []
    start = first_day or date.fromisoformat(min(found))
    end = last_day or date.fromisoformat(max(found))
    step = timedelta(days=1 if bucket == "day" else 7)
    if bucket == "week":
        start -= timedelta(days=start.weekday())
    out = []
    day = start
    while day <= end:
        key_ = day.isoformat()
        out.append(found.get(key_) or {"bucket": key_, "plays": 0, "skips": 0, "listening_ms": 0})
        day += step
    return out


def _weekday_hour(col: str) -> str:
    return f"""
        (CAST(strftime('%w', local_ts({col}, :tz)) AS INTEGER) + 6) % 7 AS weekday,
        CAST(strftime('%H', local_ts({col}, :tz)) AS INTEGER) AS hour
    """


def heatmap(conn: sqlite3.Connection, r: Range) -> list[dict[str, Any]]:
    """168 cells, weekday 0 = Monday ... 6 = Sunday, hour 0-23 in local time.

    listening_ms = music_ms (songs, plays and skips) + podcast_ms (episode segments),
    each counted in the hour it started.
    """
    music = conn.execute(
        f"""
        SELECT {_weekday_hour("p.started_at")},
               COUNT(*) FILTER (WHERE p.outcome = 'play') AS plays,
               COUNT(*) FILTER (WHERE p.outcome = 'skip') AS skips,
               COALESCE(SUM({LISTENED}), 0) AS music_ms
        FROM plays p JOIN tracks t ON t.uri = p.track_uri
        WHERE {IN_RANGE}
        GROUP BY weekday, hour
        """,
        r.params,
    )
    podcasts = conn.execute(
        f"""
        SELECT {_weekday_hour("p.started_at")}, SUM(p.listened_ms) AS podcast_ms
        FROM episode_listens p
        WHERE {IN_RANGE}
        GROUP BY weekday, hour
        """,
        r.params,
    )
    cells = {
        (d, h): {"weekday": d, "hour": h, "plays": 0, "skips": 0, "music_ms": 0, "podcast_ms": 0}
        for d in range(7)
        for h in range(24)
    }
    for row in [*music, *podcasts]:
        cells[(row["weekday"], row["hour"])].update(dict(row))
    out = list(cells.values())
    for c in out:
        c["listening_ms"] = c["music_ms"] + c["podcast_ms"]
    return out


def podcasts(conn: sqlite3.Connection, r: Range, *, limit: int) -> list[dict[str, Any]]:
    """Shows by time listened, with how many of their episodes were heard."""
    rows = conn.execute(
        f"""
        SELECT s.uri, s.name, s.publisher,
               SUM(p.listened_ms) AS listening_ms,
               COUNT(DISTINCT p.episode_uri) AS episodes,
               MAX(p.ended_at) AS last_listened_at
        FROM episode_listens p
        JOIN episodes e ON e.uri = p.episode_uri
        JOIN shows s ON s.uri = e.show_uri
        WHERE {IN_RANGE}
        GROUP BY s.uri
        ORDER BY listening_ms DESC, s.name COLLATE NOCASE
        LIMIT :limit
        """,
        {**r.params, "limit": limit},
    )
    return [dict(row) for row in rows]


def skips(
    conn: sqlite3.Connection,
    r: Range,
    *,
    limit: int,
    min_skips: int = 1,
    context_uri: str | None = None,
) -> list[dict[str, Any]]:
    """Most skipped tracks, optionally only those in one synced context."""
    in_context = (
        "AND t.uri IN (SELECT track_uri FROM context_tracks WHERE context_uri = :context"
        " UNION SELECT track_uri FROM plays WHERE context_uri = :context)"
        if context_uri
        else ""
    )
    rows = conn.execute(
        f"""
        SELECT t.uri, t.title AS name, t.artists, t.album, t.album_uri, t.duration_ms,
               COUNT(*) FILTER (WHERE p.outcome = 'skip') AS skips,
               COUNT(*) FILTER (WHERE p.outcome = 'play') AS plays,
               MAX(p.started_at) FILTER (WHERE p.outcome = 'skip') AS last_skipped_at,
               CAST(AVG(p.played_ms) FILTER (WHERE p.outcome = 'skip') AS INTEGER)
                   AS avg_skip_at_ms
        FROM plays p JOIN tracks t ON t.uri = p.track_uri
        WHERE {IN_RANGE} {in_context}
        GROUP BY t.uri
        HAVING skips >= :min_skips
        ORDER BY skips DESC, CAST(skips AS REAL) / (skips + plays) DESC, last_skipped_at DESC
        LIMIT :limit
        """,
        {**r.params, "limit": limit, "min_skips": max(1, min_skips), "context": context_uri},
    )
    out = []
    for row in rows:
        item = dict(row)
        item["artists"] = _artists(item["artists"])
        item["skip_rate"] = _rate(item["skips"], item["plays"])
        out.append(item)
    return out


# -- contexts ------------------------------------------------------------------

# Global per-song counts, all time (the date filter doesn't apply to coverage).
_TRACK_COUNTS = """
    counts AS (
        SELECT track_uri,
               COUNT(*) FILTER (WHERE outcome = 'play') AS plays,
               COUNT(*) FILTER (WHERE outcome = 'skip') AS skips,
               MAX(started_at) FILTER (WHERE outcome = 'play') AS last_played_at
        FROM plays GROUP BY track_uri
    )
"""


# Songs of each context: the stored track list, or for observed contexts (other people's
# playlists, complete = 0) the songs played or skipped in them.
_MEMBERS = """
    members AS (
        SELECT DISTINCT context_uri, track_uri FROM context_tracks
        UNION
        SELECT p.context_uri, p.track_uri
        FROM plays p JOIN contexts c ON c.uri = p.context_uri AND c.complete = 0
    )
"""


def _coverage_numbers(complete: bool, known: int, played: int, track_total: int | None) -> dict:
    """For an observed context the size is Spotify's item count (if it gave one), not the
    number of known songs; never_played and coverage are then estimates."""
    tracks = known if complete else track_total
    if tracks is None:
        return {"tracks": None, "never_played": None, "coverage": None}
    return {
        "tracks": tracks,
        "never_played": max(0, tracks - played),
        "coverage": round(min(1.0, played / tracks), 4) if tracks else None,
    }


# Listening done from each context itself (not plays of its songs elsewhere).
_CONTEXT_PLAYS = """
    listened AS (
        SELECT context_uri,
               COUNT(*) AS context_plays,
               MAX(started_at) AS last_listened_at
        FROM plays WHERE outcome = 'play' AND context_uri IS NOT NULL
        GROUP BY context_uri
    )
"""


def contexts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """`plays` sums the all-time plays of the context's songs, wherever they were played;
    `context_plays` and `last_listened_at` count only plays made from the context."""
    rows = conn.execute(
        f"""
        WITH {_TRACK_COUNTS}, {_MEMBERS}, {_CONTEXT_PLAYS}
        SELECT c.uri, c.type, c.name, c.synced_at, c.complete, c.owner_name, c.track_total,
               COUNT(m.track_uri) AS known_tracks,
               COUNT(m.track_uri) FILTER (WHERE COALESCE(n.plays, 0) > 0) AS played,
               COALESCE(SUM(n.plays), 0) AS plays,
               COALESCE(l.context_plays, 0) AS context_plays,
               l.last_listened_at
        FROM contexts c
        LEFT JOIN members m ON m.context_uri = c.uri
        LEFT JOIN counts n ON n.track_uri = m.track_uri
        LEFT JOIN listened l ON l.context_uri = c.uri
        GROUP BY c.uri
        ORDER BY c.type = 'album', c.complete DESC, c.name COLLATE NOCASE
        """
    )
    out = []
    for row in rows:
        item = dict(row)
        item["complete"] = bool(item["complete"])
        item.update(
            _coverage_numbers(
                item["complete"], item["known_tracks"], item["played"], item["track_total"]
            )
        )
        out.append(item)
    return out


def coverage(conn: sqlite3.Connection, uri: str, *, limit: int) -> dict[str, Any] | None:
    ctx = conn.execute(
        "SELECT uri, type, name, synced_at, complete, owner_name, track_total"
        " FROM contexts WHERE uri = ?",
        (uri,),
    ).fetchone()
    if ctx is None:
        return None
    member_counts = f"""
        WITH {_TRACK_COUNTS}, {_MEMBERS}
        SELECT t.uri, t.title AS name, t.artists, t.album, t.duration_ms,
               COALESCE(n.plays, 0) AS plays, COALESCE(n.skips, 0) AS skips,
               n.last_played_at
        FROM members m
        JOIN tracks t ON t.uri = m.track_uri
        LEFT JOIN counts n ON n.track_uri = m.track_uri
        WHERE m.context_uri = :uri
    """
    distribution = [
        dict(row)
        for row in conn.execute(
            f"SELECT plays, COUNT(*) AS tracks FROM ({member_counts})"
            " GROUP BY plays ORDER BY plays",
            {"uri": uri},
        )
    ]
    least = _track_rows(
        conn,
        member_counts
        + " ORDER BY plays, n.last_played_at IS NOT NULL, n.last_played_at, skips DESC, name"
        + " LIMIT :limit",
        {"uri": uri, "limit": limit},
    )
    # Every song, most played first; the page re-sorts it as asked.
    songs = _track_rows(
        conn,
        member_counts + " ORDER BY plays DESC, name COLLATE NOCASE",
        {"uri": uri},
    )
    known = sum(d["tracks"] for d in distribution)
    played = known - next((d["tracks"] for d in distribution if d["plays"] == 0), 0)
    complete = bool(ctx["complete"])
    return {
        **dict(ctx),
        "complete": complete,
        "known_tracks": known,
        "played": played,
        **_coverage_numbers(complete, known, played, ctx["track_total"]),
        "distribution": distribution,
        "least_played": least,
        "songs": songs,
    }


def _track_rows(conn: sqlite3.Connection, sql: str, params: dict) -> list[dict[str, Any]]:
    out = []
    for row in conn.execute(sql, params):
        item = dict(row)
        item["artists"] = _artists(item["artists"])
        out.append(item)
    return out


def _artists(raw: str | None) -> list[dict[str, Any]]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []
