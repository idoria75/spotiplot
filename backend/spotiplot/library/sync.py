"""Context sync: copies the track lists of playlists, Liked Songs and played albums.

Runs in the background (at startup, after login, every SYNC_INTERVAL, or on request)
and only refetches what changed:
- playlists: when their snapshot_id changes; only owned or collaborative ones, since
  Spotify serves playlist items for nothing else (Feb 2026 change);
- Liked Songs: when the first page (total count, newest addition) changes;
- albums: once, for albums that were played as a context;
- other people's playlists that were played as a context ("observed"): metadata only
  (name, owner, item count), refreshed daily. Spotify won't list their items, so their
  songs are known only from plays made in them.

Errors never escape the loop. A failing playlist is skipped; rate limits, login
problems and outages end the run and set `state`.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Literal

from spotiplot.config import Settings
from spotiplot.db import library, repo
from spotiplot.spotify.client import SpotifyClient
from spotiplot.spotify.errors import (
    NeedsLogin,
    NotConfigured,
    RateLimited,
    SpotifyAPIError,
    SpotifyUnavailable,
)
from spotiplot.spotify.models import TrackInfo, parse_track
from spotiplot.spotify.tokens import TokenStore
from spotiplot.timeutil import utcnow

log = logging.getLogger(__name__)

SyncState = Literal[
    "idle", "running", "not_configured", "needs_login", "rate_limited", "unavailable", "error"
]

STARTUP_DELAY = 20.0  # let the monitor take the first requests after a restart
SYNC_INTERVAL = 6 * 3600.0
ERROR_INTERVAL = 30 * 60.0
LOGIN_WAIT_INTERVAL = 3600.0  # login wakes the loop anyway
PAGE_DELAY = 0.2  # pause between page requests, to go easy on the quota
MAX_PAGES = 400  # 20,000 items per context
ALBUMS_PER_RUN = 25
OBSERVED_PER_RUN = 25
OBSERVED_REFRESH = timedelta(days=1)

LIKED_SONGS_NAME = "Liked Songs"


def liked_songs_uri(user_id: str) -> str:
    return f"spotify:user:{user_id}:collection"


class LibrarySync:
    def __init__(
        self,
        *,
        settings: Settings,
        store: TokenStore,
        client: SpotifyClient,
        conn: sqlite3.Connection,
        now: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        page_delay: float = PAGE_DELAY,
    ):
        self.settings = settings
        self.store = store
        self.client = client
        self.conn = conn
        self.now = now
        self.sleep = sleep
        self.page_delay = page_delay

        self.state: SyncState = "idle"
        self.last_error: str | None = None
        self.last_sync_at: datetime | None = None
        self.next_sync_at: datetime | None = None
        self.last_result: dict[str, int] | None = None
        self._wake = asyncio.Event()

    # -- loop ----------------------------------------------------------------

    async def run(self) -> None:
        delay = STARTUP_DELAY
        while True:
            self.next_sync_at = self.now() + timedelta(seconds=delay)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except TimeoutError:
                pass
            self._wake.clear()
            delay = await self.tick()

    def wake(self) -> None:
        """Sync now (after login, or when asked from the UI)."""
        self._wake.set()

    async def tick(self) -> float:
        """One sync run. Returns seconds until the next one."""
        if not self.settings.configured:
            return self._fail("not_configured", None, LOGIN_WAIT_INTERVAL)
        if self.store.get() is None:
            return self._fail("needs_login", None, LOGIN_WAIT_INTERVAL)
        self.state = "running"
        try:
            result = await self.sync()
        except (NeedsLogin, NotConfigured) as e:
            return self._fail("needs_login", str(e), LOGIN_WAIT_INTERVAL)
        except RateLimited as e:
            return self._fail("rate_limited", str(e), max(e.retry_after, 60.0))
        except SpotifyUnavailable as e:
            return self._fail("unavailable", str(e), ERROR_INTERVAL)
        except Exception as e:
            log.exception("Library sync failed")
            return self._fail("error", repr(e), ERROR_INTERVAL)
        self.state = "idle"
        self.last_error = None
        self.last_sync_at = self.now()
        self.last_result = result
        if any(result.values()):
            log.info("Library sync: %s", result)
        return SYNC_INTERVAL

    def _fail(self, state: SyncState, error: str | None, delay: float) -> float:
        if state != self.state or error != self.last_error:
            log.warning("Library sync -> %s%s", state, f": {error}" if error else "")
        self.state = state
        self.last_error = error
        return delay

    # -- sync ------------------------------------------------------------------

    async def sync(self) -> dict[str, int]:
        me = await self.client.me()
        user_id = me.get("id")
        if not isinstance(user_id, str) or not user_id:
            raise SpotifyAPIError(200, "GET /me returned no user id")
        repo.set_setting(self.conn, "spotify_user_id", user_id)

        result = {"playlists_synced": 0, "playlists_removed": 0, "liked_songs_synced": 0}
        synced, removed = await self._sync_playlists(user_id)
        result["playlists_synced"], result["playlists_removed"] = synced, removed
        result["liked_songs_synced"] = int(await self._sync_liked_songs(user_id))
        result["albums_synced"] = await self._sync_played_albums()
        result["observed_playlists_synced"] = await self._sync_played_playlists(user_id)
        return result

    async def _sync_playlists(self, user_id: str) -> tuple[int, int]:
        playlists = [
            p
            for page in await self._pages(lambda offset: self.client.my_playlists(offset=offset))
            for p in page
            if isinstance(p, dict)
        ]
        known = library.context_snapshots(self.conn, "playlist")
        keep: set[str] = set()
        synced = 0
        for p in playlists:
            uri, playlist_id = p.get("uri"), p.get("id")
            if not isinstance(uri, str) or not isinstance(playlist_id, str):
                continue
            owner = p.get("owner") if isinstance(p.get("owner"), dict) else {}
            if owner.get("id") != user_id and not p.get("collaborative"):
                continue  # Spotify no longer serves items of other people's playlists
            name = p.get("name") or "Untitled playlist"
            snapshot = p.get("snapshot_id") or None
            if uri in known and snapshot is not None and known[uri] == snapshot:
                library.rename_context(self.conn, uri, name, self.now())
                keep.add(uri)
                continue
            try:
                pages = await self._pages(
                    lambda offset, pid=playlist_id: self.client.playlist_items(pid, offset=offset)
                )
            except SpotifyAPIError as e:
                # Keep what we had; a playlist we can't read is retried next run.
                log.warning("Skipping playlist %s (%s): %s", name, uri, e)
                if uri in known:
                    keep.add(uri)
                continue
            tracks = [t for page in pages for t in _playlist_tracks(page)]
            library.save_context(
                self.conn,
                uri=uri,
                type="playlist",
                name=name,
                snapshot_id=snapshot,
                tracks=tracks,
                synced_at=self.now(),
            )
            keep.add(uri)
            synced += 1
        removed = library.delete_contexts_except(self.conn, "playlist", keep)
        return synced, removed

    async def _sync_liked_songs(self, user_id: str) -> bool:
        uri = liked_songs_uri(user_id)
        first = await self.client.saved_tracks(offset=0)
        items = [i for i in first.get("items") or [] if isinstance(i, dict)]
        newest = items[0] if items else {}
        track = newest.get("track") if isinstance(newest.get("track"), dict) else {}
        fingerprint = f"{first.get('total')}:{newest.get('added_at')}:{track.get('uri')}"
        if library.context_snapshots(self.conn, "collection").get(uri) == fingerprint:
            return False
        pages = await self._pages(
            lambda offset: self.client.saved_tracks(offset=offset), first=first
        )
        tracks = [
            t
            for page in pages
            for i in page
            if isinstance(i, dict)
            if (t := parse_track(i.get("track")))
        ]
        library.save_context(
            self.conn,
            uri=uri,
            type="collection",
            name=LIKED_SONGS_NAME,
            snapshot_id=fingerprint,
            tracks=tracks,
            synced_at=self.now(),
        )
        return True

    async def _sync_played_playlists(self, user_id: str) -> int:
        """Playlists played as a context but not synced from the library: usually other
        people's, stored as metadata only. One of the user's own (or collaborative) that
        isn't followed, and so missing from /me/playlists, gets its full track list."""
        synced = 0
        candidates = library.observed_playlist_candidates(
            self.conn, stale_before=self.now() - OBSERVED_REFRESH, limit=OBSERVED_PER_RUN
        )
        for uri in candidates:
            playlist_id = uri.removeprefix("spotify:playlist:")
            try:
                meta = await self.client.playlist(playlist_id)
            except SpotifyAPIError as e:
                # 404 for Spotify's own editorial/algorithmic playlists, 403 for private ones.
                log.info("No metadata for played playlist %s: %s", uri, e)
                meta = {}
            owner = meta.get("owner") if isinstance(meta.get("owner"), dict) else {}
            name = meta.get("name") or "Unavailable playlist"
            owner_name = owner.get("display_name") or owner.get("id") or None
            snapshot = meta.get("snapshot_id") or None
            # Item count: `items` since Feb 2026, `tracks` before.
            counts = (
                meta.get("items") if isinstance(meta.get("items"), dict) else meta.get("tracks")
            )
            total = counts.get("total") if isinstance(counts, dict) else None
            total = total if isinstance(total, int) else None

            tracks = None
            if meta and (owner.get("id") == user_id or meta.get("collaborative")):
                try:
                    pages = await self._pages(
                        lambda offset, pid=playlist_id: self.client.playlist_items(
                            pid, offset=offset
                        )
                    )
                    tracks = [t for page in pages for t in _playlist_tracks(page)]
                except SpotifyAPIError as e:
                    log.info("Items of played playlist %s unavailable: %s", uri, e)
            library.save_context(
                self.conn,
                uri=uri,
                type="playlist",
                name=name,
                snapshot_id=snapshot,
                tracks=tracks or [],
                synced_at=self.now(),
                complete=tracks is not None,
                # With a track list, its length is the count (save_context fills it in).
                track_total=total if tracks is None else None,
                owner_name=owner_name,
            )
            synced += 1
        return synced

    async def _sync_played_albums(self) -> int:
        synced = 0
        for uri in library.unsynced_album_contexts(self.conn, ALBUMS_PER_RUN):
            album_id = uri.removeprefix("spotify:album:")
            try:
                album = await self.client.album(album_id)
                first = album.get("tracks") if isinstance(album.get("tracks"), dict) else {}
                pages = await self._pages(
                    lambda offset, aid=album_id: self.client.album_tracks(aid, offset=offset),
                    first=first,
                )
            except SpotifyAPIError as e:
                log.warning("Skipping album %s: %s", uri, e)
                continue
            name = album.get("name") or "Unknown album"
            ref = {"name": name, "uri": album.get("uri") or uri}
            tracks = [
                t
                for page in pages
                for item in page
                if isinstance(item, dict)
                # Album track objects are "simplified": they carry no album of their own.
                if (t := parse_track({**item, "album": item.get("album") or ref}))
            ]
            library.save_context(
                self.conn,
                uri=uri,
                type="album",
                name=name,
                snapshot_id=None,
                tracks=tracks,
                synced_at=self.now(),
            )
            synced += 1
        return synced

    async def _pages(
        self,
        fetch: Callable[[int], Awaitable[dict[str, Any]]],
        *,
        first: dict[str, Any] | None = None,
    ) -> list[list[Any]]:
        """Follow an offset-paged list to its end. Returns the `items` of every page."""
        pages: list[list[Any]] = []
        offset = 0
        page = first
        for _ in range(MAX_PAGES):
            if page is None:
                await self.sleep(self.page_delay)
                page = await fetch(offset)
            items = page.get("items")
            items = items if isinstance(items, list) else []
            pages.append(items)
            offset += len(items)
            if not items or not page.get("next"):
                break
            page = None
        else:
            log.warning("Stopped paging after %d pages", MAX_PAGES)
        return pages


def _playlist_tracks(items: list[Any]) -> list[TrackInfo]:
    """Tracks of one page of playlist items; episodes and removed tracks are dropped.

    Since Feb 2026 the entry is under `item`; `track` is the older name.
    """
    tracks = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        obj = entry.get("item") if "item" in entry else entry.get("track")
        track = parse_track(obj)
        if track is not None:
            tracks.append(track)
    return tracks
