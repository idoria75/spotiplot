"""Play/skip state machine, driven by player snapshots at simulated poll times."""

from __future__ import annotations

from conftest import FakeClock, load_fixture, player

from spotiplot.monitor.tracker import FinishedPlay, PlayTracker
from spotiplot.spotify.models import parse_player

A, B, C = "spotify:track:A", "spotify:track:B", "spotify:track:C"
DUR = 200_000  # 200 s


class Sim:
    """Drives the tracker; each step() advances the clock then observes."""

    def __init__(self) -> None:
        self.clock = FakeClock()
        self.tracker = PlayTracker()
        self.finished: list[FinishedPlay] = []

    def step(self, dt: float, body) -> None:
        self.clock.advance(dt)
        snap = parse_player(body)
        self.finished += self.tracker.observe(snap, self.clock.now(), self.clock.mono())

    def play_through(self, uri: str, start_ms: int, end_ms: int, every: float = 3.0, **kw):
        """Normal listening from start_ms to end_ms, polled every `every` seconds."""
        pos = start_ms
        while pos + every * 1000 <= end_ms:
            pos += int(every * 1000)
            self.step(every, player(uri, pos, **kw))


def test_full_listen_then_next_track_is_a_play():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 198_000)
    s.step(3, player(B, 1_000))  # A ended ~2 s ago, B is 1 s in
    assert len(s.finished) == 1
    f = s.finished[0]
    assert f.track.uri == A
    assert f.outcome == "play"
    assert abs(f.played_ms - DUR) <= 1_000
    assert s.tracker.pending.track.uri == B


def test_skip_at_30_percent():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 60_000)
    s.step(1, player(B, 500))
    f = s.finished[0]
    assert f.outcome == "skip"
    assert 60_000 <= f.played_ms <= 61_000


def test_skip_just_past_half_is_a_play_thanks_to_tail_credit():
    # Last poll at 99 s (49.5%), skipped at ~101.5 s; B is 0.5 s in at next poll.
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 99_000)
    s.step(3, player(B, 500))
    f = s.finished[0]
    assert f.played_ms > DUR / 2
    assert f.outcome == "play"


def test_long_pause_does_not_count_as_listening():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 30_000)
    s.step(3, player(A, 31_000, playing=False))
    for _ in range(100):  # five minutes paused
        s.step(3, player(A, 31_000, playing=False))
    assert s.finished == []  # a pause is neither play nor skip
    s.step(3, player(B, 0))
    f = s.finished[0]
    assert f.outcome == "skip"
    assert 30_000 <= f.played_ms <= 31_000


def test_pause_then_resume_then_finish_is_a_play():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 90_000)
    s.step(600, player(A, 90_000, playing=False))
    s.step(3, player(A, 92_000, playing=True))
    s.play_through(A, 92_000, 197_000)
    s.step(3, player(B, 0))
    assert s.finished[0].outcome == "play"


def test_seek_forward_is_not_heard():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 30_000)
    s.step(3, player(A, 180_000))  # jumped to 90%
    s.play_through(A, 180_000, 195_000)
    s.step(3, player(B, 0))
    f = s.finished[0]
    assert f.outcome == "skip"
    assert f.played_ms < 55_000


def test_seek_while_paused_is_not_heard():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 30_000)
    s.step(3, player(A, 30_000, playing=False))
    s.step(3, player(A, 31_000, playing=False))
    s.step(3, player(A, 150_000, playing=False))  # scrubbed while paused
    s.step(3, player(B, 0))
    assert s.finished[0].outcome == "skip"


def test_repeat_one_records_each_loop():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 198_000)
    s.step(3, player(A, 1_000))  # looped
    s.play_through(A, 1_000, 198_000)
    s.step(3, player(A, 1_000))  # looped again
    assert [f.outcome for f in s.finished] == ["play", "play"]
    assert s.finished[1].started_at > s.finished[0].started_at


def test_restart_before_half_is_not_a_skip_and_starts_over():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 60_000)
    s.step(3, player(A, 1_000))  # back to the start at 30%
    assert s.finished == []
    assert s.tracker.pending.played_ms <= 1_000  # the share heard starts over
    s.play_through(A, 1_000, 198_000)
    s.step(3, player(B, 1_000))
    assert [f.outcome for f in s.finished] == ["play"]


def test_restart_after_half_counts_a_play_and_can_make_a_second_one():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 120_000)
    s.step(3, player(A, 1_000))  # back to the start at 60%
    assert [f.outcome for f in s.finished] == ["play"]
    assert s.tracker.pending.played_ms <= 1_000
    s.play_through(A, 1_000, 198_000)
    s.step(3, player(B, 1_000))
    assert [f.outcome for f in s.finished] == ["play", "play"]


def test_restart_after_half_then_leaving_the_replay_early_is_a_play_then_a_skip():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 120_000)
    s.step(3, player(A, 1_000))
    s.play_through(A, 1_000, 30_000)
    s.step(3, player(B, 1_000))
    assert [f.outcome for f in s.finished] == ["play", "skip"]


def test_rewinding_mid_track_is_not_a_restart():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 120_000)
    s.step(3, player(A, 60_000))  # back 60 s, not to the start
    assert s.finished == []
    assert s.tracker.pending.played_ms >= 117_000


def test_ad_between_tracks_does_not_finish_anything():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 198_000)
    ad = load_fixture("ad.json")
    for _ in range(10):
        s.step(3, ad)
    assert s.finished == []
    s.step(3, player(B, 1_000))
    assert len(s.finished) == 1
    assert s.finished[0].outcome == "play"
    assert s.tracker.pending.played_ms <= 1_000  # B not credited with ad time


def test_episode_closes_the_pending_track_and_is_not_recorded():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 150_000)
    s.step(3, load_fixture("episode.json"))
    assert len(s.finished) == 1
    assert s.finished[0].outcome == "play"
    assert s.tracker.pending is None
    s.step(3, load_fixture("episode.json"))
    assert len(s.finished) == 1


def test_no_playback_keeps_the_track_open():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 60_000)
    for _ in range(20):
        s.step(15, None)  # device went away
    assert s.finished == []
    assert s.tracker.pending.track.uri == A


def test_startup_mid_track_credits_progress_so_far():
    s = Sim()
    s.step(0, player(A, 120_000))  # monitor starts at 60%
    s.play_through(A, 120_000, 150_000)
    s.step(3, player(B, 0))
    assert s.finished[0].outcome == "play"


def test_new_track_after_long_idle_gets_its_progress():
    s = Sim()
    s.step(0, None)
    s.step(15, player(A, 10_000))
    assert s.tracker.pending.played_ms == 10_000


def test_new_track_initial_credit_capped_by_poll_gap():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 30_000)
    s.step(3, player(B, 90_000))  # jumped straight into the middle of B
    assert s.tracker.pending.played_ms <= 3_000 + 1_500


def test_played_ms_never_exceeds_duration():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 198_000)
    s.step(30, player(B, 0))  # long gap before noticing
    assert s.finished[0].played_ms <= DUR


def test_context_and_shuffle_are_from_when_the_track_started():
    s = Sim()
    s.step(0, player(A, 0, context_uri="spotify:playlist:first", shuffle=True))
    s.play_through(A, 0, 150_000, context_uri="spotify:playlist:first", shuffle=True)
    s.step(3, player(B, 0, context_uri="spotify:album:other"))
    f = s.finished[0]
    assert f.context_uri == "spotify:playlist:first"
    assert f.context_type == "playlist"
    assert f.shuffle_state == "shuffle"


def test_flush_only_keeps_real_plays():
    s = Sim()
    s.step(0, player(A, 0))
    s.play_through(A, 0, 60_000)
    assert s.tracker.flush(s.clock.now()) is None  # 30% heard: unknown, dropped
    s.step(3, player(B, 0))
    s.play_through(B, 0, 150_000)
    f = s.tracker.flush(s.clock.now())
    assert f is not None and f.outcome == "play" and f.track.uri == B


def test_zero_duration_track_does_not_crash():
    s = Sim()
    s.step(0, player(A, 0, duration_ms=0))
    s.step(3, player(A, 3_000, duration_ms=0))
    s.step(3, player(C, 0))
    assert s.finished[0].track.uri == A
