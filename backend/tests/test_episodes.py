"""Podcast listening segments, driven by player snapshots at simulated poll times."""

from __future__ import annotations

from conftest import FakeClock, episode, load_fixture, player

from spotiplot.monitor.episodes import SEGMENT_MAX_MS, EpisodeListen, EpisodeTracker
from spotiplot.spotify.models import parse_player

E1, E2 = "spotify:episode:e1", "spotify:episode:e2"


class Sim:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.tracker = EpisodeTracker()
        self.done: list[EpisodeListen] = []

    def step(self, dt: float, body) -> None:
        self.clock.advance(dt)
        snap = parse_player(body)
        self.done += self.tracker.observe(snap, self.clock.now(), self.clock.mono())

    def listen(self, uri: str, start_ms: int, seconds: int, every: float = 3.0, speed: float = 1.0):
        pos = start_ms
        for _ in range(int(seconds / every)):
            pos += int(every * 1000 * speed)
            self.step(every, episode(uri, pos))
        return pos


def total(done: list[EpisodeListen]) -> int:
    return sum(d.listened_ms for d in done)


def test_parses_episode_and_show():
    snap = parse_player(episode(E1, 5_000))
    assert snap.kind == "episode" and snap.track is None
    assert snap.episode.show_uri == "spotify:show:s1"
    assert snap.episode.show_name == "Some show" and snap.episode.publisher == "Pub"


def test_show_without_uri_still_groups_by_name():
    snap = parse_player(load_fixture("episode.json"))
    assert snap.episode.show_uri == "spotiplot:show:Some show"


def test_pause_closes_a_segment_and_resume_opens_another():
    s = Sim()
    s.step(0, episode(E1, 600_000))  # startup, 10 min in: nothing credited
    pos = s.listen(E1, 600_000, 60)
    s.step(3, episode(E1, pos + 3_000, playing=False))
    assert len(s.done) == 1
    assert abs(s.done[0].listened_ms - 63_000) <= 1_000
    for _ in range(10):  # a long pause adds nothing
        s.step(10, episode(E1, pos + 3_000, playing=False))
    s.listen(E1, pos + 3_000, 30)
    s.step(3, player("spotify:track:A", 1_000))  # music takes over
    assert len(s.done) == 2
    assert abs(s.done[1].listened_ms - 32_000) <= 1_500
    assert s.tracker.current is None


def test_long_sittings_are_split_and_seeking_is_not_counted():
    s = Sim()
    s.step(0, player("spotify:track:A", 0))
    s.step(3, episode(E1, 2_000))  # started between polls: its 2 s count
    pos = s.listen(E1, 2_000, 20 * 60)
    s.step(3, episode(E1, pos + 600_000))  # skipped ahead 10 minutes
    # A segment ends on the poll that takes it past the limit.
    assert all(d.listened_ms < SEGMENT_MAX_MS + 5_000 for d in s.done)
    assert len(s.done) == 1  # first 15 min closed; the rest is still open
    rest = s.tracker.flush(s.clock.now())
    assert rest is not None
    assert abs(s.done[0].listened_ms + rest.listened_ms - (2_000 + 20 * 60_000 + 4_500)) <= 3_000


def test_fast_playback_counts_real_time():
    s = Sim()
    s.step(0, episode(E1, 0))
    s.listen(E1, 0, 60, speed=2.0)
    done = s.tracker.flush(s.clock.now())
    # Two minutes of the episode in one minute: at most a minute (plus poll slack) counted.
    assert done is not None and done.listened_ms <= 60_000 + 20 * 1_500


def test_switching_episode_closes_the_previous_one():
    s = Sim()
    s.step(0, episode(E1, 0))
    s.listen(E1, 0, 30)
    s.step(3, episode(E2, 1_000))
    assert [d.episode.uri for d in s.done] == [E1]
    assert s.tracker.current.uri == E2
