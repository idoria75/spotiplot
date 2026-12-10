"""Podcast listening time.

Episodes are not plays: there is no play/skip, and one episode is often heard over
several sittings. Fed the same GET /me/player snapshots as PlayTracker, this emits
listening *segments*: stretches of one episode heard without a pause.

- Time heard comes from progress_ms gains, capped by the wall-clock time between polls,
  so seeking forward isn't counted, and 1.5x/2x playback counts real time spent.
- A segment ends on pause, when something else plays, or after SEGMENT_MAX_MS, so long
  sittings spread over the hours they happened in (for the weekday/hour heatmap).
- Resuming an episode later (even after a restart) only credits progress made since, never
  where it already was: unlike songs, episodes are rarely started from the beginning.

Pure logic: no I/O, time is passed in.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from spotiplot.monitor.tracker import SLACK_MS
from spotiplot.spotify.models import EpisodeInfo, PlayerSnapshot

SEGMENT_MAX_MS = 15 * 60 * 1000
# Segments shorter than this (a glance at an episode) aren't recorded.
MIN_SEGMENT_MS = 1000


@dataclass(frozen=True)
class EpisodeListen:
    episode: EpisodeInfo
    started_at: datetime
    ended_at: datetime
    listened_ms: int


@dataclass
class _Last:
    """The previous episode observation."""

    uri: str
    progress_ms: int
    mono: float
    playing: bool


@dataclass
class _Segment:
    episode: EpisodeInfo
    started_at: datetime
    listened_ms: int = 0


class EpisodeTracker:
    def __init__(self) -> None:
        self._last: _Last | None = None
        self._segment: _Segment | None = None
        self._last_mono: float | None = None

    @property
    def current(self) -> EpisodeInfo | None:
        """The episode of the open segment, if one is being heard."""
        return self._segment.episode if self._segment else None

    def observe(self, snap: PlayerSnapshot, now: datetime, mono: float) -> list[EpisodeListen]:
        out: list[EpisodeListen] = []
        prev, prev_mono = self._last, self._last_mono
        self._last_mono = mono

        ep = snap.episode if snap.kind == "episode" else None
        if ep is None:
            if self._segment is not None and prev is not None and prev.playing:
                # Something else started: credit the time until it did, up to the episode end.
                elapsed = (mono - prev.mono) * 1000
                tail = elapsed - (snap.progress_ms if snap.kind == "track" else elapsed)
                remaining = self._segment.episode.duration_ms - prev.progress_ms
                self._segment.listened_ms += int(max(0.0, min(tail, remaining)))
            out += self._close(now)
            self._last = None
            return out

        if prev is not None and prev.uri == ep.uri:
            elapsed = (mono - prev.mono) * 1000
            gained = snap.progress_ms - prev.progress_ms if (prev.playing or snap.is_playing) else 0
            gained = max(0.0, min(gained, elapsed + SLACK_MS))
        else:
            out += self._close(now)
            # Started since the last poll: credit at most the time since then. At startup
            # (no previous poll) nothing: we don't know when it was heard.
            gained = 0.0
            if prev_mono is not None and snap.is_playing:
                gained = max(0.0, min(snap.progress_ms, (mono - prev_mono) * 1000 + SLACK_MS))

        if gained > 0:
            if self._segment is None:
                self._segment = _Segment(ep, started_at=now - timedelta(milliseconds=gained))
            self._segment.listened_ms += int(gained)

        if self._segment is not None and (
            not snap.is_playing or self._segment.listened_ms >= SEGMENT_MAX_MS
        ):
            out += self._close(now)
        self._last = _Last(ep.uri, snap.progress_ms, mono, snap.is_playing)
        return out

    def flush(self, now: datetime) -> EpisodeListen | None:
        """Close the open segment (e.g. on shutdown)."""
        done = self._close(now)
        self._last = None
        return done[0] if done else None

    def _close(self, now: datetime) -> list[EpisodeListen]:
        seg, self._segment = self._segment, None
        if seg is None or seg.listened_ms < MIN_SEGMENT_MS:
            return []
        ended = max(now, seg.started_at + timedelta(milliseconds=seg.listened_ms))
        return [EpisodeListen(seg.episode, seg.started_at, ended, seg.listened_ms)]
