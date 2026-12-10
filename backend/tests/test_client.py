"""Spotify client + OAuth error handling against a mocked transport."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from conftest import T0, FakeClock

from spotiplot.config import Settings
from spotiplot.spotify.client import SpotifyClient
from spotiplot.spotify.errors import (
    NeedsLogin,
    RateLimited,
    SpotifyAPIError,
    SpotifyUnavailable,
)
from spotiplot.spotify.oauth import OAuth
from spotiplot.spotify.tokens import Tokens, TokenStore

TOKEN_URL = "https://accounts.spotify.com/api/token"


class Router:
    """Queue of canned responses per (method, url-path); records requests."""

    def __init__(self):
        self.routes: dict[tuple[str, str], list] = {}
        self.calls: list[httpx.Request] = []

    def add(self, method: str, url: str, *responses):
        self.routes.setdefault((method, url), []).extend(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = (request.method, str(request.url.copy_with(query=None)))
        queue = self.routes.get(key)
        if not queue:
            raise AssertionError(f"unexpected request {key}")
        r = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(r, Exception):
            raise r
        return r

    def count(self, url: str) -> int:
        return sum(1 for c in self.calls if str(c.url.copy_with(query=None)) == url)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        client_id="cid",
        client_secret="secret",
        public_url="https://spotiplot.test",
        data_dir=tmp_path,
    )


@pytest.fixture
def store(settings):
    s = TokenStore(settings.token_path)
    s.save(Tokens("access-1", "refresh-1", T0 + timedelta(hours=1), T0 - timedelta(days=10)))
    return s


@pytest.fixture
def router():
    return Router()


@pytest.fixture
async def client(settings, store, router):
    clock = FakeClock()
    http = httpx.AsyncClient(transport=httpx.MockTransport(router))
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)

    oauth = OAuth(settings, store, http, now=clock.now)
    c = SpotifyClient(oauth, http, sleep=fake_sleep)
    c.sleeps = sleeps
    c.clock = clock
    yield c
    await http.aclose()


ME = "https://api.spotify.com/v1/me"
PLAYER = "https://api.spotify.com/v1/me/player"


async def test_success_sends_bearer_token(client, router):
    router.add("GET", ME, httpx.Response(200, json={"display_name": "ivan"}))
    assert (await client.me())["display_name"] == "ivan"
    assert router.calls[0].headers["Authorization"] == "Bearer access-1"


async def test_204_means_nothing_playing(client, router):
    router.add("GET", PLAYER, httpx.Response(204))
    assert await client.player() is None


async def test_401_refreshes_once_and_retries(client, router, store):
    router.add("GET", ME, httpx.Response(401), httpx.Response(200, json={"id": "u"}))
    router.add(
        "POST",
        TOKEN_URL,
        httpx.Response(200, json={"access_token": "access-2", "expires_in": 3600}),
    )
    assert await client.me() == {"id": "u"}
    assert router.calls[-1].headers["Authorization"] == "Bearer access-2"
    assert store.get().access_token == "access-2"
    assert store.get().refresh_token == "refresh-1"  # not rotated -> kept


async def test_repeated_401_is_an_error_not_a_loop(client, router):
    router.add("GET", ME, httpx.Response(401))
    router.add(
        "POST",
        TOKEN_URL,
        httpx.Response(200, json={"access_token": "access-2", "expires_in": 3600}),
    )
    with pytest.raises(SpotifyAPIError):
        await client.me()
    assert router.count(TOKEN_URL) == 1


async def test_expired_access_token_refreshed_before_request(client, router, store):
    client.clock.advance(3600)
    router.add(
        "POST",
        TOKEN_URL,
        httpx.Response(
            200, json={"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 3600}
        ),
    )
    router.add("GET", ME, httpx.Response(200, json={}))
    await client.me()
    assert store.get().refresh_token == "refresh-2"
    assert router.calls[0].url == TOKEN_URL


async def test_invalid_grant_clears_tokens_and_needs_login(client, router, store, settings):
    router.add("GET", ME, httpx.Response(401))
    router.add(
        "POST",
        TOKEN_URL,
        httpx.Response(
            400, json={"error": "invalid_grant", "error_description": "Refresh token revoked"}
        ),
    )
    with pytest.raises(NeedsLogin):
        await client.me()
    assert store.get() is None
    assert not settings.token_path.exists()
    with pytest.raises(NeedsLogin):  # stays logged out, no further token calls
        await client.me()
    assert router.count(TOKEN_URL) == 1


async def test_429_raises_with_retry_after(client, router):
    router.add("GET", PLAYER, httpx.Response(429, headers={"Retry-After": "17"}))
    with pytest.raises(RateLimited) as e:
        await client.player()
    assert e.value.retry_after == 17
    assert not e.value.quota_exceeded


async def test_429_quota_exceeded(client, router):
    router.add(
        "GET",
        PLAYER,
        httpx.Response(
            429,
            headers={"Retry-After": "3600"},
            json={"error": {"status": 429, "message": "QUOTA_EXCEEDED"}},
        ),
    )
    with pytest.raises(RateLimited) as e:
        await client.player()
    assert e.value.quota_exceeded
    assert e.value.retry_after == 3600


async def test_5xx_retries_with_backoff_then_succeeds(client, router):
    router.add("GET", ME, httpx.Response(502), httpx.Response(503), httpx.Response(200, json={}))
    assert await client.me() == {}
    assert client.sleeps == [1.0, 2.0]


async def test_5xx_gives_up(client, router):
    router.add("GET", ME, httpx.Response(500))
    with pytest.raises(SpotifyUnavailable):
        await client.me()
    assert router.count(ME) == 4  # 1 + 3 retries
    assert client.sleeps == [1.0, 2.0, 4.0]


async def test_network_error_retries_then_unavailable(client, router):
    router.add("GET", ME, httpx.ConnectError("no route to host"))
    with pytest.raises(SpotifyUnavailable):
        await client.me()
    assert router.count(ME) == 4


async def test_403_is_api_error(client, router):
    router.add(
        "GET", ME, httpx.Response(403, json={"error": {"status": 403, "message": "Forbidden"}})
    )
    with pytest.raises(SpotifyAPIError, match="Forbidden"):
        await client.me()


async def test_not_logged_in(client, router, store):
    store.clear()
    with pytest.raises(NeedsLogin):
        await client.me()
    assert router.calls == []


async def test_code_exchange_stores_tokens(settings, tmp_path, router):
    store = TokenStore(settings.token_path)
    router.add(
        "POST",
        TOKEN_URL,
        httpx.Response(
            200,
            json={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": "x y"},
        ),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(router)) as http:
        oauth = OAuth(settings, store, http, now=lambda: T0)
        await oauth.exchange_code("the-code")
    body = router.calls[0].content.decode()
    assert "grant_type=authorization_code" in body
    assert "redirect_uri=https%3A%2F%2Fspotiplot.test%2Fauth%2Fcallback" in body
    assert router.calls[0].headers["Authorization"].startswith("Basic ")
    t = TokenStore(settings.token_path).get()  # reloaded from disk
    assert (t.access_token, t.refresh_token, t.authorized_at) == ("a", "r", T0)
    assert t.refresh_expires_at == T0 + timedelta(days=182)
    assert oct(settings.token_path.stat().st_mode & 0o777) == "0o600"


async def test_code_exchange_invalid_grant_does_not_clear_existing(settings, store, router):
    router.add("POST", TOKEN_URL, httpx.Response(400, json={"error": "invalid_grant"}))
    async with httpx.AsyncClient(transport=httpx.MockTransport(router)) as http:
        oauth = OAuth(settings, store, http, now=lambda: T0)
        with pytest.raises(SpotifyAPIError):
            await oauth.exchange_code("stale-code")
    assert store.get() is not None


def test_authorize_url_has_all_scopes(settings, store):
    oauth = OAuth(settings, store, http=None)  # type: ignore[arg-type]
    url = httpx.URL(oauth.authorize_url("st"))
    scopes = url.params["scope"].split()
    assert "user-modify-playback-state" in scopes and "user-library-read" in scopes
    assert url.params["redirect_uri"] == "https://spotiplot.test/auth/callback"
    assert url.params["state"] == "st"


async def test_library_endpoints_use_new_paths_and_offset_paging(client, router):
    api = "https://api.spotify.com/v1"
    for path in (
        "/me/playlists",
        "/playlists/p%2F1/items",
        "/me/tracks",
        "/albums/a1",
        "/albums/a1/tracks",
    ):
        router.add("GET", api + path, httpx.Response(200, json={"items": []}))
    await client.my_playlists(offset=50)
    await client.playlist_items("p/1", offset=100)  # ids are quoted into the path
    await client.saved_tracks(offset=0, limit=1)
    await client.album("a1")
    await client.album_tracks("a1", offset=50)
    params = [dict(c.url.params) for c in router.calls]
    assert params == [
        {"limit": "50", "offset": "50"},
        {"limit": "50", "offset": "100"},
        {"limit": "1", "offset": "0"},
        {},
        {"limit": "50", "offset": "50"},
    ]


async def test_add_to_queue_accepts_a_non_json_body(client, router):
    # Spotify answers POST /me/player/queue with 200 and a body that isn't JSON.
    router.add("POST", "https://api.spotify.com/v1/me/player/queue", httpx.Response(200, text="ok"))
    assert await client.add_to_queue("spotify:track:x") is None
    (call,) = router.calls
    assert call.url.params["uri"] == "spotify:track:x"
