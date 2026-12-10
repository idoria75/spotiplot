"""Thin Spotify Web API client: only the endpoints spotiplot uses.

Error policy (no exit() anywhere):
- 401: refresh the access token once and retry.
- 429: raise RateLimited with Retry-After (callers decide how long to back off).
- 5xx / network errors: exponential back-off, then SpotifyUnavailable.
- other 4xx: SpotifyAPIError.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

from spotiplot.spotify.errors import RateLimited, SpotifyAPIError, SpotifyUnavailable
from spotiplot.spotify.oauth import OAuth, retry_after_seconds

log = logging.getLogger(__name__)

API_BASE = "https://api.spotify.com/v1"
PAGE_SIZE = 50


def backoff_seconds(attempt: int) -> float:
    return float(min(2 ** (attempt - 1), 30))


class SpotifyClient:
    def __init__(
        self,
        oauth: OAuth,
        http: httpx.AsyncClient,
        *,
        max_retries: int = 3,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.oauth = oauth
        self.http = http
        self.max_retries = max_retries
        self.sleep = sleep

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        expect_json: bool = True,
    ) -> Any:
        """The JSON body of a successful response (None if empty, or if expect_json is False:
        some write endpoints answer 200 with a body that isn't JSON)."""
        refreshed = False
        attempt = 0
        while True:
            token = await self.oauth.access_token()
            try:
                resp = await self.http.request(
                    method,
                    API_BASE + path,
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError as e:
                attempt += 1
                if attempt > self.max_retries:
                    raise SpotifyUnavailable(f"{method} {path}: {e!r}") from e
                await self.sleep(backoff_seconds(attempt))
                continue

            status = resp.status_code
            if status == 401 and not refreshed:
                refreshed = True
                await self.oauth.refresh(stale_access_token=token)
                continue
            if status == 429:
                raise RateLimited(retry_after_seconds(resp), "QUOTA_EXCEEDED" in resp.text)
            if status >= 500:
                attempt += 1
                if attempt > self.max_retries:
                    raise SpotifyUnavailable(f"{method} {path} returned {status}")
                await self.sleep(backoff_seconds(attempt))
                continue
            if status >= 400:
                raise SpotifyAPIError(status, _error_message(resp))
            if status == 204 or not resp.content or not expect_json:
                return None
            return resp.json()

    async def me(self) -> dict[str, Any]:
        return await self.request("GET", "/me") or {}

    async def player(self) -> dict[str, Any] | None:
        """Current playback state, or None when nothing is active (HTTP 204)."""
        return await self.request("GET", "/me/player", params={"additional_types": "episode"})

    async def queue(self) -> dict[str, Any]:
        """The user's queue: `currently_playing` and the upcoming `queue` items."""
        return await self.request("GET", "/me/player/queue") or {}

    async def add_to_queue(self, uri: str) -> None:
        """Append a track to the end of the user's queue (Premium only)."""
        # Answers 200 with a non-JSON body.
        await self.request("POST", "/me/player/queue", params={"uri": uri}, expect_json=False)

    async def recently_played(
        self, *, after_ms: int | None = None, limit: int = 50
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if after_ms is not None:
            params["after"] = after_ms
        return await self.request("GET", "/me/player/recently-played", params=params) or {}

    # -- library (Stage 2 context sync); all offset-paged, PAGE_SIZE items per page -----

    async def my_playlists(self, *, offset: int = 0) -> dict[str, Any]:
        params = {"limit": PAGE_SIZE, "offset": offset}
        return await self.request("GET", "/me/playlists", params=params) or {}

    async def playlist(self, playlist_id: str) -> dict[str, Any]:
        """Playlist metadata. Spotify's own editorial/algorithmic playlists return 404."""
        return await self.request("GET", f"/playlists/{quote(playlist_id, safe='')}") or {}

    async def playlist_items(self, playlist_id: str, *, offset: int = 0) -> dict[str, Any]:
        """Only works for playlists the user owns or collaborates on (Feb 2026 change)."""
        params = {"limit": PAGE_SIZE, "offset": offset}
        path = f"/playlists/{quote(playlist_id, safe='')}/items"
        return await self.request("GET", path, params=params) or {}

    async def saved_tracks(self, *, offset: int = 0, limit: int = PAGE_SIZE) -> dict[str, Any]:
        """Liked Songs, most recently added first."""
        params = {"limit": limit, "offset": offset}
        return await self.request("GET", "/me/tracks", params=params) or {}

    async def album(self, album_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/albums/{quote(album_id, safe='')}") or {}

    async def album_tracks(self, album_id: str, *, offset: int = 0) -> dict[str, Any]:
        params = {"limit": PAGE_SIZE, "offset": offset}
        path = f"/albums/{quote(album_id, safe='')}/tracks"
        return await self.request("GET", path, params=params) or {}


def _error_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200]
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message", err))
        if err:
            return str(err)
    return resp.text[:200]
