"""FairShuffleFeeder: the pure fair-shuffle state machine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import count

from spotiplot.shuffle.engine import Candidate
from spotiplot.shuffle.feeder import (
    IDLE_END,
    Enqueue,
    FairShuffleFeeder,
    PickMissed,
    PickStarted,
    SessionEnded,
    SessionStarted,
)
from spotiplot.spotify.models import Artist, PlayerSnapshot, TrackInfo

T0 = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)
P1, P2 = "spotify:playlist:p1", "spotify:playlist:p2"
SONGS = [f"spotify:track:{i:02d}" for i in range(20)]
POOLS = {
    P1: [Candidate(u, i % 3) for i, u in enumerate(SONGS)],
    P2: [Candidate(u, 0) for u in SONGS[:5]],
}


def snap(
    uri: str,
    *,
    shuffle: str = "shuffle",
    context: str | None = P1,
    playing: bool = True,
    kind: str = "track",
) -> PlayerSnapshot:
    track = TrackInfo(uri, uri, (Artist("A", None),), "Al", None, 200_000)
    return PlayerSnapshot(
        kind=kind,  # type: ignore[arg-type]
        is_playing=playing,
        progress_ms=1_000,
        track=track if kind == "track" else None,
        context_uri=context,
        context_type="playlist" if context else None,
        shuffle_state=shuffle,  # type: ignore[arg-type]
    )


def feeder() -> FairShuffleFeeder:
    seeds = count(1)
    return FairShuffleFeeder(lambda uri: POOLS.get(uri, []), new_seed=lambda: next(seeds))


def kinds(events) -> list[str]:
    return [type(e).__name__ for e in events]


def enqueued(events) -> list[str]:
    return [e.uri for e in events if isinstance(e, Enqueue)]


def test_shuffle_off_does_nothing():
    f = feeder()
    assert f.observe(snap(SONGS[0], shuffle="off"), T0) == []
    assert f.state == "off" and f.session is None


def test_switching_on_starts_a_session_and_queues_exactly_one_pick():
    f = feeder()
    events = f.observe(snap(SONGS[0]), T0)
    assert kinds(events) == ["SessionStarted", "Enqueue"]
    s = f.session
    assert f.state == "on" and s.context_uri == P1 and s.current == SONGS[0]
    (pick,) = enqueued(events)
    assert pick != SONGS[0]  # the song playing when it started is used for this round
    # Same song keeps playing: nothing more is queued.
    assert f.observe(snap(SONGS[0]), T0 + timedelta(seconds=3)) == []
    assert len(f.upcoming(9)) == 9 and pick not in [c.uri for c in f.upcoming(9)]


def test_pick_starting_queues_the_next_one():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    shown_next = f.upcoming(1)[0].uri
    events = f.observe(snap(pick), T0 + timedelta(minutes=3))
    assert kinds(events) == ["PickStarted", "Enqueue"]
    assert events[0].uri == pick and f.session.playing_pick == pick
    assert enqueued(events) == [shown_next]  # what was shown next is what was queued


def test_switching_off_ends_the_session_and_reports_the_stale_pick():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    events = f.observe(snap(SONGS[0], shuffle="off"), T0 + timedelta(seconds=3))
    assert kinds(events) == ["SessionEnded"]
    assert events[0].reason == "off" and events[0].stale_uri == pick
    assert f.session is None and f.state == "off"
    # Its pick then plays (it can't be removed): nothing new is queued.
    assert f.observe(snap(pick, shuffle="off"), T0 + timedelta(minutes=3)) == []


def test_switching_on_again_reshuffles():
    f = feeder()
    first = f.observe(snap(SONGS[0]), T0)
    order1 = [enqueued(first)[0], *(c.uri for c in f.upcoming(9))]
    f.observe(snap(SONGS[0], shuffle="off"), T0 + timedelta(seconds=3))
    second = f.observe(snap(SONGS[0]), T0 + timedelta(seconds=6))
    assert kinds(second) == ["SessionStarted", "Enqueue"]
    assert second[0].session.seed != first[0].session.seed
    order2 = [enqueued(second)[0], *(c.uri for c in f.upcoming(9))]
    assert order1 != order2


def test_smart_shuffle_never_starts_it_and_ends_a_running_one():
    f = feeder()
    assert f.observe(snap(SONGS[0], shuffle="smart"), T0) == []
    assert f.state == "off" and "Smart Shuffle" in f.reason
    f.observe(snap(SONGS[0]), T0 + timedelta(seconds=3))
    events = f.observe(snap(SONGS[0], shuffle="smart"), T0 + timedelta(seconds=6))
    assert kinds(events) == ["SessionEnded"] and events[0].reason == "smart shuffle"


def test_another_context_starts_a_new_session():
    f = feeder()
    f.observe(snap(SONGS[0]), T0)
    events = f.observe(snap(SONGS[1], context=P2), T0 + timedelta(seconds=3))
    assert kinds(events) == ["SessionEnded", "SessionStarted", "Enqueue"]
    assert events[0].reason == "context changed" and f.session.context_uri == P2


def test_a_pick_reporting_another_context_does_not_end_the_session():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    events = f.observe(snap(pick, context=None), T0 + timedelta(minutes=3))
    assert kinds(events) == ["PickStarted", "Enqueue"]
    # Still the pick playing, now reporting some other context: no change either.
    assert f.observe(snap(pick, context=P2), T0 + timedelta(minutes=3, seconds=3)) == []


def test_a_song_tapped_by_hand_leaves_the_round_and_triggers_a_queue_check():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    tapped = f.upcoming(3)[2].uri
    assert f.observe(snap(tapped), T0 + timedelta(seconds=30)) == []
    assert f.needs_queue_check
    assert tapped not in [c.uri for c in f.upcoming(9)]
    # The pick is still waiting in Spotify's queue: no second pick.
    assert f.queue_seen([pick, SONGS[19]]) == []
    assert not f.needs_queue_check and f.session.pending == pick


def test_a_pick_gone_from_the_queue_is_missed_and_replaced():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    f.observe(snap(f.upcoming(1)[0].uri), T0 + timedelta(seconds=30))
    events = f.queue_seen([])
    assert kinds(events) == ["PickMissed", "Enqueue"] and events[0].uri == pick


def test_your_own_queued_song_does_not_trigger_a_second_pick():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    mine = "spotify:track:not-in-playlist"
    assert f.observe(snap(mine, context=None), T0 + timedelta(minutes=3)) == []
    assert f.queue_seen([pick]) == []
    assert f.session is not None  # a song with no context doesn't end the session


def test_failed_enqueue_is_retried_with_the_same_song():
    f = feeder()
    (pick,) = enqueued(f.observe(snap(SONGS[0]), T0))
    f.enqueue_failed(pick)
    assert enqueued(f.observe(snap(SONGS[0]), T0 + timedelta(seconds=3))) == [pick]


def test_paused_long_enough_ends_it_and_play_starts_a_new_one():
    f = feeder()
    f.observe(snap(SONGS[0]), T0)
    assert f.observe(snap(SONGS[0], playing=False), T0 + timedelta(seconds=10)) == []
    events = f.observe(snap(SONGS[0], playing=False), T0 + IDLE_END + timedelta(seconds=10))
    assert kinds(events) == ["SessionEnded"] and events[0].reason == "idle"
    # Still paused: no new session until playback resumes.
    assert f.observe(snap(SONGS[0], playing=False), T0 + IDLE_END + timedelta(seconds=20)) == []
    assert kinds(f.observe(snap(SONGS[0]), T0 + IDLE_END + timedelta(minutes=1))) == [
        "SessionStarted",
        "Enqueue",
    ]


def test_switching_off_while_paused_is_noticed():
    f = feeder()
    f.observe(snap(SONGS[0]), T0)
    events = f.observe(snap(SONGS[0], shuffle="off", playing=False), T0 + timedelta(seconds=10))
    assert kinds(events) == ["SessionEnded"]


def test_unknown_context_is_unsupported_and_retried_later():
    f = feeder()
    unknown = "spotify:playlist:unknown"
    assert f.observe(snap(SONGS[0], context=unknown), T0) == []
    assert f.state == "unsupported" and "No songs known" in f.reason
    POOLS[unknown] = [Candidate(SONGS[0], 0), Candidate(SONGS[1], 0)]
    try:
        # Within a minute the pool isn't looked up again...
        assert f.observe(snap(SONGS[0], context=unknown), T0 + timedelta(seconds=30)) == []
        # ...after that it is.
        events = f.observe(snap(SONGS[0], context=unknown), T0 + timedelta(minutes=2))
        assert kinds(events) == ["SessionStarted", "Enqueue"]
    finally:
        del POOLS[unknown]


def test_no_context_is_unsupported():
    f = feeder()
    assert f.observe(snap(SONGS[0], context=None), T0) == []
    assert f.state == "unsupported"


def test_podcast_ends_it():
    f = feeder()
    f.observe(snap(SONGS[0]), T0)
    events = f.observe(snap("", kind="episode"), T0 + timedelta(seconds=3))
    assert kinds(events) == ["SessionEnded"] and events[0].reason == "podcast"


def test_ads_are_ignored():
    f = feeder()
    f.observe(snap(SONGS[0]), T0)
    assert f.observe(snap("", kind="ad"), T0 + timedelta(seconds=3)) == []
    assert f.session is not None


def test_shutdown_ends_the_session():
    f = feeder()
    f.observe(snap(SONGS[0]), T0)
    (event,) = f.shutdown()
    assert isinstance(event, SessionEnded) and event.reason == "stopped"
    assert f.shutdown() == []


def test_every_song_comes_up_once_per_round():
    f = feeder()
    events = f.observe(snap(SONGS[0], context=P2), T0)
    heard = [SONGS[0]]
    t = T0
    for _ in range(4):
        (pick,) = enqueued(events)
        t += timedelta(minutes=3)
        heard.append(pick)
        events = f.observe(snap(pick, context=P2), t)
        assert isinstance(events[0], PickStarted)
    assert sorted(heard) == sorted(SONGS[:5])
    assert all(isinstance(e, SessionStarted | Enqueue | PickStarted | PickMissed) for e in events)
