"""Authorization Code flow, server side."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from spotiplot.config import Settings
from spotiplot.spotify.errors import (
    NeedsLogin,
    NotConfigured,
    RateLimited,
    SpotifyAPIError,
    SpotifyUnavailable,
)
from spotiplot.spotify.tokens import Tokens, TokenStore
from spotiplot.timeutil import utcnow

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

# Everything Stages 1-3 need, requested up front so there is only one consent.
SCOPES = (
    "user-read-playback-state",
    "user-read-currently-playing",
    "user-read-recently-played",
    "user-modify-playback-state",
    "playlist-read-private",
    "playlist-read-collaborative",
    "user-library-read",
)

# Refresh the access token this long before Spotify says it expires.
EXPIRY_MARGIN = timedelta(seconds=60)


def retry_after_seconds(resp: httpx.Response, default: float = 5.0) -> float:
    try:
        return max(1.0, float(resp.headers["Retry-After"]))
    except (KeyError, ValueError):
        return default


class OAuth:
    def __init__(
        self,
        settings: Settings,
        store: TokenStore,
        http: httpx.AsyncClient,
        now: Callable[[], datetime] = utcnow,
    ):
        self.settings = settings
        self.store = store
        self.http = http
        self.now = now
        self._lock = asyncio.Lock()

    def authorize_url(self, state: str) -> str:
        if not self.settings.configured:
            raise NotConfigured(
                "SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET and PUBLIC_URL are required"
            )
        params = {
            "client_id": self.settings.client_id,
            "response_type": "code",
            "redirect_uri": self.settings.redirect_uri,
            "scope": " ".join(SCOPES),
            "state": state,
        }
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    async def exchange_code(self, code: str) -> Tokens:
        payload = await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.settings.redirect_uri,
            },
            is_refresh=False,
        )
        now = self.now()
        tokens = Tokens(
            access_token=payload["access_token"],
            refresh_token=payload["refresh_token"],
            expires_at=now + timedelta(seconds=int(payload.get("expires_in", 3600))),
            authorized_at=now,
            scope=payload.get("scope", ""),
        )
        self.store.save(tokens)
        log.info("Spotify login completed")
        return tokens

    async def access_token(self) -> str:
        tokens = self.store.get()
        if tokens is None:
            raise NeedsLogin("Not logged in to Spotify")
        if tokens.expires_at - EXPIRY_MARGIN > self.now():
            return tokens.access_token
        return (await self.refresh(stale_access_token=tokens.access_token)).access_token

    async def refresh(self, stale_access_token: str | None = None) -> Tokens:
        """Refresh the access token. Concurrent callers share one refresh."""
        async with self._lock:
            tokens = self.store.get()
            if tokens is None:
                raise NeedsLogin("Not logged in to Spotify")
            if stale_access_token is not None and tokens.access_token != stale_access_token:
                return tokens  # refreshed by another caller while we waited
            payload = await self._token_request(
                {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token},
                is_refresh=True,
            )
            new = replace(
                tokens,
                access_token=payload["access_token"],
                # Spotify may or may not rotate the refresh token.
                refresh_token=payload.get("refresh_token") or tokens.refresh_token,
                expires_at=self.now() + timedelta(seconds=int(payload.get("expires_in", 3600))),
                scope=payload.get("scope", tokens.scope),
            )
            self.store.save(new)
            return new

    async def _token_request(self, data: dict[str, str], *, is_refresh: bool) -> dict[str, Any]:
        if not self.settings.configured:
            raise NotConfigured(
                "SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET and PUBLIC_URL are required"
            )
        try:
            resp = await self.http.post(
                TOKEN_URL,
                data=data,
                auth=(self.settings.client_id, self.settings.client_secret),
            )
        except httpx.TransportError as e:
            raise SpotifyUnavailable(f"Spotify token endpoint unreachable: {e!r}") from e

        if resp.status_code == 200:
            return resp.json()

        try:
            body = resp.json()
        except ValueError:
            body = {}
        error = body.get("error", "") if isinstance(body, dict) else ""
        description = body.get("error_description", "") if isinstance(body, dict) else ""

        if is_refresh and resp.status_code == 400 and error == "invalid_grant":
            # Refresh token expired (6-month limit) or was revoked: drop it, keep running.
            self.store.clear()
            log.warning("Spotify rejected the refresh token (invalid_grant); log in again")
            raise NeedsLogin("Spotify rejected the refresh token; log in again")
        if resp.status_code == 429:
            raise RateLimited(retry_after_seconds(resp), "QUOTA_EXCEEDED" in resp.text)
        if resp.status_code >= 500:
            raise SpotifyUnavailable(f"Spotify token endpoint returned {resp.status_code}")
        raise SpotifyAPIError(resp.status_code, f"token endpoint: {error} {description}".strip())
