"""Play/skip state machine.

Fed one GET /me/player snapshot per poll, it accumulates how much of the
current track was actually heard (from `progress_ms`, not wall-clock ticks)
and emits a FinishedPlay when the track changes:

- heard > 50% of duration_ms -> "play", otherwise "skip";
- pause/stop is neither: a pending track stays open until a different track
  (or a podcast episode) is observed;
- seeking forward is not counted as heard (progress gain is capped by the
  wall-clock time that elapsed between polls);
- a jump back to the start of the same track (repeat-one, "previous" or
  scrubbing back to 0:00) is a restart, from anywhere in the track: if more
  than half was already heard that listen is recorded as a play and the
  restart starts a new one (so one restart can make two plays); otherwise the
  earlier listen is dropped, not recorded as a skip, and counting starts over;
- ads and empty/unknown items are ignored.

Pure logic: no I/O, time is passed in, so it is unit-testable with fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from spotiplot.spotify.models import PlayerSnapshot, ShuffleState, TrackInfo

Outcome = Literal["play", "skip"]

# Tolerance for timing jitter between our clock and Spotify's progress_ms.
SLACK_MS = 1500
# How close to the start (beyond the time since the last poll) a jump back must
# land to count as a restart rather than a rewind.
RESTART_WINDOW_MS = 5000


def outcome_for(played_ms: int, duration_ms: int) -> Outcome:
    return "play" if played_ms * 2 > duration_ms else "skip"


@dataclass
class PendingPlay:
    track: TrackInfo
    started_at: datetime
    played_ms: int
    last_progress_ms: int
    last_mono: float
    last_playing: bool
    context_uri: str | None
    context_type: str | None
    shuffle_state: ShuffleState


@dataclass(frozen=True)
class FinishedPlay:
    track: TrackInfo
    started_at: datetime
    ended_at: datetime
    played_ms: int
    outcome: Outcome
    context_uri: str | None
    context_type: str | None
    shuffle_state: ShuffleState


class PlayTracker:
    def __init__(self) -> None:
        self._pending: PendingPlay | None = None
        self._last_mono: float | None = None

    @property
    def pending(self) -> PendingPlay | None:
        return self._pending

    def observe(self, snap: PlayerSnapshot, now: datetime, mono: float) -> list[FinishedPlay]:
        """Process one snapshot. `mono` is a monotonic clock in seconds."""
        finished: list[FinishedPlay] = []
        prev_mono, self._last_mono = self._last_mono, mono

        if snap.kind != "track" or snap.track is None:
            if snap.kind == "episode" and self._pending is not None:
                finished.append(self._close(now, mono, snap.progress_ms))
            return finished

        pending = self._pending
        if pending is not None and pending.track.uri == snap.track.uri:
            elapsed_ms = (mono - pending.last_mono) * 1000
            if self._is_restart(pending, snap.progress_ms, elapsed_ms):
                done = self._close(now, mono, snap.progress_ms)
                if done.outcome == "play":
                    finished.append(done)
                self._open(snap, now, mono, credit_ms=min(snap.progress_ms, elapsed_ms + SLACK_MS))
            else:
                self._advance(pending, snap, mono, elapsed_ms)
            return finished

        if pending is not None:
            finished.append(self._close(now, mono, snap.progress_ms))

        if prev_mono is None:
            # First observation since startup: assume the track was heard from the start.
            credit = snap.progress_ms
        else:
            credit = min(snap.progress_ms, (mono - prev_mono) * 1000 + SLACK_MS)
        self._open(snap, now, mono, credit_ms=credit)
        return finished

    def flush(self, now: datetime) -> FinishedPlay | None:
        """Close the pending track without seeing what came next (e.g. on shutdown).

        Only returns a result when it already qualifies as a play; an unfinished
        track is dropped rather than recorded as a skip we never witnessed.
        """
        pending, self._pending = self._pending, None
        if pending is None:
            return None
        if outcome_for(pending.played_ms, pending.track.duration_ms) != "play":
            return None
        return self._finished(pending, ended_at=now)

    # -- internals ---------------------------------------------------------

    @staticmethod
    def _is_restart(pending: PendingPlay, progress_ms: int, elapsed_ms: float) -> bool:
        """A jump back from anywhere to (near) the start: progress went down, and the
        new position is no further than could have been played since the restart."""
        if progress_ms >= pending.last_progress_ms:
            return False
        return progress_ms <= elapsed_ms + RESTART_WINDOW_MS

    @staticmethod
    def _advance(
        pending: PendingPlay, snap: PlayerSnapshot, mono: float, elapsed_ms: float
    ) -> None:
        if pending.last_playing or snap.is_playing:
            gained = snap.progress_ms - pending.last_progress_ms
            pending.played_ms += int(max(0.0, min(gained, elapsed_ms + SLACK_MS)))
            _cap(pending)
        pending.last_progress_ms = snap.progress_ms
        pending.last_mono = mono
        pending.last_playing = snap.is_playing

    def _open(self, snap: PlayerSnapshot, now: datetime, mono: float, credit_ms: float) -> None:
        assert snap.track is not None
        self._pending = PendingPlay(
            track=snap.track,
            started_at=now - timedelta(milliseconds=snap.progress_ms),
            played_ms=int(max(0.0, credit_ms)),
            last_progress_ms=snap.progress_ms,
            last_mono=mono,
            last_playing=snap.is_playing,
            context_uri=snap.context_uri,
            context_type=snap.context_type,
            shuffle_state=snap.shuffle_state,
        )
        _cap(self._pending)

    def _close(self, now: datetime, mono: float, next_progress_ms: int) -> FinishedPlay:
        """Finish the pending track; the next item has been playing for next_progress_ms."""
        pending, self._pending = self._pending, None
        assert pending is not None
        if pending.last_playing:
            # Time between our last look and the switch = elapsed minus how far
            # the next item already got. Never more than what was left.
            elapsed_ms = (mono - pending.last_mono) * 1000
            tail = elapsed_ms - next_progress_ms
            duration = pending.track.duration_ms
            remaining = duration - pending.last_progress_ms if duration > 0 else tail
            pending.played_ms += int(max(0.0, min(tail, remaining)))
            _cap(pending)
        ended_at = max(pending.started_at, now - timedelta(milliseconds=next_progress_ms))
        return self._finished(pending, ended_at=ended_at)

    @staticmethod
    def _finished(pending: PendingPlay, ended_at: datetime) -> FinishedPlay:
        return FinishedPlay(
            track=pending.track,
            started_at=pending.started_at,
            ended_at=ended_at,
            played_ms=pending.played_ms,
            outcome=outcome_for(pending.played_ms, pending.track.duration_ms),
            context_uri=pending.context_uri,
            context_type=pending.context_type,
            shuffle_state=pending.shuffle_state,
        )


def _cap(pending: PendingPlay) -> None:
    if pending.track.duration_ms > 0:
        pending.played_ms = min(pending.played_ms, pending.track.duration_ms)
