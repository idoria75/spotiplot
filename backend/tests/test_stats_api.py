"""/api/stats/* and /api/contexts/* against a seeded database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from spotiplot.config import Settings
from spotiplot.db import connect, library, repo
from spotiplot.main import create_app
from spotiplot.spotify.models import Artist, EpisodeInfo, TrackInfo

MADRID = "Europe/Madrid"


def t(n: str, *, artists=("Artist",), album="Album", duration=200_000) -> TrackInfo:
    return TrackInfo(
        uri=f"spotify:track:{n}",
        title=f"Song {n}",
        artists=tuple(Artist(a, f"spotify:artist:{a.replace(' ', '')}") for a in artists),
        album=album,
        album_uri=f"spotify:album:{album.replace(' ', '')}",
        duration_ms=duration,
    )


A = t("A", artists=("Tyler, The Creator", "Guest"), album="One")
B = t("B", album="One")
C = t("C", album="Two")


def at(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def add(conn, track: TrackInfo, started: str, outcome="play", played_ms: int | None = 150_000):
    if outcome == "skip" and played_ms == 150_000:
        played_ms = 20_000
    start = at(started)
    repo.record_play(
        conn,
        track=track,
        started_at=start,
        ended_at=start + timedelta(minutes=3),
        played_ms=played_ms,
        outcome=outcome,
        context_uri=None,
        context_type=None,
        shuffle_state="off",
    )


@pytest.fixture
def api(tmp_path):
    settings = Settings("cid", "secret", "https://x.test", tmp_path)
    conn = connect(settings.db_path)
    add(conn, A, "2026-03-01T10:00:00")
    add(conn, A, "2026-03-01T23:30:00")  # 00:30 on Mar 2 in Madrid (UTC+1)
    add(conn, A, "2026-03-03T12:00:00", played_ms=None)  # backfilled: counts full duration
    add(conn, B, "2026-03-03T12:05:00", outcome="skip")
    add(conn, B, "2026-03-04T12:05:00", outcome="skip", played_ms=10_000)
    add(conn, B, "2026-03-05T12:05:00")
    add(conn, C, "2026-03-05T13:00:00", outcome="skip")
    add(conn, C, "2026-07-06T13:00:00")  # summer: Madrid is UTC+2
    conn.close()
    app = create_app(
        settings, transport=httpx.MockTransport(lambda r: httpx.Response(404)), start_monitor=False
    )
    with TestClient(app) as c:
        c.conn = app.state.ctx.conn
        yield c


def test_overview_all_time(api):
    o = api.get("/api/stats/overview", params={"tz": "UTC"}).json()
    assert (o["plays"], o["skips"]) == (5, 3)
    assert o["skip_rate"] == 0.375
    assert o["listening_ms"] == 4 * 150_000 + 200_000 + 20_000 + 10_000 + 20_000
    assert (o["tracks"], o["albums"], o["artists"]) == (3, 2, 3)
    assert o["tracking_since"] == "2026-03-01T10:00:00.000Z"
    assert o["from"] is None and o["tz"] == "UTC"


def test_date_filter_uses_local_days(api):
    # Mar 1 in UTC holds two plays, in Madrid only one (the other is after midnight).
    utc = api.get("/api/stats/overview", params={"from": "2026-03-01", "to": "2026-03-01"})
    madrid = api.get(
        "/api/stats/overview", params={"from": "2026-03-01", "to": "2026-03-01", "tz": MADRID}
    )
    assert utc.json()["plays"] == 2
    assert madrid.json()["plays"] == 1
    assert madrid.json()["tracking_since"] == "2026-03-01T10:00:00.000Z"  # not filtered


def test_filter_validation(api):
    assert api.get("/api/stats/overview", params={"tz": "Mars/Base"}).status_code == 400
    r = api.get("/api/stats/overview", params={"from": "2026-03-02", "to": "2026-03-01"})
    assert r.status_code == 400
    assert api.get("/api/stats/overview", params={"from": "yesterday"}).status_code == 422
    assert api.get("/api/stats/top", params={"by": "genre"}).status_code == 422


def test_top(api):
    tracks = api.get("/api/stats/top", params={"by": "track"}).json()["items"]
    assert [(i["name"], i["plays"], i["skips"]) for i in tracks] == [
        ("Song A", 3, 0),
        ("Song B", 1, 2),
        ("Song C", 1, 1),
    ]
    assert tracks[0]["artists"][0] == {
        "name": "Tyler, The Creator",
        "uri": "spotify:artist:Tyler,TheCreator",
    }

    artists = api.get("/api/stats/top", params={"by": "artist"}).json()["items"]
    # Ties are broken by listening time, then by name.
    assert [(i["name"], i["plays"]) for i in artists] == [
        ("Guest", 3),
        ("Tyler, The Creator", 3),
        ("Artist", 2),
    ]

    albums = api.get("/api/stats/top", params={"by": "album", "limit": 1}).json()["items"]
    assert [(i["name"], i["plays"], i["uri"]) for i in albums] == [("One", 4, "spotify:album:One")]


def test_timeline_days_fill_gaps_and_weeks_start_monday(api):
    params = {"from": "2026-03-01", "to": "2026-03-05", "tz": MADRID}
    days = api.get("/api/stats/timeline", params=params).json()["points"]
    assert [(p["bucket"], p["plays"], p["skips"]) for p in days] == [
        ("2026-03-01", 1, 0),
        ("2026-03-02", 1, 0),
        ("2026-03-03", 1, 1),
        ("2026-03-04", 0, 1),
        ("2026-03-05", 1, 1),
    ]
    weeks = api.get(
        "/api/stats/timeline", params={"bucket": "week", "to": "2026-03-10", "tz": MADRID}
    ).json()["points"]
    # 2026-03-01 is a Sunday: its week starts Monday Feb 23.
    assert [(p["bucket"], p["plays"]) for p in weeks] == [
        ("2026-02-23", 1),
        ("2026-03-02", 3),
        ("2026-03-09", 0),
    ]


def test_timeline_empty_range(api):
    r = api.get("/api/stats/timeline", params={"from": "2027-01-01"}).json()
    assert r["points"] == []


def test_heatmap_follows_dst(api):
    cells = api.get("/api/stats/heatmap", params={"tz": MADRID}).json()["cells"]
    assert len(cells) == 168
    by_key = {(c["weekday"], c["hour"]): c for c in cells}
    assert by_key[(6, 11)]["plays"] == 1  # Sun Mar 1, 10:00 UTC = 11:00 CET
    assert by_key[(0, 0)]["plays"] == 1  # Sun 23:30 UTC = Mon 00:30 CET
    assert by_key[(0, 15)]["plays"] == 1  # Mon Jul 6, 13:00 UTC = 15:00 CEST
    assert sum(c["plays"] for c in cells) == 5 and sum(c["skips"] for c in cells) == 3


def test_heatmap_counts_minutes_of_music_and_podcasts(api):
    ep = EpisodeInfo("spotify:episode:e", "Ep", 3_600_000, "spotify:show:s", "Show", "Pub")
    # Mon Mar 2, 09:10 UTC = 10:10 in Madrid
    repo.record_episode_listen(
        api.conn,
        episode=ep,
        started_at=at("2026-03-02T09:10:00"),
        ended_at=at("2026-03-02T09:25:00"),
        listened_ms=900_000,
    )
    cells = api.get("/api/stats/heatmap", params={"tz": MADRID}).json()["cells"]
    by_key = {(c["weekday"], c["hour"]): c for c in cells}
    assert by_key[(0, 10)]["podcast_ms"] == 900_000
    assert by_key[(0, 10)]["listening_ms"] == 900_000 and by_key[(0, 10)]["plays"] == 0
    # Sun Mar 1, 10:00 UTC: one play, 150 s heard.
    assert by_key[(6, 11)]["music_ms"] == 150_000 == by_key[(6, 11)]["listening_ms"]


def test_podcasts(api):
    a = EpisodeInfo("spotify:episode:a", "A", 3_600_000, "spotify:show:s", "Show", "Pub")
    b = EpisodeInfo("spotify:episode:b", "B", 3_600_000, "spotify:show:s", "Show", "Pub")
    o = EpisodeInfo("spotify:episode:o", "O", 1_800_000, "spotify:show:o", "Other", "")
    for ep, start, ms in (
        (a, "2026-03-02T09:00:00", 900_000),
        (a, "2026-03-02T09:15:00", 600_000),
        (b, "2026-03-05T20:00:00", 300_000),
        (o, "2026-03-03T08:00:00", 1_200_000),
    ):
        repo.record_episode_listen(
            api.conn,
            episode=ep,
            started_at=at(start),
            ended_at=at(start) + timedelta(milliseconds=ms),
            listened_ms=ms,
        )
    items = api.get("/api/stats/podcasts").json()["items"]
    assert [(i["name"], i["listening_ms"], i["episodes"]) for i in items] == [
        ("Show", 1_800_000, 2),
        ("Other", 1_200_000, 1),
    ]
    assert items[0]["last_listened_at"] == "2026-03-05T20:05:00.000Z"
    # The date filter applies.
    items = api.get("/api/stats/podcasts", params={"from": "2026-03-04"}).json()["items"]
    assert [(i["name"], i["listening_ms"]) for i in items] == [("Show", 300_000)]


def test_skips(api):
    items = api.get("/api/stats/skips").json()["items"]
    assert [(i["name"], i["skips"], i["plays"], i["skip_rate"]) for i in items] == [
        ("Song B", 2, 1, 0.6667),
        ("Song C", 1, 1, 0.5),
    ]
    assert items[0]["last_skipped_at"] == "2026-03-04T12:05:00.000Z"
    assert items[0]["avg_skip_at_ms"] == 15_000
    assert len(api.get("/api/stats/skips", params={"min_skips": 2}).json()["items"]) == 1


def test_contexts_and_coverage(api):
    conn = api.conn
    D = t("D")
    library.save_context(
        conn,
        uri="spotify:playlist:p",
        type="playlist",
        name="Mix",
        snapshot_id="s",
        tracks=[A, B, D, A],  # duplicate entry counts once
        synced_at=at("2026-03-06T00:00:00"),
    )
    items = api.get("/api/contexts").json()["items"]
    assert len(items) == 1
    mix = items[0]
    assert (mix["tracks"], mix["played"], mix["never_played"], mix["plays"]) == (3, 2, 1, 4)
    assert mix["coverage"] == 0.6667
    # No plays were made from the playlist itself.
    assert (mix["context_plays"], mix["last_listened_at"]) == (0, None)

    cov = api.get("/api/contexts/spotify:playlist:p/coverage").json()
    assert cov["name"] == "Mix" and cov["never_played"] == 1
    assert cov["distribution"] == [
        {"plays": 0, "tracks": 1},
        {"plays": 1, "tracks": 1},
        {"plays": 3, "tracks": 1},
    ]
    assert [i["name"] for i in cov["least_played"]] == ["Song D", "Song B", "Song A"]
    assert [(i["name"], i["plays"]) for i in cov["songs"]] == [
        ("Song A", 3),
        ("Song B", 1),
        ("Song D", 0),
    ]

    # Skips limited to one context.
    skipped = api.get("/api/stats/skips", params={"context": "spotify:playlist:p"}).json()
    assert [i["name"] for i in skipped["items"]] == ["Song B"]

    assert api.get("/api/contexts/spotify:playlist:nope/coverage").status_code == 404


def test_sync_endpoint_and_status(api):
    assert api.post("/api/contexts/sync").status_code == 202
    s = api.get("/api/status").json()
    assert s["library"]["state"] in {"idle", "needs_login"}


def test_observed_playlist_coverage_comes_from_plays(api):
    conn = api.conn
    uri = "spotify:playlist:friends"
    for track, outcome in ((A, "play"), (C, "skip"), (A, "play")):
        repo.record_play(
            conn,
            track=track,
            started_at=at("2026-03-07T10:00:00"),
            ended_at=None,
            played_ms=150_000 if outcome == "play" else 5_000,
            outcome=outcome,
            context_uri=uri,
            context_type="playlist",
            shuffle_state="off",
        )
    library.save_context(
        conn,
        uri=uri,
        type="playlist",
        name="Friend's mix",
        snapshot_id=None,
        tracks=[],
        synced_at=at("2026-03-08T00:00:00"),
        complete=False,
        track_total=40,
        owner_name="A Friend",
    )
    item = next(i for i in api.get("/api/contexts").json()["items"] if i["uri"] == uri)
    # Known songs: A (played) and C (skipped there, but played elsewhere): both count as heard.
    assert item["complete"] is False and item["owner_name"] == "A Friend"
    assert (item["known_tracks"], item["played"], item["tracks"], item["never_played"]) == (
        2,
        2,
        40,
        38,
    )
    assert item["coverage"] == 0.05
    # Two plays (the skip doesn't count) were made from the playlist itself.
    assert item["context_plays"] == 2
    assert item["last_listened_at"].startswith("2026-03-07T10:00:00")

    cov = api.get(f"/api/contexts/{uri}/coverage").json()
    assert cov["complete"] is False and cov["tracks"] == 40
    assert {i["name"] for i in cov["least_played"]} == {"Song A", "Song C"}

    skipped = api.get("/api/stats/skips", params={"context": uri}).json()["items"]
    # Only songs heard in that playlist: C (skipped there and once elsewhere), not B.
    assert [(i["name"], i["skips"]) for i in skipped] == [("Song C", 2)]

    # Unknown size (Spotify gave no metadata): no coverage figure.
    library.save_context(
        conn,
        uri=uri,
        type="playlist",
        name="Unavailable playlist",
        snapshot_id=None,
        tracks=[],
        synced_at=at("2026-03-09T00:00:00"),
        complete=False,
    )
    cov = api.get(f"/api/contexts/{uri}/coverage").json()
    assert (cov["tracks"], cov["never_played"], cov["coverage"], cov["known_tracks"]) == (
        None,
        None,
        None,
        2,
    )
