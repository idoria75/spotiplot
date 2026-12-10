"""MonitorService: polling -> SQLite, error states, recently-played backfill."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import T0, FakeClock, player

from spotiplot.config import Settings
from spotiplot.db import connect, repo
from spotiplot.monitor.service import PLAYING_INTERVAL, MonitorService
from spotiplot.spotify.errors import NeedsLogin, RateLimited, SpotifyUnavailable
from spotiplot.spotify.models import parse_track
from spotiplot.spotify.tokens import Tokens, TokenStore
from spotiplot.timeutil import to_db

A, B = "spotify:track:A", "spotify:track:B"


class FakeClient:
    def __init__(self):
        self.player_results: list = []
        self.recent: dict = {"items": []}
        self.recent_calls: list = []

    async def player(self):
        r = self.player_results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def recently_played(self, *, after_ms=None, limit=50):
        self.recent_calls.append(after_ms)
        return self.recent


@pytest.fixture
def env(tmp_path):
    settings = Settings("cid", "secret", "https://x.test", tmp_path)
    store = TokenStore(settings.token_path)
    store.save(Tokens("a", "r", T0 + timedelta(hours=1), T0))
    conn = connect(settings.db_path)
    clock = FakeClock()
    client = FakeClient()
    m = MonitorService(
        settings=settings, store=store, client=client, conn=conn, now=clock.now, mono=clock.mono
    )
    yield m, client, clock, conn
    conn.close()


async def run(m, client, clock, results, dt=3.0):
    delays = []
    for r in results:
        client.player_results.append(r)
        delays.append(await m.tick())
        clock.advance(dt)
    return delays


def plays(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM plays ORDER BY id")]


async def test_records_play_and_skip(env):
    m, client, clock, conn = env
    seq = [player(A, ms) for ms in range(0, 198_001, 3_000)]
    seq += [player(B, ms) for ms in range(1_000, 30_000, 3_000)]
    seq += [player(A, 500)]
    delays = await run(m, client, clock, seq)
    assert set(delays) == {PLAYING_INTERVAL}
    rows = plays(conn)
    assert [(r["track_uri"], r["outcome"]) for r in rows] == [(A, "play"), (B, "skip")]
    assert rows[0]["source"] == "organic"
    assert rows[0]["context_uri"] == "spotify:playlist:p1"
    assert rows[0]["shuffle_state"] == "off"
    track = conn.execute("SELECT * FROM tracks WHERE uri = ?", (A,)).fetchone()
    assert track["duration_ms"] == 200_000
    assert m.state == "running"


async def test_pause_and_idle_poll_slower(env):
    m, client, clock, _ = env
    d = await run(m, client, clock, [player(A, 0, playing=False), None])
    assert d == [10.0, 15.0]


async def test_errors_do_not_crash_and_set_state(env):
    m, client, clock, conn = env
    assert (await run(m, client, clock, [SpotifyUnavailable("down")])) == [30.0]
    assert m.state == "unavailable"
    assert (await run(m, client, clock, [RateLimited(42, quota_exceeded=True)])) == [42]
    assert m.state == "rate_limited"
    await run(m, client, clock, [RuntimeError("boom")])
    assert m.state == "error" and "boom" in m.last_error
    await run(m, client, clock, [player(A, 0)])
    assert m.state == "running" and m.last_error is None


async def test_needs_login_keeps_running(env):
    m, client, clock, _ = env
    await run(m, client, clock, [NeedsLogin("revoked")])
    assert m.state == "needs_login"
    m.store.clear()
    delay = await m.tick()  # no tokens: doesn't call Spotify
    assert m.state == "needs_login" and delay == 60.0


async def test_not_configured(tmp_path):
    settings = Settings("", "", "", tmp_path)
    conn = connect(":memory:")
    m = MonitorService(
        settings=settings, store=TokenStore(settings.token_path), client=FakeClient(), conn=conn
    )
    await m.tick()
    assert m.state == "not_configured"


async def test_shutdown_keeps_a_finished_enough_track(env):
    m, client, clock, conn = env
    await run(m, client, clock, [player(A, ms) for ms in range(0, 150_001, 3_000)])
    m.shutdown()
    assert [(r["track_uri"], r["outcome"]) for r in plays(conn)] == [(A, "play")]


async def test_fresh_database_is_not_backfilled(env):
    m, client, clock, conn = env
    client.recent = {
        "items": [
            {
                "played_at": "2026-11-30T11:00:00.000Z",
                "track": player(B, 0)["item"],
                "context": None,
            }
        ]
    }
    await run(m, client, clock, [None])
    assert plays(conn) == []
    assert client.recent_calls == []


def _recent(uri, played_at, context_uri="spotify:album:x"):
    return {
        "played_at": to_db(played_at),
        "track": player(uri, 0)["item"],
        "context": {"type": "album", "uri": context_uri},
    }


async def test_backfill_after_last_play_with_dedup(env):
    m, client, clock, conn = env
    track_a = parse_track(player(A, 0)["item"])
    track_b = parse_track(player(B, 0)["item"])
    last_start = T0 - timedelta(hours=2)
    repo.record_play(
        conn,
        track=track_a,
        started_at=last_start,
        ended_at=last_start + timedelta(seconds=200),
        played_ms=200_000,
        outcome="play",
        context_uri=None,
        context_type=None,
        shuffle_state="off",
    )
    client.recent = {
        "items": [
            _recent(A, last_start + timedelta(seconds=201)),  # the play we already have
            _recent(B, last_start + timedelta(seconds=401)),  # missed
            _recent(A, last_start + timedelta(seconds=601)),  # missed, same track again
        ]
    }
    await run(m, client, clock, [None])
    assert client.recent_calls == [int(last_start.timestamp() * 1000)]
    rows = plays(conn)
    assert [(r["track_uri"], r["played_ms"]) for r in rows] == [(A, 200_000), (B, None), (A, None)]
    assert rows[1]["context_type"] == "album" and rows[1]["shuffle_state"] is None
    # Running it again inserts nothing new.
    assert await m.reconcile() == 0
    assert track_b.uri == B


async def test_reconcile_after_outage(env):
    m, client, clock, conn = env
    await run(m, client, clock, [player(A, ms) for ms in range(0, 30_001, 3_000)])
    await run(m, client, clock, [SpotifyUnavailable("x")] * 30, dt=10)  # 5 min outage
    client.recent_calls.clear()
    await run(m, client, clock, [player(B, 0)])
    # A is closed by the tracker first, then recently-played is checked.
    assert [r["track_uri"] for r in plays(conn)] == [A]
    assert len(client.recent_calls) == 1


async def test_raw_responses_recorded(tmp_path, env):
    m, client, clock, _ = env
    rec = tmp_path / "rec"
    m.settings = Settings("cid", "secret", "https://x.test", tmp_path, record_dir=rec)
    await run(m, client, clock, [player(A, 0), None])
    lines = next(rec.iterdir()).read_text().splitlines()
    assert len(lines) == 2


async def test_new_context_triggers_library_sync_once(env):
    m, client, clock, conn = env
    seen = []
    m.on_new_context = seen.append
    seq = [player(A, ms) for ms in range(0, 198_001, 3_000)]
    seq += [player(B, ms) for ms in range(1_000, 30_000, 3_000)]
    seq += [player(A, 500)]
    await run(m, client, clock, seq)  # two plays in spotify:playlist:p1
    assert seen == ["spotify:playlist:p1"]
