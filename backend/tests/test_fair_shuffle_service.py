"""Fair shuffle wired into MonitorService: queue calls, sessions, picks and play attribution."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import T0, FakeClock, player

from spotiplot.config import Settings
from spotiplot.db import connect, library
from spotiplot.monitor.service import MonitorService
from spotiplot.spotify.errors import SpotifyAPIError
from spotiplot.spotify.models import parse_track
from spotiplot.spotify.tokens import Tokens, TokenStore

PLAYLIST = "spotify:playlist:p1"
SONGS = [f"spotify:track:s{i}" for i in range(6)]


class FakeClient:
    def __init__(self):
        self.player_results: list = []
        self.queued: list[str] = []
        self.queue_items: list[str] | None = None  # None: whatever was queued and not played
        self.queue_calls = 0
        self.fail_enqueue: Exception | None = None

    async def player(self):
        return self.player_results.pop(0)

    async def recently_played(self, *, after_ms=None, limit=50):
        return {"items": []}

    async def queue(self):
        self.queue_calls += 1
        items = self.queue_items if self.queue_items is not None else self.queued
        return {"currently_playing": None, "queue": [{"uri": u, "type": "track"} for u in items]}

    async def add_to_queue(self, uri):
        if self.fail_enqueue is not None:
            raise self.fail_enqueue
        self.queued.append(uri)


def make_service(tmp_path, *, fair_shuffle=True):
    settings = Settings("cid", "secret", "https://x.test", tmp_path, fair_shuffle=fair_shuffle)
    store = TokenStore(settings.token_path)
    store.save(Tokens("a", "r", T0 + timedelta(hours=1), T0))
    conn = connect(settings.db_path)
    library.save_context(
        conn,
        uri=PLAYLIST,
        type="playlist",
        name="Mix",
        snapshot_id="s",
        tracks=[parse_track(player(u, 0)["item"]) for u in SONGS],
        synced_at=T0,
    )
    clock = FakeClock()
    client = FakeClient()
    m = MonitorService(
        settings=settings, store=store, client=client, conn=conn, now=clock.now, mono=clock.mono
    )
    return m, client, clock, conn


@pytest.fixture
def env(tmp_path):
    m, client, clock, conn = make_service(tmp_path)
    yield m, client, clock, conn
    conn.close()


async def listen(m, client, clock, uri, seconds=180, *, shuffle=True, step=3):
    """Poll a song from 0 for `seconds` of playback."""
    for ms in range(0, seconds * 1000 + 1, step * 1000):
        client.player_results.append(player(uri, ms, shuffle=shuffle, context_uri=PLAYLIST))
        await m.tick()
        clock.advance(step)


def rows(conn, sql):
    return [dict(r) for r in conn.execute(sql)]


async def test_shuffle_on_queues_one_pick_and_records_the_session(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=6)
    assert len(client.queued) == 1 and client.queued[0] != SONGS[0]
    (session,) = rows(conn, "SELECT * FROM shuffle_sessions")
    assert session["context_uri"] == PLAYLIST and session["ended_at"] is None
    (pick,) = rows(conn, "SELECT * FROM shuffle_picks")
    assert pick["track_uri"] == client.queued[0] and pick["outcome"] is None
    assert m.shuffle.state == "on" and m.shuffle_error is None


async def test_pick_play_is_attributed_and_next_pick_queued(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=180)
    pick = client.queued[0]
    await listen(m, client, clock, pick, seconds=180)
    await listen(m, client, clock, client.queued[1], seconds=3)
    plays = rows(conn, "SELECT track_uri, outcome, source, session_id FROM plays ORDER BY id")
    assert plays[0] == {
        "track_uri": SONGS[0],
        "outcome": "play",
        "source": "organic",
        "session_id": None,
    }
    assert plays[1]["track_uri"] == pick and plays[1]["source"] == "fair_shuffle"
    assert plays[1]["session_id"] == 1
    outcomes = rows(conn, "SELECT track_uri, outcome FROM shuffle_picks ORDER BY id")
    assert outcomes[0] == {"track_uri": pick, "outcome": "play"}
    assert len(client.queued) == 3  # one more each time a pick starts


async def test_shuffle_off_ends_the_session_and_stops_queueing(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=6)
    await listen(m, client, clock, SONGS[0], seconds=6, shuffle=False)
    (session,) = rows(conn, "SELECT * FROM shuffle_sessions")
    assert session["end_reason"] == "off" and session["ended_at"] is not None
    assert rows(conn, "SELECT outcome FROM shuffle_picks") == [{"outcome": "stale"}]
    # The stale pick plays (it can't be removed), then nothing more is queued.
    await listen(m, client, clock, client.queued[0], seconds=30, shuffle=False)
    assert len(client.queued) == 1
    assert m.shuffle.state == "off"


async def test_tapped_song_checks_the_queue_and_does_not_double_queue(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=6)
    other = next(s for s in SONGS[1:] if s != client.queued[0])
    await listen(m, client, clock, other, seconds=6)
    assert client.queue_calls == 2 and len(client.queued) == 1  # read on each song start
    # Now the pick vanished from Spotify's queue: it is replaced.
    client.queue_items = []
    third = next(s for s in SONGS[1:] if s not in (other, client.queued[0]))
    await listen(m, client, clock, third, seconds=3)
    assert len(client.queued) == 2
    assert rows(conn, "SELECT outcome FROM shuffle_picks ORDER BY id")[0] == {"outcome": "missed"}


async def test_enqueue_failure_is_reported_and_retried(env):
    m, client, clock, conn = env
    client.fail_enqueue = SpotifyAPIError(403, "Premium required")
    await listen(m, client, clock, SONGS[0], seconds=6)
    assert "Premium required" in m.shuffle_error
    assert m.state == "running"  # play tracking is unaffected
    assert rows(conn, "SELECT * FROM shuffle_picks") == []
    client.fail_enqueue = None
    await listen(m, client, clock, SONGS[0], seconds=3)
    assert len(client.queued) == 1 and m.shuffle_error is None


async def test_shutdown_ends_the_open_session(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=6)
    m.shutdown()
    (session,) = rows(conn, "SELECT end_reason FROM shuffle_sessions")
    assert session["end_reason"] == "stopped"


async def test_disabled_by_setting(tmp_path):
    m, client, clock, conn = make_service(tmp_path, fair_shuffle=False)
    await listen(m, client, clock, SONGS[0], seconds=6)
    assert m.shuffle is None and client.queued == []
    conn.close()


async def test_sessions_left_open_by_a_restart_are_closed(tmp_path):
    m, client, clock, conn = make_service(tmp_path)
    await listen(m, client, clock, SONGS[0], seconds=6)
    conn.close()  # no shutdown(): a crash
    _, _, _, conn = make_service(tmp_path)
    (session,) = rows(conn, "SELECT end_reason FROM shuffle_sessions")
    assert session["end_reason"] == "restart"
    conn.close()


async def test_a_pick_queued_before_a_restart_is_kept_not_doubled(tmp_path):
    m, client, clock, conn = make_service(tmp_path)
    await listen(m, client, clock, SONGS[0], seconds=6)
    (pick,) = client.queued
    conn.close()  # restart while the pick waits in Spotify's queue
    m, client, clock, conn = make_service(tmp_path)
    client.queue_items = [pick]
    await listen(m, client, clock, SONGS[0], seconds=6)
    assert client.queued == []  # nothing added behind it
    picks = rows(conn, "SELECT session_id, track_uri, outcome FROM shuffle_picks ORDER BY id")
    assert picks == [
        {"session_id": 1, "track_uri": pick, "outcome": "stale"},
        {"session_id": 2, "track_uri": pick, "outcome": None},
    ]
    # When it plays it counts for the new session, and the next pick is queued.
    await listen(m, client, clock, pick, seconds=180)
    assert len(client.queued) == 1
    await listen(m, client, clock, client.queued[0], seconds=3)  # its play is saved
    assert rows(conn, "SELECT outcome FROM shuffle_picks WHERE id = 2") == [{"outcome": "play"}]
    conn.close()


async def test_resuming_after_a_long_pause_does_not_add_a_second_song(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=6)
    for _ in range(40):  # paused for 40 min: the session ends (idle)
        client.player_results.append(
            player(SONGS[0], 6000, shuffle=True, context_uri=PLAYLIST, playing=False)
        )
        await m.tick()
        clock.advance(60)
    await listen(m, client, clock, SONGS[0], seconds=6)
    assert len(client.queued) == 1
    assert [r["end_reason"] for r in rows(conn, "SELECT end_reason FROM shuffle_sessions")] == [
        "idle",
        None,
    ]


async def test_unexpected_enqueue_error_still_records_the_session(env):
    m, client, clock, conn = env
    client.fail_enqueue = ValueError("Expecting value: line 1 column 1 (char 0)")
    await listen(m, client, clock, SONGS[0], seconds=3)
    assert "Expecting value" in m.shuffle_error
    assert len(rows(conn, "SELECT * FROM shuffle_sessions")) == 1
    assert m.state == "running"


async def test_queue_check_failure_keeps_the_poll_s_other_events(env):
    m, client, clock, conn = env
    await listen(m, client, clock, SONGS[0], seconds=3)
    pick = client.queued[0]

    async def broken_queue():
        raise RuntimeError("queue down")

    client.queue = broken_queue
    other = next(s for s in SONGS[1:] if s != pick)
    await listen(m, client, clock, other, seconds=3)
    assert m.shuffle_error == "queue down"
    assert m.shuffle.needs_queue_check  # tried again next poll
    assert m.shuffle.session.current == other


async def test_state_names_a_song_not_stored_yet_from_the_live_player(env):
    # A song outside the synced list (e.g. added after the last sync) has no tracks row until
    # its play is recorded; /api/shuffle/state must still show its title, not its uri.
    from types import SimpleNamespace

    from spotiplot.api.shuffle import state

    m, client, clock, conn = env
    fresh = "spotify:track:fresh"
    for ms in (0, 3000):
        client.player_results.append(
            player(fresh, ms, shuffle=True, context_uri=PLAYLIST, title="Fresh Song")
        )
        await m.tick()
        clock.advance(3)
    assert m.shuffle.state == "on"
    assert not rows(conn, f"SELECT uri FROM tracks WHERE uri = '{fresh}'")
    now = (await state(SimpleNamespace(monitor=m, conn=conn)))["now_playing"]
    assert now["uri"] == fresh and now["name"] == "Fresh Song"
    assert now["artists"] == [{"name": "Artist", "uri": "spotify:artist:ar"}]
    assert now["album"] == "Album" and now["plays"] == 0
