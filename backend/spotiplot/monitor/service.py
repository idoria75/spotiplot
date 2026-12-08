"""Polling loop: GET /me/player -> PlayTracker -> plays table.

Never exits on errors: every failure becomes a state shown in /api/status,
and the loop keeps polling at a slower pace.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal

from spotiplot.config import Settings
from spotiplot.db import library, repo
from spotiplot.db import shuffle as shuffle_db
from spotiplot.monitor.episodes import EpisodeListen, EpisodeTracker
from spotiplot.monitor.tracker import FinishedPlay, PlayTracker
from spotiplot.shuffle.feeder import (
    Enqueue,
    Event,
    FairShuffleFeeder,
    PickMissed,
    PickStarted,
    SessionEnded,
    SessionStarted,
)
from spotiplot.spotify.client import SpotifyClient
from spotiplot.spotify.errors import (
    NeedsLogin,
    NotConfigured,
    RateLimited,
    SpotifyAPIError,
    SpotifyUnavailable,
)
from spotiplot.spotify.models import PlayerSnapshot, parse_player, parse_track
from spotiplot.spotify.tokens import TokenStore
from spotiplot.timeutil import to_db, utcnow

log = logging.getLogger(__name__)

MonitorState = Literal[
    "starting",
    "not_configured",
    "needs_login",
    "running",
    "rate_limited",
    "unavailable",
    "error",
]

PLAYING_INTERVAL = 3.0
PAUSED_INTERVAL = 10.0
IDLE_INTERVAL = 15.0
ERROR_INTERVAL = 30.0
LOGIN_WAIT_INTERVAL = 60.0
# After failing this long, check recently-played for plays we missed.
OUTAGE_RECONCILE_AFTER = 60.0
# Tolerance when matching recently-played items to plays we already recorded.
RECONCILE_MATCH_SLACK = timedelta(minutes=2)


class MonitorService:
    def __init__(
        self,
        *,
        settings: Settings,
        store: TokenStore,
        client: SpotifyClient,
        conn: sqlite3.Connection,
        now: Callable[[], datetime] = utcnow,
        mono: Callable[[], float] = time.monotonic,
    ):
        self.settings = settings
        self.store = store
        self.client = client
        self.conn = conn
        self.now = now
        self.mono = mono
        self.tracker = PlayTracker()
        self.episodes = EpisodeTracker()
        # Called with a playlist/album URI the first time a play is saved in a context that
        # has no stored entry yet (main.py wires it to the library sync).
        self.on_new_context: Callable[[str], None] | None = None
        self._signaled_contexts: set[str] = set()
        # Fair shuffle (None when SPOTIPLOT_FAIR_SHUFFLE=off).
        self.shuffle: FairShuffleFeeder | None = None
        self.shuffle_error: str | None = None
        self._fair_playing: tuple[str, int] | None = None  # (track uri, session id)
        if settings.fair_shuffle:
            leftover = shuffle_db.end_open_sessions(conn, now())
            self.shuffle = FairShuffleFeeder(
                lambda uri: shuffle_db.pool(self.conn, uri), leftover=leftover
            )

        self.state: MonitorState = "starting"
        self.last_error: str | None = None
        self.last_poll_at: datetime | None = None
        self.last_snapshot: PlayerSnapshot | None = None
        self.retry_at: datetime | None = None

        self._failing_since: float | None = None
        self._reconcile_pending = True  # once at startup
        self._wake = asyncio.Event()

    # -- loop ----------------------------------------------------------------

    async def run(self) -> None:
        log.info("Monitor started")
        while True:
            self._wake.clear()
            delay = await self.tick()
            self.retry_at = self.now() + timedelta(seconds=delay)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except TimeoutError:
                pass

    def wake(self, *, reconcile: bool = False) -> None:
        """Poll now (e.g. right after login)."""
        if reconcile:
            self._reconcile_pending = True
        self._wake.set()

    async def tick(self) -> float:
        """One poll. Returns seconds to wait before the next one."""
        if not self.settings.configured:
            return self._fail(
                "not_configured", "Spotify credentials are not configured", LOGIN_WAIT_INTERVAL
            )
        if self.store.get() is None:
            return self._fail("needs_login", None, LOGIN_WAIT_INTERVAL)

        try:
            data = await self.client.player()
            self._record_raw(data)
            snap = parse_player(data)
            now, mono = self.now(), self.mono()
            for play in self.tracker.observe(snap, now, mono):
                self._save(play)
            for listen in self.episodes.observe(snap, now, mono):
                self._save_listen(listen)
        except NeedsLogin as e:
            return self._fail("needs_login", str(e), LOGIN_WAIT_INTERVAL)
        except NotConfigured as e:
            return self._fail("not_configured", str(e), LOGIN_WAIT_INTERVAL)
        except RateLimited as e:
            return self._fail("rate_limited", str(e), e.retry_after)
        except SpotifyUnavailable as e:
            return self._fail("unavailable", str(e), ERROR_INTERVAL)
        except SpotifyAPIError as e:
            return self._fail("error", str(e), ERROR_INTERVAL)
        except Exception as e:
            log.exception("Unexpected monitor error")
            return self._fail("error", repr(e), ERROR_INTERVAL)

        self._succeed(snap)
        if self.shuffle is not None:
            await self._feed_shuffle(snap, now)
        # Reconcile after observing, so a track that ended during an outage is
        # first closed by the tracker and then deduplicated, not inserted twice.
        if self._reconcile_pending:
            self._reconcile_pending = False
            try:
                await self.reconcile()
            except Exception as e:
                log.warning("Reconciling with recently-played failed: %r", e)

        if snap.kind == "none":
            return IDLE_INTERVAL
        return PLAYING_INTERVAL if snap.is_playing else PAUSED_INTERVAL

    def shutdown(self) -> None:
        """Keep the current track if it already counts as a play, and the podcast time heard."""
        play = self.tracker.flush(self.now())
        if play is not None:
            self._save(play)
        listen = self.episodes.flush(self.now())
        if listen is not None:
            self._save_listen(listen)
        if self.shuffle is not None:
            for event in self.shuffle.shutdown():
                self._record_shuffle_event(event, self.now())

    # -- recently-played backfill -------------------------------------------

    async def reconcile(self) -> int:
        """Insert plays missed while the monitor was down.

        Only plays after the newest recorded one are considered, and nothing is
        imported into an empty database (v2 starts fresh). Backfilled rows have
        played_ms = NULL: recently-played has no skip information.
        """
        latest = repo.latest_play_started_at(self.conn)
        if latest is None:
            return 0
        data = await self.client.recently_played(after_ms=int(latest.timestamp() * 1000))
        inserted = 0
        items = [i for i in data.get("items") or [] if isinstance(i, dict)]
        for item in sorted(items, key=lambda i: str(i.get("played_at", ""))):
            track = parse_track(item.get("track"))
            played_at_raw = item.get("played_at")
            if track is None or not isinstance(played_at_raw, str):
                continue
            try:
                played_at = datetime.fromisoformat(played_at_raw)
            except ValueError:
                continue
            # played_at is when playback of the track was logged (around its end).
            started_at = played_at - timedelta(milliseconds=track.duration_ms)
            if repo.play_exists_between(
                self.conn,
                track.uri,
                started_at - RECONCILE_MATCH_SLACK,
                played_at + RECONCILE_MATCH_SLACK,
            ):
                continue
            context = item.get("context") if isinstance(item.get("context"), dict) else {}
            repo.record_play(
                self.conn,
                track=track,
                started_at=started_at,
                ended_at=played_at,
                played_ms=None,
                outcome="play",
                context_uri=context.get("uri"),
                context_type=context.get("type"),
                shuffle_state=None,
            )
            inserted += 1
        if inserted:
            log.info("Backfilled %d play(s) from recently-played", inserted)
        return inserted

    # -- helpers -------------------------------------------------------------

    def _save(self, play: FinishedPlay) -> None:
        source, session_id = "organic", None
        if self._fair_playing is not None and self._fair_playing[0] == play.track.uri:
            source, session_id = "fair_shuffle", self._fair_playing[1]
            self._fair_playing = None
            shuffle_db.set_pick_outcome(self.conn, session_id, play.track.uri, play.outcome)
        repo.record_play(
            self.conn,
            track=play.track,
            started_at=play.started_at,
            ended_at=play.ended_at,
            played_ms=play.played_ms,
            outcome=play.outcome,
            context_uri=play.context_uri,
            context_type=play.context_type,
            shuffle_state=play.shuffle_state,
            source=source,
            session_id=session_id,
        )
        self._signal_new_context(play.context_uri, play.context_type)
        log.info(
            "%s%s: %s - %s (%d/%d ms)",
            play.outcome.upper(),
            " (fair shuffle)" if source == "fair_shuffle" else "",
            play.track.artist_names,
            play.track.title,
            play.played_ms,
            play.track.duration_ms,
        )

    def _save_listen(self, listen: EpisodeListen) -> None:
        repo.record_episode_listen(
            self.conn,
            episode=listen.episode,
            started_at=listen.started_at,
            ended_at=listen.ended_at,
            listened_ms=listen.listened_ms,
        )
        log.info(
            "PODCAST: %s - %s (%d ms)",
            listen.episode.show_name,
            listen.episode.title,
            listen.listened_ms,
        )

    def _signal_new_context(self, uri: str | None, type_: str | None) -> None:
        if (
            self.on_new_context is None
            or not uri
            or type_ not in ("playlist", "album")
            or uri in self._signaled_contexts
        ):
            return
        self._signaled_contexts.add(uri)
        if not library.is_known_context(self.conn, uri):
            self.on_new_context(uri)

    def _succeed(self, snap: PlayerSnapshot) -> None:
        if self._failing_since is not None:
            if self.mono() - self._failing_since >= OUTAGE_RECONCILE_AFTER:
                self._reconcile_pending = True
            log.info("Monitor recovered from %s", self.state)
        self._failing_since = None
        self.state = "running"
        self.last_error = None
        self.last_poll_at = self.now()
        self.last_snapshot = snap

    def _fail(self, state: MonitorState, error: str | None, delay: float) -> float:
        if self.state != state:
            log.warning("Monitor state -> %s%s", state, f": {error}" if error else "")
        if self._failing_since is None:
            self._failing_since = self.mono()
        self.state = state
        self.last_error = error
        return max(delay, 1.0)

    def _record_raw(self, data: Any, kind: str = "player") -> None:
        if self.settings.record_dir is None:
            return
        try:
            self.settings.record_dir.mkdir(parents=True, exist_ok=True)
            now = self.now()
            path = self.settings.record_dir / f"{kind}-{now:%Y%m%d}.jsonl"
            with path.open("a", encoding="utf-8") as f:
                line = {"at": to_db(now), "mono": self.mono(), "response": data}
                f.write(json.dumps(line) + "\n")
        except OSError as e:
            log.warning("Could not record raw %s response: %r", kind, e)

    # -- fair shuffle ----------------------------------------------------------

    async def _feed_shuffle(self, snap: PlayerSnapshot, now: datetime) -> None:
        """Let the feeder react to this poll. Its failures never stop play tracking."""
        assert self.shuffle is not None
        try:
            events = self.shuffle.observe(snap, now)
        except Exception as e:
            self._shuffle_failed(e)
            return
        if self.shuffle.needs_queue_check:
            try:
                data = await self.client.queue()
                self._record_raw(data, "queue")
                items = data.get("queue") if isinstance(data, dict) else None
                uris = [i.get("uri") for i in items or [] if isinstance(i, dict)]
                events += self.shuffle.queue_seen([u for u in uris if isinstance(u, str)])
            except Exception as e:  # stays needed: checked again next poll
                self._shuffle_failed(e)
        # One failing event mustn't drop the others (e.g. the record of a queued pick).
        for event in events:
            try:
                if isinstance(event, Enqueue):
                    await self._enqueue(event, now)
                else:
                    self._record_shuffle_event(event, now)
            except Exception as e:
                self._shuffle_failed(e)

    def _shuffle_failed(self, e: Exception) -> None:
        error = str(e) or repr(e)
        if error != self.shuffle_error:  # it may repeat every poll: log it once
            log.warning("Fair shuffle: %r", e)
        self.shuffle_error = error

    async def _enqueue(self, event: Enqueue, now: datetime) -> None:
        assert self.shuffle is not None
        if event.already_queued:  # a leftover still waiting in Spotify's queue: just record it
            if event.session.id is not None:
                shuffle_db.add_pick(self.conn, event.session.id, event.uri, now)
            log.info("Fair shuffle: kept %s, still in Spotify's queue", event.uri)
            return
        try:
            await self.client.add_to_queue(event.uri)
        except (SpotifyAPIError, RateLimited, SpotifyUnavailable) as e:
            self.shuffle.enqueue_failed(event.uri)
            error = f"Could not add to Spotify's queue: {e}"
            if error != self.shuffle_error:  # it is retried every poll: log it once
                log.warning("Fair shuffle: %s", error)
            self.shuffle_error = error
            return
        self.shuffle_error = None
        if event.session.id is not None:
            shuffle_db.add_pick(self.conn, event.session.id, event.uri, now)
        log.info("Fair shuffle: queued %s", event.uri)

    def _record_shuffle_event(self, event: Event, now: datetime) -> None:
        if isinstance(event, SessionStarted):
            s = event.session
            s.id = shuffle_db.start_session(self.conn, s.context_uri, s.seed, now)
            log.info("Fair shuffle on: %s (session %d)", s.context_uri, s.id)
        elif isinstance(event, SessionEnded):
            s = event.session
            if s.id is not None:
                shuffle_db.end_session(self.conn, s.id, now, event.reason)
                if event.stale_uri is not None:
                    shuffle_db.set_pick_outcome(self.conn, s.id, event.stale_uri, "stale")
            log.info("Fair shuffle off (%s)", event.reason)
        elif isinstance(event, PickStarted):
            if event.session.id is not None:
                self._fair_playing = (event.uri, event.session.id)
        elif isinstance(event, PickMissed):
            if event.session.id is not None:
                shuffle_db.set_pick_outcome(self.conn, event.session.id, event.uri, "missed")
            log.info("Fair shuffle: %s left the queue unplayed", event.uri)
