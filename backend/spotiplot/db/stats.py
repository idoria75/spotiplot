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


def heatmap(conn: sqlite3.Connection, r: Range) -> list[dict[str, Any]]:
    """168 cells, weekday 0 = Monday ... 6 = Sunday, hour 0-23 in local time."""
    rows = conn.execute(
        f"""
        SELECT (CAST(strftime('%w', local_ts(p.started_at, :tz)) AS INTEGER) + 6) % 7 AS weekday,
               CAST(strftime('%H', local_ts(p.started_at, :tz)) AS INTEGER) AS hour,
               COUNT(*) FILTER (WHERE p.outcome = 'play') AS plays,
               COUNT(*) FILTER (WHERE p.outcome = 'skip') AS skips,
               COALESCE(SUM({LISTENED}), 0) AS listening_ms
        FROM plays p JOIN tracks t ON t.uri = p.track_uri
        WHERE {IN_RANGE}
        GROUP BY weekday, hour
        """,
        r.params,
    )
    found = {(row["weekday"], row["hour"]): dict(row) for row in rows}
    return [
        found.get((d, h)) or {"weekday": d, "hour": h, "plays": 0, "skips": 0, "listening_ms": 0}
        for d in range(7)
        for h in range(24)
    ]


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
        "AND t.uri IN (SELECT track_uri FROM context_tracks WHERE context_uri = :context)"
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


def contexts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        WITH {_TRACK_COUNTS},
        members AS (SELECT DISTINCT context_uri, track_uri FROM context_tracks)
        SELECT c.uri, c.type, c.name, c.synced_at,
               COUNT(m.track_uri) AS tracks,
               COUNT(m.track_uri) FILTER (WHERE COALESCE(n.plays, 0) > 0) AS played,
               COALESCE(SUM(n.plays), 0) AS plays
        FROM contexts c
        LEFT JOIN members m ON m.context_uri = c.uri
        LEFT JOIN counts n ON n.track_uri = m.track_uri
        GROUP BY c.uri
        ORDER BY c.type = 'album', c.name COLLATE NOCASE
        """
    )
    out = []
    for row in rows:
        item = dict(row)
        item["never_played"] = item["tracks"] - item["played"]
        item["coverage"] = round(item["played"] / item["tracks"], 4) if item["tracks"] else None
        out.append(item)
    return out


def coverage(conn: sqlite3.Connection, uri: str, *, limit: int) -> dict[str, Any] | None:
    ctx = conn.execute(
        "SELECT uri, type, name, synced_at FROM contexts WHERE uri = ?", (uri,)
    ).fetchone()
    if ctx is None:
        return None
    member_counts = f"""
        WITH {_TRACK_COUNTS},
        members AS (SELECT DISTINCT track_uri FROM context_tracks WHERE context_uri = :uri)
        SELECT t.uri, t.title AS name, t.artists, t.album, t.duration_ms,
               COALESCE(n.plays, 0) AS plays, COALESCE(n.skips, 0) AS skips,
               n.last_played_at
        FROM members m
        JOIN tracks t ON t.uri = m.track_uri
        LEFT JOIN counts n ON n.track_uri = m.track_uri
    """
    distribution = [
        dict(row)
        for row in conn.execute(
            f"SELECT plays, COUNT(*) AS tracks FROM ({member_counts})"
            " GROUP BY plays ORDER BY plays",
            {"uri": uri},
        )
    ]
    least = []
    for row in conn.execute(
        member_counts
        + " ORDER BY plays, n.last_played_at IS NOT NULL, n.last_played_at, skips DESC, name"
        + " LIMIT :limit",
        {"uri": uri, "limit": limit},
    ):
        item = dict(row)
        item["artists"] = _artists(item["artists"])
        least.append(item)
    total = sum(d["tracks"] for d in distribution)
    never = next((d["tracks"] for d in distribution if d["plays"] == 0), 0)
    return {
        **dict(ctx),
        "tracks": total,
        "played": total - never,
        "never_played": never,
        "coverage": round((total - never) / total, 4) if total else None,
        "distribution": distribution,
        "least_played": least,
    }


def _artists(raw: str | None) -> list[dict[str, Any]]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []
