"""Fair-shuffle feeder: decides what to add to Spotify's queue. Pure logic, no I/O.

Spotify's regular shuffle switch is the control: while it is on in a context with known
songs, a session runs; each time it is switched on (or another context starts with it on),
a new session draws a new order. Smart Shuffle and shuffle off mean no session.

Spotify's API can only append to the queue, so exactly one pick is kept waiting there:
the next one is added as soon as the previous pick starts playing. Songs you queue
yourself therefore play after at most that one pick, and ending a session leaves at most
one stray pick behind (it plays once; it can't be removed). A session that starts while
such a leftover may still be queued (resumed after a long pause, shuffle toggled, spotiplot
restarted) first checks the queue: a leftover still there becomes its first pick instead of
a second song being added behind it.

While paused nothing changes: the switch and the context are read again once playback
resumes (a paused or inactive player doesn't always report them faithfully).

The service feeds every player snapshot to observe() and carries out the returned events
(database writes, POST /me/player/queue). When a song other than the waiting pick starts,
the feeder can't tell whether the pick is still queued: it sets `needs_queue_check`, and the
service answers with the queue's URIs through queue_seen().
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from spotiplot.shuffle.engine import Candidate, ShuffleRound
from spotiplot.spotify.models import PlayerSnapshot

# A session ends after this long without anything playing.
IDLE_END = timedelta(minutes=30)
# How often to look again for the songs of a context that had none.
UNSUPPORTED_RETRY = timedelta(minutes=1)

FeederState = Literal["off", "on", "unsupported"]


@dataclass
class Session:
    context_uri: str
    seed: int
    started_at: datetime
    round: ShuffleRound
    id: int | None = None  # set by the service once stored
    pending: str | None = None  # pick waiting in Spotify's queue
    current: str | None = None  # track playing now
    playing_pick: str | None = None  # `current`, when it is one of our picks


@dataclass(frozen=True)
class SessionStarted:
    session: Session


@dataclass(frozen=True)
class SessionEnded:
    session: Session
    reason: str
    stale_uri: str | None  # pick still in Spotify's queue


@dataclass(frozen=True)
class Enqueue:
    session: Session
    uri: str
    already_queued: bool = False  # a leftover pick kept: record it, don't add it again


@dataclass(frozen=True)
class PickStarted:
    session: Session
    uri: str


@dataclass(frozen=True)
class PickMissed:
    session: Session
    uri: str


Event = SessionStarted | SessionEnded | Enqueue | PickStarted | PickMissed


class FairShuffleFeeder:
    def __init__(
        self,
        load_pool: Callable[[str], Sequence[Candidate]],
        new_seed: Callable[[], int] = lambda: random.SystemRandom().randrange(2**31),
        leftover: str | None = None,
    ) -> None:
        self._load_pool = load_pool
        self._new_seed = new_seed
        self.session: Session | None = None
        self.state: FeederState = "off"
        self.reason: str | None = None
        self.needs_queue_check = False
        self._idle_since: datetime | None = None
        self._unsupported: tuple[str, datetime] | None = None
        self._retry_uri: str | None = None
        # A pick of an ended session (or of before a restart) that may still be queued.
        self._leftover: str | None = leftover

    # -- input ----------------------------------------------------------------

    def observe(self, snap: PlayerSnapshot, now: datetime) -> list[Event]:
        events: list[Event] = []
        s = self.session

        if snap.kind in ("ad", "unknown"):
            return events
        if snap.kind == "none" or not snap.is_playing:
            self._idle_since = self._idle_since or now
            if s is not None and now - self._idle_since >= IDLE_END:
                return self._end("idle")
            return events  # paused: decide again once playback resumes
        else:
            self._idle_since = None

        if snap.kind == "episode" or snap.track is None:
            if s is not None:
                events += self._end("podcast")
            self.state, self.reason = "off", None
            return events

        uri = snap.track.uri
        if uri == self._leftover:
            self._leftover = None  # it is playing: no longer queued
        shuffle_on = snap.shuffle_state == "shuffle"
        # A song we queued, or one you queued, may report no context (or another one): only
        # a different context while one of the context's own songs plays counts as a change.
        context = snap.context_uri

        if s is not None:
            if not shuffle_on:
                events += self._end("smart shuffle" if snap.shuffle_state == "smart" else "off")
            elif (
                context is not None
                and context != s.context_uri
                and uri not in (s.pending, s.playing_pick)
            ):
                events += self._end("context changed")

        if self.session is None:
            if not shuffle_on:
                self.state = "off"
                self.reason = (
                    "Smart Shuffle is on: fair shuffle only follows regular shuffle"
                    if snap.shuffle_state == "smart"
                    else None
                )
                return events
            if context is None:
                self.state, self.reason = "unsupported", "Not playing from a playlist or album"
                return events
            return events + self._start(context, uri, now)

        events += self._track(uri)
        events += self._feed()
        return events

    def queue_seen(self, uris: Sequence[str]) -> list[Event]:
        """The service's answer to needs_queue_check: the URIs now in Spotify's queue."""
        self.needs_queue_check = False
        s = self.session
        if s is None:
            return []
        if s.pending is None and self._leftover is not None:
            leftover, self._leftover = self._leftover, None
            if leftover not in uris:
                return self._feed()
            s.pending = leftover  # it plays next anyway: it is this session's first pick
            s.round.mark_used(leftover)
            return [Enqueue(s, leftover, already_queued=True)]
        if s.pending is None:
            return self._feed()
        if s.pending in uris:
            return []
        missed = PickMissed(s, s.pending)
        s.pending = None
        return [missed, *self._feed()]

    def enqueue_failed(self, uri: str) -> None:
        """POST /me/player/queue failed: try the same song again on the next poll."""
        s = self.session
        if s is not None and s.pending == uri:
            s.pending = None
            self._retry_uri = uri

    def shutdown(self) -> list[Event]:
        return self._end("stopped") if self.session is not None else []

    # -- output for the UI --------------------------------------------------

    def upcoming(self, n: int) -> list[Candidate]:
        """The songs after the waiting pick (a preview: a reshuffle redraws them)."""
        s = self.session
        if s is None:
            return []
        return s.round.peek(n)

    # -- internals ----------------------------------------------------------

    def _start(self, context: str, current: str, now: datetime) -> list[Event]:
        if self._unsupported is not None:
            ctx, since = self._unsupported
            if ctx == context and now - since < UNSUPPORTED_RETRY:
                return []
        pool = list(self._load_pool(context))
        if not pool:
            self._unsupported = (context, now)
            self.state, self.reason = "unsupported", "No songs known for this context yet"
            return []
        self._unsupported = None
        seed = self._new_seed()
        s = Session(context, seed, now, ShuffleRound(pool, random.Random(seed)), current=current)
        s.round.mark_used(current)
        self.session = s
        self.state, self.reason = "on", None
        self._retry_uri = None
        if self._leftover is not None:
            self.needs_queue_check = True  # is it still queued? (queue_seen decides)
            return [SessionStarted(s)]
        return [SessionStarted(s), *self._feed()]

    def _end(self, reason: str) -> list[Event]:
        s, self.session = self.session, None
        self.needs_queue_check = False
        self._retry_uri = None
        self.state, self.reason = "off", None
        if s is None:
            return []
        if s.pending is not None:
            self._leftover = s.pending
        return [SessionEnded(s, reason, s.pending)]

    def _track(self, uri: str) -> list[Event]:
        s = self.session
        assert s is not None
        if uri == s.current:
            return []
        s.current = uri
        s.playing_pick = None
        if uri == s.pending:
            s.pending = None
            s.playing_pick = uri
            return [PickStarted(s, uri)]
        # Tapped by hand, the context's own next song, or one you queued yourself.
        s.round.mark_used(uri)
        if s.pending is not None:
            self.needs_queue_check = True
        return []

    def _feed(self) -> list[Event]:
        s = self.session
        if s is None or s.pending is not None or self._leftover is not None:
            return []  # a pick is waiting, or a leftover's queue check is
        if self._retry_uri is not None:
            uri, self._retry_uri = self._retry_uri, None
        else:
            pick = s.round.take()
            if pick is None:
                return []
            uri = pick.uri
        s.pending = uri
        return [Enqueue(s, uri)]
