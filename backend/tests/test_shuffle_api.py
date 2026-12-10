"""/api/shuffle/preview against a seeded database."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from spotiplot.config import Settings
from spotiplot.db import connect, library, repo
from spotiplot.main import create_app
from spotiplot.spotify.models import Artist, TrackInfo

T0 = datetime(2026, 3, 1, tzinfo=UTC)
PLAYLIST = "spotify:playlist:mix"
OBSERVED = "spotify:playlist:friends"


def t(n: int) -> TrackInfo:
    return TrackInfo(
        uri=f"spotify:track:{n:02d}",
        title=f"Song {n}",
        artists=(Artist("Artist", "spotify:artist:a"),),
        album="Album",
        album_uri="spotify:album:x",
        duration_ms=200_000,
    )


def play(conn, track: TrackInfo, outcome: str = "play", context_uri: str | None = None) -> None:
    repo.record_play(
        conn,
        track=track,
        started_at=T0,
        ended_at=None,
        played_ms=150_000 if outcome == "play" else 5_000,
        outcome=outcome,
        context_uri=context_uri,
        context_type="playlist" if context_uri else None,
        shuffle_state="shuffle",
    )


@pytest.fixture
def api(tmp_path):
    settings = Settings("cid", "secret", "https://x.test", tmp_path)
    conn = connect(settings.db_path)
    tracks = [t(n) for n in range(12)]
    library.save_context(
        conn,
        uri=PLAYLIST,
        type="playlist",
        name="Mix",
        snapshot_id="s",
        tracks=tracks,
        synced_at=T0,
    )
    # Songs 0-5 played 3 times each, song 6 once, song 7 skipped (skips don't count).
    for track in tracks[:6]:
        for _ in range(3):
            play(conn, track)
    play(conn, tracks[6])
    play(conn, tracks[7], outcome="skip")
    # Someone else's playlist: only the two songs heard there.
    play(conn, tracks[0], context_uri=OBSERVED)
    play(conn, tracks[10], outcome="skip", context_uri=OBSERVED)
    library.save_context(
        conn,
        uri=OBSERVED,
        type="playlist",
        name="Friend's mix",
        snapshot_id=None,
        tracks=[],
        synced_at=T0,
        complete=False,
        track_total=50,
    )
    conn.close()
    app = create_app(
        settings, transport=httpx.MockTransport(lambda r: httpx.Response(404)), start_monitor=False
    )
    with TestClient(app) as c:
        yield c


def preview(api, context: str = PLAYLIST, **params):
    return api.get("/api/shuffle/preview", params={"context": context, **params})


def test_preview_lists_ten_distinct_songs_with_plays(api):
    r = preview(api, seed=42).json()
    assert r["context"] == {"uri": PLAYLIST, "type": "playlist", "name": "Mix", "complete": True}
    assert (r["pool_size"], r["never_played"], r["min_plays"]) == (12, 5, 0)
    items = r["items"]
    assert [i["position"] for i in items] == list(range(1, 11))
    assert len({i["uri"] for i in items}) == 10
    first = items[0]
    assert first["name"].startswith("Song ") and first["artists"][0]["name"] == "Artist"
    plays = {i["uri"]: i["plays"] for i in items}
    assert plays.get("spotify:track:00", 4) == 4  # 3 plays + 1 in the observed playlist
    assert plays.get("spotify:track:07", 0) == 0  # a skip is not a play


def test_chance_is_the_first_pick_probability(api):
    items = preview(api, seed=1).json()["items"]
    by_plays = {i["plays"]: i["chance"] for i in items}
    # Weights: 0 plays -> 1, 1 play -> 1/4, 3 plays -> 1/16, 4 plays -> 1/25.
    total = 5 * 1 + 1 / 4 + 5 / 16 + 1 / 25
    assert by_plays[0] == pytest.approx(1 / total, abs=1e-6)


def test_seed_repeats_the_order_and_omitting_it_reshuffles(api):
    a = preview(api, seed=7).json()
    assert [i["uri"] for i in preview(api, seed=7).json()["items"]] == [
        i["uri"] for i in a["items"]
    ]
    seeds = {preview(api).json()["seed"] for _ in range(5)}
    assert len(seeds) > 1


def test_observed_playlist_uses_songs_heard_there(api):
    r = preview(api, OBSERVED, seed=3).json()
    assert r["context"]["complete"] is False
    assert r["pool_size"] == 2
    assert {i["uri"] for i in r["items"][:2]} == {"spotify:track:00", "spotify:track:10"}


def test_unknown_context_is_404(api):
    assert preview(api, "spotify:playlist:nope").status_code == 404
    assert api.get("/api/shuffle/preview").status_code == 422
