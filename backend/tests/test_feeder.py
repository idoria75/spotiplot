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


class Spotify:
    """Spotify's queue as the feeder sees it: what was added and hasn't played yet, plus
    songs the test puts there."""

    def __init__(self, f: FairShuffleFeeder):
        self.f = f
        self.queue: list[str] = []
        self.checks = 0

    def poll(self, s: PlayerSnapshot, at: datetime) -> list:
        if s.track is not None and s.is_playing and s.track.uri in self.queue:
            self.queue.remove(s.track.uri)
        events = self.f.observe(s, at)
        if self.f.needs_queue_check:
            self.checks += 1
            events += self.f.queue_seen(list(self.queue))
        self.queue += [e.uri for e in events if isinstance(e, Enqueue) and not e.already_queued]
        return events


def test_shuffle_off_does_nothing():
    f = feeder()
    assert Spotify(f).poll(snap(SONGS[0], shuffle="off"), T0) == []
    assert f.state == "off" and f.session is None


def test_switching_on_starts_a_session_and_queues_exactly_one_pick():
    f = feeder()
    sp = Spotify(f)
    events = sp.poll(snap(SONGS[0]), T0)
    assert kinds(events) == ["SessionStarted", "Enqueue"]
    s = f.session
    assert f.state == "on" and s.context_uri == P1 and s.current == SONGS[0]
    (pick,) = enqueued(events)
    assert pick != SONGS[0]  # the song playing when it started is used for this round
    # Same song keeps playing: nothing more is queued, and the queue isn't read again.
    assert sp.poll(snap(SONGS[0]), T0 + timedelta(seconds=3)) == [] and sp.checks == 1
    assert len(f.upcoming(9)) == 9 and pick not in [c.uri for c in f.upcoming(9)]


def test_pick_starting_queues_the_next_one():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    shown_next = f.upcoming(1)[0].uri
    events = sp.poll(snap(pick), T0 + timedelta(minutes=3))
    assert kinds(events) == ["PickStarted", "Enqueue"]
    assert events[0].uri == pick and f.session.playing_pick == pick
    assert enqueued(events) == [shown_next]  # what was shown next is what was queued


def test_your_own_songs_queue_freely_around_the_pick():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    mine = ["spotify:track:mine-a", "spotify:track:mine-b", "spotify:track:mine-c"]
    sp.queue += mine  # queued by hand: they play after the pick
    t = T0
    for uri in [pick, *mine]:
        t += timedelta(minutes=3)
        sp.poll(snap(uri, context=None), t)
    # One new pick when the first one played; none while your songs play (it still waits).
    assert len([u for u in sp.queue if u not in mine]) == 1
    assert f.session.pending == sp.queue[-1]


def test_your_songs_queued_first_play_before_the_next_pick():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    events = sp.poll(snap(pick), T0 + timedelta(minutes=3))
    nxt = enqueued(events)[0]
    sp.queue.insert(0, "spotify:track:mine")  # as if queued before it
    assert sp.poll(snap("spotify:track:mine", context=None), T0 + timedelta(minutes=6)) == []
    assert sp.queue == [nxt]


def test_switching_off_ends_the_session_and_reports_the_stale_pick():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    events = sp.poll(snap(SONGS[0], shuffle="off"), T0 + timedelta(seconds=3))
    assert kinds(events) == ["SessionEnded"]
    assert events[0].reason == "off" and events[0].stale_uri == pick
    assert f.session is None and f.state == "off"
    # Its pick then plays (it can't be removed): nothing new is queued.
    assert sp.poll(snap(pick, shuffle="off"), T0 + timedelta(minutes=3)) == []


def test_switching_on_again_reshuffles_and_reuses_the_waiting_pick():
    f = feeder()
    sp = Spotify(f)
    first = sp.poll(snap(SONGS[0]), T0)
    (pick,) = enqueued(first)
    order1 = [c.uri for c in f.upcoming(9)]
    sp.poll(snap(SONGS[0], shuffle="off"), T0 + timedelta(seconds=3))
    second = sp.poll(snap(SONGS[0]), T0 + timedelta(seconds=6))
    assert kinds(second) == ["SessionStarted", "Enqueue"]
    assert second[0].session.seed != first[0].session.seed
    assert second[1].uri == pick and second[1].already_queued and sp.queue == [pick]
    order2 = [c.uri for c in f.upcoming(9)]
    assert order1 != order2 and pick not in order2


def test_a_pick_gone_from_the_queue_is_replaced():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    sp.queue.clear()  # e.g. cleared in the Spotify app
    events = sp.poll(snap(f.upcoming(1)[0].uri), T0 + timedelta(seconds=30))
    assert kinds(events) == ["PickMissed", "Enqueue"] and events[0].uri == pick


def test_a_pick_gone_while_off_is_not_reused():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    sp.poll(snap(SONGS[0], shuffle="off"), T0 + timedelta(seconds=3))
    sp.queue.clear()
    events = sp.poll(snap(SONGS[0]), T0 + timedelta(seconds=6))
    assert kinds(events) == ["SessionStarted", "Enqueue"] and not events[1].already_queued


def test_a_pick_from_before_a_restart_is_reused():
    seeds = count(1)
    f = FairShuffleFeeder(
        lambda uri: POOLS.get(uri, []), new_seed=lambda: next(seeds), last_added=SONGS[7]
    )
    sp = Spotify(f)
    sp.queue = [SONGS[7]]
    events = sp.poll(snap(SONGS[0]), T0)
    assert kinds(events) == ["SessionStarted", "Enqueue"]
    assert events[1].uri == SONGS[7] and events[1].already_queued and sp.queue == [SONGS[7]]


def test_smart_shuffle_never_starts_it_and_ends_a_running_one():
    f = feeder()
    sp = Spotify(f)
    assert sp.poll(snap(SONGS[0], shuffle="smart"), T0) == []
    assert f.state == "off" and "Smart Shuffle" in f.reason
    sp.poll(snap(SONGS[0]), T0 + timedelta(seconds=3))
    events = sp.poll(snap(SONGS[0], shuffle="smart"), T0 + timedelta(seconds=6))
    assert kinds(events) == ["SessionEnded"] and events[0].reason == "smart shuffle"


def test_another_context_starts_a_new_session():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    events = sp.poll(snap(SONGS[1], context=P2), T0 + timedelta(seconds=3))
    assert kinds(events) == ["SessionEnded", "SessionStarted", "Enqueue"]
    assert events[0].reason == "context changed" and f.session.context_uri == P2
    assert events[2].uri == pick and events[2].already_queued  # it plays next anyway


def test_a_pick_reporting_another_context_does_not_end_the_session():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    events = sp.poll(snap(pick, context=None), T0 + timedelta(minutes=3))
    assert kinds(events) == ["PickStarted", "Enqueue"]
    # Still the pick playing, now reporting some other context: no change either.
    assert sp.poll(snap(pick, context=P2), T0 + timedelta(minutes=3, seconds=3)) == []


def test_a_song_tapped_by_hand_leaves_the_round_and_keeps_the_pick():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    tapped = f.upcoming(3)[2].uri
    assert sp.poll(snap(tapped), T0 + timedelta(seconds=30)) == []
    assert tapped not in [c.uri for c in f.upcoming(9)]
    assert f.session.pending == pick and sp.queue == [pick]


def test_a_song_with_no_context_does_not_end_the_session():
    f = feeder()
    sp = Spotify(f)
    sp.poll(snap(SONGS[0]), T0)
    assert sp.poll(snap("spotify:track:x", context=None), T0 + timedelta(minutes=3)) == []
    assert f.session is not None


def test_failed_enqueue_is_retried_with_the_same_song():
    f = feeder()
    events = f.observe(snap(SONGS[0]), T0) + f.queue_seen([])
    (pick,) = enqueued(events)
    f.enqueue_failed(pick)
    assert f.needs_queue_check
    f.observe(snap(SONGS[0]), T0 + timedelta(seconds=3))
    assert enqueued(f.queue_seen([])) == [pick]


def test_paused_long_enough_ends_it_and_play_starts_a_new_one():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    assert sp.poll(snap(SONGS[0], playing=False), T0 + timedelta(seconds=10)) == []
    events = sp.poll(snap(SONGS[0], playing=False), T0 + IDLE_END + timedelta(seconds=10))
    assert kinds(events) == ["SessionEnded"] and events[0].reason == "idle"
    # Still paused: no new session until playback resumes.
    assert sp.poll(snap(SONGS[0], playing=False), T0 + IDLE_END + timedelta(seconds=20)) == []
    events = sp.poll(snap(SONGS[0]), T0 + IDLE_END + timedelta(minutes=1))
    assert kinds(events) == ["SessionStarted", "Enqueue"]
    assert events[1].already_queued and sp.queue == [pick]  # no second song


def test_pause_and_resume_change_nothing():
    f = feeder()
    sp = Spotify(f)
    (pick,) = enqueued(sp.poll(snap(SONGS[0]), T0))
    session = f.session
    for i in range(1, 20):
        assert sp.poll(snap(SONGS[0], playing=False), T0 + timedelta(seconds=10 * i)) == []
    assert sp.poll(snap(SONGS[0]), T0 + timedelta(minutes=5)) == []
    assert f.session is session and session.pending == pick and sp.queue == [pick]


def test_a_paused_player_s_report_is_ignored_until_playback_resumes():
    f = feeder()
    sp = Spotify(f)
    sp.poll(snap(SONGS[0]), T0)
    paused = [
        snap(SONGS[0], shuffle="off", playing=False),
        snap(SONGS[0], context=P2, playing=False),
        snap(SONGS[0], context=None, playing=False),
    ]
    for i, s in enumerate(paused):
        assert sp.poll(s, T0 + timedelta(seconds=10 * (i + 1))) == []
    assert f.session is not None
    events = sp.poll(snap(SONGS[0], shuffle="off"), T0 + timedelta(minutes=1))
    assert kinds(events) == ["SessionEnded"]


def test_unknown_context_is_unsupported_and_retried_later():
    f = feeder()
    sp = Spotify(f)
    unknown = "spotify:playlist:unknown"
    assert sp.poll(snap(SONGS[0], context=unknown), T0) == []
    assert f.state == "unsupported" and "No songs known" in f.reason
    POOLS[unknown] = [Candidate(SONGS[0], 0), Candidate(SONGS[1], 0)]
    try:
        # Within a minute the pool isn't looked up again...
        assert sp.poll(snap(SONGS[0], context=unknown), T0 + timedelta(seconds=30)) == []
        # ...after that it is.
        events = sp.poll(snap(SONGS[0], context=unknown), T0 + timedelta(minutes=2))
        assert kinds(events) == ["SessionStarted", "Enqueue"]
    finally:
        del POOLS[unknown]


def test_no_context_is_unsupported():
    f = feeder()
    assert Spotify(f).poll(snap(SONGS[0], context=None), T0) == []
    assert f.state == "unsupported"


def test_podcast_ends_it():
    f = feeder()
    sp = Spotify(f)
    sp.poll(snap(SONGS[0]), T0)
    events = sp.poll(snap("", kind="episode"), T0 + timedelta(seconds=3))
    assert kinds(events) == ["SessionEnded"] and events[0].reason == "podcast"


def test_ads_are_ignored():
    f = feeder()
    sp = Spotify(f)
    sp.poll(snap(SONGS[0]), T0)
    assert sp.poll(snap("", kind="ad"), T0 + timedelta(seconds=3)) == []
    assert f.session is not None


def test_shutdown_ends_the_session():
    f = feeder()
    Spotify(f).poll(snap(SONGS[0]), T0)
    (event,) = f.shutdown()
    assert isinstance(event, SessionEnded) and event.reason == "stopped"
    assert f.shutdown() == []


def test_every_song_comes_up_once_per_round():
    f = feeder()
    sp = Spotify(f)
    events = sp.poll(snap(SONGS[0], context=P2), T0)
    heard = [SONGS[0]]
    t = T0
    for _ in range(4):
        (pick,) = enqueued(events)
        t += timedelta(minutes=3)
        heard.append(pick)
        events = sp.poll(snap(pick, context=P2), t)
        assert isinstance(events[0], PickStarted)
    assert sorted(heard) == sorted(SONGS[:5])
    assert all(isinstance(e, SessionStarted | Enqueue | PickStarted | PickMissed) for e in events)
