"""Fair-shuffle feeder: decides what to add to Spotify's queue. Pure logic, no I/O.

Spotify's regular shuffle switch is the control: while it is on in a context with known
songs, a session runs; each time it is switched on (or another context starts with it on),
a new session draws a new order. Smart Shuffle and shuffle off mean no session.

Spotify's API can only append to the queue, and its queue listing mixes the songs you
queued with the playlist's own upcoming ones. So spotiplot remembers the last song it added
and, each time a song starts, looks for it in the queue: still there, nothing is added;
gone (it played, or it was removed), the next pick is added. At most one fair pick waits in
the queue, songs you queue yourself go in around it as you like, and a song added by an
earlier session (or before a restart) is reused instead of a second one being added.

While paused nothing changes: the switch and the context are read again once playback
resumes (a paused or inactive player doesn't always report them faithfully).

The service feeds every player snapshot to observe() and carries out the returned events
(database writes, POST /me/player/queue). When `needs_queue_check` is set it reads
GET /me/player/queue and answers with the queue's URIs through queue_seen().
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
    already_queued: bool = False  # added earlier and still queued: record it, don't add it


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
        last_added: str | None = None,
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
        # The last song spotiplot added to Spotify's queue, until it plays or leaves it
        # (it outlives sessions, and restarts through the database).
        self._last_added: str | None = last_added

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
        if uri == self._last_added:
            self._last_added = None  # it is playing: no longer queued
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

        return events + self._track(uri)

    def queue_seen(self, uris: Sequence[str]) -> list[Event]:
        """The service's answer to needs_queue_check: the URIs now in Spotify's queue."""
        self.needs_queue_check = False
        s = self.session
        if s is None:
            return []
        last = self._last_added
        if last is not None and last in uris:
            if s.pending == last:
                return []  # still waiting: nothing to add
            # Added by an earlier session: it plays next anyway, so it is this one's pick.
            s.pending = last
            s.round.mark_used(last)
            return [Enqueue(s, last, already_queued=True)]
        self._last_added = None
        events: list[Event] = []
        if s.pending is not None:  # it left the queue without playing
            events.append(PickMissed(s, s.pending))
            s.pending = None
        return events + self._feed()

    def enqueue_failed(self, uri: str) -> None:
        """POST /me/player/queue failed: try the same song again on the next poll."""
        s = self.session
        if s is not None and s.pending == uri:
            s.pending = None
            self._retry_uri = uri
            if self._last_added == uri:
                self._last_added = None
            self.needs_queue_check = True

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
        self.needs_queue_check = True  # queue_seen() adds the first pick, unless one waits
        return [SessionStarted(s)]

    def _end(self, reason: str) -> list[Event]:
        s, self.session = self.session, None
        self.needs_queue_check = False
        self._retry_uri = None
        self.state, self.reason = "off", None
        if s is None:
            return []
        return [SessionEnded(s, reason, s.pending)]

    def _track(self, uri: str) -> list[Event]:
        s = self.session
        assert s is not None
        if uri == s.current:
            return []
        s.current = uri
        s.playing_pick = None
        self.needs_queue_check = True  # a song started: is a pick still waiting?
        if uri == s.pending:
            s.pending = None
            s.playing_pick = uri
            return [PickStarted(s, uri)]
        # Tapped by hand, the context's own next song, or one you queued yourself.
        s.round.mark_used(uri)
        return []

    def _feed(self) -> list[Event]:
        s = self.session
        if s is None or s.pending is not None:
            return []
        if self._retry_uri is not None:
            uri, self._retry_uri = self._retry_uri, None
        else:
            pick = s.round.take()
            if pick is None:
                return []
            uri = pick.uri
        s.pending = self._last_added = uri
        return [Enqueue(s, uri)]
