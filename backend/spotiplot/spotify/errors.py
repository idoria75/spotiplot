from __future__ import annotations


class SpotifyError(Exception):
    """Base class for every error the Spotify layer raises."""


class NotConfigured(SpotifyError):
    """Client ID, secret or PUBLIC_URL is missing."""


class NeedsLogin(SpotifyError):
    """No usable tokens: never logged in, or the refresh token was rejected."""


class RateLimited(SpotifyError):
    def __init__(self, retry_after: float, quota_exceeded: bool = False):
        self.retry_after = retry_after
        self.quota_exceeded = quota_exceeded
        kind = "quota exceeded" if quota_exceeded else "rate limited"
        super().__init__(f"Spotify {kind}; retry after {retry_after:.0f}s")


class SpotifyUnavailable(SpotifyError):
    """Network failure or 5xx that persisted through retries."""


class SpotifyAPIError(SpotifyError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"Spotify API error {status}: {message}")
